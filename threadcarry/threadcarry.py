"""Reconcile a compacted LangChain todo snapshot with a revisioned evidence ledger."""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
import sys
from collections import deque
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable, Optional

Record = dict[str, Any]
ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
MARKER = re.compile(r"^\[tc:([A-Za-z0-9_-]{1,64})@([1-9][0-9]{0,15})\] (.*)$", re.S)


def _string(obj: Any, field: str) -> str:
    if not isinstance(obj, str) or not obj.strip():
        raise ValueError("missing or invalid " + field)
    return obj


def _key(obj: Any) -> str:
    value = _string(obj, "identifier")
    if not ID.fullmatch(value):
        raise ValueError("invalid identifier")
    return value


def _hash(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


@dataclass
class Task:
    text: str
    needs: list[str]
    revision: int = 1
    status: str = "pending"
    evidence: Optional[str] = None
    reason: Optional[str] = None


class Board:
    """Append one event at a time. Invalid and conflicting events leave state unchanged."""

    def __init__(self) -> None:
        self._tasks: dict[str, Task] = {}
        self._events: dict[str, str] = {}
        self.head = _hash([])
        self._changes: list[Record] = []

    def _dependencies(self, key: str, needs: Any) -> list[str]:
        if not isinstance(needs, list):
            raise ValueError("needs must be an array")
        names = [_key(n) for n in needs]
        if len(set(names)) != len(names):
            raise ValueError("duplicate dependency")
        queue = list(names)
        seen = set()
        while queue:
            k = queue.pop()
            if k == key:
                raise ValueError("task dependency cycle")
            if k not in self._tasks:
                raise ValueError(f"unknown dependency {k}")
            if k not in seen:
                seen.add(k)
                queue.extend(self._tasks[k].needs)
        return names

    def _invalidate(self, key: str, event: str) -> list[str]:
        reverse: dict[str, list[str]] = {}
        for child, t in self._tasks.items():
            for parent in t.needs:
                reverse.setdefault(parent, []).append(child)
        changed = []
        queue = deque([key])
        seen = {key}
        while queue:
            for dep in reverse.get(queue.popleft(), []):
                if dep in seen:
                    continue
                seen.add(dep)
                task = self._tasks[dep]
                if task.status == "cancelled":
                    continue
                task.status = "pending"
                task.revision += 1
                task.evidence = None
                task.reason = f"prerequisite {key} changed at {event}"
                changed.append(dep)
                queue.append(dep)
        return changed

    def apply(self, event: Record) -> bool:
        if not isinstance(event, dict):
            raise ValueError("expected an event object")
        eid = _key(event.get("event"))
        key = _key(event.get("id"))
        kind = _key(event.get("op"))
        fingerprint = _hash(event)
        if eid in self._events:
            if self._events[eid] != fingerprint:
                raise ValueError(f"conflicting duplicate event {eid}")
            return False
        mandatory = {"event", "id", "op", "base"}
        flags = {
            "add": {"text", "needs"},
            "revise": {"text", "needs"},
            "start": set(),
            "complete": {"evidence"},
            "cancel": {"reason"},
            "reopen": {"reason"},
        }
        if kind not in flags or set(event) - mandatory - flags[kind]:
            raise ValueError("bad operation or unexpected fields")
        old = self._tasks.get(key)
        base = event.get("base")
        if type(base) is not int or base != (old.revision if old else 0):
            raise ValueError(f"stale base for {key}")
        if kind == "add":
            if old:
                raise ValueError(f"{key} already exists")
            task = Task(
                _string(event.get("text"), "text"),
                self._dependencies(key, event.get("needs", [])),
            )
        else:
            if old is None:
                raise ValueError(f"unknown task {key}")
            task = copy.deepcopy(old)
            task.revision += 1
            if kind == "reopen":
                if old.status not in ("completed", "cancelled"):
                    raise ValueError("only terminal tasks can reopen")
                task.reason = _string(event.get("reason"), "reason")
                task.status = "pending"
                task.evidence = None
            elif old.status == "cancelled":
                raise ValueError("explicitly reopen cancelled work first")
            elif kind == "revise":
                if not {"text", "needs"}.intersection(event):
                    raise ValueError("no revision supplied")
                task.text = _string(event.get("text", old.text), "text")
                task.needs = self._dependencies(key, event.get("needs", old.needs))
                if task.text == old.text and task.needs == old.needs:
                    raise ValueError("empty revision")
                task.status = "pending"
                task.evidence = None
                task.reason = "definition revised"
            elif kind == "cancel":
                task.status = "cancelled"
                task.reason = _string(event.get("reason"), "reason")
                task.evidence = None
            else:
                if old.status == "completed":
                    raise ValueError("completed work must be reopened or revised")
                if any(self._tasks[n].status != "completed" for n in task.needs):
                    raise ValueError(f"{key} has unresolved prerequisites")
                if kind == "start" and old.status == "in_progress":
                    raise ValueError("task already started")
                task.status = "in_progress" if kind == "start" else "completed"
                task.reason = None
                if kind == "complete":
                    task.evidence = _string(event.get("evidence"), "evidence")
        self._tasks[key] = task
        changed = (
            self._invalidate(key, eid) if kind in ("revise", "cancel", "reopen") else []
        )
        self._events[eid] = fingerprint
        self.head = _hash([self.head, fingerprint])
        self._changes.append(
            {"event": eid, "id": key, "revision": task.revision, "invalidated": changed}
        )
        return True

    def snapshot(self) -> Record:
        return {
            "head": self.head,
            "tasks": {k: asdict(v) for k, v in self._tasks.items()},
            "changes": copy.deepcopy(self._changes),
            "ready": [
                k
                for k, v in self._tasks.items()
                if v.status in ("pending", "in_progress")
                and all(self._tasks[n].status == "completed" for n in v.needs)
            ],
            "blocked": {
                k: [n for n in v.needs if self._tasks[n].status != "completed"]
                for k, v in self._tasks.items()
                if v.status == "pending"
                and any(self._tasks[n].status != "completed" for n in v.needs)
            },
        }

    def todos(self) -> list[Record]:
        """Embed stable identities in LangChain's content/status schema."""
        return [
            {"content": f"[tc:{k}@{task.revision}] {task.text}", "status": task.status}
            for k, task in self._tasks.items()
            if task.status != "cancelled"
        ]

    def reconcile(self, observed: list[Record]) -> Record:
        """Construct a guarded patch. Foreign managed IDs and ambiguous duplicates block repair."""
        if not isinstance(observed, list):
            raise ValueError("expected an array of todos")
        issues = []
        unmanaged = []
        seen = set()
        blocked = False
        for i, row in enumerate(observed):
            if (
                not isinstance(row, dict)
                or not isinstance(row.get("content"), str)
                or row.get("status") not in ("pending", "in_progress", "completed")
            ):
                raise ValueError(f"invalid todo at {i}")
            match = MARKER.fullmatch(row["content"])
            if not match:
                if row["content"].startswith("[tc:"):
                    blocked = True
                    issues.append({"code": "malformed_marker", "index": i})
                else:
                    unmanaged.append(copy.deepcopy(row))
                continue
            key, rev, text = match.groups()
            if key in seen:
                issues.append({"code": "duplicate", "id": key, "index": i})
                blocked = True
                continue
            seen.add(key)
            t = self._tasks.get(key)
            if not t:
                issues.append({"code": "unknown_id", "id": key, "index": i})
                blocked = True
                continue
            if int(rev) > t.revision:
                issues.append({"code": "ledger_behind", "id": key, "index": i})
                blocked = True
            if set(row) - {"content", "status"}:
                issues.append({"code": "extra_managed_fields", "id": key, "index": i})
                blocked = True
            if t.status == "cancelled":
                issues.append({"code": "cancelled_reappeared", "id": key, "index": i})
                continue
            if int(rev) < t.revision:
                issues.append({"code": "stale", "id": key, "index": i})
            if text != t.text:
                issues.append({"code": "text_changed", "id": key, "index": i})
            if row["status"] != t.status:
                code = (
                    "unverified_completion"
                    if row["status"] == "completed"
                    else "status_changed"
                )
                issues.append({"code": code, "id": key, "index": i})
        for key, task in self._tasks.items():
            if key not in seen and task.status != "cancelled":
                issues.append({"code": "missing", "id": key})
        replacement = self.todos() + unmanaged
        changes = []
        if issues and not blocked:
            changes = [
                {"op": "test", "path": "/todos", "value": copy.deepcopy(observed)},
                {"op": "replace", "path": "/todos", "value": replacement},
            ]
        return {
            "head": self.head,
            "issues": issues,
            "unmanaged": len(unmanaged),
            "action": "review" if blocked else "repair" if issues else "clean",
            "patch": changes,
        }


def replay(events: Iterable[Record]) -> Board:
    board = Board()
    for n, event in enumerate(events, 1):
        try:
            board.apply(event)
        except ValueError as e:
            raise ValueError(f"event {n}: {e}") from e
    return board


def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("events", help="JSONL ledger, or -")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument(
        "--todos", action="store_true", help="emit LangChain-compatible todos only"
    )
    mode.add_argument(
        "--check", metavar="FILE", help="compare a JSON todo array to the ledger"
    )
    a = p.parse_args(argv)
    try:
        data = (
            sys.stdin.read()
            if a.events == "-"
            else Path(a.events).read_text(encoding="utf8")
        )
        board = replay(json.loads(line) for line in data.splitlines() if line.strip())
        if a.check:
            result = board.reconcile(json.loads(Path(a.check).read_text(encoding="utf8")))
            print(json.dumps(result, indent=2))
            return {"clean": 0, "repair": 1, "review": 3}[result["action"]]
        print(json.dumps(board.todos() if a.todos else board.snapshot(), indent=2))
        return 0
    except (OSError, ValueError, RecursionError) as e:
        p.error(str(e))
    return 2


def _entry() -> int:
    """Run the sample from source or from the installed wheel, independent of cwd."""
    import sys
    from pathlib import Path

    if sys.argv[1:] != ["--demo"]:
        if sys.argv[1:] in (["--help"], ["-h"]):
            print("Run the bundled example with threadcarry --demo.")
        return main()
    samples = Path(__file__).resolve().parent
    if (
        not (samples / "example.jsonl").is_file()
        or not (samples / "pyproject.toml").is_file()
    ):
        from importlib.metadata import distribution

        dist = distribution("ls787-threadcarry")
        suffix = "share/ls787/threadcarry/example.jsonl"
        match = next((f for f in dist.files or [] if f.as_posix().endswith(suffix)), None)
        if match is None:
            raise SystemExit(
                "Demo data unavailable. Install a wheel or use the source directory."
            )
        samples = Path(str(dist.locate_file(match))).parent
    return main([str(samples / "example.jsonl"), "--todos"])


if __name__ == "__main__":
    raise SystemExit(_entry())
