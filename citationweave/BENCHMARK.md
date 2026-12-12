# Rechecking line references across 20 commits

A coding agent cites an exact code span at one revision. Can a later agent find the same lines after edits? This comparison uses Git 2.50.1 on the public [OpenAI Agents SDK](https://github.com/openai/openai-agents-python) history. It does not copy source files into this repository.

## Observations

| Method on the 10,707 spans unique in both revisions | Exact location |
| --- | ---: |
| Reuse the previous line number | 958 |
| Translate the old lines through zero-context Git diff hunks | 10,704 |
| Resolve the hash-only span in the new document | 10,707 |

All **209** absent spans were marked stale. No resolved span returned different text. Another 1,155 cases contained repeated content in the old or new version. They are excluded from the unique-location comparison because textual equality cannot establish which occurrence the author intended. The total was 12,071 spans across 33 changed files.

The measured advantage over hunk translation is small. The main operational benefit is that the resolver does not need the original checkout or a shared Git history. A [permanent GitHub link](https://docs.github.com/en/get-started/writing-on-github/working-with-advanced-formatting/creating-a-permanent-link-to-a-code-snippet) is preferable for historical evidence. Use the resolver to propose a **new** reference when reviewing current code. Git is better suited to line ancestry and changed-text review.

## Method

1. Use revisions [c87d878](https://github.com/openai/openai-agents-python/tree/c87d8789aedf7a8c51ed544c2d20a1d406e648e9) and [f6a4ffb](https://github.com/openai/openai-agents-python/tree/f6a4ffba148ffb5383be51f3e37232db67352e0c). Take modified Python files under `src/agents` with the same path in both commits.
2. Starting at line one, take nonoverlapping three-line windows. Drop any window with a blank line. Ground truth comes from an independent dictionary of literal three-line tuples at every position in the target.
3. Use [Git diff](https://git-scm.com/docs/git-diff) with Myers, zero context and indentation heuristic disabled. The baseline offsets completely unchanged ranges by prior hunk sizes and abstains on intersections. This is a documented mapping policy, not a measurement of GitHub's internal review anchor implementation.
4. Resolve each fingerprint against its corresponding target file. Count unique pairs and absent spans separately. The code includes separate controlled tests for renames and duplicate resolution.

## What happens when the quote repeats?

Of 1,155 anchors repeated on at least one side, **230 (19.91%)** were left unresolved. The other 925 selected text spans exactly equal to the quote. None selected a mismatching quote. The target contained more than one candidate in 1,149 cases. In **three** cases the selected location and the Git translation both matched the quote yet pointed to different copies. Without labeled source identity, an exact text match cannot establish whether the right occurrence was chosen. The wrong-occurrence rate is unknown. Prefer manual review for repeated passages where provenance matters.

## Reproduce

```sh
git init --quiet sdk-sample
git -C sdk-sample fetch --depth=25 https://github.com/openai/openai-agents-python.git f6a4ffba148ffb5383be51f3e37232db67352e0c
python benchmark.py sdk-sample --verify
```

The benchmark only reads Git objects. Custom diff settings or different Git versions can change hunk boundaries. [Recorded commit IDs and counts](results.json).

## 中文摘要

两个版本都只出现一次的片段，Git 行号映射与内容指纹都表现良好。内容指纹可以在没有旧仓库的情况下复查引用。重复文本的归属存在歧义，不能把所有相同文本都视为正确定位。
