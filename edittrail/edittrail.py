"""Reconstruct file-operation evidence across Claude Code compaction boundaries, offline."""

from __future__ import annotations

import argparse
import hashlib
import json
import posixpath
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Optional

Record = dict[str, Any]
MAX_CHARS = 8 * 1024 * 1024
SUPPORTED = ("Write", "Edit", "MultiEdit", "NotebookEdit")


def _text(val: Any) -> bool:
    return isinstance(val, str) and bool(val.strip())


def _path(raw: Any, cwd: Any, root: str) -> Optional[str]:
    if not _text(raw) or "\x00" in raw:
        return None
    if not posixpath.isabs(raw):
        if not _text(cwd) or not posixpath.isabs(cwd):
            return None
        raw = posixpath.join(cwd, raw)
    path = posixpath.normpath(raw)
    if path == root or posixpath.commonpath([path, root]) != root:
        return None
    return posixpath.relpath(path, root)


def _digest(body: str) -> str:
    return hashlib.sha256(body.encode()).hexdigest()


@dataclass(frozen=True)
class Entry:
    line: int
    row: Record


def _lineage(
    rows: Iterable[Record], leaf: Optional[str], strict: bool
) -> tuple[list[Entry], int, list[str]]:
    index: dict[str, Entry] = {}
    parents: dict[str, Optional[str]] = {}
    warnings = []
    last = None
    for line, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise ValueError(f"invalid entry at line {line}")
        uid = row.get("uuid")
        if not isinstance(uid, str) or not uid.strip():
            if (
                row.get("type") in ("assistant", "user")
                or row.get("subtype") == "compact_boundary"
            ):
                raise ValueError(f"missing message uuid at line {line}")
            continue
        if uid in index:
            if index[uid].row != row:
                raise ValueError(f"conflicting UUID at line {line}")
            continue
        parent = row.get("parentUuid")
        # Logical links intentionally recover the superseded history only at compaction.
        if row.get("type") == "system" and row.get("subtype") == "compact_boundary":
            parent = row.get("logicalParentUuid") or parent
            if parent is None:
                if strict:
                    raise ValueError("compact boundary has no parent evidence")
                warnings.append("unlinked_compaction")

        if parent is not None and not _text(parent):
            raise ValueError(f"invalid parent at line {line}")
        index[uid] = Entry(line, row)
        parents[uid] = parent
        if row.get("type") in ("assistant", "user") and not row.get("isSidechain"):
            last = uid
    tip = leaf if leaf is not None else last
    if not _text(tip) or tip not in index:
        raise ValueError("no such conversation leaf")
    chain = []
    seen = set()
    while tip is not None:
        if tip in seen:
            raise ValueError("parent cycle")
        seen.add(tip)
        if tip not in index:
            if strict:
                raise ValueError("missing transcript prefix")
            warnings.append("missing_parent")
            break
        chain.append(index[tip])
        tip = parents[tip]
    sessions = {x.row.get("sessionId") for x in chain if _text(x.row.get("sessionId"))}
    if len(sessions) > 1:
        raise ValueError("lineage crosses session IDs")
    return list(reversed(chain)), len(index) - len(chain), warnings


def _after(tool: str, args: Record, prior: Optional[str]) -> tuple[Optional[str], str]:
    if tool == "Write" and isinstance(args.get("content"), str):
        if len(args["content"]) > MAX_CHARS:
            return None, "replay_limit"
        return args["content"], "write"
    if tool not in ("Edit", "MultiEdit"):
        return None, "unsupported_replay"
    if prior is None:
        return None, "missing_base"
    edits = [args] if tool == "Edit" else args.get("edits")
    if not isinstance(edits, list) or not edits:
        return None, "invalid_edits"
    current = prior
    for edit in edits:
        if (
            not isinstance(edit, dict)
            or not isinstance(edit.get("old_string"), str)
            or not isinstance(edit.get("new_string"), str)
        ):
            return None, "invalid_edits"
        old, new = edit["old_string"], edit["new_string"]
        replace_all = edit.get("replace_all", False)
        if type(replace_all) is not bool or not old or old not in current:
            return None, "patch_mismatch"
        first = current.index(old)
        if not replace_all and current.find(old, first + 1) >= 0:
            return None, "ambiguous_patch"
        n = current.count(old) if replace_all else 1
        if len(current) + n * (len(new) - len(old)) > MAX_CHARS:
            return None, "replay_limit"
        current = current.replace(old, new, -1 if replace_all else 1)
    return current, "exact_replace"


