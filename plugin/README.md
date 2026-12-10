# KittyBox for Claude Code

> **Not installed yet?** KittyBox installs with one line or one prompt: see the
> [quick start](../docs/quickstart.md). This plugin is an optional extra for Claude Code on top of that.

This plugin adds a side panel and two commands to Claude Code for [KittyBox](../README.md): boxes, each a real Chromium with its own persistent logged-in profile and its own screen, running in one Docker container. Claude drives the boxes over one MCP server, `kittybox`; you watch or take over the same screen in a web viewer or over RDP.

It adds:

- `/kittybox`: a side panel that lists every box next to the conversation.
- `/kittybox:setup`: runs the project's installer (`install.sh` or `install.ps1`), which starts KittyBox with Docker and connects it.
- `/kittybox:connect`: registers the MCP server `kittybox` and saves the agent token for the side panel. Needed again only if the token changes; new boxes work at once.
- A `browser-boxes` skill Claude reads on its own: which box to pick or create, when to hand the screen to you, and what the box's autonomy setting tells it to confirm first.

Requires Docker and `python3` on the machine that runs Claude Code. Built and tested on Claude Code 2.1.341; the install line below needs 2.1.292 or later.

## Install

```bash
claude plugin marketplace add NicolasCarrasco/kittybox
claude plugin install kittybox@kittybox
```

Inside a session the same lines work as `/plugin marketplace add NicolasCarrasco/kittybox` and `/plugin install kittybox@kittybox`. The panel's "Connect your agent" section shows them too.

Then, in Claude Code:

```text
/kittybox:setup
```

It runs the same installer as the one-line install, so the result is the same: the container, the boxes `work` and `personal`, an admin password shown once, and the MCP server registered. Start a new session afterwards: MCP tools load when a session starts.

If KittyBox is already running, `/kittybox:connect` is all you need.

## Configure

`/plugin configure kittybox@kittybox` opens the options. None is required.

| Option | Default | What it does |
| :- | :- | :- |
| `url` | `http://localhost:6900` | Where KittyBox listens |
| `token` | empty | The agent token. Saved by `/kittybox:connect` (kept in your system's credential store), or read from the local container if present. `KITTYBOX_TOKEN` in the environment wins over both |
| `boxes` | empty (all) | Limit the side panel to these box names |
| `panel` | `auto` | `auto` opens the panel the first time Claude uses a box, `always` at session start, `manual` only with `/kittybox` |
| `thumbnails` | `true` | Show a live picture of each screen where the app can draw one |
| `refresh_seconds` | `5` | Refresh interval while the panel is open (2 to 120) |

`/kittybox:connect` reads `KITTYBOX_CONTAINER` from the environment if the container has another name.

### How boxes become tools

`/kittybox:connect` registers one server with the same command you could type yourself:

```bash
claude mcp add --transport http -s user kittybox http://localhost:6900/mcp \
  --header "Authorization: Bearer <agent token>"
```

Claude then sees the tools as `mcp__kittybox__boxes_list`, `mcp__kittybox__browser_navigate` (with a `box` argument), and so on. That one server reaches every box, including boxes created later. The token is stored where `claude mcp add` stores it: in your user configuration file, readable only by you. `claude mcp remove kittybox -s user` undoes it.

For a KittyBox on another machine, set `url`, then run the helper in your own terminal so the token is typed, not pasted into a chat:

```bash
python3 <plugin folder>/scripts/kittybox.py connect --ask-token
```

## The panel

`/kittybox` opens it, `/kittybox close` closes it, and by default it opens by itself the first time Claude touches a box. For each box it shows:

- name, purpose and status (ready, a part that is down, or stopped)
- a thumbnail of the screen where the app can draw one, refreshed on a timer and right after each tool call on that box
- the sessions using it: client, windows, last activity, and who holds the screen
- the last tool this conversation ran there
- **Open viewer** (the web viewer for that screen), **Copy RDP** (for example `localhost:3390`; the box's password is in the KittyBox panel), and **Revive** when something is down

Thumbnails are drawn in the Claude desktop app and in terminals that can show pictures (kitty, Ghostty, iTerm2 3.5 or later with fullscreen rendering). Everywhere else, and in VS Code, the panel is text only. In a narrow terminal the panel sits above the prompt and leaves the pictures out.

The panel is covered by automated tests that run on mock data. It has had little live use so far, so if it shows something odd, `/kittybox check` and an issue are welcome. The skill and the MCP tools do not depend on it.

## Troubleshooting

| What you see | What to do |
| :- | :- |
| Panel: "KittyBox is not running" | `/kittybox:setup`, or `docker start kittybox` |
| Panel: "No agent token saved" or "refused the agent token" | `/kittybox:connect` |
| No `mcp__kittybox__...` tools | Run `/kittybox:connect`, then start a new session. `/mcp` lists the servers and their state |
| A new box is missing from the side panel | Check the `boxes` option: when set, the panel shows only those names |
| The panel shows nothing, or no pictures | `/kittybox check` prints what the panel reads, thumbnails included. A terminal without picture support shows each picture's caption instead; set `thumbnails` to `false` to leave them out |
| The panel never opens by itself | In a terminal narrower than 144 columns an unrequested panel waits; open it once with `/kittybox` |
| `/kittybox` is unknown | The panel is a mod, and mods can be turned off by an organization's policy. See <https://code.claude.com/docs/en/plugins/mods/troubleshoot>. The skills and the MCP tools work without it |
| A step only you can do (a password, a code on your phone) | Claude sends you the viewer link. Do it there; the box stays logged in afterwards |
| Links open the wrong host | In the desktop app links to `127.0.0.1` are written as `localhost`; you may need to sign in to the panel once under that name |

## Develop

```bash
claude plugin validate ./plugin          # manifest, skills, hooks module
claude plugin test ./plugin              # unit and pane tests, no network
KITTYBOX_TOKEN="$(docker exec kittybox kittybox token)" claude --plugin-dir ./plugin   # load it for one session
KITTYBOX_TOKEN=... node --experimental-strip-types plugin/tests/live-check.mjs   # the panel's parsing against a live KittyBox
```

A plugin loaded with `--plugin-dir` lives for that session only, so it has no saved options: `/plugin configure` and the token `/kittybox:connect` saves do not apply to it. Give the panel its token through the `KITTYBOX_TOKEN` variable, as above; without it the panel reads the token from a local container named `kittybox` (`KITTYBOX_CONTAINER` for another name). `/kittybox:connect` still registers the MCP server, because that goes through `claude mcp add`.

The panel is `hooks/register.tsx`; everything it knows about the API is in `hooks/bay.ts`, which follows `docs/ARCHITECTURE.md`.
