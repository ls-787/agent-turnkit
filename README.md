# Conversation state and context budgets

**对话状态与上下文预算** · [MIT](LICENSE) · Python 3.9+ · Standard library at runtime

A model can answer the next turn only if its history still makes sense. Start with the exact messages, preserve the links between tool calls and results, and check what survived a cut. These small, local tools let you reproduce a failure from an export before spending another model call.

长会话里，工具结果、用户要求和文件修改记录都可能在压缩后丢失。这里的工具可以直接检查导出的对话，帮助定位丢失发生在哪一步。

## Choose a tool · 按场景选择

| Project | Use it to… | 使用场景 |
| --- | --- | --- |
| [Turnbraid](turnbraid/) · [Evidence](turnbraid/BENCHMARK.md) | Recover recorded tool results, then fit a complete conversation into a budget with a replayable cut receipt. | 从可信执行日志补回缺失的工具结果，按完整轮次裁剪对话，并用可复核的记录重放裁剪结果。 |
| [Deltaspool](deltaspool/) · [Evidence](deltaspool/BENCHMARK.md) | Reassemble parallel function calls from captured Chat Completions SSE and trace broken arguments back to their original byte ranges. | 从原始 SSE 记录复原并行调用，把损坏的参数定位到对应事件和字节区间。 |
| [Resultpocket](resultpocket/) · [Evidence](resultpocket/BENCHMARK.md) | Page large tool outputs under an exact JSON byte cap, with scoped deduplication and verified range reads. | 把超长工具输出按实际 JSON 字节数分页，支持作用域内去重、跨块检索与逐页校验。 |
| [Tokenmargin](tokenmargin/) · [Evidence](tokenmargin/BENCHMARK.md) | Calibrate token reserves per request route and decide when a harness should fit, trim or measure again. | 按请求类型校准输入 token 余量。输出可直接放入、需要裁剪或需要精确计数的判断。 |
| [Contextloom](contextloom/) · [Evidence](contextloom/BENCHMARK.md) | Choose context under token, dependency, conflict and coverage constraints. Explain which evidence a forced inclusion displaces. | 在预算、依赖、互斥和覆盖约束下选取上下文，解释强制加入某条证据会挤掉哪些内容。 |
| [Edittrail](edittrail/) · [Evidence](edittrail/BENCHMARK.md) | Reconstruct acknowledged file operations across Claude Code compactions and compare expected content with supplied snapshots. | 追溯跨越上下文压缩边界的文件操作，区分已确认、失败、未确认和内容不一致。 |
| [Threadcarry](threadcarry/) · [Evidence](threadcarry/BENCHMARK.md) | Check a compacted todo list against a revisioned task ledger and propose a guarded JSON Patch for missing work. | 根据任务版本和完成证据检查压缩后的待办列表，在修复前验证列表没有被并发改写。 |

## Run one example · 快速上手

```sh
git clone https://github.com/ls-787/agent-turnkit.git
cd agent-turnkit/turnbraid
python turnbraid.py example.json --check
python -m unittest -v
```

Each directory is a complete Python distribution with a command, importable module, sample input, documentation and local tests. Run `python -m pip install .` inside the chosen directory to install only that tool. Direct Git installation commands are in the individual READMEs. There is no PyPI release requirement.

每个目录都可独立使用。可直接运行示例，也可以在所需的子目录内执行 `python -m pip install .`。所有示例均使用合成数据，运行时无需 API 密钥。

## Evidence before integration · 先看对比再接入

Each **Evidence** link names a reference implementation, records the workload and explains the decision the comparison supports. A passing example only verifies one path. Check failure behavior, supported protocol variants and data assumptions before selecting a tool.

每个项目单独提供对照实验脚本和实测结果。基准会注明数据来源、对照版本、可复现步骤和未覆盖情形。请先阅读局限，再决定是否接入自己的执行环境。

## Reproduce, report, contribute

From the repository root, run `python verify.py` to execute every project's test suite in a separate process. Each project links to the upstream documentation or discussion that shaped its design. These are independent implementations. A reported issue is a useful test scenario even after its upstream fix.

When reporting a failure, include the tool name, Python version, expected result and a minimal synthetic example. Remove credentials, personal data and private conversation content. New behavior should include a regression test and a stated boundary.

[MIT license](LICENSE) · Copyright © 2026 ls-787
