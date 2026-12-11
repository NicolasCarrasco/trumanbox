# RDP: a box's screen in a remote desktop window

Every box has its own RDP port. Connecting lands you on the same screen the agent is driving: nothing restarts,
and you see its windows as they are.

## What you need

| | |
|---|---|
| **Address** | `localhost:3390` for the first box, `localhost:3391` for the second, and so on |
| **Username** | The box's name, for example `work` |
| **Password** | The box's own password: 8 random characters |

All three are in the panel: the box's **Connect** button, under **Remote desktop (RDP)**. From a shell,
`docker exec trumanbox trumanbox status` lists each box's port.

RDP is tested with FreeRDP on Linux. The Windows and macOS steps below are the standard ones for those
clients; tested guides for them are coming soon, and if you try them first, tell us how it went.

## Windows (coming soon)

1. Press <kbd>Win</kbd>+<kbd>R</kbd> and run:

   ```
   mstsc /v:localhost:3390
   ```

2. Enter the box name as the username and the box password.
3. Accept the certificate warning (see below).

## macOS (coming soon)

1. Install **Windows App** (Microsoft's free remote desktop client) from the App Store.
2. Choose **+** → **Add PC**.
3. PC name: `localhost:3390`. Add a credential with the box name and the box password, or type them when asked.
4. Connect and accept the certificate.

## Linux (tested with FreeRDP)

FreeRDP:

```bash
xfreerdp /v:localhost:3390 /u:work /p:'<box password>' /cert:tofu
```

On newer distributions the command is `xfreerdp3`. Remmina should work too (protocol RDP, server
`localhost:3390`); we have not tested it.

## About the certificate warning

TrumanBox generates its own RDP certificate the first time it starts, on your machine. It is self-signed, and
its name is `trumanbox`, not `localhost`, so every client asks whether to trust it. On localhost or over a
private network that is expected; accept it once.

FreeRDP is the loudest about it: it prints `CERTIFICATE NAME MISMATCH!` and says the certificate was issued for
`trumanbox`. That is this same warning, not a failure. `/cert:tofu` ("trust on first use") tells FreeRDP to
accept the certificate the first time and to complain only if it ever changes:

```bash
xfreerdp /v:localhost:3390 /u:work /p:'<box password>' /cert:tofu
```

## About the password

RDP into a box is a bridge to the box's VNC screen, and the VNC protocol only uses 8 characters. So the password
is generated for you, random, and exactly that long. This is why RDP ports are published on `127.0.0.1` only and
should stay off public networks. From another machine, use [Remote access](remote-access.md).

A wrong password does not look like an RDP error. The client connects, and a small **Connection Log** window
appears on a blue screen saying `VNC password failed`. Close it and connect again with the box's password from
the panel (the username is the box name).

Per-user RDP accounts with real passwords are on the roadmap.

## Sharing the screen with agents

- Connecting takes the screen for you, within a few seconds, for as long as you stay. Agents' `screen_*`
  calls are refused meanwhile (`focus_held`); the screen goes back to them when you disconnect.
- Agents working with `browser_*` tools keep working in their own windows while you are connected.
- You see everything on the box's screen, including windows of every agent session in that box.
- If an agent asked you in with `box_view`, its window is already in front.
- Connecting to a sleeping box wakes it: you see the empty screen for a moment, then the browser.

## It does not connect

See [Troubleshooting](troubleshooting.md#rdp-does-not-connect).
