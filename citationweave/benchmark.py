"""Evaluate hash-only code anchors and actual Git hunk mapping on two public revisions."""

import argparse
import json
import re
import subprocess
from collections import Counter
from pathlib import Path

from citationweave import Index

FIRST = "c87d8789aedf7a8c51ed544c2d20a1d406e648e9"
LAST = "f6a4ffba148ffb5383be51f3e37232db67352e0c"


def hunks(diff):
    return [
        (int(i), int(a or 1), int(b or 1))
        for i, a, b in re.findall(r"^@@ -(\d+)(?:,(\d+))? \+\d+(?:,(\d+))? @@", diff, re.M)
    ]


def translate(edits, start, end):
    delta = 0
    for pos, old, new in edits:
        last = pos + old - 1 if old else pos
        if last < start:
            delta += new - old
        elif pos <= end and (old or pos < end):
            return None
    return start + delta


def run(repo):
    def git(*args):
        return subprocess.check_output(["git", "-C", str(repo), *args]).decode("utf8")

    files = git(
        "diff", "--diff-filter=M", "--name-only", FIRST, LAST, "--", "src/agents/*.py"
    ).splitlines()
    stats = Counter(files=len(files))
    for path in files:
        old = git("show", f"{FIRST}:{path}")
        new = git("show", f"{LAST}:{path}")
        edits = hunks(
            git(
                "diff",
                "--no-color",
                "--no-ext-diff",
                "--no-textconv",
                "--diff-algorithm=myers",
                "--no-indent-heuristic",
                "--unified=0",
                FIRST,
                LAST,
                "--",
                path,
            )
        )
        before = Index({path: old})
        after = Index({path: new})
        seq = old.splitlines()
        target = new.splitlines()
        # Ground truth is an exact tuple match, independent of digests and Git's hunk choice.
        triples = {}
        for j in range(len(target) - 2):
            triples.setdefault(tuple(target[j : j + 3]), []).append(j + 1)
        for i in range(0, len(seq) - 2, 3):
            snippet = tuple(seq[i : i + 3])
            if not all(s.strip() for s in snippet):
                continue
            answer = triples.get(snippet, [])
            a = before.anchor(path, i + 1, i + 3, name="example")
            report = after.resolve(a)
            loc = report["match"]["start"] if report["match"] else None
            git_line = translate(edits, i + 1, i + 3)
            stats["examined"] += 1
            if len(answer) == 1 and a["copies"] == 1:
                stats["unique_pairs"] += 1
                stats["unchanged_line_number"] += int(answer[0] == i + 1)
                stats["git_exact"] += int(git_line == answer[0])
                stats["citationweave_exact"] += int(loc == answer[0])
            elif not answer:
                stats["absent"] += 1
                stats["declared_stale"] += int(report["state"] == "stale")
            else:
                stats["repeated"] += 1
                stats["repeat_abstained"] += int(loc is None)
                stats["repeat_returned_matching_span"] += int(loc in answer)
                stats["repeat_wrong_span"] += int(loc is not None and loc not in answer)
                stats["repeat_multi_candidate"] += int(len(answer) > 1)
                stats["repeat_conflicts_with_git_when_both_match"] += int(
                    loc in answer and git_line in answer and loc != git_line
                )
            stats["bad_quote_matches"] += int(loc is not None and loc not in answer)
    return dict(first=FIRST, last=LAST, counts=dict(sorted(stats.items())))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("git_dir", type=Path)
    p.add_argument("--verify", action="store_true")
    a = p.parse_args()
    result = run(a.git_dir)
    print(json.dumps(result, sort_keys=True, indent=2))
    if a.verify and result != json.loads(
        Path(__file__).with_name("results.json").read_text()
    ):
        raise SystemExit("counts differ. Check Git version, diff properties and commits.")
