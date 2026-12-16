<p align="center">
  <img src="site/assets/readme-header.png" alt="TrumanBox: a big robot peeks into a box where a small robot works at its own computer" width="560">
</p>

<h1 align="center">TrumanBox</h1>

[![Indexed on TensorBlock MCP Index](https://mcp-index.tensorblock.co/v1/servers/github-nicolascarrasco-trumanbox-ae7be923/badge.svg)](https://www.tensorblock.co/mcp/servers/github-nicolascarrasco-trumanbox-ae7be923)

<p align="center"><strong>Your AI agent, with its own computer.</strong><br>
Many isolated, signed-in desktops on one server, one MCP endpoint for MCP-compatible agents,<br>
and you can watch, approve a request, or take over. Open source.</p>

<p align="center">
  <a href="LICENSE"><img alt="License: Apache-2.0" src="https://img.shields.io/badge/license-Apache--2.0-blue"></a>
  <a href="#quick-start"><img alt="Runs with Docker" src="https://img.shields.io/badge/runs%20with-Docker-2496ED?logo=docker&logoColor=white"></a>
  <a href="docs/connect-your-agent.md"><img alt="Speaks MCP over HTTP" src="https://img.shields.io/badge/speaks-MCP%20over%20HTTP-6f42c1"></a>
  <img alt="Runs on Chromium" src="https://img.shields.io/badge/runs%20on-Chromium-4285F4">
  <a href="https://glama.ai/mcp/servers/NicolasCarrasco/trumanbox"><img alt="TrumanBox MCP server on Glama" src="https://glama.ai/mcp/servers/NicolasCarrasco/trumanbox/badges/score.svg"></a>
</p>

<p align="center"><sub>by <a href="https://nicocarrasco.dev">Nicolás Carrasco</a> · Santiago, Chile</sub></p>

<p align="center"><em>Early versions: used daily, still rough in places. Issues and contributions are very welcome.</em></p>

<p align="center">
  <a href="README.es.md">Español</a> ·
  <a href="docs/quickstart.md">Quick start</a> ·
  <a href="docs/README.md">Docs</a> ·
  <a href="docs/use-cases.md">Use cases</a> ·
  <a href="docs/ARCHITECTURE.md">Architecture</a> ·
  <a href="https://nicocarrasco.dev/en/trumanbox/">Website</a>
</p>

<p align="center"><a href="https://nicocarrasco.dev/trumanbox/demo/"><img src="site/assets/og.png" alt="TrumanBox: give every AI agent its own computer" width="820"></a></p>
<p align="center"><sub><a href="https://nicocarrasco.dev/trumanbox/demo/">Watch the 40-second animated walkthrough</a> · <a href="https://nicocarrasco.dev/trumanbox/demo/?lang=es">en español</a></sub></p>

A **box** is a small, real computer on your own machine: a screen, a real keyboard and mouse, a real Chromium,
saved logins and a downloads folder. Agents drive it over [MCP](https://modelcontextprotocol.io). You watch the
same screen, or take it, through a web viewer or a normal remote desktop client.

Think of it as a hypervisor, but for agent browsers: one layer that runs many boxes side by side, keeps each
one's logins apart, puts idle ones to sleep and wakes them on demand. It is an analogy, not virtual machines:
each box is a Linux user with its own display and Chromium, inside a single container.

TrumanBox brings no agent of its own. It plugs into the one you already use, such as Claude Code or Codex.

## Built for your real accounts

- **Passwords stay out of the chat.** Each box keeps its own, tied to its site. The agent asks for one by name,
  the box types it, and the agent never sees it.
- **Your own connection.** It runs on your machine or server, and the boxes go out through that machine's
  network, not a cloud browser service's.
- **Enter verification codes from your phone.** You get a link to the box's screen: you type the code, tap
  Done, and the agent carries on. The code never goes through the chat.
- **Delicate tasks, with your yes.** In `ask` mode the agent is told to wait for your yes before paying, sending
  or deleting. It is an instruction to the agent, not a lock.

## New in 0.3.0

- **Passwords per box:** stored in the box, tied to their site, filled by name, never shown to the agent.
- **Handoff link:** opens the box's screen on your phone, with the request on top and a Done button.
- **Per-box tokens:** give each agent a token that reaches only its boxes.
- **WebGL on the host GPU** (Linux; software elsewhere): sites that require WebGL, some banks among them, now load.
- **One Chrome profile per box:** its own bookmarks and one identity per box.
- **About 92 % fewer tokens** in our test of 27 calls ([numbers](docs/boxes.md#token-use)), and `?tools=browser|screen` to load only the tools you use.
- **Windows stay open** while you finish a step the agent handed you.

Everything is in the [CHANGELOG](CHANGELOG.md) and the [release notes](https://github.com/NicolasCarrasco/trumanbox/releases/tag/v0.3.0).
Most of this came from people who tried it and wrote in, and from using it every day. Keep it coming: issues and
emails are read.

## The idea

<p align="center"><img src="site/assets/truman-boxes.gif" alt="A robot works inside its own box, a person watches from outside, and someone peeks in from an even bigger box" width="560"></p>

Every agent lives in its own box: its own screen, its own logins, its own world. You watch from outside and
step in when it raises its hand. And who knows who is watching your box.

## Who it is for

TrumanBox is for agents that work all day, not for a single task. If you ask one agent to open a page once,
the browser that already comes with Claude's desktop app or with Codex is enough.

It earns its place when you run **several agents at the same time**, on accounts that must stay signed in and
apart from each other, without giving up your own screen.

What you get here that a built-in browser does not give you:

- **Separate accounts, side by side.** Work, personal and each client live in different boxes. An agent in one
  cannot reach the others.
- **Tabs with an owner.** Several agents share a box without seeing or closing each other's tabs.
- **A whole desktop, not a tab.** Real mouse and keyboard on a real screen, a downloads folder, and remote
  desktop (RDP) for you.
- **It does not live on your laptop.** Put it on a server and the boxes stay on, signed in, when you close the
  lid. You watch or step in from any browser, your phone included.
- **Any agent.** The same boxes serve Claude Code, Codex and any other MCP client.

**A concrete morning.** One agent downloads last month's invoices from a supplier portal in the work box.
Another checks a client's ad account in that client's box. A third answers customer messages in the messages
box. All three run at once, on a machine that stays on. You keep working in your own browser, and when the
supplier portal asks for a code, you open the link on your phone and type it.

## What you get

- **A real computer per agent.** Each box has its own screen, browser profile, downloads folder and Linux user.
  Many boxes live in one container.
- **Logins that stay.** Sign in to a site once inside a box, the way you would on a new laptop. The session is
  saved on your disk and is still there next week.
- **Two ways to drive.** Fast page-level control with the Playwright tools (`browser_*`), or a real mouse and
  keyboard on the screen (`screen_*`) for everything the page structure cannot reach.
- **Many agents per box, without collisions.** Each agent session works in its own windows and cannot see or
  touch another session's tabs. Popups belong to whoever opened them.
- **Always on, light when idle.** Boxes are supervised and revive themselves. A box nobody has used for
  30 minutes goes to sleep (about 434 MB down to about 20 MB) and wakes in about half a second on the next use.
- **Yours, and private.** One container on your own computer or server. Your logins and files stay there:
  TrumanBox itself sends nothing out (the panel only asks GitHub, from your browser and once a day, whether
  there is a new version; [it can be turned off](docs/updating.md#is-there-a-new-version)). Localhost only by
  default, no cloud account, no telemetry, and every line is open to read.

## One box per profile

A box is like a browser profile that never closes. If you already keep separate browser profiles (work,
personal, one for a client), you already know how to organise boxes: the same split, except each one lives on
its own always-on computer that your agents can use. Nothing is imported; you sign in once, inside the box.

In other words, a box is a persistent, signed-in Chromium profile for Claude Code, Codex or any MCP agent: the
same idea as a separate Chrome profile for your agent, but on a machine that stays on, isolated from your own
browser, and shareable by several agents at once. Importing an existing Chrome profile is not supported.

- **Your work profile.** Company mail, calendar, docs and the internal tools that have no API stay signed in.
  Agents triage the inbox, pull this month's invoices into the downloads folder and fill in the reports.
- **Your messaging and inbox, always open.** WhatsApp Web, your mail and your conversations stay open in a box,
  like on a second computer. Link WhatsApp Web once with the QR code, as you would any other device, and an
  agent can read, draft and reply: on *ask first* it is told to wait for your yes before sending; on *full*, to
  send on its own. WhatsApp treats the box as one more linked device, and its terms apply.
- **One profile per client or brand.** Ad accounts, a client's CMS, social dashboards: each identity in its own
  box, with several agents working in the same box at once, each in its own windows.

Also good for: a clean `qa` box with no logins for testing a staging site, back-office portals that have no API,
and several agents sharing one signed-in session.

**What the API can't do, the box does.** The agent pulls the numbers through the API, then opens the dashboard
in a box to check what a person actually sees, or to finish the step that only exists in the web interface.

## Quick start

Three ways in; pick one. The first two do the same thing, because the assistant runs the same installer.

**1. Ask your assistant.** Paste this into Claude Code (terminal or desktop app) or Codex CLI. About a minute
later it shows you an address and a password:

```text
Install TrumanBox on this machine by following https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/docs/install-with-your-agent.md step by step. Use the defaults and don't ask me questions unless something fails.
```

**2. One line in the terminal.**

```bash
curl -fsSL https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/install.sh | sh      # macOS, Linux
```

```powershell
irm https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/install.ps1 | iex           # Windows
```

The installer checks Docker (and asks once before installing it), starts the container on this machine only,
creates the boxes `work` and `personal`, connects Claude Code and Codex CLI if they are installed, and prints
the panel address and the admin password it generated (once: save it). Run it again to update; your data
stays. Options: `--yes`, `--port N`, `--remote tailscale`, `--bind <address>`, `--uninstall`. Read it first if you like: [`install.sh`](install.sh),
[`install.ps1`](install.ps1). On a VPS: [Run it on a server](docs/cloud.md).

**3. Docker by hand.** The reference, with Chromium's sandbox on where the host allows it (the profile file lets it run; see
[Security](#security-in-plain-words)):

```bash
curl -fsSLO https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/docker/seccomp.json
docker run -d --name trumanbox --restart unless-stopped --shm-size=1g --security-opt seccomp=seccomp.json -p 127.0.0.1:6900:6900 -p 127.0.0.1:3390-3399:3390-3399 -v trumanbox-data:/data ghcr.io/nicolascarrasco/trumanbox:latest
```

Optional: `-e TZ=America/New_York` (your time zone; the boxes say UTC without it) and, on Linux with a GPU,
`--device /dev/dri` (WebGL on the GPU instead of in software). The installer adds both by itself.

`docker exec trumanbox trumanbox status` should say `sandbox on` (a host that blocks user namespaces leaves it
off). Then open <http://trumanbox.localhost:6900>: a wizard asks for an admin password and your first boxes, and the
panel shows the command that connects your agent.

**Whichever way you chose**, three things are left:

1. Open <http://trumanbox.localhost:6900> and sign in. (`trumanbox.localhost` is this machine: browsers resolve
   every `*.localhost` name by themselves, and plain `localhost:6900` works too.)
2. Open each box once and sign in to its sites by hand, the way you would on a new laptop. The box stays
   signed in.
3. Start a new agent session so the TrumanBox tools load, and ask for something: *"List my boxes"*, or *"In the
   work box, open my inbox and list today's unread subjects."* Need another box? Just ask: *"create a box called
   shopping for my store accounts"*. No new MCP server, no restart.

What each flag does, the sandbox option and day-to-day commands: [docs/quickstart.md](docs/quickstart.md).

**Stay up to date.** When a release is out, the panel shows a new-version button (your browser asks GitHub at most
once a day; no telemetry; `"update_check": false` turns it off). On GitHub, **Watch → Custom → Releases** emails
you each release. Updating is running the installer again: boxes, logins and settings are kept, and your agent can
do it ([docs/updating.md](docs/updating.md)).

## Works with

TrumanBox is a standard MCP server over HTTP (Streamable HTTP) with a bearer token: one server, `trumanbox`,
that reaches every box and lets the agent list, create and manage them.

| Client | How |
|---|---|
| **Claude Code**, in the terminal and in the desktop app | The installer connects it. Tested end to end. An optional plugin adds a side panel |
| **Codex CLI** | The installer connects it (`~/.codex/config.toml`). Tested end to end |
| Any other MCP client | The generic JSON: [docs/connect-your-agent.md](docs/connect-your-agent.md#any-other-client). Not tested by the project yet |
| ChatGPT | Needs a public address: coming with a managed tunnel (see the [roadmap](#roadmap)) |

The panel shows these under **Connect your agent** with your token already filled in. Here `tb_...` stands
for the agent token (also printed by `docker exec trumanbox trumanbox token`). The server is named `trumanbox`,
so tools read `mcp__trumanbox__browser_navigate`.

<details open>
<summary><strong>Claude Code</strong></summary>

```bash
claude mcp add --transport http -s user trumanbox http://localhost:6900/mcp --header "Authorization: Bearer tb_..."
```

`-s user` makes TrumanBox available in every project.

Non-interactive runs (`claude -p`) cannot ask for permission, so allow its tools:
`--allowedTools "mcp__trumanbox"`.

Optional plugin, for a side panel with every box next to the conversation ([plugin/README.md](plugin/README.md)):

```bash
claude plugin marketplace add NicolasCarrasco/trumanbox
claude plugin install trumanbox@trumanbox
```
</details>

<details open>
<summary><strong>Codex CLI</strong></summary>

`~/.codex/config.toml`:

```toml
[mcp_servers.trumanbox]
url = "http://localhost:6900/mcp"
bearer_token_env_var = "TRUMANBOX_TOKEN"
```

The token stays out of the file. Put it in the shell that starts Codex, or in your shell profile:

```bash
export TRUMANBOX_TOKEN=tb_...
```

Codex asks before each tool call. `codex exec` cannot ask, so for unattended runs add
`default_tools_approval_mode = "approve"` to the same table.
</details>

<details>
<summary><strong>Any other client (JSON)</strong></summary>

```json
{"mcpServers": {"trumanbox": {"type": "http", "url": "http://localhost:6900/mcp", "headers": {"Authorization": "Bearer tb_..."}}}}
```
</details>

You do not have to teach your agent how to use a box: the server sends its own instructions to whichever client
connects. To pin house rules in a project anyway (which box is for what), there is a paste-ready block for
`AGENTS.md` or `CLAUDE.md` in [docs/agent-instructions.md](docs/agent-instructions.md).

## Three doors into one screen

Every box has one display. Agents and people reach that same display, each through their own door.

| Door | For | Address | Signs in with |
|---|---|---|---|
| **MCP** | Agents | `http://localhost:6900/mcp` (every tool takes a `box`) | The agent token |
| **Web viewer** | People | `http://localhost:6900/viewer/<box>` | The panel's admin password |
| **RDP** | People | `localhost:3390` for the first box, `3391` for the second… | Username: the box name. Password: the box's own |

Nothing restarts when you walk in. You see the agent's windows exactly as they are. Entering by the web viewer
or by RDP takes the screen for you, for as long as you stay; meanwhile every agent session keeps working in its
own windows with the `browser_*` tools, which go through DevTools and do not need the screen. When the last
person leaves, the screen goes back to the agents.

**RDP in 20 seconds.** The address and password of each box are in the panel, under **Connect**.

- **Windows:** press <kbd>Win</kbd>+<kbd>R</kbd>, run `mstsc /v:localhost:3390`, enter the box name and its password.
- **macOS:** install Microsoft's free **Windows App**, choose **Add PC**, set the PC name to `localhost:3390`,
  and connect with the box name and its password.
- **Linux:** Remmina, or `xfreerdp /v:localhost:3390 /u:work /p:<password> /cert:tofu`.

The first connection asks you to accept a certificate: it is self-signed, generated on your machine the first time
TrumanBox starts. RDP is tested with FreeRDP on Linux; the `mstsc` and Windows App steps are the standard ones
for those clients, and tested guides for them are coming soon. More in [docs/rdp.md](docs/rdp.md).

## What agents can do

The `trumanbox` server gives an agent the full [Playwright MCP](https://github.com/microsoft/playwright-mcp) tool
set in every box, filtered so a session only sees its own tabs, plus tools of its own. Each per-box tool takes a
`box` argument.

**52 tools in all**: 31 `browser_*` (Playwright), 5 `screen_*` and 16 to find, manage and use boxes (`boxes_list`,
`box_*`). Their definitions cost about 13,000 tokens of context: about 7,800 for `browser_*`, 1,200 for
`screen_*` and 4,000 for the box tools. To load fewer, add `?tools=browser` or `?tools=screen` to the server's
address (`http://localhost:6900/mcp?tools=browser`); the box tools always come. To let Claude Code run only the
page tools without asking: `--allowedTools "mcp__trumanbox__browser_*"`. More in
[docs/connect-your-agent.md](docs/connect-your-agent.md#load-fewer-tools).

| Tools | What they do |
|---|---|
| `browser_navigate`, `browser_snapshot`, `browser_click`, `browser_type`, `browser_fill_form`, `browser_tabs`, `browser_take_screenshot`, `browser_file_upload`, `browser_pdf_save`, … | Page-level control through Playwright: read the page's structure, click and type by reference, handle tabs, dialogs, uploads, console and network |
| `screen_capture`, `screen_click`, `screen_type`, `screen_key`, `screen_scroll` | A real mouse and keyboard on the box's screen. Reaches browser dialogs, file pickers, canvases, and keeps working when the DevTools connection does not. Two agents on one box take turns automatically |
| `boxes_list` | Every box: name, purpose, autonomy, state (running, asleep, stopped), memory, who is using it, viewer link, RDP address. Never wakes a box |
| `box_create`, `box_update`, `box_sleep`, `box_wake` | Create a box and use it in the same session, change its purpose, sites or settings, stop or start its browser. There is no tool to delete a box or read a password: that stays in the panel |
| `box_info` | The box's name, purpose and autonomy setting, the [settings](docs/settings.md) agents may read, where downloads and output go, the viewer link, the RDP address, who else is using it |
| `box_secrets`, `box_fill_secret` | [Box secrets](docs/secrets.md): the names of the values you stored for a box, and filling one into a field by name. The agent never sees the value: every tool result is scrubbed of it, and your viewer shows each fill as a sensitive action |
| `box_request_secret` | Ask you for a secret the box does not have: returns a link to the panel's form, filled in, where you type the value. Passwords never go through the chat |
| `box_view` | Hand over to a person: brings the agent's window to the front, holds the screen and returns the viewer link and RDP address. With `ask` (`approve`, `code`, `takeover`) it also returns a page made for your phone |
| `box_handoff_status` | Read your answer to a `box_view` request: pending, approved, denied, done or expired. Never a code |
| `box_focus`, `box_exclusive` | Hold or give back the screen; in rare cases, lock the box for one session |
| `box_revive` | Check the screen and the browser and restart only what is down, keeping the profile |
| `box_release` | Close this session's windows when the work is done, in one box or in all of them |

After a crash, only read-only or idempotent calls are retried. A click is never repeated blindly.

## How it works

One container. Inside, every box is a Linux user with a screen.

```
            you                                     your agents
   browser tab    RDP client                     any MCP client
        │             │                                │
  :6900 /viewer   :3390, :3391…                  :6900 /mcp      
────────┼─────────────┼────────────────────────────────┼──────────  127.0.0.1 only
        │             │                                │
        │           xrdp                 one Playwright MCP per session
        │             │                                │
        │             │                      DevTools filter: a session
        │             │                      only sees its own tabs
        ▼             ▼                                ▼
   ┌─────────── box "work" (its own Linux user) ───────────┐
   │   screen (Xvnc)  ◄────────  Chromium + saved profile  │
   └───────────────────────────────────────────────────────┘
   box "qa", box "ads" …                  everything on the /data volume
```

No magic and nothing proprietary: Chromium, a virtual display, the Playwright MCP server behind a filter, and
xrdp. A small Python daemon serves the panel, the viewer and MCP on one port and keeps the boxes alive.
The full contract is in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md); the MCP details are in
[docs/MCP.md](docs/MCP.md).

## Requirements

| | |
|---|---|
| **Memory** | Rule of thumb: 2 GB for the first box, plus 1 GB for each extra box |
| **CPU** | 2 vCPU are enough for three or four boxes |
| **Docker** | Any recent Docker Engine. The commands above already set `--shm-size=1g` |
| **Boxes** | Up to 10 per container |

Measured on the system TrumanBox grew out of: an idle box uses 110–360 MB of memory; one with several sessions
and heavy tabs uses 1–2 GB. A sleeping box keeps only its screen: in one measurement, a box with three tabs went
from about 434 MB awake to about 20 MB asleep, and woke in about half a second.

### Where it runs

**Tested on Linux (amd64) and on Windows 11 with Docker Desktop.** macOS and arm64: published, not tested yet.

| Where | How | Status |
|---|---|---|
| Linux amd64 (laptop, server, VPS) | Docker Engine | Tested. RDP tested with FreeRDP |
| macOS | Docker Desktop; RDP with Windows App | Not tested yet. The image runs on Apple Silicon (arm64, row below) and the installer supports macOS: please report how it goes |
| Windows 11 | Docker Desktop with WSL2 | Tested: install, panel, viewer and agents. RDP with `mstsc`: coming soon |
| Linux arm64, Apple Silicon | Docker Engine or Docker Desktop | arm64 image published since 0.2.0; not tested yet on a real machine: please report how it goes |
| From another device | Tailscale (`--remote tailscale`), your LAN or WireGuard (`--bind`), an SSH tunnel, or an HTTPS tunnel with an identity check, for the panel only | [docs/remote-access.md](docs/remote-access.md) |
| A VPS | Docker, Tailscale and the installer, step by step | [docs/cloud.md](docs/cloud.md) |

If you try one of the untested rows, tell us how it went: that report is worth a lot right now.

## Security in plain words

- **Cookies are credentials.** A box's profile folder is as sensitive as every password signed in there. Anyone
  who copies it is logged in, with no password and no second factor.
- **Localhost only by default.** Every published port binds to `127.0.0.1`. From another machine, use
  Tailscale, an SSH tunnel, or a reverse proxy with TLS. Do not publish the ports to the internet.
  See [docs/remote-access.md](docs/remote-access.md).
- **A token is required.** Agents authenticate with a bearer token; the panel and the viewer with the admin
  password. There is no anonymous mode.
- **One identity per box.** Every session in a box acts as the same person. Separate identities get separate
  boxes; each box runs as its own Linux user and one box cannot read another's profile.
- **An agent in a box can do whatever that account can do.** Each box has an autonomy setting: *ask first* (the
  default) tells the agent to check with you before it sends, pays, publishes or deletes; *full* tells it to
  carry on and report. It is an instruction the agent reads, not a lock TrumanBox enforces. The firm control is
  which accounts you sign in to in which box.
- **The RDP password is 8 characters.** That is the limit of the VNC protocol underneath. It is random, and it is
  one more reason to keep RDP off public networks.
- **Cookies are not encrypted at rest.** Inside the container Chromium has no system keychain, so the profile is
  protected by file permissions only. Use an encrypted disk on laptops and VPSs.
- **Chromium's sandbox depends on how you start the container.** With a `docker run` that leaves out `--security-opt`, Docker's default
  seccomp profile blocks the user namespaces the sandbox needs, so Chromium runs without it, and TrumanBox hides
  the warning bar Chromium would show. What then stands between a hostile page and a box's profile is Chromium's
  renderer, the box's unprivileged Linux user and the container. With the recommended command, or Compose, the
  shipped [`docker/seccomp.json`](docker/seccomp.json) lets the sandbox run: keep it whenever a box holds real
  sign-ins. `trumanbox status` says which:
  `sandbox on` or `sandbox off`.
- **No stealth, no captcha solver.** The browser is an unmodified Chromium and TrumanBox does not hide
  automation. When a captcha stops the agent, a person takes the screen.

What an agent in a box can and cannot do, which accounts to put where, and prompt injection from mail and web
pages: [docs/security.md](docs/security.md).

Found a vulnerability? Please report it privately: [SECURITY.md](SECURITY.md).

## Comparison

None of the individual ideas here is new: shared profiles, live views and human takeover all exist elsewhere.
TrumanBox puts them in one self-hosted container and adds RDP into the agent's own screen.

| | TrumanBox | Cloud browsers | Playwright MCP on its own | Your own Chrome + an extension |
|---|---|---|---|---|
| Self-hosted | Yes, one container | Mostly no; a few publish an open-source core | Yes | Yes, it is your daily browser |
| Logins that persist | Yes, profile on your disk | Yes, stored with the vendor | Yes, with a user data dir | Yes, your real sessions |
| Several isolated agents on one profile | Yes, each in its own windows | Varies by vendor | No, clients sharing a profile collide | Partly, in the browser you are using too |
| Human takeover | Viewer or RDP | Live-view links; they do this well | Only if the window is in front of you | You are already there |
| RDP into the same screen | Yes | No | No | Not applicable |
| Price | Free; you pay for the machine | Metered, usually with a free tier | Free | Free or bundled |
| Pick it when | You run agents daily against accounts you own, on your hardware | You need hundreds of browsers on demand and no server to look after | One agent, one browser, your machine (TrumanBox uses it under the hood) | You want help in the browser you already have open |

These are categories, not products: individual tools differ and change fast. If a cell is out of date, open an
issue.

## FAQ

**Is this a browser in the cloud?**
No. It runs on your machine or your server, and TrumanBox itself contacts nobody: no account to create, no
telemetry. Only the panel, from your browser, asks GitHub once a day whether there is a new version (you can
turn that off). What an agent reads in a box goes to that agent's model, like anything else it reads.

**Chromium or Chrome?**
Chromium by default: Debian's `chromium` package, an ordinary build. Google Chrome is optional (add it to the
image and set `TRUMANBOX_BROWSER=chrome`). You sign in to sites, not to the browser.

**How do I log in to my accounts inside a box?**
Open the box in the viewer or over RDP and sign in by hand, once. The session is saved in the box's profile.
See [docs/logging-in.md](docs/logging-in.md).

**Can two agents use the same box at once?**
Yes. Each session gets its own windows and sees only its own tabs. They share the box's logins, so they act as
the same person. Use different boxes for different identities.

**What happens to a box nobody is using?**
After 30 minutes it goes to sleep: its browser exits and its memory is freed, logins stay on disk. The next
agent call, viewer visit or RDP connection wakes it in about half a second. Its tabs come back reloaded, so a
half-filled form is not kept. The limit is a setting, per box or for the whole installation.

**What happens when a site asks for a password, a 2FA code or a captcha?**
When the agent is stuck, or needs something only you have, it calls `box_view`, gives you the viewer link and
waits. You do that step by hand and the agent continues from the same page.

**Does it get around bot detection?**
No. It is an unmodified Chromium with your normal session, and each site's terms apply to you.

**Can I reach it from my phone or another computer?**
Yes, through a private network such as Tailscale (the installer sets it up with `--remote tailscale`), an SSH
tunnel, or a TLS reverse proxy. Never by opening the ports. See [docs/remote-access.md](docs/remote-access.md).

**It was stopped after the server rebooted.**
On Linux, when it is published on a Tailscale or WireGuard address, Docker can start before that address
exists. Run the installer again with `--remote tailscale` or `--bind <address>`, which handle it: see
[the FAQ](docs/faq.md#trumanbox-was-stopped-after-the-server-rebooted-why).

**Where is my data, and how do I back it up?**
In the `trumanbox-data` Docker volume: configuration, secrets and every box's profile. Backing up that volume
backs up everything. See [docs/boxes.md](docs/boxes.md#back-up-and-restore).

More in [docs/faq.md](docs/faq.md).

## Roadmap

- **A full desktop per box.** Files, a terminal, any app, not only the browser.
- **Per-user RDP accounts.** A real user and password per box instead of the 8-character one.
- **A managed tunnel** for remote access, and with it ChatGPT and other cloud-side clients.
- **Box templates.** Start a box from a known setup.
- **Memory per box.** Notes a box keeps about its own accounts and habits, for whichever agent uses it next.

## Standing on open source

Nothing inside a box is exotic. TrumanBox wires well-known open-source projects together:

| Project | What it does here |
|---|---|
| [Chromium](https://www.chromium.org/) | The browser in every box, unmodified (Debian's `chromium` package) |
| [Playwright](https://playwright.dev/) and [Playwright MCP](https://github.com/microsoft/playwright-mcp), by Microsoft | The `browser_*` tools agents call; one Playwright MCP process per agent session, driving Chromium over DevTools |
| [noVNC](https://novnc.com/) | The web viewer: a box's screen in a browser tab |
| [TigerVNC](https://tigervnc.org/) | The screen itself: one virtual display (Xvnc) per box |
| [xrdp](https://www.xrdp.org/) | The RDP door into that same screen |
| [Docker](https://www.docker.com/) | One container and one volume hold everything |

What TrumanBox adds on top: the boxes, isolation between agent sessions, screen focus and handoff to a person,
self-healing, sleep, the panel and the Claude Code plugin. Licences are listed in [NOTICE](NOTICE).

## Contributing

Bug reports with a failing case are gold. So are reports from the untested platforms (arm64, macOS,
`mstsc`, Windows App) and working setups for MCP clients beyond Claude Code and Codex CLI. Start with
[CONTRIBUTING.md](CONTRIBUTING.md); the architecture file is the contract between the parts.

## Feedback

The panel's top bar has a **Star** button and a **Feedback** menu with the same links. They only open GitHub
in a new tab: TrumanBox sends nothing anywhere.

- **Something broke:** [open an issue](https://github.com/NicolasCarrasco/trumanbox/issues/new?template=bug_report.yml).
- **An idea:** [Ideas](https://github.com/NicolasCarrasco/trumanbox/discussions/new?category=ideas) in Discussions.
- **How it went:** [Show and tell](https://github.com/NicolasCarrasco/trumanbox/discussions/new?category=show-and-tell). What you set it up for,
  what worked, what didn't. It shapes what comes next.
- **A star** on [the repo](https://github.com/NicolasCarrasco/trumanbox) helps others find it. **Watch → Custom → Releases** tells you when a new
  version is out, and nothing else.

## License

[Apache-2.0](LICENSE). Chromium and Chrome are trademarks of Google LLC; Windows is a trademark of the Microsoft
group of companies. All trademarks and logos belong to their respective owners. TrumanBox is an independent
open-source project, not affiliated with or endorsed by them.

---

Created by [Nicolás Carrasco](https://nicocarrasco.dev), from the daily work of running a team of agents that
each needed a computer of their own.
