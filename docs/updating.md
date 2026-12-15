# Updating

Updating is running the installer again. It downloads the newer image and makes the container again. Your
boxes, their logins and downloads, the admin password, the agent token and every setting live in the Docker
volume (`trumanbox-data`), and the volume is kept.

Boxes restart during an update (their open pages come back), so do it when no agent is in the middle of a task.

## Three ways

**Ask your agent.** Paste:

```text
Update TrumanBox on this machine following https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/docs/install-with-your-agent.md#updating
```

**One line in a terminal.** macOS and Linux:

```bash
curl -fsSL https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/install.sh | sh
```

Windows (PowerShell):

```powershell
irm https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/install.ps1 | iex
```

At the end it prints `Updated: <old> -> <new>`. No such line means you already had the newest version.

**Docker by hand.** Pull, remove the container (not the volume) and run it again with the same command you
installed it with ([quick start](quickstart.md)):

```bash
docker pull ghcr.io/nicolascarrasco/trumanbox
docker rm -f trumanbox
docker run -d --name trumanbox ...   # the same flags as before, with -v trumanbox-data:/data
```

Start a new session of your agent afterwards if the tools changed.

## Is there a new version?

The panel tells you. At most once a day, when you open it, your browser asks GitHub for the latest release;
if it is newer than yours, a small **v0.X.Y available** button appears in the top bar, with what's new and the
command to update. **Remind me later** hides that version for 7 days. GitHub sees your IP address and nothing
else (no cookies, no referrer, nothing about your boxes), and the TrumanBox server itself makes no request.

To turn it off, set `"update_check": false` in [settings](settings.md) (or `TRUMANBOX_UPDATE_CHECK=0` on the
container). **Check for updates** at the bottom of the panel still asks GitHub, only when you click it.
`trumanbox status`, `/api/health` and the agent's `boxes_list` say which version is running.

### How you hear about new versions

- **The panel**: the **v0.X.Y available** button above, or **Check for updates** at the bottom.
- **Your agent**: when the panel has seen a newer release, it tells the TrumanBox server, and each agent
  session mentions it once (in its first `boxes_list` or `box_info`, which also carries an `update` field). The
  agent tells you and leaves the update to you: it never runs the installer on its own, because boxes restart.
  With `update_check` off, the panel reports nothing and agents say nothing.
- **Email from GitHub**: on the [repository](https://github.com/NicolasCarrasco/trumanbox), **Watch** →
  **Custom** → **Releases**.
- **A feed reader**: <https://github.com/NicolasCarrasco/trumanbox/releases.atom>.

## Pin a version

The installer uses `:latest`. To stay on one version, name it:

```bash
TRUMANBOX_IMAGE=ghcr.io/nicolascarrasco/trumanbox:0.3.0 sh install.sh
```

(PowerShell: `$env:TRUMANBOX_IMAGE = "ghcr.io/nicolascarrasco/trumanbox:0.3.0"` before the line.)

## Go back to the previous version

Run the installer with the previous tag, as above. If the newer version had changed the format of the data,
it left the old configuration next to the new one, as `config.toml.bak-<number>` in the volume: an older
TrumanBox refuses to start on data written by a newer one and says so in `docker logs trumanbox`. Stop the
container, put that file back as `config.toml`, and start the older version.

## How versions are numbered

[Semantic versioning](https://semver.org/). Before 1.0, a change that breaks something comes only in a minor
version (0.1 to 0.2), never in a patch (0.1.0 to 0.1.1), and is always written in the
[changelog](../CHANGELOG.md). Images are published as `:<version>`, `:<major>.<minor>` and `:latest`.
