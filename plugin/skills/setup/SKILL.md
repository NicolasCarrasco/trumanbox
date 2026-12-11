---
description: Install and start TrumanBox in Docker, do its first-run setup, and connect it to Claude Code as MCP tools.
disable-model-invocation: true
allowed-tools: Bash(curl -fsSL https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/install.sh *), Bash(sh *install.sh *), Bash(powershell *install.ps1 *), Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/trumanbox.py" *)
---

Install TrumanBox on this machine with the project's installer. It is the one place the steps live (Docker check, container, first-run setup, registering the MCP server), so run it and relay what it prints; do not repeat its steps by hand. It is safe to run again.

1. Run the installer for this system, with a ten-minute timeout (the first run downloads the image):

   - macOS or Linux:

     ```bash
     curl -fsSL https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/install.sh -o /tmp/trumanbox-install.sh && sh /tmp/trumanbox-install.sh --yes
     ```

   - Windows (PowerShell):

     ```powershell
     irm https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/install.ps1 -OutFile $env:TEMP\trumanbox-install.ps1; powershell -ExecutionPolicy Bypass -File $env:TEMP\trumanbox-install.ps1 -Yes
     ```

   `--yes` lets it install Docker when Docker is missing. That is a system-level install: if `docker version` fails, ask the user one yes/no first, and run it without `--yes` (it then stops and says what to install) when they say no.

2. Give the side panel its token:

   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/trumanbox.py" connect
   ```

3. Relay the installer's final block to the user as it printed it: the panel address, the admin password (shown that one time: ask them to save it now), the three next steps, and that the tools load in a **new session**. `/trumanbox` opens the side panel.

If the installer fails, show its last lines and stop. Never print, echo or ask for the agent token.
