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

TrumanBox never calls out, so it does not check by itself. `trumanbox status`, `/api/health` and the agent's
`boxes_list` say which version is running. In the panel, **Check for updates** (at the bottom) asks GitHub for
the latest release from your browser, only when you click it.

## Pin a version

The installer uses `:latest`. To stay on one version, name it:

```bash
TRUMANBOX_IMAGE=ghcr.io/nicolascarrasco/trumanbox:0.2.0 sh install.sh
```

(PowerShell: `$env:TRUMANBOX_IMAGE = "ghcr.io/nicolascarrasco/trumanbox:0.2.0"` before the line.)

## Go back to the previous version

Run the installer with the previous tag, as above. If the newer version had changed the format of the data,
it left the old configuration next to the new one, as `config.toml.bak-<number>` in the volume: an older
TrumanBox refuses to start on data written by a newer one and says so in `docker logs trumanbox`. Stop the
container, put that file back as `config.toml`, and start the older version.

## How versions are numbered

[Semantic versioning](https://semver.org/). Before 1.0, a change that breaks something comes only in a minor
version (0.1 to 0.2), never in a patch (0.1.0 to 0.1.1), and is always written in the
[changelog](../CHANGELOG.md). Images are published as `:<version>`, `:<major>.<minor>` and `:latest`.
