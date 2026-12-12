# Reproduce this version · 固定版本安装

Use a fresh Python 3.9+ virtual environment with Git available. Pick one command pair below. Each wheel carries its own synthetic fixtures. The first command installs only the selected tool from [this code commit](https://github.com/ls-787/agent-turnkit/tree/d4e2141252bd97e17233bfe16bc2163297dc0138).

使用安装了 Git 的 Python 3.9 以上虚拟环境。从下方选择需要的一项即可。每个安装包都自带示例。复现实验所需的额外依赖见各项目单独的说明。

### [deltaspool](deltaspool/)

```sh
python -m pip install 'git+https://github.com/ls-787/agent-turnkit.git@d4e2141252bd97e17233bfe16bc2163297dc0138#subdirectory=deltaspool'
deltaspool --demo
```

### [turnbraid](turnbraid/)

```sh
python -m pip install 'git+https://github.com/ls-787/agent-turnkit.git@d4e2141252bd97e17233bfe16bc2163297dc0138#subdirectory=turnbraid'
turnbraid --demo
```

### [threadcarry](threadcarry/)

```sh
python -m pip install 'git+https://github.com/ls-787/agent-turnkit.git@d4e2141252bd97e17233bfe16bc2163297dc0138#subdirectory=threadcarry'
threadcarry --demo
```

### [contextloom](contextloom/)

```sh
python -m pip install 'git+https://github.com/ls-787/agent-turnkit.git@d4e2141252bd97e17233bfe16bc2163297dc0138#subdirectory=contextloom'
contextloom --demo
```

### [turnfork](turnfork/)

```sh
python -m pip install 'git+https://github.com/ls-787/agent-turnkit.git@d4e2141252bd97e17233bfe16bc2163297dc0138#subdirectory=turnfork'
turnfork --demo
```

### [edittrail](edittrail/)

```sh
python -m pip install 'git+https://github.com/ls-787/agent-turnkit.git@d4e2141252bd97e17233bfe16bc2163297dc0138#subdirectory=edittrail'
edittrail --demo
```

### [resultpocket](resultpocket/)

```sh
python -m pip install 'git+https://github.com/ls-787/agent-turnkit.git@d4e2141252bd97e17233bfe16bc2163297dc0138#subdirectory=resultpocket'
resultpocket --demo
```

### [tokenmargin](tokenmargin/)

```sh
python -m pip install 'git+https://github.com/ls-787/agent-turnkit.git@d4e2141252bd97e17233bfe16bc2163297dc0138#subdirectory=tokenmargin'
tokenmargin --demo
```

### [prefixmeter](prefixmeter/)

```sh
python -m pip install 'git+https://github.com/ls-787/agent-turnkit.git@d4e2141252bd97e17233bfe16bc2163297dc0138#subdirectory=prefixmeter'
prefixmeter --demo
```

### [citationweave](citationweave/)

```sh
python -m pip install 'git+https://github.com/ls-787/agent-turnkit.git@d4e2141252bd97e17233bfe16bc2163297dc0138#subdirectory=citationweave'
citationweave --demo
```

## Reproduce the complete local walkthrough

```sh
git clone https://github.com/ls-787/agent-turnkit.git
cd agent-turnkit
git checkout --detach d4e2141252bd97e17233bfe16bc2163297dc0138
python walkthrough.py
python verify.py
```

Only the last two commands are offline. [Compatibility notes](CHANGELOG.md) · [Home](README.md)
