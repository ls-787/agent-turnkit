# Resultpocket

Page large tool outputs under an exact JSON byte cap, with scoped deduplication and verified range reads.

[中文入口](../README.zh-CN.md) · [Comparison and trade-offs](BENCHMARK.md) · [Compatibility](../CHANGELOG.md)

## Try it

Run the example from this directory with Python 3.9 or later. It uses only the standard library.

```sh
python resultpocket.py demo example.log --budget 255
```

Selected output from the bundled example, using dotted paths and zero-based array indices.

```json
{
  "total": 351,
  "start": 0,
  "end": 90
}
```

Install only this tool in a virtual environment. The installed command includes the sample files. [Pinned installation](../INSTALL.md) is available for reproducible runs.

```sh
python -m pip install 'git+https://github.com/ls-787/agent-turnkit.git#subdirectory=resultpocket'
resultpocket --demo
```

The in-memory demo returns the first 90 of 351 bytes plus a continuation cursor. A caller can read the next page without copying the original output back into the model context. [See the Deep Agents comparison](BENCHMARK.md).

## Locate an error without reading every page

The fixture contains `timeout` at byte 176. Search first, then request a page starting there. Use a temporary directory for this exercise. The following shell block runs in a subshell and cleans up its own scratch directory.

```sh
(
  set -eu
  scratch=$(mktemp -d)
  trap 'rm -f "$scratch/demo.sqlite" "$scratch/demo.sqlite-wal" "$scratch/demo.sqlite-shm" "$scratch/demo.sqlite-journal" && rmdir "$scratch"' EXIT
  python resultpocket.py --db "$scratch/demo.sqlite" --scope task-17 put call-a example.log
  python resultpocket.py --db "$scratch/demo.sqlite" --scope task-17 find call-a timeout
  python resultpocket.py --db "$scratch/demo.sqlite" --scope task-17 page call-a --offset 176 --budget 300 --quoted
  python resultpocket.py --db "$scratch/demo.sqlite" --scope task-17 verify call-a
)
```

Pass `-` to `put` for binary stdin containing UTF-8. The store accepts stream fragments split inside a Unicode character. `find` takes a literal substring, reports overlapping byte positions and matches across 16 KiB blocks. Pass one of those positions to `page --offset` or resume with the exact `--cursor` from `next`. A null cursor indicates completion.

```python
from resultpocket import Pocket, wire

with Pocket(":memory:") as db:
    raw = '🌏"result"\n' * 500
    db.put("run-1", "call-a", [raw.encode()])
    cursor = None
    parts = []
    while True:
        page = db.page("run-1", "call-a", cursor=cursor, budget=512, quoted=True)
        assert len(wire(wire(page).decode())) <= 512
        parts.append(page["text"])
        cursor = page["next"]
        if cursor is None:
            break
    assert "".join(parts) == raw
```

## LangChain integration

```python
from langchain_core.messages import ToolMessage
from resultpocket import Pocket, wire

msg = ToolMessage(content="a" * 8000, tool_call_id="c1")
from tempfile import TemporaryDirectory
from pathlib import Path

with TemporaryDirectory() as temp, Pocket(str(Path(temp) / "demo.sqlite")) as db:
    compact = db.fit_message("example", msg, budget=512)
    assert len(wire(compact.content)) <= 512
```

`fit_message` leaves short text alone and replaces only the content of an oversized text message. Retain the original ID for subsequent `page` calls. The adapter keeps other metadata intact, so account for those fields separately. A budget too small for a cursor and a character fails explicitly. The captured result remains available for a higher budget retry.

## Storage and failure behavior

- `page` budgets the entire compact JSON object by default. `quoted=True` also accounts for embedding that JSON as another JSON string, as in a text ToolMessage. A final page can fit more text because it drops the continuation token. Byte limits do not translate directly to tokenizer limits.
- Use one connection per thread. A temporary file stages validated UTF-8 before taking the write lock. Publication, reference updates and release are transactions. Captures default to a 256 MiB limit. Pages have a 16 MiB upper bound.
- Repeating the same call with the same bytes is idempotent. Changed bytes require a new ID. Equal payloads share storage within a scope. `stats` reports logical size. `release CALL --expected DIGEST` removes one binding and reclaims blocks after the last reference. Retain a backup if you need recovery after release.
- Reads verify checksums of touched blocks. `verify` checks the entire SHA-256. Cursors detect accidental changes of scope, call, content or offset. The database is local plaintext. Use separate files and external access controls for mutually untrusted tenants. Neither checksums nor cursors authenticate users.
- Database and data failures exit 1. Invalid command syntax exits 2. Keep stdout for JSON. Use a dedicated SQLite path and exclude it from commits.

## Background and tests

Long lines can undermine line-based offloading. The [Python backend discussion](https://github.com/langchain-ai/deepagents/issues/553) also describes context exhaustion during readback. [Read the source context](https://github.com/langchain-ai/deepagentsjs/issues/82).

```sh
python -m unittest -v test_resultpocket.py
```

[MIT](LICENSE) · [All tools in this collection](../README.md)
