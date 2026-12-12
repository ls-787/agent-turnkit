"""Relocate hash-only line citations after edits, without silently choosing between copies."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable, Optional
from urllib.parse import quote

Record = dict[str, Any]
IDENT = re.compile(r"[a-zA-Z0-9_.-]{1,100}")
HASH = re.compile(r"[0-9a-f]{64}")


def _sha(s: str) -> str:
    return hashlib.sha256(s.encode("utf8")).hexdigest()


def _path(s: Any) -> str:
    if (
        not isinstance(s, str)
        or "\\" in s
        or any(ord(c) < 32 for c in s)
        or any(x in ("", ".", "..") for x in s.split("/"))
    ):
        raise ValueError("supply a relative POSIX document name")
    return s


def _id(s: Any) -> str:
    if not isinstance(s, str) or not IDENT.fullmatch(s):
        raise ValueError("invalid citation ID")
    return s


def _lines(text: str) -> list[str]:
    if not isinstance(text, str):
        raise ValueError("expected UTF-8 text")
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    return normalized.removesuffix("\n").split("\n") if normalized else []


@dataclass(frozen=True)
class Match:
    path: str
    start: int
    end: int
    before: int
    after: int


class Index:
    """Hash each line once, then locate spans by their rarest line fingerprint."""

    def __init__(self, documents: dict[str, str]):
        if not isinstance(documents, dict) or not documents:
            raise ValueError("expected at least one document")
        self.lines: dict[str, list[str]] = {}
        self.files: dict[str, str] = {}
        self.positions: dict[str, list[tuple[str, int]]] = defaultdict(list)
        for path, text in sorted(documents.items()):
            _path(path)
            hashes = [_sha(line) for line in _lines(text)]
            self.lines[path] = hashes
            self.files[path] = _sha("".join(hashes))
            for i, digest in enumerate(hashes):
                self.positions[digest].append((path, i))

    def _matches(
        self, span: list[str], before: list[str], after: list[str]
    ) -> Iterable[Match]:
        pivot = min(range(len(span)), key=lambda i: len(self.positions.get(span[i], ())))
        for path, pos in self.positions.get(span[pivot], []):
            start = pos - pivot
            end = start + len(span)
            seq = self.lines[path]
            if start < 0 or seq[start:end] != span:
                continue
            a = b = 0
            for j, h in enumerate(before, 1):
                if start < j or seq[start - j] != h:
                    break
                a += 1
            for j, h in enumerate(after):
                if end + j >= len(seq) or seq[end + j] != h:
                    break
                b += 1
            yield Match(path, start + 1, end, a, b)

    def anchor(
        self, path: str, start: int, end: int, *, name: str, context: int = 3
    ) -> Record:
        """Capture inclusive one-based lines. No source text enters the manifest."""
        if _path(path) not in self.lines:
            raise ValueError("unknown document")
        seq = self.lines[path]
        if (
            any(type(n) is not int for n in (start, end, context))
            or not 1 <= start <= end <= len(seq)
            or not 0 <= context <= 100
        ):
            raise ValueError("invalid line span or context")
        span = seq[start - 1 : end]
        return {
            "schema": 1,
            "id": _id(name),
            "source": path,
            "file_hash": self.files[path],
            "start": start,
            "lines": span,
            "before": seq[max(0, start - 1 - context) : start - 1][::-1],
            "after": seq[end : end + context],
            "copies": sum(1 for _ in self._matches(span, [], [])),
        }

    def resolve(self, a: Record, *, minimum: int = 1, show: int = 5) -> Record:
        if not isinstance(a, dict) or a.get("schema") != 1:
            raise ValueError("unsupported anchor")
        uid = _id(a.get("id"))
        source = _path(a.get("source"))
        for k in ("lines", "before", "after"):
            if not isinstance(a.get(k), list) or not all(
                isinstance(h, str) and HASH.fullmatch(h) for h in a[k]
            ):
                raise ValueError("invalid line digest")
        if (
            not a["lines"]
            or not isinstance(a.get("file_hash"), str)
            or not HASH.fullmatch(a["file_hash"])
        ):
            raise ValueError("invalid file digest or empty span")
        if any(
            type(n) is not int or n < 1
            for n in (minimum, show, a.get("start"), a.get("copies"))
        ):
            raise ValueError("invalid anchor or resolution options")
        found = list(self._matches(a["lines"], a["before"], a["after"]))
        found.sort(key=lambda x: (-x.before - x.after, x.path, x.start))
        choice = None
        basis = "no_exact_match"
        if found:
            first = found[0]
            score = first.before + first.after
            original = next(
                (
                    m
                    for m in found
                    if m.path == source
                    and m.start == a["start"]
                    and self.files[source] == a["file_hash"]
                ),
                None,
            )
            if original:
                choice = original
                basis = "unchanged_document"
            elif len(found) == 1 and a["copies"] == 1:
                choice = first
                basis = "unique_span"
            elif score >= minimum and (
                len(found) == 1 or score > found[1].before + found[1].after
            ):
                choice = first
                basis = "unique_context"
            else:
                basis = "insufficient_context"
        state = "ambiguous" if found else "stale"
        if choice:
            state = (
                "confirmed"
                if (choice.path, choice.start) == (source, a["start"])
                else "relocated"
            )
        return {
            "id": uid,
            "state": state,
            "basis": basis,
            "match": asdict(choice) if choice else None,
            "count": len(found),
            "candidates": [asdict(m) for m in found[:show]],
        }

    def batch(self, anchors: Iterable[Record], *, minimum: int = 1) -> list[Record]:
        results = [self.resolve(a, minimum=minimum) for a in anchors]
        if len({r["id"] for r in results}) != len(results):
            raise ValueError("duplicate citation IDs")
        if not results:
            raise ValueError("empty manifest")
        return results


def render(markdown: str, reports: Iterable[Record], *, repo: str, commit: str) -> str:
    """Expand [[cite:id]] into immutable links. Refuse the entire render on ambiguity."""
    if not re.fullmatch(r"[a-zA-Z0-9_-]+/[a-zA-Z0-9_.-]+", repo) or repo.split("/")[1] in (
        ".",
        "..",
    ):
        raise ValueError("expected owner/repository")
    if not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", commit):
        raise ValueError("expected full lowercase commit ID")
    entries = {}
    for report in reports:
        name = _id(report.get("id"))
        if name in entries:
            raise ValueError("duplicate report ID")
        entries[name] = report

    def replace(m: re.Match[str]) -> str:
        key = _id(m[1])
        report = entries.get(key)
        if (
            not report
            or report.get("state") not in ("confirmed", "relocated")
            or not isinstance(report.get("match"), dict)
        ):
            raise ValueError(f"unresolved citation {key}")
        match = report["match"]
        start, end = match.get("start"), match.get("end")
        if type(start) is not int or type(end) is not int or start < 1 or end < start:
            raise ValueError("invalid span")
        path = quote(_path(match.get("path")), safe="/")
        fragment = f"L{start}" if start == end else f"L{start}-L{end}"
        return f"[{key}](https://github.com/{repo}/blob/{commit}/{path}#{fragment})"

    updated = re.sub(r"\[\[cite:([^\]\n]*)\]\]", replace, markdown)
    if "[[cite:" in updated:
        raise ValueError("malformed citation marker")
    return updated


def _docs(entries: list[str]) -> Index:
    docs = {}
    for pair in entries:
        label, sep, path = pair.partition("=")
        if not sep or label in docs:
            raise ValueError("use a unique relative label=local-path")
        docs[label] = Path(path).read_text(encoding="utf8")
    return Index(docs)


def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    commands = p.add_subparsers(dest="op", required=True)
    for op in ("capture", "resolve", "render"):
        cmd = commands.add_parser(op)
        cmd.add_argument("manifest", help="JSON array of ranges (capture) or anchors")
        cmd.add_argument(
            "--doc",
            action="append",
            required=True,
            help="label=local-path, repeat for all candidate files",
        )
        if op == "capture":
            cmd.add_argument("--context", type=int, default=3)
        else:
            cmd.add_argument("--minimum", type=int, default=1)
        if op == "render":
            cmd.add_argument("--markdown", required=True)
            cmd.add_argument("--repo", required=True)
            cmd.add_argument("--commit", required=True)
    a = p.parse_args(argv)
    try:
        records = json.loads(Path(a.manifest).read_text(encoding="utf8"))
        if not isinstance(records, list) or not records:
            raise ValueError("expected a nonempty JSON array")
        idx = _docs(a.doc)
        if a.op == "capture":
            if any(
                not isinstance(r, dict) or not {"path", "start", "end", "id"} <= r.keys()
                for r in records
            ):
                raise ValueError("expected id, path, start, end")
            anchors = [
                idx.anchor(x["path"], x["start"], x["end"], name=x["id"], context=a.context)
                for x in records
            ]
            if len({x["id"] for x in anchors}) != len(anchors):
                raise ValueError("duplicate citation IDs")
            print(json.dumps(anchors, indent=2))
            return 0
        reports = idx.batch(records, minimum=a.minimum)
        if a.op == "render":
            text = Path(a.markdown).read_text(encoding="utf8")
            sys.stdout.write(render(text, reports, repo=a.repo, commit=a.commit))
            return 0
        print(json.dumps(reports, indent=2))
        return int(any(r["match"] is None for r in reports))
    except (ValueError, OSError, RecursionError) as e:
        p.error(str(e))
    return 2


def _entry() -> int:
    """Run the sample from source or from the installed wheel, independent of cwd."""
    import sys
    from pathlib import Path

    if sys.argv[1:] != ["--demo"]:
        if sys.argv[1:] in (["--help"], ["-h"]):
            print("Run the bundled example with citationweave --demo.")
        return main()
    samples = Path(__file__).resolve().parent
    if (
        not (samples / "example-after.txt").is_file()
        or not (samples / "pyproject.toml").is_file()
    ):
        from importlib.metadata import distribution

        dist = distribution("ls787-citationweave")
        suffix = "share/ls787/citationweave/example-after.txt"
        match = next((f for f in dist.files or [] if f.as_posix().endswith(suffix)), None)
        if match is None:
            raise SystemExit(
                "Demo data unavailable. Install a wheel or use the source directory."
            )
        samples = Path(str(dist.locate_file(match))).parent
    return main(
        [
            "resolve",
            str(samples / "example-anchors.json"),
            "--doc",
            "notes.md=" + str(samples / "example-after.txt"),
        ]
    )


if __name__ == "__main__":
    raise SystemExit(_entry())
