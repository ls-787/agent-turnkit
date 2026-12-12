"""Compare LangGraph checkpoint branches from a value-free JSONL manifest."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import defaultdict, deque
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

Record = dict[str, Any]


def _string(s: Any, *, empty: bool = False) -> str:
    if not isinstance(s, str) or (not empty and not s.strip()):
        raise ValueError("expected a string identifier")
    return s


def _json_shape(value: Any) -> None:
    if isinstance(value, dict):
        for name, child in value.items():
            if not isinstance(name, str):
                raise ValueError("non-string key")
            _json_shape(child)
    elif isinstance(value, list):
        for child in value:
            _json_shape(child)
    elif value is not None and type(value) not in (str, int, float, bool):
        raise ValueError("unsupported value")


def _hash(obj: Any, key: bytes = b"") -> str:
    raw = json.dumps(
        obj, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode()
    return hashlib.blake2b(raw, key=key, digest_size=32).hexdigest()


@dataclass(frozen=True)
class Checkpoint:
    id: str
    parent: Optional[str]
    thread: str
    namespace: str
    projection: str
    keys: dict[str, str]
    next_nodes: tuple[str, ...]
    source: str

    def as_dict(self) -> Record:
        row = asdict(self)
        row["next_nodes"] = list(self.next_nodes)
        return row

    @classmethod
    def from_dict(cls, r: Record) -> Checkpoint:
        if not isinstance(r, dict) or set(r) != {
            "id",
            "parent",
            "thread",
            "namespace",
            "projection",
            "keys",
            "next_nodes",
            "source",
        }:
            raise ValueError("unexpected checkpoint shape")
        if not isinstance(r["keys"], dict) or not isinstance(r["next_nodes"], list):
            raise ValueError("invalid fields or next_nodes")
        for name, digest in r["keys"].items():
            _string(name)
            if (
                not isinstance(digest, str)
                or len(digest) != 64
                or any(x not in "0123456789abcdef" for x in digest)
            ):
                raise ValueError("expected a 32-byte hex fingerprint")
        return cls(
            _string(r["id"]),
            _string(r["parent"]) if r["parent"] is not None else None,
            _string(r["thread"]),
            _string(r["namespace"], empty=True),
            _string(r["projection"]),
            dict(r["keys"]),
            tuple(_string(v) for v in r["next_nodes"]),
            _string(r["source"]),
        )


def capture(
    snapshot: Any,
    *,
    key: bytes = b"",
    version: str = "json-v1",
    project: Optional[Callable[[Any], Record]] = None,
) -> Record:
    """Take a LangGraph StateSnapshot and retain fingerprints of its projected fields."""
    try:
        cfg = snapshot.config["configurable"]
        up = (
            snapshot.parent_config["configurable"]
            if snapshot.parent_config is not None
            else None
        )
        fields = project(snapshot.values) if project is not None else snapshot.values
        metadata = snapshot.metadata or {}
        name = cfg["checkpoint_id"]
        thread = cfg["thread_id"]
        namespace = cfg.get("checkpoint_ns", "")
        if up is not None and (up["thread_id"], up.get("checkpoint_ns", "")) != (
            thread,
            namespace,
        ):
            raise ValueError("parent scope mismatch")
        parent = up["checkpoint_id"] if up is not None else None
    except (AttributeError, TypeError, KeyError) as exc:
        raise ValueError("malformed snapshot") from exc
    if not isinstance(fields, dict):
        raise ValueError("project state into a field dictionary")
    if not isinstance(key, bytes) or len(key) > 64:
        raise ValueError("key must be 0–64 bytes")
    version = _string(version)
    try:
        _json_shape(fields)
        hashes = {_string(k): _hash([k, v], key) for k, v in fields.items()}
    except (TypeError, ValueError, RecursionError) as exc:
        raise ValueError("state fields need a deterministic JSON projection") from exc
    return Checkpoint.from_dict(
        {
            "id": name,
            "parent": parent,
            "thread": thread,
            "namespace": namespace,
            "projection": _hash(["projection", version], key),
            "keys": hashes,
            "next_nodes": list(snapshot.next),
            "source": metadata.get("source", "unknown"),
        }
    ).as_dict()


def _diff(a: Checkpoint, b: Checkpoint) -> list[str]:
    return sorted(
        k for k in a.keys.keys() | b.keys.keys() if a.keys.get(k) != b.keys.get(k)
    )


class History:
    """An order-independent, validated forest scoped to one thread and namespace."""

    def __init__(self, records: Iterable[Record], *, allow_partial: bool = False):
        self.nodes: dict[str, Checkpoint] = {}
        self.children: dict[str, list[str]] = defaultdict(list)
        for row in records:
            node = Checkpoint.from_dict(row)
            if node.id in self.nodes and self.nodes[node.id] != node:
                raise ValueError("checkpoint ID collision")
            self.nodes[node.id] = node
        if not self.nodes:
            raise ValueError("empty checkpoint set")
        if len({(s.thread, s.namespace, s.projection) for s in self.nodes.values()}) != 1:
            raise ValueError("mixed threads, namespaces or projections")
        roots = []
        self.missing = set()
        for item in self.nodes.values():
            if item.parent is not None and item.parent in self.nodes:
                self.children[item.parent].append(item.id)
            else:
                roots.append(item.id)
                if item.parent is not None:
                    self.missing.add(item.parent)
        if self.missing and not allow_partial:
            raise ValueError(
                "missing parents. Export the full thread or request a partial view"
            )
        self.roots = sorted(roots)
        todo = deque(self.roots)
        visited = 0
        while todo:
            s = todo.popleft()
            visited += 1
            todo.extend(self.children.get(s, []))
        if visited != len(self.nodes):
            raise ValueError("cycle in checkpoint parents")

    def summary(self) -> Record:
        return {
            "size": len(self.nodes),
            "roots": self.roots,
            "missing_parents": sorted(self.missing),
            "tips": sorted(k for k in self.nodes if k not in self.children),
            "forks": {k: sorted(v) for k, v in sorted(self.children.items()) if len(v) > 1},
        }

    def path(self, tip: str) -> list[str]:
        if tip not in self.nodes:
            raise ValueError("unknown checkpoint")
        seq = []
        while tip in self.nodes:
            seq.append(tip)
            parent = self.nodes[tip].parent
            if parent is None:
                break
            tip = parent
        return seq[::-1]

    def _edits(self, line: list[str]) -> list[Record]:
        result = []
        for parent, child in zip(line, line[1:]):
            p, q = self.nodes[parent], self.nodes[child]
            result.append(
                {
                    "id": child,
                    "source": q.source,
                    "changed": _diff(p, q),
                    "next_changed": p.next_nodes != q.next_nodes,
                }
            )
        return result

    def compare(self, left: str, right: str) -> Record:
        a, b = self.path(left), self.path(right)
        split = 0
        while split < min(len(a), len(b)) and a[split] == b[split]:
            split += 1
        if not split:
            raise ValueError("no recorded shared ancestor")
        base = a[split - 1]
        le, re = self._edits(a[split - 1 :]), self._edits(b[split - 1 :])
        terminal = _diff(self.nodes[left], self.nodes[right])
        changed_l = {k for op in le for k in op["changed"]}
        changed_r = {k for op in re for k in op["changed"]}
        both = changed_l & changed_r
        return {
            "base": base,
            "left": le,
            "right": re,
            "prefix_incomplete": self.nodes[a[0]].parent is not None,
            "left_only_touched": sorted(changed_l - changed_r),
            "right_only_touched": sorted(changed_r - changed_l),
            "both_touched_different": sorted(both & set(terminal)),
            "both_touched_same_final": sorted(both - set(terminal)),
            "final_differences": terminal,
            "different_next_nodes": self.nodes[left].next_nodes
            != self.nodes[right].next_nodes,
            "same_observed_end": not terminal
            and self.nodes[left].next_nodes == self.nodes[right].next_nodes,
        }

    def dot(self) -> str:
        """Render DOT using quoted identifiers, without embedding field values."""
        out = ["digraph checkpoints {"]
        for k, node in sorted(self.nodes.items()):
            out.append(
                f"  {json.dumps(k)} [label={json.dumps(k + ' (' + node.source + ')')}];"
            )
            if node.parent is not None:
                style = "solid" if node.parent in self.nodes else "dashed"
                out.append(
                    f"  {json.dumps(node.parent)} -> {json.dumps(k)} [style={style}];"
                )
        return "\n".join(out + ["}"])


def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("manifest", help="captured checkpoint rows as JSONL or -")
    p.add_argument(
        "--allow-partial",
        action="store_true",
        help="allow absent parents. Gaps are never bridged",
    )
    view = p.add_mutually_exclusive_group()
    view.add_argument("--path", metavar="TIP")
    view.add_argument("--compare", metavar=("LEFT", "RIGHT"), nargs=2)
    view.add_argument("--dot", action="store_true")
    a = p.parse_args(argv)
    try:
        raw = (
            sys.stdin.read()
            if a.manifest == "-"
            else Path(a.manifest).read_text(encoding="utf8")
        )
        history = History(
            (json.loads(s) for s in raw.splitlines() if s.strip()),
            allow_partial=a.allow_partial,
        )
        result: Any
        if a.dot:
            print(history.dot())
            return 0
        if a.path:
            result = {
                "path": history.path(a.path),
                "missing_parents": sorted(history.missing),
            }
        elif a.compare:
            result = history.compare(*a.compare)
        else:
            result = history.summary()
        print(json.dumps(result, indent=2))
        return 0
    except (RecursionError, ValueError, OSError) as exc:
        p.error(str(exc))
    return 2


def _entry() -> int:
    """Run the sample from source or from the installed wheel, independent of cwd."""
    import sys
    from pathlib import Path

    if sys.argv[1:] != ["--demo"]:
        if sys.argv[1:] in (["--help"], ["-h"]):
            print("Run the bundled example with turnfork --demo.")
        return main()
    samples = Path(__file__).resolve().parent
    if (
        not (samples / "example.jsonl").is_file()
        or not (samples / "pyproject.toml").is_file()
    ):
        from importlib.metadata import distribution

        dist = distribution("ls787-turnfork")
        suffix = "share/ls787/turnfork/example.jsonl"
        match = next((f for f in dist.files or [] if f.as_posix().endswith(suffix)), None)
        if match is None:
            raise SystemExit(
                "Demo data unavailable. Install a wheel or use the source directory."
            )
        samples = Path(str(dist.locate_file(match))).parent
    return main([str(samples / "example.jsonl"), "--compare", "A", "B"])


if __name__ == "__main__":
    raise SystemExit(_entry())
