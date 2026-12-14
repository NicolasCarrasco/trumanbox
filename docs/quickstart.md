# Quick start

From nothing to an agent working in its own box. About five minutes, most of it Docker pulling the image.

You need 2 GB of free memory. Tested on Linux (amd64) and on Windows 11 with Docker Desktop. macOS and arm64
machines (Apple Silicon, ARM boards and servers): the image is published, not tested yet; please report how it
goes.

## Install: three ways

Pick one. The first two do the same thing, because the assistant runs the same installer as the one-liner.

### Ask your assistant

Paste this into Claude Code (terminal or desktop app) or Codex CLI:

```text
Install TrumanBox on this machine by following https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/docs/install-with-your-agent.md step by step. Use the defaults and don't ask me questions unless something fails.
```

### One line in the terminal

macOS and Linux:

```bash
curl -fsSL https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/install.sh | sh
```

Windows (PowerShell):

```powershell
irm https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/install.ps1 | iex
```

The installer checks Docker (and asks once before installing it if it is missing), starts the container with
its ports on this machine only, creates the boxes `work` and `personal`, connects Claude Code and Codex CLI if
they are installed, and prints the panel address, the admin password it generated (once: save it) and what to
do next. Run it again any time to update; your data stays.

Options: `--yes` (no question), `--port N` (panel port, default 6900), `--remote tailscale` or
`--bind <address>` (reach it from your other devices over a private network: see
[Remote access](remote-access.md#pick-a-way-in)) and `--uninstall` (add `--purge` to
also delete the data). They go after `sh -s --`, as in `... | sh -s -- --yes --port 7000`. In PowerShell set
`$env:TRUMANBOX_YES = 1` or `$env:TRUMANBOX_PORT` first, or save the file and run `.\install.ps1 -Yes`. Read the
scripts before you run them: [`install.sh`](../install.sh), [`install.ps1`](../install.ps1).

### Docker by hand

The reference, for people who want to see every flag:

```bash
curl -fsSLO https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/docker/seccomp.json
docker run -d --name trumanbox --restart unless-stopped --shm-size=1g --security-opt seccomp=seccomp.json -p 127.0.0.1:6900:6900 -p 127.0.0.1:3390-3399:3390-3399 -v trumanbox-data:/data ghcr.io/nicolascarrasco/trumanbox:latest
```

Then open <http://trumanbox.localhost:6900>: the first visit shows a wizard where you choose the admin password
and your first boxes.

| Flag | Why |
|---|---|
| `--restart unless-stopped` | TrumanBox comes back after a reboot |
| `--shm-size=1g` | Chromium keeps its shared memory there; the default is too small |
| `--security-opt seccomp=seccomp.json` | Lets Chromium's own sandbox run (the file is [`docker/seccomp.json`](../docker/seccomp.json), downloaded on the first line) |
| `-p 127.0.0.1:6900:6900` | The panel, the viewer and MCP, on this machine only |
| `-p 127.0.0.1:3390-3399:3390-3399` | RDP, one port per box, on this machine only |
| `-v trumanbox-data:/data` | Everything worth keeping: configuration, secrets, every box's profile |

Without `--security-opt`, Docker's default settings block Chromium's own sandbox and Chromium runs without it.
The installer and the Compose file ([Build from source](#build-from-source)) add it too. Keep it whenever a box
holds real sign-ins or agents open pages you do not trust. `docker exec trumanbox trumanbox status` prints `sandbox on` or
`sandbox off` on its first line.

## After installing

### 1. Sign in to the panel

Open <http://trumanbox.localhost:6900> and sign in with the admin password. (`trumanbox.localhost` is this
machine: browsers resolve every `*.localhost` name by themselves, and plain `localhost:6900` works too.) If the
installer generated the password, the panel offers once to replace it with one of your own; **Change
password** in the top bar does it later.

The **bay** is the panel's home: one card per box, with a live thumbnail of its screen, its status, the memory
it uses and the agent sessions connected to it. A new installation shows a three-step checklist at the top
that ticks itself as you go through the steps below.

### 2. Sign in to your accounts

Choose **Open viewer** on a box. You are looking at its screen: a Chromium window, ready to use. Go to the sites
this box is for and sign in, the same way you would on a new laptop. That is it; the box stays signed in.

More about this step, including RDP and what is saved: [Logging in to sites](logging-in.md).

### 3. Connect your agent

The installer already did this for Claude Code and Codex CLI: start a **new** agent session, because MCP tools
load when a session starts. Otherwise, **Connect your agent** in the bay shows one command with your token
filled in; paste it and start a new session. Details: [Connect your agent](connect-your-agent.md).

### 4. First task

Ask for something that needs a browser:

> Use the work box: open example.com and tell me the page title.

The agent calls `boxes_list`, navigates and reads the page. Open the viewer while it works and you will see its
window move. When it is done it may close its own windows (`box_release`); if it does not, its session expires
on its own and the windows close then. Either way the box stays signed in.

Then try something that needs a login:

> In the work box, open my inbox and list today's unread subjects.

Need another box? Ask for it ("create a box called shopping for my store accounts"): the agent creates it
and gives you the link to sign in there.

If the site asks for a password or a code only you have, the agent gives you the viewer link and waits. Sign
in, say "done", and it continues.

Leave a box alone for 30 minutes and it goes to sleep to free memory. The next request wakes it in about half a
second, still signed in. More in [Boxes](boxes.md#sleep).

## Day to day

```bash
docker exec trumanbox trumanbox status      # what is running
docker logs trumanbox                      # the daemon's log
docker stop trumanbox                      # stop everything (browsers close cleanly)
docker start trumanbox                     # and bring it back
```

To update, run the installer again. By hand: pull the new image and recreate the container. The volume keeps
your boxes and their logins:

```bash
docker pull ghcr.io/nicolascarrasco/trumanbox
docker stop trumanbox && docker rm trumanbox
# then the same docker run as before
```

## Build from source

```bash
git clone https://github.com/NicolasCarrasco/trumanbox
cd trumanbox
docker compose -f docker/compose.yaml up -d --build
```

The Compose file builds the image locally, names the container `trumanbox`, publishes the same ports on
`127.0.0.1` and applies `docker/seccomp.json`, so Chromium's sandbox is on.

## Next

- [Connect your agent](connect-your-agent.md): the snippets for Claude Code and Codex CLI, and what is coming.
- [Boxes](boxes.md): add, stop, delete, back up.
- [Remote access](remote-access.md): reach it from another machine, safely.
- [Run it on a server](cloud.md): a VPS reachable from your laptop and phone over Tailscale.
