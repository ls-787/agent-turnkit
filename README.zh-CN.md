# Agent Turnkit

[English](README.md) · [安装固定版本](INSTALL.md) · [兼容范围与版本变化](CHANGELOG.md) · [MIT](LICENSE)

两个并行工具都已完成，下一次请求却只带回一条回复。用可信完成日志补齐缺失项，再核对仍在历史里的内容。

用 Python 3.9 或以上版本在本地运行示例。

```sh
git clone https://github.com/ls-787/agent-turnkit.git
cd agent-turnkit
python walkthrough.py
```

```console
2 calls reconstructed, 1 reply restored, 5 messages kept
10,500 original bytes, 298 bytes in the quoted preview
Recovery blocked on missing, unrecorded, conflict
```

示例是合成流，预览大小按字节计。缺少可信记录或已有回复不符时停止。仅回放日志无法确认外部系统最终状态。 [演示与接入说明](GUIDE.md)

## 从手里的证据开始

| 现有材料 | 路径 | 需要做的判断 |
| --- | --- | --- |
| 中断的对话 | [还原流](deltaspool/) → [逐条对账](turnbraid/) | 仅补回已记录的缺失项。已有回复缺凭据或内容不一致时停止。 |
| 遗漏任务的摘要 | [回放任务版本](threadcarry/) → [为必需证据分配空间](contextloom/) | 找回未结事项，核实依赖项能否放入窗口。 |
| 两个回答不一致的分支 | [找共同父节点](turnfork/) → [核查文件操作](edittrail/) | 区分已确认的编辑与内容仍未知的文件。 |

运行 `python walkthrough.py --json` 查看每个调用 ID 和决策。示例使用 Chat Completions。[回放实验](turnbraid/BENCHMARK.md) 另覆盖 Messages 和 Responses 的合成记录。调用 ID 配对齐全仍可能存在内容差异。[接入自己的日志](GUIDE.md)。

## 按症状查找

| 遇到的问题 | 从这里开始 | 实验与局限 |
| --- | --- | --- |
| 工具回复丢失或被改动 | [Turnbraid](turnbraid/) | [对照实验](turnbraid/BENCHMARK.md) |
| 流式参数无法解析 | [Deltaspool](deltaspool/) | [对照实验](deltaspool/BENCHMARK.md) |
| 工具日志太长，需按关键词回读 | [Resultpocket](resultpocket/) | [对照实验](resultpocket/BENCHMARK.md) |
| 服务端计数高于客户端估算 | [Tokenmargin](tokenmargin/) | [对照实验](tokenmargin/BENCHMARK.md) |
| 固定一条信息挤掉了哪些证据 | [Contextloom](contextloom/) | [对照实验](contextloom/BENCHMARK.md) |
| 压缩后无法确定文件变更 | [Edittrail](edittrail/) | [对照实验](edittrail/BENCHMARK.md) |
| 交接后漏掉了约束或待办 | [Threadcarry](threadcarry/) | [对照实验](threadcarry/BENCHMARK.md) |
| 后段仍驻留却不能复用 | [Prefixmeter](prefixmeter/) | [对照实验](prefixmeter/BENCHMARK.md) |
| 文件改动后旧引用失效 | [Citationweave](citationweave/) | [对照实验](citationweave/BENCHMARK.md) |
| 分支终点相同，过程却有差异 | [Turnfork](turnfork/) | [对照实验](turnfork/BENCHMARK.md) |

## 单独安装与验证

在虚拟环境中从仓库根目录安装。命令自带合成样例，安装后可从任意目录运行。

```sh
python -m pip install ./turnbraid
turnbraid --demo
```

每个子项目独立安装，核心运行时只需要 Python 标准库。对照实验依赖另装。用 `python verify.py` 跑离线测试。在临时虚拟环境中运行 `python smoke.py --install`，会安装所有命令并从空目录验证输出与失败路径。

反馈问题时请注明版本、预期结果与最小合成输入，去除密钥和私人记录。提交修复请附回归测试。
