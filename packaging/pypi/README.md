# TrumanBox launcher

TrumanBox gives every AI agent its own computer: a real Chromium on its own screen, with its own
logins, reachable over MCP, plus a web viewer and RDP for people. It runs in Docker, so a package
manager cannot install it directly. This small package is the official launcher:

```bash
pipx install trumanbox      # or: npx trumanbox install
trumanbox install           # downloads and runs the official installer from GitHub
trumanbox install --help    # the installer's options
trumanbox status            # any other command runs inside the TrumanBox container
```

It has no dependencies and does nothing else. The installer it runs is the same one as
`curl -fsSL https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/install.sh | sh`.

Docs and source: https://github.com/NicolasCarrasco/trumanbox
