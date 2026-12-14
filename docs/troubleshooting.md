# Troubleshooting

First, the three commands that answer most questions:

```bash
docker ps --filter name=trumanbox            # is the container up, and on which ports?
docker exec trumanbox trumanbox status        # is every part of every box up?
docker logs --tail 100 trumanbox             # what does the daemon say?
```

Per-box logs are in the volume, under `/data/boxes/<box>/state/logs/` (`display.log`, `browser.log`, `rdp.log`,
`playwright-mcp.log`):

```bash
docker exec trumanbox tail -n 50 /data/boxes/work/state/logs/browser.log
```

## The panel does not open

- `curl http://localhost:6900/api/health` should answer `{"ok": true, "version": "..."}`. If it does not, the
  container is not running or the port is not published: check `docker ps` and `docker logs trumanbox`.
- **Port 6900 is taken.** Publish another one and tell TrumanBox, so its links match:
  `-p 127.0.0.1:7900:6900 -e TRUMANBOX_PUBLIC_PORT=7900`.
- **The image cannot be pulled.** Build it from a clone of the repository instead:
  `docker compose -f docker/compose.yaml up -d --build`.
- **You opened it from another machine.** Ports are bound to localhost on purpose. See
  [Remote access](remote-access.md).

## I forgot the admin password

```bash
docker exec -it trumanbox trumanbox passwd
```

It asks for a new one twice and signs everyone out. Boxes, logins and the agent token are not touched.

## "Too many wrong passwords"

After ten wrong attempts the panel refuses logins for a few minutes. Wait five minutes and try again.

## A box says "Sleeping"

Nothing is wrong. Nobody used it for 30 minutes, so its browser stopped to free memory; `trumanbox status` shows
`browser=DOWN` for it. It wakes on the next agent call, viewer visit or RDP connection, or with **Wake** on its
card. To keep a box awake, set **Sleep when idle** to `0` in its **Settings**.

## A box says "Needs attention" or "No signal"

Choose **Revive** on its card, or:

```bash
docker exec trumanbox trumanbox revive work
```

It restarts only what is down and prints what it did. TrumanBox does the same by itself every few seconds, so if
a box keeps falling over, read its `browser.log` and `display.log`.

- **Chromium crashes on heavy pages:** check that the container was started with `--shm-size=1g`.
- **Boxes die when several are busy:** the machine is out of memory. Count 2 GB for the first box and 1 GB for
  each extra one; stop the boxes you are not using.

## The agent has no TrumanBox tools

- MCP tools load when the agent's session starts. After adding the `trumanbox` server, start a new session. A
  new box needs neither: the one server reaches every box, and the agent can create boxes itself (`box_create`).
- Claude Code: `/mcp` lists the servers and their state. With the plugin, run `/trumanbox:connect` again if the
  server is missing or the token changed.
- Check the URL by hand. This must return the server's description, not an error:

  ```bash
  curl -s http://localhost:6900/mcp \
    -H "Authorization: Bearer $TRUMANBOX_TOKEN" \
    -H "Content-Type: application/json" -H "Accept: application/json, text/event-stream" \
    -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"check","version":"1"}}}'
  ```

## The agent gets `401`

The token is missing or wrong. Print the current one with `docker exec trumanbox trumanbox token` and compare.
If the token was rotated, every client needs the new one. The header is exactly
`Authorization: Bearer tb_...`.

## The agent gets `403`

A browser-based client sent an `Origin` TrumanBox does not know. Set `TRUMANBOX_PUBLIC_HOST` to the name you use
to reach TrumanBox, or list the client's origin in `TRUMANBOX_ALLOWED_ORIGINS`.

## A tool fails with `focus_held` or `exclusive_held`

- `focus_held`: somebody else holds the screen: a person in the viewer or connected over RDP, or another agent
  that took it with `box_focus` or `box_view`. `browser_*` tools still work. Close the viewer or the RDP window,
  or wait: an agent's hold expires. Two agents that are just using `screen_*` normally do not see this error: they take turns, each
  call waiting up to about 20 seconds for the other's.
- `exclusive_held`: another session locked the whole box with `box_exclusive`. It frees itself after
  30 minutes without use.

## A tool fails with `not_retried`

The browser connection broke in the middle of an action. TrumanBox revived the box and did **not** repeat the
action, because it may already have happened. The agent should look at the page and decide.