def trace(
    rows: Iterable[Record],
    *,
    root: str,
    leaf: Optional[str] = None,
    hashes: Optional[dict[str, str]] = None,
    strict: bool = False,
) -> Record:
    """Return operation receipts and derived hashes. Never open a path obtained from a log."""
    if not _text(root) or not posixpath.isabs(root):
        raise ValueError("root must be an absolute POSIX path")
    root = posixpath.normpath(root)
    if hashes is not None and (
        not isinstance(hashes, dict)
        or any(
            not isinstance(h, str) or not re.fullmatch("[0-9a-f]{64}", h)
            for h in hashes.values()
        )
    ):
        raise ValueError("expected relative paths mapped to lowercase SHA-256")
    chain, ignored, warnings = _lineage(rows, leaf, strict)
    calls: dict[str, list[tuple[int, Entry, Record, int]]] = defaultdict(list)
    results: dict[str, list[tuple[int, Entry, Record]]] = defaultdict(list)
    compact = 0
    for i, entry in enumerate(chain):
        row = entry.row
        if row.get("type") == "system" and row.get("subtype") == "compact_boundary":
            compact += 1
            continue
        message = row.get("message")
        if not isinstance(message, dict):
            continue
        blocks = message.get("content")
        if not isinstance(blocks, list):
            continue
        for block in blocks:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use" and row.get("type") == "assistant":
                if not _text(block.get("id")):
                    raise ValueError(f"missing call ID on line {entry.line}")
                calls[block["id"]].append((i, entry, block, compact))
            elif block.get("type") == "tool_result" and row.get("type") == "user":
                if not _text(block.get("tool_use_id")):
                    raise ValueError(f"missing result ID on line {entry.line}")
                results[block["tool_use_id"]].append((i, entry, block))
    ops = []
    per_file: dict[str, list[Record]] = defaultdict(list)
    excluded = 0
    for ident, group in calls.items():
        for i, entry, call, epoch in group:
            if call.get("name") not in SUPPORTED:
                continue
            args = call.get("input")
            if not isinstance(args, dict):
                args = {}
            path = _path(
                args.get("file_path", args.get("notebook_path")), entry.row.get("cwd"), root
            )
            if path is None:
                excluded += 1
                continue
            replies = results.get(ident, [])
            end = len(chain)
            result_line = None
            if len(group) > 1 or len(replies) > 1:
                status = "ambiguous"
            elif not replies:
                status = "pending"
            else:
                end, receipt, result = replies[0]
                result_line = receipt.line
                flag = result.get("is_error")
                if end <= i:
                    status = "ambiguous"
                    end = len(chain)
                elif flag is True:
                    status = "failed"
                elif flag is False:
                    status = "acknowledged"
                else:
                    status = "unconfirmed"
            operation = {
                "path": path,
                "tool": call["name"],
                "call_line": entry.line,
                "result_line": result_line,
                "state": status,
                "compactions_since": compact - epoch,
                "source": entry.row["uuid"],
                "_start": i,
                "_end": end,
                "_args": args,
            }
            ops.append(operation)
            per_file[path].append(operation)

    summaries = []
    for path, history in sorted(per_file.items()):
        expected: Optional[str] = None
        basis = "no_acknowledged_write"
        last_line = None
        active_until = -1
        for op in history:
            if op["state"] == "failed":
                continue
            overlap = op["_start"] <= active_until
            active_until = max(active_until, op["_end"])
            if op["state"] == "acknowledged":
                last_line = op["call_line"]
            if overlap:
                expected, basis = None, "overlap"
            elif op["state"] != "acknowledged":
                expected, basis = None, "uncertain_result"
            else:
                expected, basis = _after(op["tool"], op["_args"], expected)
            op["derivation"] = basis
        sha = _digest(expected) if expected is not None else None
        if sha is None or hashes is None or path not in hashes:
            agreement = "unknown"
        else:
            agreement = "matches" if sha == hashes[path] else "differs"
        summaries.append(
            dict(
                path=path,
                last_acknowledged_line=last_line,
                basis=basis,
                expected_sha256=sha,
                snapshot=agreement,
            )
        )
    ops.sort(key=lambda op: op["_start"])
    public = [{k: v for k, v in op.items() if not k.startswith("_")} for op in ops]
    return dict(
        leaf=chain[-1].row["uuid"],
        compactions=compact,
        ignored_entries=ignored,
        excluded_paths=excluded,
        unpaired_result_ids=len(results.keys() - calls.keys()),
        warnings=warnings,
        counts=dict(Counter(o["state"] for o in ops)),
        operations=public,
        files=summaries,
    )


