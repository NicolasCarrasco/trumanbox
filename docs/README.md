# TrumanBox documentation

Short, task-first pages. Start at the top; stop when your agent is working.

| Page | When you need it |
|---|---|
| [Quick start](quickstart.md) | Install (one prompt to your agent, or by hand), sign in, give your agent its first task |
| [Install with your agent](install-with-your-agent.md) | The page your agent follows when you paste the install prompt. Written for the agent; readable by you |
| [Connect your agent](connect-your-agent.md) | Snippets for Claude Code and Codex CLI, the generic one, and what is coming |
| [Instructions for your agent](agent-instructions.md) | Why you need none, and an optional block for `AGENTS.md` or `CLAUDE.md` |
| [Use cases](use-cases.md) | What an agent can do with a box, case by case, each one run and measured |
| [Logging in to sites](logging-in.md) | Sign in to your accounts inside a box, and what is kept |
| [Box secrets](secrets.md) | Values an agent fills in by name without seeing them: an ID number, a password. Linked to 1Password, Bitwarden, pass and others |
| [RDP](rdp.md) | Open a box's screen with a remote desktop client |
| [Boxes](boxes.md) | Create, stop, delete, back up; autonomy and sleep; where the data lives |
| [Settings and activity log](settings.md) | `settings.json`: every setting, per box, from the panel, the CLI or the file; what agents did, call by call, without content |
| [Updating](updating.md) | Update (your agent can do it), pin a version, go back |
| [Run it on a server](cloud.md) | A VPS step by step: size, Docker, Tailscale, firewall, updates, encrypted backups |
| [Remote access](remote-access.md) | Reach TrumanBox from another machine without exposing it: which way for your case |
| [Troubleshooting](troubleshooting.md) | Something is down or refuses to connect |
| [Using TrumanBox safely](security.md) | What an agent can and cannot do, which accounts go in which box, prompt injection |
| [FAQ](faq.md) | Short answers |

Reference, for contributors and the curious:

| Page | What |
|---|---|
| [Architecture](ARCHITECTURE.md) | The contract between the parts: processes, ports, data layout, HTTP surface, MCP tools, security model |
| [MCP gateway](MCP.md) | Sessions, protocol revisions, errors |
| [Claude Code plugin](../plugin/README.md) | Commands, options and the side panel |

En español: [docs/es/](es/README.md).
