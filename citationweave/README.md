# Citationweave

Move line citations between source snapshots with hash-only anchors, explicit ambiguity and commit-pinned Markdown links.

[中文入口](../README.zh-CN.md) · [Comparison and trade-offs](BENCHMARK.md) · [Compatibility](../CHANGELOG.md)

## Try it

Run the example from this directory with Python 3.9 or later. It uses only the standard library.

```sh
python citationweave.py resolve example-anchors.json --doc notes.md=example-after.txt
```

Selected output from the bundled example, using dotted paths and zero-based array indices.

```json
{
  "0.id": "pairing",
  "0.state": "relocated",
  "0.basis": "unique_span",
  "0.match": {
    "path": "notes.md",
    "start": 5,
    "end": 6,
    "before": 1,
    "after": 1
  }
}
```

Install only this tool in a virtual environment. The installed command includes the sample files. [Pinned installation](../INSTALL.md) is available for reproducible runs.

```sh
python -m pip install 'git+https://github.com/ls-787/agent-turnkit.git#subdirectory=citationweave'
citationweave --demo
```

A saved span manifest lets you recheck quotes using only the new files, even if the old repository is unavailable. Among 1,155 repeated-text cases the comparison withheld 230 placements. Correct occurrence identity cannot always be established from text. [See abstentions and disagreements](BENCHMARK.md#what-happens-when-the-quote-repeats).

Two lines were inserted near the top of the example. The citation previously on lines 3–4 now resolves to 5–6. [See the comparison with Git hunk mapping on 33 files](BENCHMARK.md).

```sh
python citationweave.py capture example-ranges.json --doc notes.md=example-before.txt > saved.json
python citationweave.py resolve saved.json --doc notes.md=example-after.txt
```

## Keep evidence without keeping a second source tree

```python
from citationweave import Index

source = Index({"old.py": "start\nresult = f()\nreturn result\n"})
anchor = source.anchor("old.py", 2, 3, name="calculation")
target = Index({"lib/new.py": "# renamed\nstart\nresult = f()\nreturn result\n"})
hit = target.resolve(anchor)
assert hit["state"] == "relocated"
assert hit["match"]["start"] == 3
```

`capture` takes a JSON array of `id`, `path`, `start` and `end` objects. Lines are one-based and inclusive. Repeat `--doc path=local-file` for each document you want searched. Only explicit file arguments are opened. You supply the new search scope, including files that were renamed. The manifest stores path labels, positions, copy counts, SHA-256 digests and up to three neighboring line hashes on each side by default.

## What the states mean

| State | Interpretation |
| --- | --- |
| `confirmed` | The selected exact occurrence is at the previous path and position |
| `relocated` | The selected exact occurrence moved |
| `ambiguous` | Multiple candidates or insufficient evidence about a formerly repeated span |
| `stale` | No contiguous exact occurrence remains |

The rarest line in a quote narrows the search. A candidate must match every line digest. An unchanged original document has priority. When the source and target each have one copy, exact text suffices. Otherwise the longest combined matching context on either side must win uniquely and meet `--minimum`. A tie never falls back to proximity. Increasing the minimum affects duplicate resolution only. Candidate locations are sampled up to five, with the total count retained.

## Render references

Save prose containing markers such as `[[cite:pairing]]`. Run the following with your real repository, full commit hash and documents taken from exactly that commit.

```sh
python citationweave.py render saved.json --doc notes.md=example-after.txt \
  --markdown example-report.md --repo "$OWNER_REPO" --commit "$FULL_COMMIT"
```

Rendering expands every marker, including ones in code fences. A missing or uncertain marker aborts the render before anything is printed. The resolver does not fetch the commit. The caller is responsible for the correspondence between the paths, file contents and commit.

CRLF, CR and LF are normalized. The final newline is ignored. Indentation and other whitespace remain significant. Line hashes can disclose predictable short strings through guessing. Treat manifests as private when their source is sensitive. The index holds line digests and occurrence positions in memory. Queries with common or blank lines may scan a large part of the corpus.

Exit 0 indicates success, exit 1 indicates an unresolved batch, and exit 2 covers malformed input, file errors or an aborted render.

## Background and tests

The W3C text quote selector uses surrounding text to disambiguate occurrences. Citationweave adapts that idea to line fingerprints and code-review handoffs. [Read the source context](https://www.w3.org/TR/annotation-model/#text-quote-selector).

```sh
python -m unittest -v test_citationweave.py
```

[MIT](LICENSE) · [All tools in this collection](../README.md)
