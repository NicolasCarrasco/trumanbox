# Run it on a server

TrumanBox on a small cloud server (a VPS): boxes that stay up when your laptop sleeps, reachable from your laptop
and your phone, and never from the internet. This page takes a fresh Ubuntu or Debian server to a working
install over Tailscale in about fifteen minutes. Other ways to reach it are in [Remote access](remote-access.md).

Status: the installer with `--remote tailscale` is tested on a Linux amd64 server (panel, viewer, RDP and MCP
from other devices on the tailnet). This exact path from a brand-new VPS, a full server reboot and arm64 servers
are **not tested yet**.

## What server

Any provider works. What you need: a public IPv4 address, **2 GB of RAM or more**, Ubuntu 24.04 or Debian 12,
and SSH access with a key. No inbound port has to be opened for TrumanBox.

**Memory** is what decides the size. Measured:

| | Memory |
|---|---|
| A sleeping box (its browser closed, screen kept) | about 20 MB |
| An active box, a few normal tabs | about 330-440 MB |
| An active box, several agent sessions and heavy tabs | 1-2 GB |

A box sleeps after 30 minutes without use and wakes in about half a second, so what counts is how many are
**active at the same time**. A safe start: about 1 GB of RAM for every two active boxes, plus about 1 GB for the
system, Docker and TrumanBox itself; count a box with heavy tabs as 1-2 GB on its own. So 2 GB for one or two
boxes working at once, 4 GB for four to six. On a 2 GB server, a swap file of 2 GB keeps a busy moment from
ending in the kernel closing a browser:

```bash
sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
```

**CPU.** 2 vCPU are enough for three or four boxes. 1 vCPU is not measured; expect pages to load slowly.

**Disk.** The image is about 500 MB to download and takes more once unpacked. Each box grows with its profile,
cache and downloads. 20 GB of disk is a comfortable start; `docker system df -v` shows what is used.

**Architecture.** The image is published for amd64 and arm64, so ARM servers pull the right one with the same
command. Tested on amd64; arm64 is not tested yet.

## Step by step

### 1. Prepare the server

Create the server with your SSH key, then sign in. Use a normal user with `sudo`, not `root`:

```bash
ssh you@203.0.113.10        # the server's public address, from the provider's dashboard
sudo apt update && sudo apt upgrade -y
sudo apt install -y unattended-upgrades    # security updates on their own
```

### 2. Docker

