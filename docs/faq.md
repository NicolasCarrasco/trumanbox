# FAQ

## What is a box, exactly?

A Linux user, a virtual screen and one Chromium with its own profile, inside the TrumanBox container. From the
outside it behaves like a small computer: it has a screen you can look at, a keyboard and mouse, a browser that
stays signed in, and a downloads folder.

## Is there one container per agent?

No. One container holds many boxes. Each box is its own Linux user with its own screen, browser and profile, so
agents in different boxes do not see each other. It is much lighter than a container per agent, and any number
of agents can use the same boxes.

## Doesn't Claude's desktop app or Codex already do this?

For one task at a time, yes, and if that covers you, you do not need TrumanBox. It is for the case they do not
cover: several agents working at the same time, each in its own isolated computer with its own set of
accounts, on a machine that stays on, without taking your screen or your mouse. The same boxes serve Claude
Code, Codex or any other MCP client.

What you get here that a built-in browser does not give you:

- **Separate accounts, side by side.** Work, personal and each client live in different boxes. An agent in one
  cannot reach the others.
- **Tabs with an owner.** Several agents share a box without seeing or closing each other's tabs.
- **A whole desktop, not a tab.** Real mouse and keyboard on a real screen, a downloads folder, and remote
  desktop (RDP) for you.
- **It does not live on your laptop.** Put it on a server and the boxes stay on, signed in, when you close the
  lid. You watch or step in from any browser, your phone included.
- **Any agent.** The same boxes serve Claude Code, Codex and any other MCP client.

A concrete case: one agent pulls invoices from a supplier portal in the work box, another checks a client's ad
account in that client's box, a third answers messages in a third box. All at once, while you use your own
browser. When a site asks for a code, you type it from your phone and the agent carries on.

## Is anything sent to a cloud?

