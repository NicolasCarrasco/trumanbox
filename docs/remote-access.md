# Remote access

TrumanBox publishes its ports on `127.0.0.1` only. That is on purpose: a box is signed in to your accounts, and
its screen password is 8 characters.

**Never publish the raw ports to the internet.** No `-p 6900:6900`, no `-p 0.0.0.0:...`, no port forwarding on
the router, no cloud firewall rule that opens 6900 or 3390-3399 to the world.

Three good ways to reach it from somewhere else, simplest first.

## 1. SSH tunnel

Nothing to configure on the server. From your own machine:

```bash
ssh -N -L 6900:127.0.0.1:6900 -L 3390:127.0.0.1:3390 you@your-server
```

While that runs, everything works as if TrumanBox were local: the panel at <http://trumanbox.localhost:6900>
(or plain `localhost:6900`), RDP at
`localhost:3390`, and agents on your machine at `http://localhost:6900/mcp`. Add one
`-L 3391:127.0.0.1:3391` per extra box you want over RDP.

Best for: a VPS and one person.

**On a VPS.** There is no separate tooling: run the same one-line installer on the server over SSH
(`curl -fsSL https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/install.sh | sh`), then open the
tunnel above from your own machine (`ssh -L 6900:localhost:6900 -L 3390:localhost:3390 user@server`) and sign
in at <http://trumanbox.localhost:6900> with the password the installer printed. The installer publishes
TrumanBox on the server's `127.0.0.1` only, so without the tunnel nobody reaches it. Agents on your machine
connect through the tunnel with the command under **Connect your agent** in the panel; an agent that runs on
the server itself is connected by the installer.

## 2. A private network (Tailscale, WireGuard)

Put the server and your devices on the same private network and let the installer do the rest. Both options
below keep TrumanBox up after the server reboots.

**Tailscale.** On the server, with Tailscale connected:

```bash
curl -fsSL https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/install.sh | sh -s -- --remote tailscale
```

The container stays on `127.0.0.1`, as in a normal install. The installer asks Tailscale to forward ports 6900
and 3390-3399 of the server's tailnet address to it (`tailscale serve --bg --tcp 6900 tcp://127.0.0.1:6900`,
and one per RDP port) and tells TrumanBox the server's MagicDNS name (for example
`my-server.tail1234.ts.net`), so the panel's links and commands use it. Tailscale keeps the forwards in its own
settings and brings them back after a reboot, and Docker only ever publishes on `127.0.0.1`, which exists from
the first instant: there is nothing to start in the right order. If this user may not change Tailscale's
settings, the installer uses `sudo tailscale` (or run `sudo tailscale set --operator=$USER` once). Only devices
on your tailnet reach the forwards; it is not Funnel, nothing goes to the internet. `tailscale serve status`
lists them.

**WireGuard, a LAN, or Tailscale without `tailscale serve`.** Give the server's private address:

```bash
curl -fsSL https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/install.sh | sh -s -- --bind 10.8.0.1
```

TrumanBox is then published on `127.0.0.1` and on that address. The installer refuses `0.0.0.0` and any
address outside the private ranges (10.x, 172.16-31.x, 192.168.x, 100.64-127.x, fc00::/7). Add
`--public-host my-server` when your devices use a name instead of the address.

On Linux, Docker can start at boot before the private network has its address. It then cannot publish the
ports on it, leaves TrumanBox stopped and does not try again. So with `--bind` the installer offers to write
one system setting that lets Docker reserve an address that is not up yet
(`/etc/sysctl.d/99-trumanbox.conf` with `net.ipv4.ip_nonlocal_bind = 1`, through sudo). Say yes, or `--yes`
answers it. If you say no, it prints the two commands to run later:

```bash
echo 'net.ipv4.ip_nonlocal_bind = 1' | sudo tee /etc/sysctl.d/99-trumanbox.conf
sudo sysctl --system
```

Running the installer again keeps the address and the name. `--local` goes back to this machine only: it
publishes on `127.0.0.1` alone and removes the Tailscale forwards it made. `--uninstall` removes them too.
The installer options are for macOS and Linux; on Windows, use the command below.