The TrumanBox installer installs Docker if it is missing (with Docker's official script, after asking once).
To do it yourself first:

```bash
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER    # then sign out and in again
```

### 3. Tailscale

Install it on the server and on each device you will use (laptop, phone: the apps are in the usual stores), all
signed in to the same account:

```bash
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up
```

`tailscale up` prints a link; open it to add the server to your tailnet. In the admin console, turn on MagicDNS
(on by default in new tailnets) and turn off key expiry for this server, or it drops off the tailnet after 180
days. `tailscale status` should now list your devices.

### 4. TrumanBox

```bash
curl -fsSL https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/install.sh | sh -s -- --remote tailscale --yes
```

The container listens on the server's `127.0.0.1` only, and Tailscale forwards ports 6900 and 3390-3399 to it
from the tailnet. The end of the output gives the panel address, with the server's MagicDNS name, and the admin
password. **Save the password now**: it is shown once.

### 5. Open the panel

From your laptop or phone, with Tailscale on:

```
https://box-server.tailnet-name.ts.net:6900
```

(Replace it with the address the installer printed.) Sign in, open a box, and sign in to your sites. It is
`https` when the tailnet has HTTPS Certificates on, and `http` otherwise; both are encrypted by Tailscale between
your devices (see [Remote access](remote-access.md#tailscale-recommended)).

### 6. Connect your agent

The installer connects an agent only when Claude Code or Codex runs on the server itself. Yours probably runs on
your laptop: in the panel, open **Connect your agent** and copy the command for your client. It already has
the server's address. For Claude Code it looks like:

```bash
claude mcp add --transport http -s user trumanbox https://box-server.tailnet-name.ts.net:6900/mcp --header "Authorization: Bearer tb_..."
```

For Codex and other MCP clients, the same URL and header: see [Connect your agent](connect-your-agent.md).
Start a new agent session and ask it "List my boxes". For an agent that should only use one box, make it its own
token: `docker exec trumanbox trumanbox token add <box>` on the server.

### 7. Firewall

Docker publishes TrumanBox on `127.0.0.1` only, and Tailscale needs no inbound port. So the only public door is
SSH. Close everything else:

```bash
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw allow OpenSSH
sudo ufw allow in on tailscale0
sudo ufw enable
```

If your provider has a cloud firewall too, allow only TCP 22 there.

**Or no public port at all**, with Tailscale SSH: `sudo tailscale set --ssh`, add an `ssh` rule for the server in
your tailnet policy if it has none, and check that `ssh you@box-server` works over the tailnet **from a new
terminal** before you run `sudo ufw delete allow OpenSSH`. Keep the provider's web console as the way back in.

Why not open 6900 "just for a moment": Docker writes its own firewall rules, and a port published on `0.0.0.0`
goes around `ufw` entirely. The panel controls browsers that are signed in to your accounts; it does not belong
on the internet. That is why the installer refuses to publish there.

## Updating

Run the same installer line again. It pulls the new image, makes the container again and keeps the volume, the
password, the token and the Tailscale forwards (`--remote tailscale` is remembered). Boxes restart, so do it
when no agent is in the middle of a task. More: [Updating](updating.md).

The server itself: `unattended-upgrades` takes care of security updates; reboot now and then for a new kernel
(`/var/run/reboot-required` exists when it wants one). Tailscale can update itself:
`sudo tailscale set --auto-update`. After a reboot, the panel should answer again within a minute; if it does
not, see [If TrumanBox stopped after a reboot](remote-access.md#if-trumanbox-stopped-after-a-reboot).

## Backups

Everything is in the Docker volume `trumanbox-data`: boxes, **their cookies and signed-in sessions**, the admin
password, the agent tokens and the secrets vault. A copy of it is a copy of your accounts, so **store backups
encrypted**, and never in a public bucket.

On the server, stop TrumanBox so the browsers write their cookies to disk, and write an encrypted archive:

```bash
docker stop trumanbox
docker run --rm -v trumanbox-data:/data:ro busybox tar czf - -C /data . \
  | gpg --symmetric --cipher-algo AES256 -o trumanbox-$(date +%F).tgz.gpg
docker start trumanbox
```

`gpg` asks for a passphrase; keep it somewhere other than the server. Copy the file off the server
(`scp you@box-server:trumanbox-*.tgz.gpg .`). To restore, into an empty volume on this or another server:

```bash
docker volume create trumanbox-data
gpg -d trumanbox-2026-01-31.tgz.gpg | docker run --rm -i -v trumanbox-data:/data busybox tar xzf - -C /data
```

Then run the installer (with `--remote tailscale` on a new server). Sites may ask you to sign in again from a
new address; that is their call. Provider
snapshots of the whole disk work too, and hold the same cookies: treat them the same way. Unencrypted steps and
more detail: [Back up and restore](boxes.md#back-up-and-restore).

## The vault passphrase

Box secrets (passwords and ID numbers an agent fills in without seeing them) are encrypted in the volume, but by
default the key sits in the volume too. On a server, where the disk, its snapshots and your backups live with
someone else, set a passphrase:

```bash
docker exec -it trumanbox trumanbox secret passphrase set
```

Then a copy of the volume does not open the stored secrets. The cost: after every restart (an update, a reboot)
the vault is locked until you unlock it in the panel or with `docker exec -it trumanbox trumanbox secret unlock`;
until then, agents that need a secret get a link to unlock it and pass it to you. Cookies and signed-in
sessions are not covered by the passphrase. Details: [Box secrets](secrets.md#a-passphrase-for-the-secrets-optional).

## Checklist

- [ ] `docker ps` shows `127.0.0.1:` in front of every TrumanBox port, never `0.0.0.0:`.
- [ ] From a phone on mobile data with Tailscale **off**, `http://<public address>:6900` does not load.
- [ ] `sudo ufw status` allows SSH and `tailscale0` only (or nothing public, with Tailscale SSH).
- [ ] The admin password is saved in your password manager.
- [ ] The vault has a passphrase, and backups are encrypted and stored off the server.