def jsonl(lines: Iterable[str]) -> Iterable[Record]:
    for line_number, line in enumerate(lines, 1):
        if not line.strip():
            raise ValueError(f"blank line at {line_number}")
        try:
            yield json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"invalid JSON at line {line_number}") from exc


def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("transcript", help="one JSONL session or - for stdin")
    p.add_argument(
        "--root",
        required=True,
        help="absolute POSIX project path as seen in the transcript",
    )
    p.add_argument(
        "--leaf", help="UUID to follow instead of the last main user or assistant message"
    )
    p.add_argument(
        "--hashes", help="JSON dictionary of relative paths to SHA-256 of UTF-8 content"
    )
    p.add_argument(
        "--strict",
        action="store_true",
        help="reject broken ancestry, unresolved edits and unknown or differing requested snapshots",
    )
    p.add_argument(
        "--require-match",
        action="store_true",
        help="also require an exact nonempty match of tracked files and supplied --hashes",
    )
    p.add_argument("--summary", action="store_true", help="omit operation and path details")
    a = p.parse_args(argv)
    if a.require_match and not a.hashes:
        p.error("--require-match needs --hashes")
    if a.require_match:
        a.strict = True
    try:
        hashes = json.loads(Path(a.hashes).read_text(encoding="utf8")) if a.hashes else None
        if a.transcript == "-":
            report = trace(
                jsonl(sys.stdin), root=a.root, leaf=a.leaf, hashes=hashes, strict=a.strict
            )
        else:
            with Path(a.transcript).open(encoding="utf8") as fp:
                report = trace(
                    jsonl(fp), root=a.root, leaf=a.leaf, hashes=hashes, strict=a.strict
                )
        uncertain = any(
            op["state"] in ("ambiguous", "pending", "unconfirmed")
            for op in report["operations"]
        )
        uncertain = uncertain or bool(
            report["excluded_paths"] or report["unpaired_result_ids"]
        )
        tracked = {f["path"] for f in report["files"]}
        report["untracked_hashes"] = len(set(hashes or {}) - tracked)
        uncertain = uncertain or any(
            f["expected_sha256"] is None
            or (hashes is not None and f["snapshot"] != "matches")
            for f in report["files"]
        )
        if a.require_match:
            uncertain = uncertain or not tracked or bool(report["untracked_hashes"])
        if a.summary:
            report["snapshots"] = dict(Counter(f["snapshot"] for f in report.pop("files")))
            del report["operations"], report["leaf"]
        print(json.dumps(report, indent=2, ensure_ascii=True))
        return int(a.strict and uncertain)
    except (ValueError, RecursionError, OSError) as exc:
        p.error(str(exc))
    return 2


def _entry() -> int:
    """Run the sample from source or from the installed wheel, independent of cwd."""
    import sys
    from pathlib import Path

    if sys.argv[1:] != ["--demo"]:
        if sys.argv[1:] in (["--help"], ["-h"]):
            print("Run the bundled example with edittrail --demo.")
        return main()
    samples = Path(__file__).resolve().parent
    if (
        not (samples / "example-hashes.json").is_file()
        or not (samples / "pyproject.toml").is_file()
    ):
        from importlib.metadata import distribution

        dist = distribution("ls787-edittrail")
        suffix = "share/ls787/edittrail/example-hashes.json"
        match = next((f for f in dist.files or [] if f.as_posix().endswith(suffix)), None)
        if match is None:
            raise SystemExit(
                "Demo data unavailable. Install a wheel or use the source directory."
            )
        samples = Path(str(dist.locate_file(match))).parent
    return main(
        [
            str(samples / "example.jsonl"),
            "--root",
            "/demo",
            "--hashes",
            str(samples / "example-hashes.json"),
            "--summary",
        ]
    )


if __name__ == "__main__":
    raise SystemExit(_entry())