**By hand.** The same as `--bind`, written out (add `--security-opt seccomp=seccomp.json` as in the
[quick start](quickstart.md#docker-by-hand) to keep Chromium's sandbox on):

```bash
docker run -d --name trumanbox --restart unless-stopped \
  --shm-size=1g --stop-timeout 30 \
  -p 127.0.0.1:6900:6900 -p 127.0.0.1:3390-3399:3390-3399 \
  -p 100.64.0.10:6900:6900 -p 100.64.0.10:3390-3399:3390-3399 \
  -e TRUMANBOX_PUBLIC_HOST=my-server \
  -v trumanbox-data:/data ghcr.io/nicolascarrasco/trumanbox
```

Replace `100.64.0.10` with the server's private address and `my-server` with the name or address your devices
use for it. `TRUMANBOX_PUBLIC_HOST` is what the panel puts in its links and commands, and what the
browser-origin checks accept. On Linux, add the system setting above so it survives a reboot.

**If it already happened** (TrumanBox stopped after a reboot): `docker ps -a` shows it as `Exited` and
`journalctl -u docker` shows `cannot assign requested address`. Run `docker restart trumanbox`; if the panel
still does not answer, run `docker network connect bridge trumanbox` and restart it again. Then run the
installer with `--remote tailscale`, or with no option to be offered the setting, so it does not happen again.

Then, from any device on that network: the panel at `http://my-server:6900`, RDP at `my-server:3390`, agents at
`http://my-server:6900/mcp`. The installer prints these addresses. The private network encrypts the traffic;
only its members can connect.

Best for: phones, several devices, a small team that already shares a tailnet.

## 3. A reverse proxy with TLS

For the panel, the viewer and MCP (port 6900) behind a proxy you control. Keep TrumanBox on localhost and let
the proxy terminate TLS. With Caddy:

```
trumanbox.example.com {
    reverse_proxy 127.0.0.1:6900
}
```

Requirements for any proxy:

- Forward **WebSockets** (the viewer uses one) and do not buffer responses (MCP answers tool calls as a stream).
- Pass the original `Host` header and set `X-Forwarded-Proto: https` (Caddy does both by default).
- Allow long requests: a tool call may take up to five minutes.
- Start TrumanBox with
  `-e TRUMANBOX_PUBLIC_SCHEME=https -e TRUMANBOX_PUBLIC_HOST=trumanbox.example.com -e TRUMANBOX_PUBLIC_PORT=443`,
  so every link and command the panel shows starts with `https://trumanbox.example.com`.
- Put your own access control in front (an identity-aware proxy, a VPN, an IP allow-list). The admin password
  and the agent token are then a second layer, not the only one.

**RDP does not go through an HTTP proxy.** Use the web viewer remotely, or reach RDP with option 1 or 2.

Best for: people who already run a proxy with single sign-on and want the viewer in a browser tab anywhere.

## On a phone

The web viewer works on a phone or tablet: open the panel through any of the options above, sign in, and open
a box. The page fills the screen in portrait and landscape, and a bar at the bottom holds the touch controls.

| Gesture | What it does |
| --- | --- |
| Tap | Left click where you tapped |
| Hold one finger (half a second) | Double click; a ring fills under your finger and the phone vibrates when it goes |
| Drag one finger | Scrolls the page in the box. Switch **Scroll** to **Select** in the bar to drag instead (select text, move things) |
| Pinch | Zooms the view around your fingers. Only your view: the box's screen does not change |
| Drag two fingers | Moves the zoomed view |
| Tap twice with two fingers | Back to fit (the fit button in the top bar does the same) |
| **Right click** in the bar | The next tap is a right click |
| **Select**, then hold and move | Press, hold, move and release, in small steps: sliders and drag and drop |
| **Lock** in the bar | Two fingers stop zooming, so a drag is not taken for a pinch |
| **2×** in the bar | Twice the fitted size around your last touch; again to fit |

The keyboard button opens your phone's keyboard; what you type goes to the box, accents and `ñ` included (letters outside plain ASCII go through the box's clipboard, so they replace what it held). The
bar also has Enter, Backspace, Tab and Esc, which some phone keyboards lack. To paste longer text, use **Paste**
in the top bar.

When an agent asks you for something specific (an approval, a code, a step on the screen), it can send you a
shorter page made for this: see [Answering an agent from your phone](handoff.md).

## Connecting agents from another machine

Use the remote name in the URL and keep the header:

```
http://my-server:6900/mcp
Authorization: Bearer tb_...
```

With the Claude Code plugin, set the `url` option to that address and run the helper described in the
[plugin's README](../plugin/README.md) so the token is typed, not pasted into a chat.

If a browser-based client is refused with `403`, its page's origin is not one TrumanBox knows: list it in
`TRUMANBOX_ALLOWED_ORIGINS` (comma separated, for example `https://app.example.com`).

## Checklist

- [ ] `docker ps` shows `127.0.0.1:` or a private address in front of every TrumanBox port, never `0.0.0.0:`.
- [ ] The server's disk is encrypted, or you accept that a copy of the disk is a copy of your sessions.
- [ ] The admin password is long and not reused.
- [ ] Nobody outside your private network can open `http://<public address>:6900`.

ChatGPT and other clients that connect from a vendor's cloud need a public HTTPS endpoint. TrumanBox does not
ship one, so they are not supported out of the box; a managed tunnel is on the roadmap.
