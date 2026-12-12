"""Store immutable UTF-8 tool results in SQLite and page them by exact JSON byte cost."""

from __future__ import annotations

import argparse
import codecs
import hashlib
import json
import sqlite3
import sys
import tempfile
from pathlib import Path
from typing import Any, Iterable, Optional, Protocol

BLOCK = 16384
SCHEMA = """
CREATE TABLE IF NOT EXISTS pocket_blobs(
    scope TEXT NOT NULL, digest TEXT NOT NULL, size INTEGER NOT NULL,
    PRIMARY KEY(scope,digest));
CREATE TABLE IF NOT EXISTS pocket_parts(
    scope TEXT NOT NULL, digest TEXT NOT NULL, part INTEGER NOT NULL,
    checksum TEXT NOT NULL, body BLOB NOT NULL,
    PRIMARY KEY(scope,digest,part),
    FOREIGN KEY(scope,digest) REFERENCES pocket_blobs ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS pocket_calls(
    scope TEXT NOT NULL, call TEXT NOT NULL, digest TEXT NOT NULL,
    PRIMARY KEY(scope,call),
    FOREIGN KEY(scope,digest) REFERENCES pocket_blobs);
CREATE INDEX IF NOT EXISTS pocket_refs ON pocket_calls(scope,digest);
"""


