# Edittrail

Reconstruct acknowledged file operations across Claude Code compactions and compare expected content with supplied snapshots.

追溯跨越上下文压缩边界的文件操作，区分已确认、失败、未确认和内容不一致。

## Try it

Run the example from this directory with Python 3.9 or later. It uses only the standard library.

```sh
python edittrail.py example.jsonl --root /demo --hashes example-hashes.json --summary
```

To install just this tool from the repository, run the following in a virtual environment.

```sh
python -m pip install 'git+https://github.com/ls-787/agent-turnkit.git#subdirectory=edittrail'
edittrail --help
```

The demo contains four acknowledged operations and one failure. One file matches the final derived hash. The other differs. Drop `--summary` to see the supporting call and result line numbers.

```sh
python edittrail.py example.jsonl --root /demo
python edittrail.py example.jsonl --root /demo --hashes example-hashes.json --strict
```

The second command exits 1 because one snapshot differs. [See the experiment with the official Claude Agent SDK](BENCHMARK.md) for the difference between the current conversation view and historical evidence.

## Audit an explicit export

```python
from pathlib import Path
from edittrail import jsonl, trace

with Path("example.jsonl").open(encoding="utf8") as stream:
    report = trace(jsonl(stream), root="/demo")
earlier = [op for op in report["operations"] if op["compactions_since"]]
assert [op["state"] for op in earlier] == ["acknowledged", "acknowledged", "failed"]
```

The input is a Claude Code-style JSONL export with `uuid`, `parentUuid`, `type`, optional `cwd` and `message.content` blocks. Pass the original POSIX project path as `--root`. No file named inside the transcript is opened. A user-supplied `--hashes` file maps project-relative paths to lowercase SHA-256 strings, computed over exact UTF-8 bytes without newline normalization. Pass `-` to read the transcript from stdin.

## Interpretation

| Observation | What it permits |
| --- | --- |
| Explicit `is_error: false` paired by tool ID | Count an acknowledged attempt |
| Explicit error | Leave the last known content unchanged |
| Missing result, reused ID, absent flag or overlapping writes | Retain diagnostic evidence and mark the expected content unknown |
| Complete Write plus unambiguous replacements | Compare a derived digest against an independent snapshot |
| Digest differs | Investigate the difference. No author is inferred |

The default tip is the last non-sidechain assistant or user entry in file order. Supply `--leaf UUID` for another branch. The walk follows `parentUuid` and uses `logicalParentUuid` specifically on compact boundaries. It reports ignored records and refuses cycles or mixed sessions. A broken link gives a partial report with warnings. Sibling branches are never silently spliced into this one.

Write, Edit and MultiEdit replay is limited to exact substitutions and 8 Mi characters per derived file. NotebookEdit is tracked without simulating notebook serialization. Shell commands and indirect filesystem effects are outside the evidence model. Relative paths use each record's working directory. Paths outside the supplied root are counted separately.

By default a completed report exits 0. Strict mode rejects missing ancestors as input errors and exits 1 for unresolved calls, out-of-scope paths, orphan replies or snapshot differences. Malformed input exits 2. A full report includes relative paths, entry UUIDs and digests. Use `--summary` when sharing aggregate counts. The input transcript stays in process memory during analysis.

## Background and tests

A long-session report describes losing the history of earlier file edits after compaction. This project keeps evidence separate from the model's working context. [Read the source context](https://github.com/anthropics/claude-code/issues/63601).

```sh
python -m unittest -v test_edittrail.py
```

[MIT](LICENSE) · [All tools in this collection](../README.md)
