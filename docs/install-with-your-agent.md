# Install TrumanBox (instructions for an AI coding agent)

This page is written for an AI coding agent (Claude Code, Codex CLI or similar) that can run commands on the
user's machine. A person pasted a prompt like this one:

> Install TrumanBox on this machine by following
> https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/docs/install-with-your-agent.md step by step.
> Use the defaults and don't ask me questions unless something fails.

TrumanBox gives AI agents their own browsers: one Docker container named `trumanbox`, where each **box** is a
real Chromium with its own screen and saved logins. The project's installer does the whole installation. Your
job is to run it and pass on what it prints. Do not repeat its steps by hand.

## Rules

- Use the defaults and ask nothing, with one exception: step 1.
- Never stop or remove anything that is not named `trumanbox`.
- The agent token is a secret: never print it, repeat it or write it anywhere.
- Talk to the user in the language they wrote to you in.

## Step 1. Is Docker there?

Run `docker version`. If it works, go on. If Docker is missing, the installer would install it (Docker
Desktop on Windows, Docker's official script on Linux, which needs `sudo`). That is a system-level install, so
ask the user one yes/no question first. If they say no, give them
<https://docs.docker.com/get-started/get-docker/> and stop.

## Step 2. Run the installer

Give the command ten minutes: the first run downloads the image (about 500 MB).

On macOS, tell the user first, in one line, that TrumanBox is not tested on macOS yet (the image runs on Apple
Silicon and Intel; reports are welcome at <https://github.com/NicolasCarrasco/trumanbox/issues>), and go on
unless they say no.

macOS and Linux:

```bash
curl -fsSL https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/install.sh -o /tmp/trumanbox-install.sh && sh /tmp/trumanbox-install.sh --yes
```

Windows (PowerShell):

```powershell
irm https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/install.ps1 -OutFile $env:TEMP\trumanbox-install.ps1; powershell -ExecutionPolicy Bypass -File $env:TEMP\trumanbox-install.ps1 -Yes
```

**On a server the user reaches from other devices** (they said so, or you are on a VPS over SSH): if
`tailscale status` works, add `--remote tailscale` to the command, so their laptop and phone reach it over
their tailnet. Never publish it on a public address. Without Tailscale, keep the default and point them to
<https://github.com/NicolasCarrasco/trumanbox/blob/main/docs/cloud.md>.

It checks Docker, starts the container (reachable from this machine only), creates the boxes `work` and
`personal`, generates the admin password and registers the MCP server `trumanbox` in Claude Code and Codex CLI
when they are installed. It is safe to run again: it updates the image and keeps the data.

## Step 3. Tell the user

Relay the installer's final block as it printed it:

- the panel address, `http://trumanbox.localhost:6900`;
- the admin password. It is shown this one time: ask them to save it now. The panel offers to replace it with
  one of their own at the first sign-in;
- the three next steps: open a box and sign in to their sites, start a **new** agent session (the TrumanBox
  tools load when a session starts), then ask for something, such as "List my boxes".

If the block says the agent was not connected, point them to **Connect your agent** in the panel.

## Step 4. Claude Code only: the plugin

It adds a side panel with every box. If you are Claude Code, run:

```bash
claude plugin marketplace add NicolasCarrasco/trumanbox
claude plugin install trumanbox@trumanbox
```

If either command fails, skip it and say so in one line. TrumanBox works without the plugin.

## Updating

The user pasted something like "Update TrumanBox on this machine following
https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/docs/install-with-your-agent.md#updating".

Updating is running the same installer again, with the command of step 2 for this machine (`--yes`, or `-Yes`
in PowerShell). It downloads the newer image and makes the container again; boxes, logins, passwords, the
agent token and every setting live in the Docker volume and are kept. Then:

- Do it when no agent is in the middle of a task in a box: the boxes restart (their open pages come back).
- Report the line the installer prints, `Updated: <old> -> <new>`. If there is no such line, TrumanBox was
  already on the newest version: say so.
- Remind the user to start a **new** agent session if the tools changed.

More, with pinning a version and going back: <https://github.com/NicolasCarrasco/trumanbox/blob/main/docs/updating.md>.

## If it fails

Show the installer's last lines and stop, unless the table has the fix.

| What it says | What to do |
|---|---|
| Docker is installed but not running, or does not answer | Start Docker (Docker Desktop, or `sudo systemctl start docker`), wait until `docker version` works, run the installer again |
| Windows asks for a reboot (WSL2 was missing) | Tell the user to reboot and paste the prompt again |
| Ports already in use | Run it again with another panel port: `--port 7000` (PowerShell: `-Port 7000`) |
| The image cannot be downloaded | Check the network and run it again. Nothing was changed |
| No password in the final block | TrumanBox was already set up: the password is the one chosen then. Nothing else to do |

To remove TrumanBox: the same installer with `--uninstall` (PowerShell `-Uninstall`). The data stays unless
`--purge` (`-Purge`) is added, which deletes every box and its logins: never add it unless the user asked.