def wire(obj: Any) -> bytes:
    """Canonical envelope encoding for page budgets."""
    return json.dumps(
        obj, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode()


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class _Reader(Protocol):
    def read(self, n: int, /) -> bytes: ...


def _blocks(stream: _Reader) -> Iterable[bytes]:
    while buf := stream.read(BLOCK):
        yield buf


def _identity(scope: str, call: str) -> None:
    if not all(isinstance(x, str) and x.strip() for x in (scope, call)):
        raise ValueError("scope and call must be nonempty strings")


def _cursor(scope: str, call: str, digest: str, offset: int) -> str:
    # Check accidental mix-ups on resume. This is deliberately not an access token.
    return f"{offset:x}." + _sha(wire([1, scope, call, digest, offset]))[:32]


class Pocket:
    """Use a separate instance per thread. Database transactions never span a model call."""

    def __init__(self, database: str):
        self.db = sqlite3.connect(database, timeout=10)
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript(SCHEMA)

    def __enter__(self) -> Pocket:
        return self

    def __exit__(self, *args: Any) -> None:
        self.db.close()

    def put(
        self,
        scope: str,
        call: str,
        chunks: Iterable[bytes],
        *,
        max_bytes: int = 256 * 1024**2,
    ) -> dict[str, Any]:
        """Stage in a private temporary file, then publish all blocks in one transaction."""
        _identity(scope, call)
        if type(max_bytes) is not int or max_bytes < 0:
            raise ValueError("bad capture limit")
        decoder = codecs.getincrementaldecoder("utf8")()
        hasher = hashlib.sha256()
        size = 0
        with tempfile.SpooledTemporaryFile(max_size=BLOCK * 4, mode="w+b") as staging:
            for buf in chunks:
                if not isinstance(buf, bytes):
                    raise TypeError("pass an iterable of byte chunks")
                size += len(buf)
                if size > max_bytes:
                    raise ValueError("capture exceeds max_bytes")
                decoder.decode(buf)
                hasher.update(buf)
                staging.write(buf)
            decoder.decode(b"", final=True)
            digest = hasher.hexdigest()
            staging.seek(0)
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                old = self.db.execute(
                    "SELECT digest FROM pocket_calls WHERE scope=? AND call=?",
                    (scope, call),
                ).fetchone()
                if old and old[0] != digest:
                    raise ValueError("immutable call ID already has a different result")
                inserted = self.db.execute(
                    "INSERT OR IGNORE INTO pocket_blobs VALUES(?,?,?)",
                    (scope, digest, size),
                ).rowcount
                if inserted:
                    self.db.executemany(
                        "INSERT INTO pocket_parts VALUES(?,?,?,?,?)",
                        (
                            (scope, digest, n, _sha(part), part)
                            for n, part in enumerate(_blocks(staging))
                        ),
                    )
                self.db.execute(
                    "INSERT OR IGNORE INTO pocket_calls VALUES(?,?,?)",
                    (scope, call, digest),
                )
        return {"sha256": digest, "bytes": size, "stored_new_blob": bool(inserted)}

    def _lookup(self, scope: str, call: str) -> tuple[str, int]:
        _identity(scope, call)
        row = self.db.execute(
            """SELECT b.digest,b.size FROM pocket_calls c
            JOIN pocket_blobs b ON b.scope=c.scope AND b.digest=c.digest
            WHERE c.scope=? AND c.call=?""",
            (scope, call),
        ).fetchone()
        if not row:
            raise ValueError("no such result in this scope")
        return row[0], row[1]

    def _read(
        self, scope: str, digest: str, size: int, start: int, end: int
    ) -> Iterable[bytes]:
        if start == end:
            return
        expected = start // BLOCK
        parts = self.db.execute(
            """SELECT part,checksum,body FROM pocket_parts
            WHERE scope=? AND digest=? AND part BETWEEN ? AND ? ORDER BY part""",
            (scope, digest, expected, (end - 1) // BLOCK),
        )
        for i, checksum, data in parts:
            if (
                i != expected
                or len(data) != min(BLOCK, size - i * BLOCK)
                or _sha(data) != checksum
            ):
                raise ValueError("missing or damaged result block")
            yield data[max(0, start - i * BLOCK) : min(BLOCK, end - i * BLOCK)]
            expected += 1
        if expected != (end - 1) // BLOCK + 1:
            raise ValueError("missing result block")

    def verify(self, scope: str, call: str) -> dict[str, Any]:
        with self.db:
            self.db.execute("BEGIN")
            digest, size = self._lookup(scope, call)
            h = hashlib.sha256()
            for data in self._read(scope, digest, size, 0, size):
                h.update(data)
            if h.hexdigest() != digest:
                raise ValueError("full digest mismatch")
            return {"verified": True, "sha256": digest, "bytes": size}

    def page(
        self,
        scope: str,
        call: str,
        *,
        budget: int = 2048,
        cursor: Optional[str] = None,
        offset: int = 0,
        quoted: bool = False,
    ) -> dict[str, Any]:
        """Find the longest UTF-8 prefix fitting the full metadata + escaped-text envelope."""
        if type(budget) is not int or not 1 <= budget <= 16 * 1024**2:
            raise ValueError("budget must be in [1,16777216]")
        with self.db:
            self.db.execute("BEGIN")
            digest, size = self._lookup(scope, call)
            if cursor is not None:
                if offset != 0 or not isinstance(cursor, str) or len(cursor) > 80:
                    raise ValueError("pass one cursor or byte offset")
                try:
                    offset = int(cursor.partition(".")[0], 16)
                except ValueError as e:
                    raise ValueError("malformed cursor") from e
                if cursor != _cursor(scope, call, digest, offset):
                    raise ValueError("cursor belongs to a different result or offset")
            if type(offset) is not int or not 0 <= offset <= size:
                raise ValueError("invalid offset")
            end = min(size, offset + budget)
            blob = b"".join(self._read(scope, digest, size, offset, end))
        try:
            text = codecs.getincrementaldecoder("utf8")().decode(blob, final=end == size)
        except UnicodeDecodeError as e:
            raise ValueError("offset must lie on a UTF-8 character boundary") from e

        def candidate(n: int) -> dict[str, Any]:
            part = text[:n]
            stop = offset + len(part.encode())
            return {
                "sha256": digest,
                "total": size,
                "start": offset,
                "end": stop,
                "next": _cursor(scope, call, digest, stop) if stop < size else None,
                "text": part,
            }

        # The last page drops the continuation token. Check this non-monotone case first.
        def cost(page: dict[str, Any]) -> int:
            data = wire(page)
            return len(wire(data.decode())) if quoted else len(data)

        full = candidate(len(text))
        if cost(full) <= budget and (text or offset == size):
            return full
        low, high = 0, len(text)
        while low + 1 < high:
            mid = (low + high) // 2
            if cost(candidate(mid)) <= budget:
                low = mid
            else:
                high = mid
        if not low:
            raise ValueError("budget cannot fit the envelope and one more character")
        return candidate(low)

    def fit_message(self, scope: str, message: Any, *, budget: int = 2048) -> Any:
        """Return a LangChain-compatible ToolMessage with content bounded as a JSON string."""
        if type(budget) is not int or not 1 <= budget <= 16 * 1024**2:
            raise ValueError("invalid budget")
        if getattr(message, "type", None) != "tool" or not isinstance(message.content, str):
            raise ValueError("expected a text ToolMessage")
        if len(wire(message.content)) <= budget:
            return message
        self.put(scope, message.tool_call_id, [message.content.encode()])
        first = self.page(scope, message.tool_call_id, budget=budget, quoted=True)
        return message.model_copy(update={"content": wire(first).decode()})

    def find(
        self, scope: str, call: str, needle: str, *, limit: int = 20, start: int = 0
    ) -> list[int]:
        """Return UTF-8 byte positions, including overlapping and cross-block matches."""
        if not isinstance(needle, str) or not 0 < len(needle.encode()) <= BLOCK:
            raise ValueError("needle must encode to between 1 and 16384 bytes")
        if type(limit) is not int or not 1 <= limit <= 10000:
            raise ValueError("bad match limit")
        word = needle.encode()
        matches = []
        carry = b""
        with self.db:
            self.db.execute("BEGIN")
            digest, size = self._lookup(scope, call)
            if type(start) is not int or not 0 <= start <= size:
                raise ValueError("invalid search offset")
            for chunk in self._read(scope, digest, size, start, size):
                data = carry + chunk
                i = data.find(word)
                while i >= 0:
                    matches.append(start - len(carry) + i)
                    if len(matches) == limit:
                        return matches
                    i = data.find(word, i + 1)
                carry = data[-(len(word) - 1) :] if len(word) > 1 else b""
                start += len(chunk)
        return matches

    def release(self, scope: str, call: str, *, expected: str) -> bool:
        """Remove this call binding. Return True if the final reference was removed."""
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            digest, _ = self._lookup(scope, call)
            if digest != expected:
                raise ValueError("release digest mismatch")
            self.db.execute(
                "DELETE FROM pocket_calls WHERE scope=? AND call=?", (scope, call)
            )
            removed = self.db.execute(
                """DELETE FROM pocket_blobs WHERE scope=? AND digest=?
                AND NOT EXISTS (SELECT 1 FROM pocket_calls WHERE scope=? AND digest=?)""",
                (scope, digest, scope, digest),
            )
            return bool(removed.rowcount)

    def stats(self, scope: str) -> dict[str, int]:
        with self.db:
            self.db.execute("BEGIN")
            calls = self.db.execute(
                "SELECT COUNT(*) FROM pocket_calls WHERE scope=?", (scope,)
            ).fetchone()[0]
            blobs, size = self.db.execute(
                "SELECT COUNT(*),COALESCE(SUM(size),0) FROM pocket_blobs WHERE scope=?",
                (scope,),
            ).fetchone()
            return {"calls": calls, "unique_results": blobs, "logical_bytes": size}


def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db", help="SQLite path (omitted for demo)")
    p.add_argument(
        "--scope", default="local", help="explicit scope recommended for each conversation"
    )
    sub = p.add_subparsers(dest="cmd", required=True)
    for op in ("demo", "put", "page", "find", "verify", "stats", "release"):
        cmd = sub.add_parser(op)
        if op not in ("demo", "stats"):
            cmd.add_argument("call")
        if op in ("demo", "put"):
            cmd.add_argument("file", help="UTF-8 file or - for stdin")
        if op in ("demo", "page"):
            cmd.add_argument("--budget", type=int, default=2048)
            cmd.add_argument(
                "--quoted",
                action="store_true",
                help="also budget JSON string wrapping used by tool messages",
            )
        if op == "page":
            seek = cmd.add_mutually_exclusive_group()
            seek.add_argument("--cursor")
            seek.add_argument("--offset", type=int, default=0)
        if op == "find":
            cmd.add_argument("needle")
            cmd.add_argument("--limit", type=int, default=20)
            cmd.add_argument("--start", type=int, default=0)
        if op == "release":
            cmd.add_argument("--expected", required=True)
    a = p.parse_args(argv)
    if (a.cmd == "demo") != (a.db is None):
        p.error("demo is in-memory. Other commands require --db")
    try:
        result: Any
        with Pocket(a.db or ":memory:") as store:
            if a.cmd in ("demo", "put"):
                call = "sample" if a.cmd == "demo" else a.call
                if a.file == "-":
                    result = store.put(a.scope, call, _blocks(sys.stdin.buffer))
                else:
                    with Path(a.file).open("rb") as fp:
                        result = store.put(a.scope, call, _blocks(fp))
                if a.cmd == "demo":
                    result = store.page(a.scope, call, budget=a.budget, quoted=a.quoted)
            elif a.cmd == "find":
                result = store.find(a.scope, a.call, a.needle, limit=a.limit, start=a.start)
            elif a.cmd == "page":
                result = store.page(
                    a.scope,
                    a.call,
                    budget=a.budget,
                    cursor=a.cursor,
                    offset=a.offset,
                    quoted=a.quoted,
                )
            elif a.cmd == "stats":
                result = store.stats(a.scope)
            elif a.cmd == "verify":
                result = store.verify(a.scope, a.call)
            else:
                result = {
                    "last_reference": store.release(a.scope, a.call, expected=a.expected)
                }
        sys.stdout.buffer.write(wire(result))
        return 0
    except (ValueError, OSError, sqlite3.Error) as exc:
        print(str(exc), file=sys.stderr)
        return 1


def _entry() -> int:
    """Run the sample from source or from the installed wheel, independent of cwd."""
    import sys
    from pathlib import Path

    if sys.argv[1:] != ["--demo"]:
        if sys.argv[1:] in (["--help"], ["-h"]):
            print("Run the bundled example with resultpocket --demo.")
        return main()
    samples = Path(__file__).resolve().parent
    if (
        not (samples / "example.log").is_file()
        or not (samples / "pyproject.toml").is_file()
    ):
        from importlib.metadata import distribution

        dist = distribution("ls787-resultpocket")
        suffix = "share/ls787/resultpocket/example.log"
        match = next((f for f in dist.files or [] if f.as_posix().endswith(suffix)), None)
        if match is None:
            raise SystemExit(
                "Demo data unavailable. Install a wheel or use the source directory."
            )
        samples = Path(str(dist.locate_file(match))).parent
    return main(["demo", str(samples / "example.log"), "--budget", "255"])


if __name__ == "__main__":
    raise SystemExit(_entry())
