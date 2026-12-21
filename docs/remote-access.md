# Remote access

TrumanBox publishes its ports on `127.0.0.1` only. That is on purpose: the panel and the viewer control
browsers that are signed in to your accounts. Whoever reaches them can read your mail, buy with your cards and
post as you. The admin password and the 8-character screen passwords are a lock, not a wall.

**Never publish ports 6900 or 3390-3399 to the internet.** No `-p 6900:6900`, no `-p 0.0.0.0:...`, no port
forwarding on the router, no cloud firewall rule that opens them to the world. Bots scan every public address
within minutes; a login page in front of a signed-in browser is exactly what they look for.

Reach it over a private network instead. Running it on a VPS? Start with [Run it on a server](cloud.md).

## Pick a way in

| Where your agents run | Where you are | Use |
|---|---|---|
| The same machine as TrumanBox | At that machine | Nothing. The default install |
| The same machine (a server) | Anywhere, now and then, one person | [SSH tunnel](#ssh-tunnel) |
| Your laptop, TrumanBox on a computer at home or at the office | Same home or office network | [Same network (LAN)](#same-network-lan): `--bind <LAN address>` |
| Your laptop, TrumanBox on a VPS or a home server | Anywhere, laptop and phone | [Tailscale](#tailscale-recommended): `--remote tailscale`. **The recommended default** |
| Several people or several agent machines | Anywhere | [Tailscale with tags and access rules](#a-team-on-tailscale), or [WireGuard](#wireguard) you run |
| You want to run the coordination server yourself | Anywhere | [Headscale, NetBird or ZeroTier](#other-mesh-vpns-zerotier-netbird-headscale) |
| Only the panel and the viewer, from a browser with no VPN app | Anywhere | [An HTTPS tunnel with an identity check](#panel-and-viewer-through-an-https-tunnel). Agents stay on a private network |
| A vendor's cloud (Codex cloud tasks, CI runners, hosted agents) | Not your machine | [Agents that run in the cloud](#agents-that-run-in-the-cloud) |

Status: the default install, the SSH tunnel and `--remote tailscale` (panel, viewer, RDP and MCP from other
devices on the tailnet) are tested on Linux amd64. Paths below marked **not tested yet** follow each tool's own
documentation and have not been run end to end with TrumanBox.

## SSH tunnel

Nothing to configure on the server. From your own machine:

```bash
ssh -N -L 6900:127.0.0.1:6900 -L 3390:127.0.0.1:3390 you@your-server
```

While that runs, everything works as if TrumanBox were local: the panel at <http://trumanbox.localhost:6900>
(or plain `localhost:6900`), RDP at `localhost:3390`, and agents on your machine at `http://localhost:6900/mcp`.
Add one `-L 3391:127.0.0.1:3391` per extra box you want over RDP.

On a VPS there is no separate tooling: run the normal one-line installer on the server over SSH, open the tunnel
above and sign in with the password the installer printed. Agents on your machine connect through the tunnel
with the command under **Connect your agent** in the panel; an agent that runs on the server itself is connected
by the installer.

Best for: one person who reaches the server now and then. Phones are awkward with it.

## Tailscale (recommended)

Tailscale puts your devices on one private network (a tailnet) with a name for each, and works behind any
router without opening a port. Free for personal use. On the server, with Tailscale installed and signed in
(`curl -fsSL https://tailscale.com/install.sh | sh`, then `sudo tailscale up`):

```bash
curl -fsSL https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/install.sh | sh -s -- --remote tailscale
```

The container stays on `127.0.0.1`, as in a normal install. The installer asks Tailscale to forward ports 6900
and 3390-3399 of the server's tailnet address to it (`tailscale serve --bg --https=6900 http://127.0.0.1:6900`
for the panel, `tailscale serve --bg --tcp 3390 tcp://127.0.0.1:3390` and one more per RDP port) and tells TrumanBox the server's MagicDNS name (for example
`box-server.tailnet-name.ts.net`), so the panel's links and commands use it. Tailscale keeps the forwards in its
own settings and brings them back after a reboot, and Docker only ever publishes on `127.0.0.1`, which exists
from the first instant: there is nothing to start in the right order. If this user may not change Tailscale's
settings, the installer uses `sudo tailscale` (or run `sudo tailscale set --operator=$USER` once). Only devices
on your tailnet reach the forwards; it is not Funnel, nothing goes to the internet. `tailscale serve status`
lists them.

Then, from your laptop or phone with Tailscale on:

- the panel at `https://box-server.tailnet-name.ts.net:6900`;
- RDP at `box-server.tailnet-name.ts.net:3390` (3391 for the second box, and so on);
- agents at `https://box-server.tailnet-name.ts.net:6900/mcp` (see
  [Connecting agents from another machine](#connecting-agents-from-another-machine)).

The installer prints these addresses. The panel, the viewer and MCP go over HTTPS with a real certificate for the
server's `ts.net` name, which Tailscale issues, so browsers (the one inside the Claude app included) and phones
open them without a warning. That needs **HTTPS Certificates** turned on in the tailnet (admin console, DNS page;
MagicDNS on). Without it the installer forwards the panel as raw TCP and the addresses start with `http://`:
the traffic is still encrypted by Tailscale between devices, but some browsers refuse or warn about a plain
`http` address. Turn it on and run the installer again with `--remote tailscale` to switch. RDP stays raw TCP:
it has its own encryption.

Two details:

- **From the server itself**, use `localhost:6900`. A request from the server to its own tailnet address does
  not go through `tailscale serve`.
- **Key expiry.** Tailscale signs devices out after 180 days by default. Turn off key expiry for the server in
  the admin console, or give it a tag (below); tagged devices do not expire.

### A team on Tailscale

Everyone on the tailnet can reach the server unless your access rules say otherwise. With a team, tag the
server and allow only the people and agent machines that need it. On the server:

```bash
sudo tailscale up --advertise-tags=tag:trumanbox
```

In the tailnet policy file (admin console, **Access controls**), something like:

```json
{
  "groups":    { "group:box-users": ["ana@example.com", "luis@example.com"] },
  "tagOwners": { "tag:trumanbox": ["autogroup:admin"], "tag:agents": ["autogroup:admin"] },
  "acls": [
    { "action": "accept", "src": ["group:box-users"], "dst": ["tag:trumanbox:6900,3390-3399"] },
    { "action": "accept", "src": ["tag:agents"],      "dst": ["tag:trumanbox:6900"] }
  ]
}
```

People get the panel, the viewer and RDP; machines tagged `tag:agents` get MCP only. Merge it with the rules
you already have: once you edit the policy, what is not allowed is denied. Inside TrumanBox, give each agent a
token that reaches only its boxes (`docker exec trumanbox trumanbox token add <box>`, see
[Boxes](boxes.md#a-token-for-some-boxes-only)), and remember that
everyone with the panel password acts as every box's signed-in person. Tag-based rules: **not tested yet**.

## Same network (LAN)

TrumanBox on a desktop or a small server at home or at the office, you on a laptop in the same network. Give
the installer the machine's address on that network:

```bash
curl -fsSL https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/install.sh | sh -s -- --bind 192.168.1.20
```

Then the panel is at `http://192.168.1.20:6900`. Reserve that address for the machine in the router (DHCP
reservation), or it may change and TrumanBox will not start (see
[If TrumanBox stopped after a reboot](#if-trumanbox-stopped-after-a-reboot)). Anyone on that network can reach
the panel's login page, so use this on networks you trust, not on a shared office Wi-Fi or a café. Traffic on a
LAN is not encrypted. If either is a problem, use Tailscale instead.

## WireGuard

You run the VPN yourself: one server, one key pair per device, no outside service. Set up WireGuard with its own
guide (<https://www.wireguard.com/quickstart/>); a common layout gives the server `10.8.0.1` on `wg0` and each
device a `10.8.0.x`. Then, on the server:

```bash
curl -fsSL https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/install.sh | sh -s -- --bind 10.8.0.1
```

Devices connected to the VPN open `http://10.8.0.1:6900`. Add `--public-host box-server` if they know the server
by a name. WireGuard's UDP port (51820 by default) is the one port the server opens to the internet; it does not
answer anything without a valid key. With TrumanBox: **not tested yet**.

## Other mesh VPNs (ZeroTier, NetBird, Headscale)

Any private network that gives the server a private address works with `--bind`. **Not tested yet** with any of
them.

- **ZeroTier**: use the address the server gets in your network (for example `10.147.17.5`):
  `--bind 10.147.17.5`. Pick a private range in the network's settings.
- **NetBird**: addresses are in `100.64.0.0/10`: `--bind 100.92.x.y`.
- **Headscale** (an open-source server for the Tailscale apps): try `--remote tailscale` first. If
  `tailscale serve` is refused, use `--bind` with the server's `100.x.y.z` address.

The installer refuses `0.0.0.0` and any address outside the private ranges (10.x, 172.16-31.x, 192.168.x,
100.64-127.x, fc00::/7).

## Publishing on a private address (`--bind`)

What `--bind` does, for the LAN, WireGuard and the other VPNs above. TrumanBox is published on `127.0.0.1` and on
the address you gave. Add `--public-host my-server` when your devices use a name instead of the address.

On Linux, Docker can start at boot before the private network has its address. It then cannot publish the
ports on it, leaves TrumanBox stopped and does not try again. So with `--bind` the installer offers to write
one system setting that lets Docker reserve an address that is not up yet
(`/etc/sysctl.d/99-trumanbox.conf` with `net.ipv4.ip_nonlocal_bind = 1`, through sudo). Say yes, or `--yes`
answers it. If you say no, it prints the two commands to run later:

```bash
echo 'net.ipv4.ip_nonlocal_bind = 1' | sudo tee /etc/sysctl.d/99-trumanbox.conf
sudo sysctl --system
```

`--remote tailscale` does not need it: the container stays on `127.0.0.1`.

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

### If TrumanBox stopped after a reboot

`docker ps -a` shows it as `Exited` and `journalctl -u docker` shows `cannot assign requested address`. Run
`docker restart trumanbox`; if the panel still does not answer, run `docker network connect bridge trumanbox`
and restart it again. Then run the installer with `--remote tailscale`, or with `--bind` and yes to the setting,
so it does not happen again.

## Panel and viewer through an HTTPS tunnel

For the case where you want the panel and the viewer in a browser tab anywhere, with no VPN app on that device.
Only port 6900 goes through; RDP does not cross an HTTP tunnel or proxy, so use the viewer, or RDP over one of
the private networks above. **The identity check in front is not optional.** Without it you have published the
panel to the internet, which is the one thing this page says not to do.

**Cloudflare Tunnel with Access** (**not tested yet**). `cloudflared` on the server opens an outgoing
connection to Cloudflare, so no port is opened. In the Cloudflare dashboard (Zero Trust):

1. **Access** → **Applications**: add a self-hosted application for `trumanbox.example.com`, with a policy that
   allows only your email addresses (one-time code or your identity provider). Do this first, so the hostname is
   never reachable without it.
2. **Networks** → **Tunnels**: create a tunnel, run the `cloudflared` install command it shows on the server, and
   add a public hostname `trumanbox.example.com` pointing to `http://127.0.0.1:6900`.
3. Start TrumanBox so its links use that address (see the reverse-proxy settings below):
   `TRUMANBOX_PUBLIC_SCHEME=https`, `TRUMANBOX_PUBLIC_HOST=trumanbox.example.com`, `TRUMANBOX_PUBLIC_PORT=443`.

Keep agents off the tunnel: they connect over Tailscale, an SSH tunnel or localhost. MCP behind Access would need
Access service tokens in every client, and leaving `/mcp` outside Access would put it on the internet behind
only the agent token.

**A reverse proxy with TLS** that you control, for example Caddy:

```
trumanbox.example.com {
    reverse_proxy 127.0.0.1:6900
}
```

Requirements for any proxy or tunnel:

- Forward **WebSockets** (the viewer uses one) and do not buffer responses (MCP answers tool calls as a stream).
- Pass the original `Host` header and set `X-Forwarded-Proto: https` (Caddy does both by default).
- Allow long requests: a tool call may take up to five minutes.
- Start TrumanBox with
  `-e TRUMANBOX_PUBLIC_SCHEME=https -e TRUMANBOX_PUBLIC_HOST=trumanbox.example.com -e TRUMANBOX_PUBLIC_PORT=443`
  (the [by-hand command](#publishing-on-a-private-address---bind) without the private-address lines), so every
  link and command the panel shows starts with `https://trumanbox.example.com`.
- Put your own access control in front (an identity-aware proxy such as Cloudflare Access, a VPN, an IP
  allow-list). The admin password and the agent token are then a second layer, not the only one.

## Agents that run in the cloud

Codex cloud tasks, CI runners and hosted agent platforms run on someone else's machines. `localhost` there is
not your server, and your tailnet is not their network. Two ways, both **not tested yet**:

- **Put the runner on your tailnet.** Install Tailscale in the runner and sign it in with an ephemeral,
  pre-approved auth key tagged `tag:agents` (Tailscale's admin console, **Settings** → **Keys**; GitHub Actions
  has Tailscale's own action for this). With the rules in [A team on Tailscale](#a-team-on-tailscale), it reaches
  MCP and nothing else, and disappears from the tailnet when the job ends. Containers without `/dev/net/tun` need
  Tailscale's userspace networking, and the MCP client must then go through its proxy. Give it a
  [box token](boxes.md) for one box, stored as the platform's secret, not in the repository.
- **A public HTTPS endpoint**, as in the tunnel section, with the identity check able to let a machine through
  (service tokens). Harder to get right; prefer the tailnet.

Whether a hosted platform lets its agent use your own MCP server at all is up to that platform. ChatGPT and
other clients that connect from a vendor's cloud need a public HTTPS endpoint: TrumanBox does not ship one, so
they are not supported out of the box. A managed tunnel is on the roadmap.

## On a phone

The web viewer works on a phone or tablet: open the panel through any of the options above, sign in, and open
a box. The page fills the screen in portrait and landscape, and a bar at the bottom holds the touch controls.
With Tailscale, install its app on the phone and open the panel's MagicDNS address.

| Gesture | What it does |
| --- | --- |
| Tap | Left click where you tapped |
| Hold one finger (half a second) | Double click; a ring fills under your finger and the phone vibrates when it goes |
| Drag one finger | Scrolls the page in the box. Switch **Scroll** to **Select** in the bar to drag instead (select text, move things) |
| Pinch | Zooms the view around your fingers, out to the whole screen. Only your view: the box's screen and the page in it do not change |
| Drag two fingers | Moves the zoomed view |
| Tap twice with two fingers | Back to fit (the fit button in the top bar does the same) |
| **Right click** in the bar | The next tap is a right click |
| **Select**, then hold and move | Press, hold, move and release, in small steps: sliders and drag and drop |
| **Lock** in the bar | Two fingers stop zooming, so a drag is not taken for a pinch |
| **2×** in the bar | Twice the fitted size around your last touch; again to fit |

**Keyboard** in the bar opens your phone's keyboard (after you tap a text field in the box, a **Type here** button offers it too); what you type goes to the box, suggestions and autocorrect included, accents and `ñ` included (letters outside plain ASCII go through the box's clipboard, so they replace what it held). The
bar also has Enter, Backspace, Tab and Esc, which some phone keyboards lack. To paste longer text, use **Paste**
in the top bar.

When an agent asks you for something specific (an approval, a code, a step on the screen), it can send you a
shorter page made for this: see [Answering an agent from your phone](handoff.md).

## Connecting agents from another machine

Use the remote name in the URL and keep the header:

```
https://box-server.tailnet-name.ts.net:6900/mcp
Authorization: Bearer tb_...
```

The panel's **Connect your agent** shows the full commands for Claude Code and Codex with this address already
in them. Get the token on the server with `docker exec trumanbox trumanbox token`, or make one per agent that
reaches only some boxes with `docker exec trumanbox trumanbox token add <box>`. More in
[Connect your agent](connect-your-agent.md).

With the Claude Code plugin, set the `url` option to that address and run the helper described in the
[plugin's README](../plugin/README.md) so the token is typed, not pasted into a chat.

If a browser-based client is refused with `403`, its page's origin is not one TrumanBox knows: list it in
`TRUMANBOX_ALLOWED_ORIGINS` (comma separated, for example `https://app.example.com`).

## Checklist

- [ ] `docker ps` shows `127.0.0.1:` or a private address in front of every TrumanBox port, never `0.0.0.0:`.
- [ ] From a device outside your private network (a phone on mobile data), `http://<public address>:6900` does
      not load.
- [ ] The server's disk is encrypted, or you accept that a copy of the disk is a copy of your sessions.
- [ ] The admin password is long and not reused.
- [ ] Backups of the volume are encrypted ([Run it on a server](cloud.md#backups)).
