# Compatibility and changes

## 0.2.0

All tools run on Python 3.9 or later. CI checks 3.9, 3.11 and 3.14. Tests work offline. Experiments use optional dependencies pinned per tool with Python 3.13.

- [Turnbraid](turnbraid/) separates pairing from reconciliation. Existing callers retain structural validation. Pass `require_match=True` to recovery when every surviving reply must match a trusted entry. The [walkthrough](GUIDE.md) includes three different reasons to stop.
- [Edittrail](edittrail/) distinguishes an unknown snapshot from a proven match. Use `--require-match` for strict verification.
- [Resultpocket](resultpocket/) uses a disposable database for its example. All commands include `--demo` with packaged inputs.
- [Tokenmargin](tokenmargin/BENCHMARK.md) adds a time-separated test against reported request usage, including unsupported cases. [Citationweave](citationweave/BENCHMARK.md) separates repeated-text agreement from identity. Each comparison documents the limits of its inputs.

## 0.1.0

Initial set of tools for reconstructing, trimming, budgeting and comparing conversation state. See [fixed revisions](INSTALL.md) for installing individual tools.
