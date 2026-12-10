---
description: Connect (or reconnect) KittyBox to Claude Code as its one MCP server. Use after the agent token changed, when the KittyBox tools are missing, or when the side panel says it has no token.
allowed-tools: Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/kittybox.py" *)
---

Register the KittyBox MCP server:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/kittybox.py" connect
```

It registers the user-scope server `kittybox` at the plugin's configured URL (http://localhost:6900 by default): one server for every box (tools `mcp__kittybox__*`, each with a `box` argument) that can also create and manage boxes. It saves the agent token in the plugin's settings, where the side panel reads it. (Without a saved token the panel falls back to the `KITTYBOX_TOKEN` variable and then, for a KittyBox on this machine, to `docker exec kittybox kittybox token`.) It is safe to run again, and it is not needed after adding a box: a new box works at once.

Report what it printed, briefly. Then:

- Exit 0: the tools load when a session starts, so tell the user to start a new session or restart this one. `/kittybox` opens the panel. If it listed older per-box servers (`kittybox-<box>`), say they still work and can be removed.
- Exit 11: KittyBox is not running. Suggest `/kittybox:setup`.
- Exit 14: the first-run setup is not done. Suggest `/kittybox:setup`.
- Exit 12 or 13: the agent token could not be read or was refused. Relay the message as printed.

Never print, echo or ask for the agent token.
