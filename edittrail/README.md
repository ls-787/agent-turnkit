# Edittrail

Reconstruct acknowledged file operations across Claude Code compactions and compare expected content with supplied snapshots.

[中文入口](../README.zh-CN.md) · [Comparison and trade-offs](BENCHMARK.md) · [Compatibility](../CHANGELOG.md)

## Try it

Run the example from this directory with Python 3.9 or later. It uses only the standard library.

```sh
python edittrail.py example.jsonl --root /demo --hashes example-hashes.json --summary
```

Selected output from the bundled example, using dotted paths and zero-based array indices.

```json
{
  "counts": {
    "acknowledged": 4,
    "failed": 1
  },
  "snapshots": {
    "matches": 1,
    "differs": 1
  }
}
```

Install only this tool in a virtual environment. The installed command includes the sample files. [Pinned installation](../INSTALL.md) is available for reproducible runs.

```sh
python -m pip install 'git+https://github.com/ls-787/agent-turnkit.git#subdirectory=edittrail'
edittrail --demo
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

By default a completed report exits 0. Strict mode rejects missing ancestors as input errors. It exits 1 for unresolved calls, out-of-scope paths, orphan replies or files whose expected digest cannot be derived. Without `--hashes`, an exactly derived digest can pass strict mode even though no external comparison was requested. With `--hashes`, each tracked file needs a matching supplied digest. An ambiguous edit is unresolved even if a hash was supplied.

For CI, `--require-match` implies strict mode and requires `--hashes`, at least one tracked file, no extra supplied paths and every digest matching. `untracked_hashes` counts extra paths without printing them. A mismatch or unknown result exits 1. Missing required arguments exit 2.

| Supplied snapshot | Normal report | Strict with hashes | Require match |
| --- | ---: | ---: | ---: |
| All tracked files match exactly | 0 | 0 | 0 |
| A tracked hash differs | 0 | 1 | 1 |
| Missing hash or ambiguous replacement | 0 | 1 | 1 |
| Matching tracked files plus unrelated hashes | 0 | 0 | 1 |

This table assumes otherwise complete and valid evidence. Malformed input exits 2. A full report includes relative paths, entry UUIDs and digests. Use `--summary` when sharing aggregate counts. The input transcript stays in process memory during analysis.

## Background and tests

A long-session report describes losing the history of earlier file edits after compaction. This project keeps evidence separate from the model's working context. [Read the source context](https://github.com/anthropics/claude-code/issues/63601).

```sh
python -m unittest -v test_edittrail.py
```

[MIT](LICENSE) · [All tools in this collection](../README.md)