## RDP does not connect

- **Port:** the first box is `3390`, the second `3391`. `trumanbox status` shows each box's port.
- **Username and password:** the username is the box name; the password is the box's own 8 characters (panel →
  **Connect**), not the admin password.
- **Certificate warning:** expected; the certificate is self-signed. Accept it.
- **The `rdp` part is down:** `trumanbox status` shows `rdp=DOWN`. Revive the box.
- **Ports 3390-3399 are taken on the host:** publish another range and tell TrumanBox the base, which is one
  less than the first port: `-p 127.0.0.1:13390-13399:3390-3399 -e TRUMANBOX_PUBLIC_RDP_BASE=13389`.
- **From another machine:** RDP is bound to localhost. Use an SSH tunnel or a private network
  ([Remote access](remote-access.md)).

## The viewer shows a black screen or "Connection to the screen lost"

Choose **Reconnect now**. If it stays down, revive the box. Behind a reverse proxy, make sure WebSockets are
forwarded.

## I cannot paste into the viewer

Use **Paste** in the viewer's toolbar: your browser does not share its clipboard with the box. Over RDP, the
clipboard works the way your RDP client handles it.

## A site keeps logging the box out

That is the site's decision (session timeout, a new location, "sign out everywhere"). Sign in again through the
viewer. If it happens right after you moved TrumanBox to another server, the site noticed the new address.

## A site says the browser is not supported, or rejects a correct password

Some sites (bank logins among them) check for WebGL and treat a browser without it as a bot. Since 0.3.0 the boxes
always have WebGL: on the machine's GPU when the container has it, in software otherwise. On Linux the installer
passes `/dev/dri` when there is one (check with `docker exec trumanbox ls /dev/dri`); with `docker compose`,
uncomment `devices` in `compose.yaml`. Docker Desktop on Mac and Windows cannot pass a GPU, so there WebGL runs in
software, which works but is slower. Update with the installer if your TrumanBox is older.

## A box cannot reach a service on my own machine

Inside a box, `localhost` is the container, not your computer. A dev server on your machine's port 3000 is not
at `http://localhost:3000` for the box's browser.

- **Docker Desktop (macOS, Windows):** use `http://host.docker.internal:3000`.
- **Linux:** recreate the container with one more flag, `--add-host=host.docker.internal:host-gateway`, and use
  the same address. Without recreating it, the host is at the Docker bridge's gateway address, usually
  `172.17.0.1` (`docker network inspect bridge --format '{{(index .IPAM.Config 0).Gateway}}'`).

On Linux the service must also listen on that interface: a server bound to `127.0.0.1` only is not reachable
from a container. Start it on `0.0.0.0` (or on the bridge address) and mind your firewall.

## Chromium sandbox is off

`trumanbox status` prints `sandbox off` when the container was started with the plain `docker run`. Chromium's
own sandbox needs unprivileged user namespaces, which Docker's default seccomp profile blocks, so TrumanBox
starts Chromium with `--no-sandbox` and hides the yellow warning bar Chromium would show in every window. Each
box is still its own unprivileged Linux user inside the container.

To turn the sandbox on, recreate the container with the profile TrumanBox ships. It is Docker's default profile
with one rule added: `clone`, `unshare` and `setns` are allowed, which is what creating a namespace needs.

```bash
curl -fsSLO https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/docker/seccomp.json
docker stop trumanbox && docker rm trumanbox
docker run -d --name trumanbox --restart unless-stopped \
  --shm-size=1g --stop-timeout 30 \
  --security-opt seccomp=seccomp.json \
  -p 127.0.0.1:6900:6900 -p 127.0.0.1:3390-3399:3390-3399 \
  -v trumanbox-data:/data ghcr.io/nicolascarrasco/trumanbox
```

`docker/compose.yaml` applies the same profile by default. TrumanBox tests for user namespaces at start-up and
uses the sandbox when they work; `trumanbox status` then prints `sandbox on`. The trade: code inside the
container can reach more of the kernel's namespace code, which is why Docker blocks those calls by default. Do
not use `--cap-add SYS_ADMIN` or `seccomp=unconfined` for this; they give away much more.

## Still stuck

Open an issue with the output of the three commands at the top (remove tokens and passwords first):
<https://github.com/NicolasCarrasco/trumanbox/issues>.
