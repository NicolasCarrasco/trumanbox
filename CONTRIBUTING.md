# Contributing to TrumanBox

Thanks for looking under the lid. TrumanBox is maintained by one person, so the most useful contributions are the
ones that are easy to verify: a bug report with a failing case, a fix with a test, a tested setup for a client
or platform the maintainer does not use every day.

By taking part you agree to the [Code of Conduct](CODE_OF_CONDUCT.md).

## Ways to help

- **Report a bug.** Use the bug template; the environment fields matter (architecture, Docker version, client).
- **Report a platform.** TrumanBox is tested on Linux amd64 and on Windows 11 with Docker Desktop. macOS and arm64
  are next. "It works on X" with the output of `trumanbox status` is a welcome issue.
- **Test an MCP client.** Claude Code and Codex CLI are tested end to end. If you connect another client, send
  the exact configuration that worked to [docs/connect-your-agent.md](docs/connect-your-agent.md).
- **Fix or improve something.** For anything larger than a small fix, open an issue first so we agree on the
  shape before you spend the time.
- **Security problems** go to [SECURITY.md](SECURITY.md), not to public issues.

## Repository layout

```
trumanbox/            the Python package
  config.py          boxes and settings (shared by every part)
  secrets.py         passwords, tokens, panel sessions
  runtime.py         start, stop and revive a box; screenshots; screen input
  daemon.py          trumanboxd: the aiohttp app and the supervisor
  api.py             /api/*, the viewer page and its websocket, static files
  cli.py             the `trumanbox` command
  mcp/               the MCP gateway: HTTP transport, sessions, DevTools filter, windows, tools
  web/               the panel: static files, no build step
docker/              Dockerfile, entrypoint, compose.yaml
plugin/              the Claude Code plugin (skills, side panel, helper script)
site/                the landing page (static)
tests/               pytest suites
docs/                user docs, ARCHITECTURE.md and MCP.md
```

[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) is the contract between these parts. **If you change an interface,
change that file in the same commit.** [docs/MCP.md](docs/MCP.md) records how the gateway speaks the protocol.

## Development setup

You need Python 3.11 or later, Node 22, and Docker for anything that touches real boxes.

```bash
git clone https://github.com/NicolasCarrasco/trumanbox
cd trumanbox
python3 -m venv .venv
.venv/bin/pip install -e ".[test]"
npm ci                                   # @playwright/mcp, pinned in package.json
```

### Tests that need no browser and no Docker

These run in CI on every push and pull request. A few tests in `test_cdp_filter.py` do start a browser when
the machine has one, with the tools listed in the next section; otherwise they are skipped:

```bash
.venv/bin/python -m pytest tests/test_api.py tests/test_runtime.py tests/test_windows.py \
  tests/test_mcp_http.py tests/test_cdp_filter.py tests/test_idle.py
```

### Tests with a real browser

They start their own Chrome or Chromium on Xvfb and need `Xvfb`, `xdotool`, `xwd` and `xwininfo` on the
machine. They are skipped when a browser or one of those tools is missing.

```bash
.venv/bin/python -m pytest tests/test_mcp_browser.py
```

The display, DevTools port and HTTP port they use are at the top of `tests/mcp_support.py`.

### Tests against a running container

Build the image, start a container on spare ports, run the setup wizard, then point the live tests at it:

```bash
docker build -f docker/Dockerfile -t trumanbox:dev .
docker build -f docker/Dockerfile --target test -t trumanbox:dev-test .    # adds an RDP client
docker run -d --name trumanbox-dev --shm-size=1g --stop-timeout 30 \
  -p 127.0.0.1:16900:6900 -p 127.0.0.1:13390-13399:3390-3399 \
  -e TRUMANBOX_PUBLIC_PORT=16900 -e TRUMANBOX_PUBLIC_RDP_BASE=13389 \
  -v trumanbox-dev-data:/data trumanbox:dev

TRUMANBOX_LIVE_URL=http://127.0.0.1:16900 TRUMANBOX_LIVE_CONTAINER=trumanbox-dev \
TRUMANBOX_LIVE_RDP_IMAGE=trumanbox:dev-test .venv/bin/python -m pytest tests/test_runtime_live.py
```

Use a throwaway volume for this, never the one that holds your real logins.

### The Claude Code plugin

```bash
claude plugin validate ./plugin          # manifest, skills, hooks module
claude plugin test ./plugin              # unit and pane tests, no network
claude --plugin-dir ./plugin             # load it for one session
```

More in [plugin/README.md](plugin/README.md).

### The panel and the landing page

Both are static files with no build step. Edit `trumanbox/web/` and reload; edit `site/` and open
`site/index.html`. User-facing strings of the panel live in `trumanbox/web/i18n.js`: add every key to both `en`
and `es`.

## What a good change looks like

- **Small and single-purpose.** One fix or one feature per pull request.
- **Tested.** The isolation rules in ARCHITECTURE.md ("MCP tools") are promises; a change near them needs a
  test that would fail without it.
- **No new dependencies without a reason.** The daemon has one Python dependency (`aiohttp`) and the panel has
  no build step. That is a feature.
- **English identifiers, tool names and CLI output.** Panel strings go through `i18n.js`.
- **Docs in the same pull request** when behaviour changes. English and Spanish pages are twins
  (`docs/` and `docs/es/`); if you only write one language, say so and we will fill in the other.
- **Nothing personal in the repository:** no real tokens, hostnames, IP addresses or account names in code,
  tests, fixtures or screenshots.

## Out of scope

Please do not send these; they will be declined:

- Stealth or anti-detection patches, fingerprint spoofing, captcha solvers.
- Changes that make TrumanBox listen on public interfaces by default, or that add an unauthenticated mode.
- Telemetry, analytics or update checks.

## Sign your commits (DCO)

TrumanBox uses the [Developer Certificate of Origin](https://developercertificate.org/) instead of a contributor
agreement. It is a statement that you wrote the change, or otherwise have the right to submit it under the
project's license. Add it to every commit with `-s`:

```bash
git commit -s -m "Fix focus expiry when the viewer reconnects"
```

That appends a line with your name and email:

```
Signed-off-by: Your Name <you@example.com>
```

Forgot? `git commit --amend -s` for the last commit, or `git rebase --signoff main` for a branch.

## Pull requests

1. Fork, branch from `main`.
2. Make the change, with tests and docs.
3. Run the browser-free tests (and the others, if your change touches what they cover).
4. Open the pull request and fill in the template. Say what you tested and on what.

Contributions are licensed under [Apache-2.0](LICENSE), like the rest of the project.