No. TrumanBox runs on your machine or your server, and TrumanBox itself contacts nobody: no account, no
telemetry. The only traffic is what the browsers in your boxes do, plus your agents talking to their model
provider as they always do, plus the panel asking GitHub from your browser, once a day, whether there is a new
version ([it can be turned off](updating.md#is-there-a-new-version)). Screenshots and page contents an agent reads go to that agent's model, like anything else it reads.

## Which agents work with it?

Claude Code, in the terminal and in the desktop app, and Codex CLI: both are tested end to end, and the
installer connects them. TrumanBox speaks standard MCP over HTTP with a bearer token, so any other client that
supports a remote MCP server can use the generic JSON in
[Connect your agent](connect-your-agent.md#any-other-client); the project does not test those yet. ChatGPT
needs a public address and comes with the managed tunnel on the roadmap.

## Can my agent use a Chrome profile that stays signed in? Can I import mine?

A box is that: a persistent Chromium profile, with its own cookies and saved logins, that Claude Code, Codex or
any MCP client can use, and that several agents can share at once. You fill it by signing in by hand, once, in
the web viewer or over RDP ([logging in](logging-in.md)). Importing an existing Chrome profile is not supported:
nothing from your everyday browser reaches the box, so the agent only sees the accounts you put there.

## Chromium or Chrome? Does video with DRM work?

Chromium by default: Debian's `chromium` package, an ordinary build, updated when the image is rebuilt. It
comes without Widevine, so expect DRM-protected video not to play. Google Chrome is optional: add it to the
image and set `TRUMANBOX_BROWSER=chrome`.

## How many boxes can I run?

Up to 10 per container. Memory is the real limit: as a rule of thumb, count 2 GB for the first box and 1 GB
for each extra one. Measured on the system TrumanBox grew out of, an idle box uses 110–360 MB and one with heavy
tabs 1–2 GB.

## How does memory grow as I add agents?

You pay for the boxes that are awake, not for the ones that exist. Boxes start asleep and sleep again when
nobody uses them. Measured on one box with three tabs: about 434 MB awake, about 15 MB asleep, and about half a
second to wake until the browser answers. Several agents sharing one box share its browser, so they add tabs,
not browsers.

## What happens to a box nobody is using?

It goes to sleep after 30 minutes: its browser exits and the memory is freed, while logins stay on disk. In one
measurement a box with three tabs went from about 434 MB to about 15 MB. Any agent call, opening the viewer,
connecting over RDP or **Wake** brings it back in about half a second, with its tabs reloaded (a half-filled
form is not kept). Change the limit per box or for the whole installation: [Boxes](boxes.md#sleep).

## Can several agents share a box?

Yes. Each agent session works in its own windows and cannot see or touch another session's tabs; popups belong
to the session that opened them. They do share the box's logins, so they act as the same person. The real mouse
and keyboard are shared too, and agents take turns on them automatically.

## Should I use one box for everything?

No. One box per identity or role: work accounts, personal accounts, a clean one for testing, one per client.
It keeps agents from using the wrong account, and deleting a box removes exactly one identity.

## How do I wipe a box and start fresh?

Reset it. One step, a couple of seconds:

```bash
docker exec trumanbox trumanbox reset ads    # wipes logins, cookies, history and downloads; cannot be undone
```

In the panel: **Delete** on the box's card, then **Reset box** under "Or start over", and confirm. The box comes
back empty, with the same name, purpose, autonomy, RDP port and RDP password, asleep until its first use.
Agents working in it are disconnected. Agents cannot do this themselves: there is no MCP tool to reset or delete
a box. See [Boxes](boxes.md#reset-a-box).

## Do logins survive restarting the container?

Yes. Profiles live in the `trumanbox-data` volume, so `docker restart`, a reboot or an image update keep them.
When the container stops, Chromium is closed cleanly first, which is when it writes fresh cookies to disk. A box
that was awake comes back with the tabs a person left open.

## What does the agent do when it meets a login, a 2FA prompt or a captcha?

It works the page with the same tools as any other page. When it is stuck, or needs something only you have
(a password, a code on your phone), it hands over: `box_view` brings its window to the front and gives you the
viewer link and RDP address; you do that step and it continues in the same tab, with the same session. Nothing
restarts. TrumanBox has no captcha solver and no stealth patches.

## Can an agent do damage?

An agent in a box can do whatever the accounts signed in there can do. Each box has an autonomy setting: *ask
first* tells the agent to check with you before it sends, pays, publishes or deletes, and *full* tells it to
carry on. It is an instruction the agent reads, not a lock. The firm control is which accounts you put in which
box. More in [Using TrumanBox safely](security.md).

## If one agent is compromised, does it reach all my accounts?

With the main agent token, yes: that token reaches every box. So give each agent a **box token** that reaches
only the boxes its job needs (`docker exec trumanbox trumanbox token add shop`). An agent holding it does not
see the other boxes at all, over MCP or over the API, and cannot create new ones. If a malicious page steers it,
or the token leaks, the damage stays inside those boxes' accounts; revoke the token with
`trumanbox token revoke <id>` and [reset](#how-do-i-wipe-a-box-and-start-fresh) the box if you want a clean
start. The accounts you put in each box are still the firm limit. See
[One token per agent](security.md#one-token-per-agent).

## Will sites detect it as automation?

TrumanBox does not try to hide. It is an unmodified Chromium, on a regular screen, with your regular session,
driven through the DevTools protocol. Each site's terms apply to you whether you click or your agent does.

## Will sites block my agent?

Sometimes, and nothing guarantees they won't. What helps: a box is a real browser, with your own session and
your own IP address, and by default it browses at a person's pace ([Pace](boxes.md#pace)): a few seconds
between page loads, a moment before clicks, typing time. That is often the difference between a script that
gets a 403 and a box that reads the same page. When a site still pushes back (an "unusual traffic" page, a
captcha that keeps coming back, a 403 or 429), the agent is told to stop and ask you through the viewer link
instead of retrying. TrumanBox ships no anti-detection tricks and no captcha solvers.

## What does it do with robots.txt?

Nothing special. A box is a regular browser: it opens what the agent asks for, as it would if you typed the
address, and it does not read or apply robots.txt. Respecting each site's terms, and robots.txt if you use it to
crawl, is up to whoever runs it.

## Does it work on Ubuntu, on Windows or WSL, on a Mac, on a Raspberry Pi?

Linux amd64 with Docker Engine is the main path and is tested; Ubuntu is no different from any other
distribution here. Windows 11 with Docker Desktop, which runs on WSL2, is tested too: install, panel, viewer and
agents. RDP from Windows with `mstsc` is not tested yet. The image
for macOS and arm64 (Apple Silicon, ARM boards and servers) is published since 0.2.0 but not tested on a real
machine yet. If you try one, tell us how it goes.

## Can I run it without Docker?

The code does not require Docker: it is a Python daemon plus Xvnc, xrdp, Chromium and Node. On a Linux machine
you can run it natively, but that path is undocumented for now and the isolation between boxes depends on the
daemon running as root to create a user per box. Docker is the supported way.

## How do I update?

Pull the new image and recreate the container with the same `docker run` you installed with. The `trumanbox-data` volume keeps
boxes, logins and secrets. See [Quick start](quickstart.md#day-to-day).

## How do I move it to another machine?

Back up the volume, restore it there, start the container. See [Boxes](boxes.md#back-up-and-restore).

## Is it safe to put on a VPS?

Yes, if the ports stay on localhost and you reach them through an SSH tunnel or a private network, and the disk
is encrypted or you accept what a disk copy means. See [Remote access](remote-access.md).

## TrumanBox was stopped after the server rebooted. Why?

It happens on Linux when TrumanBox is published on a private network address (Tailscale, WireGuard) instead of
localhost. At boot Docker can start before that network has its address, cannot publish the ports on it, leaves
the container stopped and does not try again. `docker ps -a` shows it as `Exited`.

Run the installer again with the option for remote access, which handles it:

- On Tailscale, `--remote tailscale`: TrumanBox stays on `127.0.0.1` and Tailscale forwards its ports to it, so
  there is no boot order to get wrong.
- On WireGuard or another private network, `--bind <address>`: the installer offers the one system setting
  that lets Docker reserve an address that is not up yet (`net.ipv4.ip_nonlocal_bind = 1`).

Installations that keep the default `127.0.0.1` (the installer without options, an SSH tunnel, a reverse proxy)
are not affected. To recover now, and if the panel still does not answer after a restart, see
[Remote access](remote-access.md#if-trumanbox-stopped-after-a-reboot).

## Is Chromium's sandbox on?

It depends on how you start the container. With the plain `docker run`, no: Docker's default settings block it,
and TrumanBox hides the warning bar Chromium would show. With the recommended command or Compose, yes: the
shipped `docker/seccomp.json` profile lets it run. `docker exec trumanbox trumanbox status` prints which. See
[Troubleshooting](troubleshooting.md#chromium-sandbox-is-off).

## Why is the RDP password only 8 characters?

RDP into a box is a bridge to the box's VNC screen, and VNC authentication only uses 8 characters. The password
is random, and RDP listens on localhost only. Real per-user RDP accounts are on the roadmap.

## Is it free? What is the catch?

It is Apache-2.0 and there is no paid edition. One person maintains it, and contributions are welcome:
see [CONTRIBUTING.md](../CONTRIBUTING.md).

## Why the name?

Truman is the robot in the drawings. Each box is the small world it works in, and you can look in whenever you like.
