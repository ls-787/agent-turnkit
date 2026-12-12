# Agent Turnkit

[中文](README.zh-CN.md) · [Install a pinned version](INSTALL.md) · [Compatibility and changes](CHANGELOG.md) · [MIT](LICENSE)

Two parallel tools finished, but only one reply made it into the next request. Recover the missing reply from a trusted completion log and check the one that survived.

Run the local example with Python 3.9 or later.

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

The walkthrough uses a synthetic stream. The preview length is a byte count. Stop if trusted records are absent or disagree. Replaying a log cannot establish the state of an external system. [Walkthrough and integration](GUIDE.md)

## Pick up at the failure

| What you have | First move | Decision |
| --- | --- | --- |
| An interrupted conversation | [Decode the stream](deltaspool/) → [compare each reply with a trusted journal](turnbraid/) | Restore only the missing, recorded reply. Stop if any existing reply is unrecorded or different. |
| A summary that lost a task | [Replay task revisions](threadcarry/) → [budget the required evidence](contextloom/) | Recover omitted open items and check whether their dependencies fit. |
| Two branches with conflicting answers | [Find the common parent](turnfork/) → [check file evidence](edittrail/) | Trace acknowledged edits and isolate files with unknown current contents. |

Run `python walkthrough.py --json` to see each call ID and recovery decision. The example uses Chat Completions. [The recovery experiment](turnbraid/BENCHMARK.md) also exercises Messages and Responses with separately constructed fixtures. A valid call/result pairing alone cannot verify the content of the result. [Bring your own logs](GUIDE.md).

## Find the failure

| What went wrong? | Start with | Reproduce |
| --- | --- | --- |
| A recorded reply vanished or changed | [Turnbraid](turnbraid/) | [Comparison](turnbraid/BENCHMARK.md) |
| A streamed argument is invalid JSON | [Deltaspool](deltaspool/) | [Comparison](deltaspool/BENCHMARK.md) |
| A tool log exceeds the next request budget | [Resultpocket](resultpocket/) | [Comparison](resultpocket/BENCHMARK.md) |
| The server counts more tokens than the client | [Tokenmargin](tokenmargin/) | [Comparison](tokenmargin/BENCHMARK.md) |
| A pinned item displaced useful evidence | [Contextloom](contextloom/) | [Comparison](contextloom/BENCHMARK.md) |
| File changes became unclear after compaction | [Edittrail](edittrail/) | [Comparison](edittrail/BENCHMARK.md) |
| A handoff dropped instructions | [Threadcarry](threadcarry/) | [Comparison](threadcarry/BENCHMARK.md) |
| A cached suffix cannot be reused | [Prefixmeter](prefixmeter/) | [Comparison](prefixmeter/BENCHMARK.md) |
| Line numbers changed after an edit | [Citationweave](citationweave/) | [Comparison](citationweave/BENCHMARK.md) |
| Two branches agree now but diverged earlier | [Turnfork](turnfork/) | [Comparison](turnfork/BENCHMARK.md) |

## Install only the tool you need

From the checkout root, in a virtual environment. The command includes its own synthetic input and runs from any directory.

```sh
python -m pip install ./turnbraid
turnbraid --demo
```

Every project is independently installable and uses the Python standard library at runtime. Benchmark packages are optional. Run `python verify.py` for the offline suites. In a disposable environment, `python smoke.py --install` installs every command and checks results and failure paths from empty directories.

For a bug report include the version, expected result and a minimal synthetic input. Remove secrets and private transcripts. Add a regression test when contributing a fix.
