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

Put the server and your devices on the same private network, then publish TrumanBox on the server's private
address instead of localhost, and tell TrumanBox the name people use:

```bash
docker run -d --name trumanbox --restart unless-stopped \
  --shm-size=1g --stop-timeout 30 \
  -p 100.64.0.10:6900:6900 -p 100.64.0.10:3390-3399:3390-3399 \
  -e TRUMANBOX_PUBLIC_HOST=my-server \
  -v trumanbox-data:/data ghcr.io/nicolascarrasco/trumanbox
```

Add `--security-opt seccomp=seccomp.json` as in the [quick start](quickstart.md#docker-by-hand) to keep
Chromium's sandbox on.

Replace `100.64.0.10` with the server's address on the private network (`tailscale ip -4` on Tailscale) and
`my-server` with the name or address your devices use for it. `TRUMANBOX_PUBLIC_HOST` is what the panel puts in
its links and commands, and what the browser-origin checks accept.

**On Linux, make it survive a reboot.** At boot Docker can start before the private network has its address.
Docker then cannot publish the ports on that address, leaves TrumanBox stopped and does not try again. Let the
system reserve an address that is not up yet, once:

```bash
echo 'net.ipv4.ip_nonlocal_bind = 1' | sudo tee /etc/sysctl.d/99-trumanbox.conf
sudo sysctl --system
```

If it already happened, `docker ps -a` shows TrumanBox as `Exited` and `journalctl -u docker` shows
`cannot assign requested address`. Run `docker restart trumanbox`; if the panel still does not answer, run
`docker network connect bridge trumanbox` and restart it again.

Then, from any device on that network: the panel at `http://my-server:6900`, RDP at `my-server:3390`, agents at
`http://my-server:6900/mcp`. The private network encrypts the traffic; only its members can connect.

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
