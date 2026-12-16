# TrumanBox architecture

TrumanBox gives every AI agent its own computer: a real Chromium with a persistent profile, on its own screen.
Agents drive it over MCP; people see and control the same screen through a web viewer or RDP.

This file is the contract between the parts. If you change an interface here, change this file in the same commit.

## One container, many boxes

```
                     host (127.0.0.1 only)
        :6900 web panel + MCP            :3390+ RDP, one port per box
              │                                  │
┌─────────────┼──────────────────────────────────┼──────────────────┐
│ trumanboxd (aiohttp)                            │   container      │
│  /              panel, setup wizard            │                  │
│  /api/*         state, boxes, screenshots      │                  │
│  /viewer/<box>  noVNC ── ws ──┐                │                  │
│  /mcp           MCP (HTTP)    │                │                  │
│     │ per MCP session:        │                │                  │
│     │  playwright-mcp ─► CDP filter            │                  │
│     │                      │                 xrdp (libvnc)        │
│  box "work"  (linux user box-work)             │                  │
│     Chromium ◄─ CDP ───────┘                   │                  │
│        └── on Xvnc :1 ◄── VNC 127.0.0.1:5901 ◄─┴── and noVNC      │
│  box "qa"  ...  Xvnc :2, CDP 9202, VNC 5902, RDP 3391             │
└────────────────────────────── /data (volume) ─────────────────────┘
```

A box is: a Linux user, an `Xvnc` display, one Chromium with `--remote-debugging-port`, and one xrdp listener
that proxies to that display. Everything a box owns lives in `/data/boxes/<name>/`.

The browser is Debian's `chromium` package (amd64 and arm64, updated by rebuilding the image): an ordinary Chromium, not
the "Chrome for Testing" build Playwright downloads. `@playwright/mcp` drives it over CDP and needs no browser
of its own. `browser = "chrome"` in `config.toml` (or `TRUMANBOX_BROWSER`, also an absolute path) picks another
binary if you install one.

## Numbering

Each box has an `index` (1-based, assigned at creation, never reused while the box exists).

| Thing | Value |
|---|---|
| X display | `:<index>` |
| VNC port (Xvnc, localhost) | `5900 + index` |
| CDP port (Chromium, localhost) | `9200 + index` |
| RDP port (xrdp) | `3389 + index` |
| Linux user | `box-<name>` |

The daemon listens on `6900`. Box names match `[a-z][a-z0-9-]{0,23}`; creating a box
(`box_create`, `POST /api/boxes`) lowercases the name asked for and turns spaces into dashes first, and
says so in a `note` when the stored name differs.

## Data layout (`TRUMANBOX_DATA`, default `/data`)

```
config.toml            boxes and settings (below), written by the panel and by agents' box_update
settings.json          the person's settings (docs/settings.md): wins over config.toml, loses to TRUMANBOX_*
secrets.json           0600: admin password hash, agent token, box tokens (SHA-256 only), per-box passwords,
                           signed-in panel sessions
onboarding.json        which first steps were done (the checklist in the bay)
cache/                     the Playwright MCP tool list, one file per @playwright/mcp version
tls/                       xrdp's key and certificate, generated on first start
boxes/<name>/profile/      Chromium user-data-dir (0700, owned by box-<name>)
boxes/<name>/downloads/    browser downloads
boxes/<name>/output/       screenshots and files written by tools
boxes/<name>/state/        windows.json (owner of each tab), focus.json, lock.json, stopped and asleep (markers;
                           asleep holds {"why": "new"|"idle"|"manual"|"memory", "since", "freed_mb"})
boxes/<name>/state/home/   the box user's home directory
boxes/<name>/memory.json   0600: the box memory (notes, sites, visits, last sign-in check); see "Box memory"
boxes/<name>/state/logs/   display.log, browser.log, rdp.log, playwright-mcp.log
vault/                     0700, owned by the daemon's user (not by any box user): box secrets
vault/<box>.json           0600: names and sites in clear, each value encrypted (links: the command); see "Box secrets"
vault/spool/<box>-<id>/    Playwright's output of a live session, before it is scrubbed and moved to output/
vault/key                  0600: the key of every value (or TRUMANBOX_VAULT_KEY_FILE, anywhere); absent with a passphrase
vault/_key.json            0600, only with a passphrase: that key wrapped (scrypt/PBKDF2), KDF salt, link key, auto-lock
vault/_requests.json       0600: agents' open requests for a secret (box_request_secret), never a value
events/<box>.json          0600: the box's last 200 sensitive actions (a secret filled, a form sent after it)
activity/<epoch ms>.jsonl  0600 (dir 0700): the activity log, one line per MCP tool call, no content; see "Activity log"
```

The daemon itself logs to stderr (`docker logs trumanbox`). Pid files and generated xrdp configuration live
outside the volume, in `/run/trumanbox` (`TRUMANBOX_RUN`). An installation holds at most 10 boxes
(`TRUMANBOX_MAX_BOXES`): the image publishes RDP ports 3390-3399.

### `config.toml`

```toml
schema = 1                    # the shape of the whole data directory; see "Schema and updates"
screen = "1600x1000"
browser = "chromium"
bind = "127.0.0.1"
public_scheme = "http"        # "https" behind a TLS proxy   (TRUMANBOX_PUBLIC_SCHEME)
public_host = "localhost"     #                              (TRUMANBOX_PUBLIC_HOST)
public_port = 6900            #                              (TRUMANBOX_PUBLIC_PORT)
public_rdp_base = 3389        #                              (TRUMANBOX_PUBLIC_RDP_BASE)
focus_minutes = 10            # how long box_focus, box_view and a person hold the screen
session_idle_minutes = 20     # an MCP session with windows ends after this long without a call
idle_sleep_minutes = 30       # a box nobody uses goes to sleep; 0 = never   (TRUMANBOX_IDLE_SLEEP_MINUTES)
memory_pressure_percent = 80  # above this share of the container's memory, idle boxes sleep; 0 = off
                              #                              (TRUMANBOX_MEMORY_PRESSURE_PERCENT)

[boxes.work]
index = 1
purpose = "Work accounts"
autonomy = "ask"              # or "full"
idle_sleep_minutes = 120      # optional: this box's own limit; 0 = this box never sleeps (and starts whole)
show_pointer = false          # optional: written only when the agent's pointer is switched off for this box
image_quality = "low"         # optional: screenshots for agents, "low", "normal" (default, not written) or "high"
chrome_profile = "Profile 1"  # the Chrome profile folder agents use; written the first time the browser starts
chrome_sync = false           # optional: written only when Chrome sync and new profiles are off for this box
```

Every link and command TrumanBox prints starts with `public_scheme://public_host:public_port` (the port is
left out when it is the scheme's default). The daemon itself always speaks plain HTTP; TLS is the proxy's job.

### Schema and updates

`schema` numbers the shape of everything under the data directory (`config.SCHEMA`). A change an older
TrumanBox could not read adds 1 and a step to `config.MIGRATIONS`. When the daemon starts, `config.migrate()`
copies `config.toml` to `config.toml.bak-<old>`, runs the missing steps and writes the new file (a file
without the number is schema 0). Data with a higher number than the code knows is never touched: the daemon
logs why and exits with code 78. Updating is running the installer again (`docs/updating.md`): it pulls the
image and makes the container again on the same volume. The server never calls out to look for versions; the
panel asks GitHub's releases API from the person's browser (`credentials: "omit"`, no referrer): when the page
loads, at most once per 24 hours (answer cached in `localStorage`), unless the setting `update_check` is false,
and on every click of "Check for updates". A newer release shows a pill in the top bar; "Remind me later"
hides that version for 7 days in that browser. What the panel learns it hands to the server
(`PUT /api/update-seen`, kept in `<data>/update.json`, module `updates`); when that version is newer than the
running one, each MCP session gets one line about it on its first `boxes_list` or `box_info`, and `boxes_list`
carries `update: {version, url}`. With `update_check` false nothing is kept or told.

## The agent's pointer

The page tools act through the page's structure, so the pointer on the screen would never move. Before
`browser_click`, `browser_hover`, `browser_type` and `browser_drag` act on an element, the session asks its
own Playwright MCP where that element is (one whole `browser_snapshot` with `boxes`, which keeps every
reference the agent holds valid; `browser_evaluate` would wait half a second) and Chromium where the tab's
window is (`windows.window_of`: `Browser.getWindowForTarget`, `Page.getLayoutMetrics`), and
`runtime.glide_pointer` moves the real X pointer there in a few eased steps (about 0.2 s) with `xdotool
mousemove`. It is only for whoever is watching: it never clicks, raises or reorders anything, and it is
skipped without a word when the box's `show_pointer` is off (panel, box settings; default on) or
`TRUMANBOX_SHOW_POINTER=0`, when another session holds the screen, when the window on top of the screen is not
the session's (compared by position, size and title), when the element is inside a frame or outside the
visible page, and on any error. With a person on the screen (viewer or RDP) it moves only while they leave
the mouse alone: if the pointer is not where TrumanBox last saw it, it is theirs. Xvnc draws the pointer into
the picture for every client whose own mouse is elsewhere, so the viewer and RDP show it; the wall and
`screen_capture` (plain screenshots) do not.

## Sleep

A box that nobody uses costs memory for nothing, so it goes to sleep: its Chromium exits cleanly (cookies and
the session reach the disk) while its screen and its RDP listener stay up. `status.asleep` is true and
`status.up` false; the supervisor leaves the browser alone.

- **New boxes start asleep.** The wizard, `trumanbox setup`, `trumanbox add` and `POST /api/boxes` bring up
  the box's screen and RDP listener and leave its browser for the first use: `status.asleep` and
  `status.fresh` are true and the panel says "Ready · wakes on first use". A browser nobody has used is
  about 290 MB for nothing. The opt-out is the existing one: a box set never to sleep
  (`idle_sleep_minutes: 0`) starts whole.
- **When.** Every 3 s the daemon looks at each box. A box is *in use* while a web viewer or an RDP client is
  connected to its screen, a handoff waits for the person (`handoff.pending`), or an MCP session has a call
  running or windows open. Otherwise its idle clock
  runs (MCP tool calls, input in the viewer, `start` and a settings change reset it), and after
  `idle_sleep_minutes` it sleeps. A session that lingers with no windows (its client left without `DELETE`)
  does not keep a box awake. `POST /api/boxes/<box>/sleep` does it at once (`409` while the box is in use,
  unless `?force=1`).
- **Waking.** An MCP tool call that needs the browser (`browser_*`, `screen_*`, `box_view`, `box_focus`,
  `box_revive`), opening the web viewer, `POST .../start` or `revive`,
  and an RDP client connecting (the next 3 s pass sees it: the person gets the empty screen first, then
  the browser). Chromium starts with `--restore-last-session`, so the windows that were open come back,
  signed in. They are reloaded: a half-filled form or the scroll position is not kept. The profile is set
  to "continue where you left off" (`session.restore_on_startup = 1`), which keeps session cookies even on
  the blank start that follows a failed restore (the old window list is moved to `Sessions.failed` first).
- **What does not wake it.** `initialize`, `tools/list`, `box_info`, `box_release` and `box_exclusive` are
  answered from configuration and state files. `box_info` says `asleep: true`, so an agent can ask every
  box what it is for and wake only the one it uses.
- **Memory pressure.** The same loop reads the container's memory: cgroup v2 `memory.current` minus the
  file cache the kernel can drop (`inactive_file`), against `memory.max`; without a limit, the machine's
  `MemTotal - MemAvailable` against `MemTotal`. At or above `memory_pressure_percent` (80) it frees memory
  one step per pass, at most every 10 s, reading the numbers again in between: first the Playwright
  processes of sessions quiet for 2 minutes (their windows stay), and when there are none, the box unused
  the longest goes to sleep. Never a box with a person on it (viewer or RDP), a handoff waiting for the
  person, a call running or a session used in the last 2 minutes, or set never to sleep. Unlike idle sleep, a quiet session with
  windows open does not protect its box here: after such a sleep the windows come back as nobody's. Each
  action is logged (`memory at 91 % (3727 of 4096 MB): put box qa to sleep ...`); when nothing can be
  freed that is logged once. There is no hard limit per box and nothing is killed.
- **What sleeps.** Only windows nobody owns are open when a box goes to sleep on its own (a session with
  windows keeps it awake), so nothing an agent was doing is lost. After a forced sleep, sessions keep
  existing but their old windows come back as nobody's.
- **Across a restart.** The `asleep` marker is a file in the box's state directory, on the volume. A box
  that was asleep when the container stopped starts asleep (screen and RDP up, no browser) and wakes on
  its first use, with its windows. A box that was awake starts its browser again, and that start also
  restores the windows of the last session: after `docker restart`, an image update or a repair by the
  supervisor, the tabs a person left open are back, not `about:blank`. Windows that belonged to MCP
  sessions are closed when the daemon stops, so they do not come back. A new profile has nothing to
  restore and opens on Chromium's New Tab page (should a browser ever come up with no window at all, a
  blank one is opened); a browser that fails to start with its old windows is started once more with a
  blank one.
- **What it saves.** Measured on the development container (amd64, 1600x1000), a box with three tabs:
  434 MB awake, about 20 MB asleep (only the screen is left); waking took 0.5 s until CDP answered, plus the time
  the restored pages need to load. `memory_mb` in the state document is the
  PSS of the box's processes (screen and browser), read from `/proc/<pid>/smaps_rollup`.

### What was measured, and what was left out

On the development container (amd64, 1600x1000, limit 4 GB), sum of the boxes' PSS:

| Situation | Before | Now |
|---|---|---|
| Two boxes just created | 598 MB (two browsers on a blank tab) | 26 MB (two screens) |
| Three sleeping boxes, after `box_info` on each | 850 MB (all three woke up) | 38 MB (none did) |

Measured again for 0.3.0: a sleeping box holds about 19 MB of its own memory (the screen's `RssAnon`), plus
shared libraries counted once for all boxes; the public texts say "about 20 MB".

Two Chromium switches were tried and not adopted:

- `--renderer-process-limit=4`: with nine tabs on five sites, 923 MB against 979 MB (6 %), 7 renderers
  against 11. Site isolation keeps one process per site whatever the limit says, so the saving comes only
  from same-site tabs sharing a process, and then one stuck tab takes its neighbours with it. Not worth it
  as a default; anyone who wants it can set `TRUMANBOX_CHROMIUM_ARGS`.
- `--disable-renderer-backgrounding` only while a session is busy: it is a command-line switch, so changing
  it means restarting the browser. It stays always on: sessions' windows cover each other on one screen,
  and without it a covered window stops rendering and Playwright's clicks time out (docs/MCP.md).

`--single-process`, turning site isolation off and killing a box that passes a memory limit are not on the
table: the first two remove the separation between sites, the third loses work.

## Autonomy

Each box has `autonomy`: `"ask"` (default) or `"full"`, set in the panel (`PATCH /api/boxes/<box>`) or
by an agent with `box_update`, whose description tells it to do so only when the person asked. It is **an instruction to the agent, not a gate**: TrumanBox does not
inspect or block clicks. What changes is the text the agent reads: the MCP server `instructions`
(`... Autonomy of this box: ask. Before you send, pay, publish or delete anything on the person's accounts,
say exactly what you are about to do and wait for their yes ...` versus `... full. ... carry the task through
... and report what you did.`) and `autonomy` / `autonomy_rule` in `box_info`, which a running session reads
fresh on each call. An agent that ignores its instructions is not stopped by this setting; a box is only as
safe as the accounts logged in to it.

## Box memory and sign-ins

Agents start each session blind, so each box remembers, in `boxes/<name>/memory.json` (`trumanbox/memory.py`):

```json
{"notes": "Personal Gmail\n- 2026-12-12: the bank asks for a code by SMS",
 "sites": ["mail.google.com", "bank.example.com"],
 "site_notes": {"accounts.google.com": "Pick ana@example.com in the account chooser"},
 "visits": {"mail.google.com": {"last_used": 1765500000.0}},
 "logins": {"checked": 1765500000.0, "key": "<browser id or cookie file mtime>", "source": "browser",
            "sites": [{"site": "mail.google.com", "signed_in": true, "expires": 1782000000.0, "why": "..."}],
            "seen": [{"site": "mail.google.com", "signed_in": true, "expires": 1782000000.0, "why": "..."},
                     {"site": "github.com", "signed_in": true, "expires": null, "why": "..."}]}}
```

- **notes** (up to 2000 characters) and **sites** (up to 20 host names; a URL or `www.` is reduced to the host)
  are the person's: `PATCH /api/boxes/<box>`, `trumanbox memory`, the panel's box settings. Agents add with
  `box_note`: one line of up to 300 characters, appended with the date, or the whole notes with `replace`, and
  one site. Text that looks like a secret is refused (`memory.secret_reason`: a 6-8 digit number, `password:`
  followed by a value with a digit or symbol, API key and JWT shapes, long random strings, private keys).
  `box_update {box, sites}` sets the whole list (it replaces it, like `PATCH`; `[]` empties it).
  Heuristics: they catch slips, they are not a guarantee.
- **site_notes** (up to 40 sites, 500 characters each, the same checks) are one note per host. The person sets
  them as `{site: text}` (`PATCH` `site_notes`, `trumanbox memory --site-note SITE TEXT`, the panel's box
  settings, one `site: note` per line); agents with `box_note` `scope: "site"`. When a session first lands on a
  host covered by a site note (the host or a parent domain), the `browser_*` result carries it, once per session
  and note (`tools._site_notes`).
- **visits** are learned: every successful `browser_*` result is scanned for `- Page URL:` lines and the host
  is remembered with the time (written at most every 10 minutes per host; the 40 most recent are kept).
  `seen_sites` is the visited hosts that had a sign-in at a check, most recent first, plus the known
  sites (below) signed in without an agent ever opening them (the person, through the viewer). A visited host
  that loses its sign-in stays, judged `signed_out`, until it falls out of the 40 visits kept.
- **Which box for a site.** `memory.owner_of(host)`: the boxes whose sites cover the host (`google.com`
  covers `mail.google.com`), or else whose seen_sites do. After a `browser_navigate` to a host owned by other
  boxes and not by this one, the result carries one hint line naming them (`tools._owner_hint`), at most once
  per session and site, and never when this box's seen_sites cover the host or its browser holds a sign-in
  there right now (`Storage.getCookies`, judged like the sign-in check): shared sites such as `google.com`
  often live in several boxes, one account each. The hint never tells the agent to switch. A box token only
  ever hears about its own boxes.
- **The link to watch** (setting `share_link`, default `always`). The first successful `browser_*` or `screen_*`
  result of an MCP session in a box carries one line with the box's viewer link, for the agent to give the
  person once; when the same session goes on to a second box, one line with the wall's (`<people_url>/#wall`),
  once. `box_view` counts as given. Tracked per MCP session: the hub session for `/mcp`, the box session for
  `/mcp/<box>` (`tools.link_line`). The instructions carry one sentence for the setting in force
  (`tools.LINK_RULES`); `when_needed` and `never` add no line to results.
- **The sign-in check** (`trumanbox/logins.py`) is read-only and loads no page. A running box is asked over
  CDP (`Storage.getCookies`, one call); a sleeping one is not woken: its cookie database
  (`profile/Default/Network/Cookies`) is opened read-only (`immutable=1`; names and expiry are in clear). Per
  site it takes the cookies the browser would send there (and its subdomains'), drops expired ones, and judges:
  for known sites (Google, YouTube, GitHub, Microsoft, Facebook, Instagram, X, LinkedIn, Slack, Notion, Reddit,
  ChatGPT, Claude, Atlassian, Amazon) by their sign-in cookie (`SID`, `user_session`, `li_at`...); for others
  by names that look like a sign-in (`session`, `auth`, `token`, `logged_in`...; `PHPSESSID`, CSRF and bot-check
  cookies do not count). The state, worked out against the clock when it is read: `ok`; `expiring` when the
  longest-lived sign-in cookie ends within `TRUMANBOX_LOGIN_EXPIRING_HOURS` (48); `signed_out` (no cookies,
  the known sign-in cookie missing, GitHub's `logged_in=no`, or expired); `unknown` (cookies, none looks like a
  sign-in: the site may keep it elsewhere; or never checked). A session cookie counts as `ok` with no date.
  `logins` lists the box's sites, then its seen sites judged the same way, marked `"seen": true` (up to 10;
  5 in `boxes_list`), leaving out a seen site that is, contains or lies under a listed site (the same
  sign-in). So a box signed in to Google that nobody registered still says so, and an agent does not ask
  the person to sign in for nothing.
- **When it runs.** A check is kept with what identified the cookies then (the browser's websocket URL, new
  on every start; or the database's modification time) and is taken again when that changed (the box woke or
  restarted), when the sites changed, or after `TRUMANBOX_LOGIN_CHECK_MINUTES` (60); `box_info` accepts one up
  to 5 minutes old. `boxes_list` and `box_info` wait for it (milliseconds); the state document never does: it
  shows the last one and starts a new one in the background when out of date. A call that wakes a box starts
  one too. Nothing is visited or refreshed: keeping sessions alive is a later feature.
- A reset keeps notes and sites and forgets visits and the last check. Deleting a box with `--purge` removes
  the file with the rest of `boxes/<name>/`.

## Box secrets

Values the person stores per box and agents fill in by name without seeing them (`trumanbox/vault.py`; the
person's guide is [secrets.md](secrets.md), the gateway side is in [MCP.md](MCP.md#box-secrets-opaque-output)).

```json
{"v": 1, "secrets": {
  "rut": {"kind": "stored", "sites": ["https://app.example.com"], "any_site": false,
          "created": 1765500000, "updated": 1765500000, "value": "<base64: nonce 16 | ciphertext | tag 32>"},
  "shop": {"kind": "linked", "sites": ["https://shop.example.com"], "any_site": false,
           "command": ["pass", "show", "web/shop"], "shell": false, "env_file": null, "json_field": null,
           "mac": "<HMAC-SHA256 of the link>", "created": 1765500000, "updated": 1765500000}}}
```

- **Who writes.** Only the person: `trumanbox secret set|link|list|rm` (in the container, straight to the
  files) and, for stored secrets only, the cookie-only routes `GET /api/boxes/<box>/vault`, `PUT|DELETE /api/boxes/<box>/vault/<name>`. No MCP
  tool writes or reveals a value; the agent token gets `401` on these routes. Deleting a box deletes its
  secrets; a reset keeps them.
- **Cipher** (standard library only, as everything else): keys derived from the 32-byte master key with
  HMAC-SHA256; the keystream is HMAC-SHA256(enc key, nonce | counter) blocks (HMAC as a PRF in counter mode),
  and an HMAC-SHA256 tag covers the box, name and sites (as associated data), nonce and ciphertext
  (encrypt-then-MAC). A value copied to another box, renamed, or given wider sites by editing the file does
  not open.
- **Sites.** Origins (`https://host[:port]`), or `https://*.domain` for the domain and its subdomains. A secret
  needs sites, or `any_site` set explicitly (any https origin and `http://localhost`/`127.0.0.1`); `any_site`
  is part of the associated data. Never an opaque origin (`null`).
- **Linked secrets** (experimental). No value: `command` (argv, or one string run by `/bin/sh -c` when `shell`),
  optional `env_file` and `json_field`, authenticated by `mac` (HMAC with the vault key) so a command edited in
  the file is refused. `reveal` runs it (`vault.run_link`: standard input closed, standard error discarded,
  `LINK_TIMEOUT_S` 15 s, a minimal environment plus the env file, which must be 0600 and the daemon's) and keeps
  the value in a module dict for `LINK_TTL_S` (600 s, renewed by `vault.still_needed` when the scrubber finds
  it); `vault.values` adds those to the stored ones. Never on disk. Errors (`VaultUnavailable`) never carry
  the output.
- **Limits.** Names `[a-z0-9][a-z0-9_.-]{0,39}`; values 4 to 1000 characters, one line; 50 per box; 10 sites.
- **Requests.** `box_request_secret` adds `{box, name, site, note, created}` to `vault/_requests.json` (one per
  box and name, at most 20, 7 days); storing that secret (`_save`) or deleting the box clears it. The panel gets
  them in the state document (`secret_requests`, cookie only) and in `GET /api/boxes/<box>/vault`.
- **Passphrase (optional).** `trumanbox secret passphrase set` wraps the same random data key with a key derived
  from the passphrase (`hashlib.scrypt` n=2^15 r=8 p=1, or PBKDF2-SHA256 600,000) into `_key.json` and deletes
  `key`; never derived from the admin password. `vault.master_key()` then answers from `vault._unlocked`, filled by
  `vault.unlock` (panel `POST /api/vault/unlock`, or the CLI through it) and emptied by `lock`, the daemon's idle
  loop (`auto_lock_check`, N minutes after the last fill or change) or a restart. Locked: writes raise
  `VaultLocked` (`423`), fills answer `vault_locked`, and `values()` keeps what it learned while open, in memory,
  for the scrubber. Links are signed with `link_key` (clear, in `_key.json`) so they run while locked.
- **Sensitive actions.** `trumanbox/alerts.py`: each fill, and a submit by the same session within 2 minutes,
  appends `{at, kind, secret, origin, who, field}` to `events/<box>.json` (last 200). `alerts` in each box of the
  state document carries the newest 5 (the viewer shows new ones as a banner; the card shows the latest).
- **Backends.** `vault.backend()` returns the store named by `TRUMANBOX_VAULT_BACKEND` (only `local`). A backend
  implements `vault.Backend` (`list`, `reveal`, `put`, `remove`, `forget_box`, `values`); `reveal` and
  `values` are for the daemon only (typing and scrubbing). Other vaults plug in through linked secrets.

## Tabs of a session

What a session sees is its own windows (the CDP filter, "MCP tools"). On top of that, `tools._after_browser`:
`browser_tabs` results start with `Your tabs in box '<box>': N. Other sessions' tabs are not listed ...`;
when a session holds more than `TRUMANBOX_TAB_SOFT_CAP` (6) windows, the next result says so once per count,
suggesting to close tabs. `browser_navigate` acts in the current tab (Playwright's behaviour, kept); a new tab
is a new window. `box_release` and the end of a session close its windows.

**Lanes.** Subagents share their client's MCP session. Every `browser_*` tool and `box_release` take an
optional `lane` (a string, up to 64 characters): `Session.lane_session(lane)` gives a lane its own `Session`
(own id, CDP filter and Playwright child) under the client's (`parent`), so windows and the active tab are
keyed by (session, lane) and popups follow their opener's lane. No lane is the session itself. A lane shares
its parent's focus, exclusive lock (`owner_id`) and handoffs, touches the parent on every call, is never
"left behind", and ends with it. `box_release {lane}` closes that lane only; without `lane`, the session and
all its lanes. Details: [MCP.md](MCP.md#lanes-subagents-that-share-a-session).

## Chrome profiles

One `--user-data-dir` (`/data/boxes/<name>/profile/`) can hold several Chrome profiles (`Default`, `Profile 1`,
...), each with its own cookies, bookmarks, passwords and extensions. `trumanbox/profiles.py` reads them from
`Local State` (`profile.info_cache`: folder, name, `user_name` = the Google account signed in to Chrome,
`is_consented_primary_account` = sync on) and nothing else of the profile.

- **The pin.** `chrome_profile` in `config.toml`. The browser starts with `--profile-directory=<pin>`; with it,
  Chrome opens (and restores the windows of) that profile only. A box with no pin is pinned the first time its
  browser starts (`runtime._with_profile`) to `Local State`'s `profile.last_used` if that folder exists, else
  `Default`. Downloads folder, startup setting, set-aside sessions and the cookie reading of `logins` all use the
  pinned profile's folder.
- **What the flag does not do.** Measured with Chrome 159: CDP's default browser context (where
  `Target.createTarget` without `browserContextId` opens, which is where Playwright's pages go) is the profile of
  the window used last, and it changes while the browser runs: a person who opens or focuses another profile's
  window moves it there. `Target.createTarget` with the other profile's `browserContextId` is refused ("Failed to
  find browser context"): only contexts made over CDP can be named. So right after a start (when only the pinned
  profile is open) the runtime records the default context id with the browser's identity
  (`run/<box>/chrome-context.json`), and before each `Target.createTarget` of a session the CDP filter calls
  `runtime.keep_profile(box)`: if the default context is another one, it activates one of the pinned profile's
  tabs (`Target.activateTarget` makes that window the last used); if the pinned profile has no window left, it
  runs the browser once more with `--profile-directory=<pin>`, which asks the running browser for a window of it.
- **Changing it.** Panel only: `PATCH /api/boxes/<box>` with `chrome_profile` (one of `chrome_profiles`) or
  `chrome_sync`. A running browser is restarted (`runtime.restart_browser`: exits the normal way, cookies written,
  comes back with its windows). Agents' `box_update` does not take these keys.
- **`chrome_sync = false`.** `--disable-sync` on that box's command line, and `profile.add_person_enabled = false`
  in that box's `Local State` (the pref the `BrowserAddPersonEnabled` policy sets), written while the browser is
  stopped and removed again when sync goes back on. Chrome's managed policies (`/etc/opt/chrome/policies/managed`,
  `/etc/chromium/policies/managed`) are one directory for every box, and Linux has no per-user policy, so they
  are not used for this. `BrowserSignin` is never touched: it can sign people out of Google.

## Pace

Each box has `pace`: `"natural"` (default) or `"fast"`, set in the panel, with `PATCH /api/boxes/<box>`, or
by an agent with `box_update` (which, unlike autonomy, it may change on its own), and per call with the `pace`
argument of the navigate, click and type tools. At `natural` the gateway pauses before those tools as a person
would (`trumanbox/mcp/pace.py`, numbers in [MCP.md](MCP.md#natural-pace)); `TRUMANBOX_PACE=fast` turns it off
for every box. Saved in `config.toml` only when it is `"fast"`.

## Settings file

`trumanbox/settings.py` declares every setting once (`SPEC`: key, type, default, limits, environment variable,
per box, readable by agents, security, when it applies). From that table come the JSON Schema
(`docs/settings.schema.json`, checked by a test), the panel's form, `trumanbox settings` and the defaults. Order:
`TRUMANBOX_*` > `settings.json` `boxes.<box>` > `settings.json` > `config.toml` > default. `config.load()` puts
settings.json's values over config.toml's (`screen`, `idle_sleep_minutes`, `memory_pressure_percent`, and the pinned
box fields `pace`, `autonomy`, `show_pointer`, `idle_sleep_minutes`) and `config.save()` writes back what config.toml
had, so a pinned value never lands in config.toml. `config.update_box` raises `config.Pinned` (HTTP `409`, MCP
`setting_pinned`) for a pinned field. The file is read again when its size or modification time changes; nothing
in it can stop the daemon (unknown keys warn, wrong values fall back, all logged once per version of the file). A
module that owns a new setting adds one `Setting` to `SPEC` (or calls `settings.register`) and reads it with
`settings.get(key, box)`.

## Activity log

`trumanbox/activity.py`. `mcp/http.py` adds a done-callback to every `tools/call` task, which writes one line with
`activity.record`: `time, box, session, client, tool, origin, role, secret, files, action, pace, result, code, ms,
tokens`, built field by field from closed vocabularies (the origin from `browser_navigate`'s `url` or the result's
`Page URL:`, reduced to scheme, host and port; the role is a word from `ROLES` found in the element's description;
the secret's name only for `box_fill_secret` and `box_request_secret`). Nothing else from the arguments or the
result is read. Each line goes through the stored-secret scrubber, then one `write` on an `O_APPEND` file under a
lock. Files rotate at `activity.max_mb / 8`; the oldest go past `activity.max_mb` in total or `activity.max_days`
in age (checked on rotation, every minute while writing, and every 10 minutes from the daemon). Readers hold at most
one file in memory.

## Python package

```
trumanbox/config.py      Config, Box, load(), save()             shared, do not fork
trumanbox/secrets.py     passwords, tokens, panel sessions
trumanbox/runtime.py     start/stop/revive a box, screenshots, screen input
trumanbox/daemon.py      aiohttp app: mounts api, mcp, then the static panel; supervises the boxes
trumanbox/api.py         /api/*, the viewer page and its websocket proxy, static files
trumanbox/onboarding.py  the first-steps checklist: which of its milestones happened
trumanbox/memory.py      box memory: notes, sites, visits, seen_sites, owner_of
trumanbox/logins.py      the read-only sign-in check from cookies
trumanbox/cli.py         `trumanbox` command: status, add, rm, up, down, revive, sleep, setup, connect-info,
                        token, passwd, memory (see "Command line")
trumanbox/mcp/           MCP gateway: http.py, session.py, cdp_filter.py, windows.py, tools.py
trumanbox/web/           static panel (no build step)
```

Runtime dependencies: Python 3.11+, `aiohttp`. Node 22 with `@playwright/mcp` (pinned in `package.json`; the
gateway finds it in the repository's `node_modules`, in `/opt/trumanbox/node_modules`, or where
`TRUMANBOX_PLAYWRIGHT_MCP` points). No other Python packages.

### Interfaces between parts

```python
# trumanbox.config
cfg = config.load()                # Config
cfg.boxes["work"]                  # Box: name, index, purpose, autonomy, idle_sleep_minutes (None: default),
                                   #      display, vnc_port, cdp_port, rdp_port,
                                   #      dir, profile_dir, downloads_dir, output_dir, state_dir, user
cfg.idle_sleep(box)                # minutes after which this box sleeps (0: never)
cfg.public_url                     # "http://localhost:6900": prefix of every link and command
config.add_box(cfg, name, purpose) # validates the name, assigns the index; config.save(cfg) writes it
config.update_box(cfg, name, purpose=..., autonomy=..., idle_sleep_minutes=..., show_pointer=...)   # validated; then save
config.migrate()                   # once, when the daemon starts: see "Schema and updates"

# trumanbox.runtime  (all async unless noted; idempotent)
await runtime.ensure_host()        # once per process: runtime dirs, xrdp keys, sandbox test
await runtime.ensure_up(box)       # start whatever is not running, wake it if asleep; returns when CDP answers.
                                   # Every start of the browser restores the windows of its last session
await runtime.revive(box, wake=True)   # diagnose and restart only what is down; returns list[str] of actions
                                   # (wake=False: a sleeping box keeps sleeping, only screen and RDP are repaired)
await runtime.sleep(box, why="idle")   # stop the browser, keep screen and RDP; True if it went to sleep
await runtime.start_asleep(box)    # a new box: screen and RDP now, the browser on first use
runtime.asleep(box)                # sync. True while the box sleeps
runtime.sleep_info(box)            # sync. {"why", "since", "freed_mb"} of a sleeping box, {} otherwise
runtime.container_memory()         # sync. {"used_mb", "limit_mb", "percent"} of the whole container
runtime.touch(box, person=False)   # sync. somebody used the box: its idle clock starts again (person: viewer/RDP input)
runtime.person_seen(box)           # sync. time.time() of the last person input on its screen, or None (session reaper)
runtime.idle_seconds(box)          # sync. seconds since the last touch
runtime.screen_clients(box)        # sync. VNC connections to the box's screen: web viewers + RDP sessions
await runtime.glide_pointer(box, x, y, window, title="", person=False)   # see "The agent's pointer"
await runtime.memory_mb(box)       # PSS of the box's processes in MB (cached 10 s), None when nothing runs
await runtime.restart_browser(box) # a running browser exits and starts again (new Chrome profile settings)
await runtime.keep_profile(box)    # the pinned Chrome profile in front before a new tab: see "Chrome profiles"
await runtime.stop(box)            # stop it and remember it: the supervisor leaves it alone
await runtime.shutdown(box)        # stop its processes without marking it stopped (daemon exit)
await runtime.remove(box, purge=False)   # stop, delete the Linux user; the data stays unless purge
await runtime.reset(box)           # stop it and empty /data/boxes/<name>/ (profile, downloads, output, state);
                                   # user, password and configuration stay: start_asleep brings it back new
runtime.wanted(box)                # sync. False after an explicit stop
await runtime.status(box)          # {"display": bool, "browser": bool, "rdp": bool}
runtime.sandbox_enabled()          # sync. True/False once tested, None before
await runtime.screenshot(box, max_width=None)   # PNG bytes of the whole screen
await runtime.screen_click(box, x, y, button="left", double=False)
await runtime.screen_type(box, text)
await runtime.screen_key(box, keys)             # "ctrl+l", "Return"
await runtime.screen_scroll(box, direction, amount=3)
await runtime.vnc_connect(box)     # (reader, writer) on the box's Xvnc, already authenticated
runtime.BoxError                   # RuntimeError whose message is safe to show; the API answers 503

# trumanbox.memory  (sync; the daemon is the only writer)
memory.load(box) / memory.save(box, data)       # {"notes", "sites", "visits", "logins"}
memory.update(box, notes=..., sites=...)        # the person's edit, validated (ValueError, NoteRefused)
memory.add_note(box, text, replace=False, site=None)   # an agent's addition (NoteRefused, NotesFull, ValueError)
memory.record_visit(box, url)                   # an agent's page is there
memory.seen_sites(data) / memory.owner_of(host, {name: data}) / memory.forget_learned(box)

# trumanbox.logins
await logins.check(box, force=False, max_age_s=None)   # the memory, with a fresh check when out of date
logins.report(data) -> [{"site", "state", "expires", "why"}]   # state: ok, expiring, signed_out, unknown
logins.refresh_soon(box, spawn)                 # start a check in the background if out of date

# trumanbox.secrets
secrets.check_agent_token(token) -> bool        # the agent token or any box token
secrets.grant(token) -> Grant | None            # Grant(id, boxes): id "global" and boxes None for the agent
                                                # token (every box); a box token's id and frozenset of names
secrets.agent_token() -> str                    # "tb_..."
secrets.new_box_token(boxes, label="") -> {"id", "token", "label", "boxes", "created"}   # token shown once
secrets.box_tokens() -> [{"id", "label", "boxes", "created"}]    # never the token or its hash
secrets.revoke_box_token(id) -> bool
secrets.forget_box(name)                        # a deleted box: its password goes, and it leaves every token
secrets.box_password(name) -> str               # 8 characters, created on first use
secrets.MIN_ADMIN_PASSWORD                      # 8
secrets.new_session() / check_session(value) / end_session(value)   # the panel cookie, kept server-side

# trumanbox.vault  (sync; values never leave the daemon)
vault.backend() -> Backend                      # .list(box) -> [{"name", "sites", "created", "updated"}]
                                                # .put(box, name, value, sites) / .remove(box, name) / .forget_box(box)
                                                # .reveal(box, name) -> str, .values(box) -> [(name, value)]
vault.names(box) -> [{"name", "sites"}]         # what agents may see
vault.site_allows(sites, origin) -> bool
vault.VaultError                                # ValueError; its message never holds a value

# trumanbox.mcp
mcp.setup(app, *, runtime=None, secrets=None, manager=None) -> Gateway
                                   # adds /mcp and /mcp/<box> to the aiohttp app; the keyword arguments
                                   # replace trumanbox.runtime / trumanbox.secrets / trumanbox.api (the
                                   # functions that create and change boxes) in tests
mcp.sessions(box_name)             # list[{"id", "client", "windows", "busy", "last_used", "has_focus", "lane", "parent"}]
mcp.focus(box_name)                # {"who", "kind", "reason", "until", "session", "needs_person"} or None
mcp.usage(box_name)                # {"tokens", "calls", "top"}: tokens agents spent on the box today, estimated
await mcp.take_focus(box_name, who, minutes)    # a person entered (who: "viewer" or "rdp");
                                                # minutes <= 0 gives the screen back
await mcp.box_slept(box_name)      # the box went to sleep: stop its sessions' Playwright processes
await mcp.box_reset(box_name)      # the box is about to be wiped: end its sessions, forget its focus and lock
await mcp.retire_idle(min_idle_s)  # memory is short: stop the Playwright processes of quiet sessions
mcp.BoxError                       # tool failure with a stable .code (docs/MCP.md, "Errors")
```

## HTTP surface

| Route | Auth | What |
|---|---|---|
| `GET /` and any other path | none | The panel's static files (`trumanbox/web/`; `/#wall` is the wall: every awake box from `screenshot.png`, about once a second, no VNC connection, and under each box one picture per agent session from `sessions/<id>/screenshot.jpg` when it has two or more); `/novnc/*` is the vendored noVNC |
| `GET /api/health` | none | `{ok: true, version}`. Liveness for Docker and scripts |
| `GET /api/state` | none before setup; then cookie or bearer | The state document, below |
| `POST /api/setup` | none, first run only | `{admin_password, generated?, boxes:[{name, purpose?, autonomy?, idle_sleep_minutes?}]}` → `{ok, agent_token, mcp_url, commands, boxes:[<secrets>]}` and the session cookie. `generated: true` marks the password as made up by a script, so the panel offers to replace it. `409` once done |
| `POST /api/login` | password | `{password}` → session cookie (`HttpOnly`, `SameSite=Strict`) |
| `POST /api/logout` | cookie | Ends the session on the server: the cookie, and any copy of it, stops working |
| `POST /api/password` | cookie | `{current, password}` → a fresh cookie; every other panel session ends. `403` when `current` is wrong, `400` when the new one is too short. |
| `POST /api/password/keep` | cookie | Keep the generated password: the panel stops offering to replace it |
| `POST /api/onboarding/dismiss` | cookie | Hide the first-steps checklist for good |
| `GET /api/agent` | cookie | `{agent_token, mcp_url: ".../mcp", server: "trumanbox", commands}`: how to connect an agent, below. Works with zero boxes |
| `POST /api/boxes` | cookie | Create `{name, purpose?, autonomy?, idle_sleep_minutes?}` → `201 {ok, name, index, ...<secrets>}` |
| `DELETE /api/boxes/<box>` | cookie | Remove the box (keeps its data unless `?purge=1`) |
| `PATCH /api/boxes/<box>` | cookie | Change `{purpose?, autonomy?: "ask"\|"full", idle_sleep_minutes?: int\|null, show_pointer?, notes?: str, sites?: [str], chrome_profile?: str, chrome_sync?: bool}` (the two `chrome_*` restart a running browser and answer `restarted`); only the keys sent change, `null` goes back to the default, `0` never sleeps → `{ok, box: <the box as in the state document>}`. `400` on anything else (a refused note included; nothing is written then) |
| `POST /api/boxes/<box>/reset` | cookie | Wipe the box and bring it back as new (`runtime.reset`, then asleep until first use): same name, settings, index (ports) and password. Its MCP sessions end first → `{ok, actions: [str], box: <the box as in the state document>}` |
| `GET /api/tokens` | cookie | `{tokens: [{id, label, boxes, created}]}`: the box tokens, never the tokens themselves |
| `POST /api/tokens` | cookie | `{boxes: [name, ...], label?}` → `201 {ok, id, token, label, boxes, created, mcp_url, server, commands}`. The token is in this answer only. `400` for no boxes or a box that does not exist |
| `DELETE /api/tokens/<id>` | cookie | Revoke a box token; its next request is refused. `404` when there is no such token |
| `POST /api/boxes/<box>/{start,stop,revive,sleep}` | cookie or bearer | Lifecycle → `{ok, actions: [str], status: {display, browser, rdp, asleep}}`. `start` and `revive` wake a sleeping box; `sleep` answers `409` while the box is in use unless `?force=1` |
| `GET /api/boxes/<box>/screenshot.png?w=480` | cookie or bearer | Screen thumbnail (PNG). `409` when the box has no screen up. Does not wake a sleeping box (its screen is up and empty) |
| `GET /api/boxes/<box>/sessions/<id>/screenshot.jpg?w=320` | cookie | One MCP session's tab (the one it used last), captured from Chromium (`Page.captureScreenshot`), so it shows a window under others and raises nothing. JPEG, 120 to 1600 px wide, shared for 2 s between panels. `404` (`no_window`) for a session with no window in that box; `409` when the capture fails. The panel shows one per session under a box's screen when the box has two or more |
| `GET /api/boxes/<box>/secrets` | cookie | The secrets document, below |
| `GET /api/boxes/<box>/vault` | cookie | Box secrets: `{box, backend, secrets: [{name, kind, sites, any_site, created, updated}]}` (links add `command`, `shell`, `env_file`, `json_field`), never a value |
| `PUT /api/boxes/<box>/vault/<name>` | cookie | `{value, sites: [origin] \| "a, b"}` or `{value, any_site: true}` store or replace → `{ok, box, secret: {...}}`. `400` when the name, value or a site is not valid, when neither sites nor `any_site` is given, or for any other field (links are CLI only); `423` while a passphrase vault is locked |
| `DELETE /api/boxes/<box>/vault/<name>` | cookie | Delete a secret. `404` when there is none |
| `DELETE /api/boxes/<box>/secret-requests/<name>` | cookie | Dismiss an agent's request for a secret. `404` when there is none. Storing the secret also clears it |
| `GET /api/boxes/<box>/events?limit=50` | cookie | The box's sensitive actions, newest first: `{box, events: [{at, kind, secret, origin, who, field}]}` |
| `GET /api/vault`, `PATCH /api/vault` | cookie | Vault passphrase state `{passphrase, locked, auto_lock_minutes, auto_lock_fixed, locks_at}`; PATCH `{auto_lock_minutes}` (`auto_lock_fixed`: settings.json or the environment set it, and that wins) |
| `GET /api/settings` | cookie | `{path, exists, text, problems: [{level, key, message}], spec: [...], schema_url, effective: {key: {value, source}}, boxes: {box: {key: {value, source}}}}`. `source` is `env`, `box`, `file`, `config` or `default` |
| `PUT /api/settings` | cookie | `{text}` replaces the file, or `{set: {key: value}, unset: [key], box?}` changes keys. `400 {error, problems}` and nothing written when a value is wrong; unknown keys are kept (warnings). The answer is the document of `GET` |
| `POST /api/settings/validate` | cookie | `{text}` → `{ok, problems}`, nothing written |
| `PUT /api/update-seen` | cookie | `{version, url}`: the latest release the panel saw on GitHub (`version` like `0.3.1`, `url` under `https://github.com/NicolasCarrasco/trumanbox/`; else `400`). `{ok, stored}`; `stored` is false when `update_check` is off. Never an agent or box token |
| `GET /api/activity?box=&agent=&tool=&errors=1&since=2h&limit=200` | cookie | `{entries: [line, newest first], agents, tools, enabled, max_mb, max_days, size_bytes, files}` |
| `GET /api/activity.jsonl` (same filters) | cookie | The matching lines, oldest first, as a download |
| `DELETE /api/activity?box=` | cookie | Delete every line, or one box's → `{ok, removed}` |
| `POST /api/vault/unlock`, `POST /api/vault/lock` | cookie | `{passphrase, auto_lock_minutes?}` unlock (`403` wrong passphrase, `429` after 10 wrong in 5 min) / lock now |
| `GET /viewer/<box>` + `WS /api/boxes/<box>/vnc` | cookie | noVNC on the box's screen. Without the cookie the page redirects to `/?next=/viewer/<box>`. Touch input is the viewer's own (`web/touch.js`), not noVNC's gesture handler: pinch zooms the view, not the box |
| `POST /mcp` (and `GET`/`DELETE` where the protocol version needs them) | bearer | MCP Streamable HTTP: the one server for every box ([MCP.md](MCP.md)) |
| `POST /mcp/<box>` | bearer | The same protocol limited to one box (advanced, [MCP.md](MCP.md)) |

Bearer is an agent token (`Authorization: Bearer tb_...`), see "Agent tokens". Every state-changing route and
the websocket validate the `Origin` header when present. Errors are `{"error": "<message>"}` with a 4xx/5xx status.
Published ports bind to `127.0.0.1` unless `TRUMANBOX_BIND` says otherwise.

### Agent tokens

Two kinds, both `tb_` followed by 43 URL-safe characters, both accepted wherever the table says bearer:

- **The agent token** (`agent_token` in `secrets.json`, in clear because the panel shows it): every box, and
  `box_create`. It is what the panel, the installers, `setup` and `connect-info` hand out. `token --rotate`
  replaces it.
- **Box tokens** (`box_tokens`: `{id: {sha256, boxes, label, created}}`), made with `trumanbox token add` or
  `POST /api/tokens`. Only the SHA-256 of each is stored, so the token is shown once. A box token reaches only
  its `boxes`:
  - over MCP: `instructions`, `tools/list`, `boxes_list` and every `box` argument see only those boxes; any
    other name is `unknown_box`, exactly like a box that does not exist; `box_create` is not listed and
    answers `not_allowed`; `/mcp/<box>` is `404` for a box out of reach. `box_update`, `box_sleep`,
    `box_wake` and every per-box tool work on its own boxes.
  - over HTTP: `GET /api/state` lists only its boxes; the bearer box routes answer `404` for any other box.
    Cookie-only routes (`/api/agent`, `/api/tokens`, creating, deleting and resetting boxes, secrets) stay
    closed to every token.
  - Every MCP session remembers the token that opened it (`Grant.id`) and is served to that token only; a
    stateless session's `Trumanbox-Session` name is kept per token. A revoked token is refused on its next
    request (`401`), and its sessions are reaped as idle.
  - Deleting a box removes its name from every box token (`secrets.forget_box`): a box made later with the
    same name is not reached by an old token. A token left with no boxes still authenticates and sees nothing.
    Resetting a box does not touch tokens.

The agent token keeps working exactly as before; an installation that never makes a box token behaves as
0.2.0 did. Making, listing and revoking box tokens has no panel screen yet (CLI and API only).

### The friendly address

People are shown `http://trumanbox.localhost:6900` instead of `http://localhost:6900`: browsers resolve every
`*.localhost` name to the loopback address by themselves, so it needs no hosts file and no port 80, and it
gives the panel a name of its own in the address bar, the history and the password manager. It is used
wherever an address is meant for a person (`people_url` in the state document, `panel_url`, every
`viewer_url`, the installer's last message) and only when `public_host` is `localhost`; a configured host
is shown as it is. Agents and RDP clients keep plain `localhost` (`mcp_url`, `rdp`), because not every
HTTP library or RDP client resolves `*.localhost`. Both names are accepted in `Origin` checks, and a
cookie set on one is not sent to the other: a person signs in on the name they use.

### The state document (`GET /api/state`)

Before the setup wizard has run, anyone gets `200`:

```json
{"version": "0.1.0", "setup_done": false, "authenticated": false,
 "min_admin_password": 8, "max_boxes": 10, "boxes": []}
```

After setup, a request without the cookie or the bearer token gets `401` with
`{"error", "version", "setup_done": true, "authenticated": false, "min_admin_password", "max_boxes"}`
and no boxes. With either credential:

```json
{"version": "0.1.0", "setup_done": true, "authenticated": true,
 "min_admin_password": 8, "max_boxes": 10, "sandbox": false,
 "public_scheme": "http", "public_host": "localhost", "public_port": 6900, "public_rdp_base": 3389,
 "public_url": "http://localhost:6900", "people_url": "http://trumanbox.localhost:6900",
 "password_generated": false,
 "onboarding": {"viewer": true, "agent": true, "task": false, "dismissed": false},
 "idle_sleep_minutes": 30, "memory_mb": 1250.9,
 "memory": {"used_mb": 1410.2, "limit_mb": 4096.0, "percent": 34.4, "pressure_percent": 80},
 "boxes": [{
   "name": "work", "purpose": "Work accounts", "index": 1, "rdp_port": 3390,
   "notes": "Company Google account", "sites": ["mail.google.com"],
   "site_notes": {"accounts.google.com": "Pick the company account"}, "image_quality": "normal",
   "chrome_profile": {"dir": "Profile 1", "name": "ana@example.com", "account": "ana@example.com", "sync": true},
   "chrome_profiles": [{"dir": "Default", "name": "Person 1", "account": "", "sync": false},
                       {"dir": "Profile 1", "name": "ana@example.com", "account": "ana@example.com", "sync": true}],
   "chrome_sync": true,
   "tokens": {"tokens": 48210, "calls": 63, "top": [{"tool": "browser_snapshot", "tokens": 30120}]},
   "seen_sites": [{"site": "mail.google.com", "last_used": "2026-12-12"}],
   "logins": [{"site": "mail.google.com", "state": "ok", "expires": "2027-06-30 00:13", "why": "sign-in cookie found"}],
   "logins_checked": "2026-12-12 10:40:07",
   "autonomy": "ask", "idle_sleep_minutes": 30, "idle_sleep_default": true, "show_pointer": true, "memory_mb": 612.4, "freed_mb": null,
   "status": {"up": true, "stopped": false, "asleep": false, "fresh": false,
              "display": true, "browser": true, "rdp": true},
   "sessions": [{"id": "a1f3c9d2", "client": "claude-code 2.1", "windows": 2, "busy": false,
                 "last_used": 1765400000.0, "has_focus": true}],
   "focus": {"who": "claude-code 2.1 (session a1f3c9d2)", "kind": "agent", "reason": "requested by the session",
             "until": 1765400600.0, "session": "a1f3c9d2", "needs_person": false}
 }]}
```

- `rdp_port` is the port on the host (`public_rdp_base + index`).
- `notes`, `sites`, `seen_sites`, `logins` and `logins_checked` are the box memory ("Box memory and sign-ins").
  `logins` is the last check: the state document never waits for one.
- `password_generated` is true while the admin password is the one `trumanbox setup --generate` made up: the
  panel then offers, once, to replace it (`POST /api/password`) or to keep it (`POST /api/password/keep`).
- `onboarding` drives the first-steps checklist in the bay. Each key turns true once and stays
  (`<data>/onboarding.json`): `viewer` when a person opened a box's viewer, `agent` when an MCP client
  listed the tools, `task` on the first `browser_*` call, `dismissed` when the person closed the checklist.
- `status.display`, `.browser`, `.rdp`: what answers right now. `up` is `display and browser` (an agent can
  work; RDP is optional). `stopped` is true after an explicit stop: the supervisor will not restart it.
  `asleep` is true while the browser is stopped to save memory (then `browser` and `up` are false, `display`
  and `rdp` stay true); the next use wakes it. `fresh` is true while a new box has never started its
  browser. See "Sleep".
- `autonomy` is `"ask"` or `"full"`. `idle_sleep_minutes` is the limit that applies to this box (`0`: never)
  and `idle_sleep_default` says whether it is the installation's (the top-level `idle_sleep_minutes`) or the
  box's own. `memory_mb` is what the box uses now (`null` when nothing runs); the top-level `memory_mb` is
  the sum over the boxes. `freed_mb` is what a sleeping box gave back when it went to sleep (`null` when
  awake, or for a box that never started). The top-level `memory` is the whole container (daemon, boxes,
  Playwright processes) against its limit, and the percentage at which idle boxes are put to sleep.
- `sessions[]`: the open MCP sessions, most recently used first. `id` is a short public id (never the
  `Mcp-Session-Id`), `windows` a count, `busy` whether a call is running, `last_used` epoch seconds.
- `focus` is `mcp.focus(box)`: `null`, or who holds the screen. `kind` is `"person"` (`who` is `"viewer"` for
  somebody in the web viewer or `"rdp"` for somebody connected by RDP; `session` is `null`) or `"agent"`
  (`session` is that session's `id`). `needs_person` is true while a session that called `box_view` holds
  the screen waiting for somebody (released with `box_focus release` or `box_release`). `until` is epoch seconds. There is no other shape; clients do not
  guess. An agent's `screen_*` call shows up here for a few seconds (`reason: "screen tools"`).

### The secrets document (`GET /api/boxes/<box>/secrets`)

What a person needs to reach one box's screen. Nothing in it is for agents.

```json
{"box": "work", "password": "<8 chars>",
 "rdp": {"host": "localhost", "port": 3390, "address": "localhost:3390", "username": "work", "password": "<8 chars>"},
 "viewer_url": "http://trumanbox.localhost:6900/viewer/work",
 "commands": {"rdp_windows": "mstsc /v:localhost:3390",
              "rdp_freerdp": "xfreerdp /v:localhost:3390 /u:work /p:... /cert:tofu"}}
```

### Connecting an agent (`GET /api/agent`)

One MCP server, named `trumanbox`, reaches every box. `commands` holds strings ready to copy, with real line
breaks and the real token, and it is the only place the connect commands are written
(`connect_commands` in `trumanbox/api.py`): the panel, `trumanbox setup`, `trumanbox connect-info` and the
installers all read it.

```json
{"agent_token": "tb_...", "mcp_url": "http://localhost:6900/mcp", "server": "trumanbox",
 "commands": {
   "claude":      "claude mcp add --transport http -s user trumanbox http://localhost:6900/mcp --header \"Authorization: Bearer tb_...\"",
   "codex":       "[mcp_servers.trumanbox]\nurl = \"http://localhost:6900/mcp\"\nbearer_token_env_var = \"TRUMANBOX_TOKEN\"",
   "codex_env":   "export TRUMANBOX_TOKEN=tb_...",
   "mcp_json":    "{\"mcpServers\": {\"trumanbox\": {\"type\": \"http\", \"url\": \"http://localhost:6900/mcp\", \"headers\": {\"Authorization\": \"Bearer tb_...\"}}}}",
   "claude_headless": "--allowedTools \"mcp__trumanbox\"",
   "codex_headless":  "default_tools_approval_mode = \"approve\"",
   "plugin":      "claude plugin marketplace add NicolasCarrasco/trumanbox\nclaude plugin install trumanbox@trumanbox"}}
```

| Key | Client | Where it goes |
|---|---|---|
| `claude` | Claude Code | a terminal (`-s user`: available in every project) |
| `codex` + `codex_env` | OpenAI Codex CLI | `~/.codex/config.toml`, and the shell profile. The token is not in the TOML |
| `mcp_json` | any other client that reads an `mcpServers` JSON | that client's configuration file |
| `claude_headless`, `codex_headless` | runs without a person (`claude -p`, `codex exec`) | a flag for the command; a line inside the `[mcp_servers.trumanbox]` table |
| `plugin` | Claude Code | a terminal: installs the optional side panel |

A key `<client>_env` or `<client>_headless` belongs with `<client>` and is not a client of its own. Three
forms are kept on purpose: other clients read the JSON one. Tools read `mcp__trumanbox__browser_navigate`.

## Command line

`trumanbox` runs where the data directory is readable, which in practice is inside the container:
`docker exec trumanbox trumanbox <command>`. It proves who it is to the daemon with the secrets file.

| Command | What |
|---|---|
| `status [--json]` | One line per box: `display=ok browser=ok rdp=ok sessions=N`. A sleeping box, and a new one before its first use, reads `browser=asleep` and `(asleep: wakes on use)`; `DOWN` is only for what should be running. `--json` prints the state document |
| `add <name> [purpose]`, `rm <name> [--purge]` | Create or remove a box |
| `reset <name>` | Wipe the box and bring it back as new, same name, settings, ports and password (`POST /api/boxes/<box>/reset`) |
| `up [box...]`, `down [box...]`, `revive <box...>`, `sleep <box...>` | Lifecycle, as the API routes of the same names (`up` is `start`, `down` is `stop`) |
| `memory <box> [--notes T \| --notes-file F] [--sites "a, b"] [--json]` | Show the box memory and its sign-ins; with options, replace notes and/or sites |
| `token [--rotate]` | Print (or replace) the agent token |
| `token add <box...> [--label L] [--json]`, `token list [--json]`, `token revoke <id>` | Box tokens: make one (printed once, with the connect commands), list them (never the token), revoke one |
| `secret set <box> <name> (--site ORIGIN ... \| --any-site) [--stdin]`, `secret link <box> <name> (--site ... \| --any-site) --from COMMAND [--shell] [--env-file F] [--json-field F] [--no-check]`, `secret list [box] [--json]`, `secret rm <box> <name>` | Box secrets. `set` reads the value from standard input (final newline dropped) or a hidden prompt typed twice; never from an argument. `link` stores the command and runs it once to check it. Nothing prints a value |
| `settings show [--box B] [--json]`, `settings get <key> [--box B]`, `settings set <key> <value> [--box B]`, `settings unset <key> [--box B]`, `settings path`, `settings validate [FILE] [--json]` | settings.json, directly on the file (works with the daemon stopped; the daemon reads it again when it changes). `validate` exits 1 on errors |
| `activity [--box B] [--agent A] [--tool T] [--errors] [--since 2h] [--limit N] [--follow] [--json]` | The activity log, oldest of the selection first; `--follow` keeps printing new lines |
| `passwd [--stdin]` | Set the admin password; signs everyone out of the panel |
| `setup` | First-run setup without the browser wizard, below |
| `connect-info [--json]` | How to reach every box, below |

### `trumanbox setup` and `trumanbox connect-info`

For installations done by a script or by an AI agent on somebody's behalf: everything the wizard does, from
`docker exec`, and everything needed afterwards in one document.

```
trumanbox setup (--generate | --admin-password-file FILE) [--boxes NAME[=PURPOSE],...] [--lang en|es]
               [--wait SECONDS] [--json]
trumanbox connect-info [--json]
```

- `--generate` makes up the admin password and prints it, this once (`admin_password` in the JSON). With
  `--admin-password-file` the password is the first line of the file (`-` reads standard input, so
  `docker exec -i trumanbox trumanbox setup --admin-password-file - < file` works) and is never printed.
- `--boxes` is a comma-separated list (default: one box named `work`; `""` creates none). Each item is a
  name, or `name=what the box is for` (no commas in it):
  `--boxes "work=Company mail and docs,personal=Personal accounts"`. The purpose is what `box_info` and
  the MCP instructions show, and how an agent with several boxes picks one. Without one, the names `work`,
  `personal` and `qa` get a default ("Work accounts: company mail, documents and tools", "Personal
  accounts", "Clean browser with no logins, for testing"; `trumanbox add` does the same) and any other name
  gets none; `--lang es` writes those defaults in Spanish. Autonomy and sleep keep their defaults; change them later in the panel or with
  `PATCH /api/boxes/<box>`.
- It waits up to `--wait` seconds (default 90, `0` does not wait) until each box is ready, and says per box
  whether it is (`up`): its screen is up and its browser either answers or, as for every new box, waits
  asleep for the first use. Right after `setup`, `trumanbox status` therefore reads
  `display=ok browser=asleep rdp=ok` for each box: that is the healthy state.
- It works once. If the setup was already done it changes nothing, prints
  `trumanbox: setup was already done ...` on standard error and exits `1`; so do a password shorter than
  8 characters and an invalid box name (nothing is written). `connect-info` exits `1` before the setup.
- Without `--json` both print the same facts as readable lines.

```json
{"admin_password": "<only from setup --generate>",
 "setup_done": true,
 "panel_url": "http://trumanbox.localhost:6900",
 "agent_token": "tb_...",
 "mcp_url": "http://localhost:6900/mcp",
 "commands": {"claude": "claude mcp add ...", "...": "the same keys as GET /api/agent"},
 "boxes": [{
   "name": "work", "purpose": "Work accounts: company mail, documents and tools", "autonomy": "ask",
   "up": true,
   "viewer_url": "http://trumanbox.localhost:6900/viewer/work",
   "rdp": {"host": "localhost", "port": 3390, "address": "localhost:3390", "username": "work", "password": "<8 chars>"}}]}
```

`up` is only in the output of `setup`; `admin_password` only with `--generate`. Addresses follow
`public_host`, `public_port` and `public_rdp_base`, so a container published on other ports is started with
`TRUMANBOX_PUBLIC_PORT` (and `TRUMANBOX_PUBLIC_RDP_BASE`) and prints the right ones. The document holds the
agent token and every box's password: treat it like the accounts signed in on those boxes.

## MCP tools

The server at `/mcp` exposes five tools that manage the installation, and every tool of a box with a
required `box` argument:

| Tool | What |
|---|---|
| `boxes_list` | The running `version`, and every box: name, purpose, `sites`, `seen_sites` (5), `note` (first line of the notes), `logins`, `secrets` (names), autonomy, pace, state (`running`, `asleep`, `stopped`, `down`), memory, who is using it, viewer URL, RDP address; `update: {version, url}` when the panel saw a newer release. Wakes nothing |
| `box_create` | `{name, purpose?, autonomy?, pace?}` a new box, asleep until its first use, usable in the same session |
| `box_update` | `{box, purpose?, sites?, autonomy?, pace?, idle_sleep_minutes?}`; `sites` replaces the box's whole list of sites |
| `box_sleep`, `box_wake` | `{box}` stop or start the box's browser; logins and open pages are kept |
| `browser_*` | `{lane?, ...}` Everything `@playwright/mcp` exposes but `browser_run_code_unsafe`, filtered so a session (or its lane) only sees its own tabs and never the browser's credential pages. `browser_snapshot` is compact unless `full: true` (`changes: true`: a diff); `browser_take_screenshot` adds `quality` and `region` (docs/MCP.md, "Token use") |
| `box_info` | Box name, purpose, `box_notes`, `sites`, `seen_sites`, `logins`, `logins_checked`, `secrets` (`[{name, sites}]`), autonomy, pace, `settings` (the values agents may read, never a security setting), paths, viewer URL, RDP address, state, who else is using it. Never wakes the box |
| `box_note` | `{note?, site?, replace?, scope?}` add a dated line to the box's notes (or rewrite them) and/or a site; with `scope: "site"`, `note` is about `site` only (`site_notes`, 500 characters per site; an empty note with `replace` removes it). Refuses secrets (`note_refused`), `notes_full` past 2000 characters. Wakes nothing, opens no session |
| `box_secrets` | Names and sites of the box's secrets, never values. Wakes nothing, opens no session |
| `box_fill_secret` | `{name, target, element?, pace?}` type a stored secret into a field (ref or CSS selector) key by key, only on the secret's sites → `{filled, field, origin, holds_value}`, never the value. Records a sensitive action; `vault_locked` while a passphrase vault is locked |
| `box_request_secret` | `{name, site, note?}` ask the person for a secret: → `{url, ...}`, the panel's form filled in. Never a value. Wakes nothing, opens no session |
| `box_release` | `{lane?}` Close this session's windows in that box (lanes included); without `box`, in every box it used; with `lane`, only that lane's |
| `box_view` | Bring a person in: give them the viewer link and hold the screen focus |
| `box_focus` | `{action: "acquire" \| "release"}` bring this session's window to the front |
| `box_exclusive` | `{action: "acquire" \| "release"}` rare: block other sessions |
| `box_revive` | Restart whatever is down |
| `screen_capture`, `screen_click`, `screen_type`, `screen_key`, `screen_scroll` | Real mouse and keyboard on the box screen (works when CDP does not). `screen_capture {quality?, full?}` is 1280 px JPEG by default; `screen_click` takes that image's pixels |

Every tool result is scrubbed of stored secret values before it is sent ("Box secrets"; [MCP.md](MCP.md#box-secrets-opaque-output)).
There is no tool that deletes or resets a box and none that reads a password or the token: both destroy saved
logins, so they stay with the person (panel, `trumanbox rm`, `trumanbox reset`). With a box token every tool
is limited to its boxes (see "Agent tokens"). With no boxes only the five management tools are
listed, and the list grows when the first box is created (`notifications/tools/list_changed`).

Rules carried over from the private original, which the tests must keep proving:

- A session never sees or touches another session's tabs. New tabs open as new windows.
- Popups and `_blank` windows belong to the session that opened them (`openerId`).
- `Browser.close` never reaches Chromium. Closing a session closes only its windows, never the last one.
- Agents never reach the browser's credential pages (`mcp/guard.py`): the CDP filter refuses `Page.navigate` and
  `Target.createTarget` to internal pages outside a short allowlist (new tab, history, downloads, version) and to
  `passwords.google.com`, and closes an own tab whose main frame gets there anyway (`Page.frameNavigated`,
  `Target.targetInfoChanged`), refusing reads, scripts and input on it until it is gone. `screen_*` calls refuse
  while any tab shows saved credentials (`credentials_page_open`), and one that brings such a page up gets it
  closed and the clipboard emptied (`page_not_allowed`). `browser_file_upload` refuses the profile and state
  directories; `browser_run_code_unsafe` is not listed (`session.hidden_tools()`; the setting `allow_run_code`).
  The person, through the viewer or RDP, opens all of them: no browser policy is used.
- The screen has one focus holder at a time, and it expires. `box_focus` and `box_view` hold it for
  `focus_minutes` (10). A `screen_*` call holds it only while it runs, plus 5 s for the same session's next
  call; another session's `screen_*`, `box_focus` or `box_view` waits for such a short hold (up to 20 s)
  instead of failing. Every `screen_*` call first puts its own session's window on top, so the mouse and
  keyboard land on that session's page.
- A person always wins the screen: opening the viewer takes the focus at once, connecting by RDP within
  about 6 s (measured: 4 to 6 s, since the 3 s loop must see the client on two passes in a row; on a
  sleeping box the browser is up 2 to 3 s after connecting and the focus is theirs after 8 to 9 s); it is renewed while they stay, and it goes back to the agents when the last person
  leaves that box. Against a person, agents' `screen_*` calls fail at once with `focus_held`. Focus and the
  exclusive lock do not survive a daemon restart.
- After a crash only read-only or idempotent calls are retried. A click is never repeated blindly.

## Security model

- Cookies are credentials. A profile directory is as sensitive as the passwords of every account logged in there.
- Chromium runs with `--password-store=basic`: cookies and the passwords the browser saves are encrypted with a
  fixed public key, so file permissions are their only protection at rest. Agents cannot open the pages that
  show saved passwords nor upload profile files (see "MCP tools").
- All sessions of a box act as the same person. Use separate boxes for separate identities.
- The agent token reaches every box; a box token only its boxes, enforced on every MCP and API request
  (see "Agent tokens").
- The RDP password is the box's VNC password: 8 random characters, the VNC protocol limit.
- Autonomy (`ask` / `full`) is an instruction to the agent, not an enforced gate (see "Autonomy").
- Box secrets are hidden from the model, not from the page: results are scrubbed of stored values and password
  fields, screenshots are not, and an agent bent on extracting a typed value from the page can (see "Box
  secrets").
- No stealth patches, no captcha solvers. The browser is an unmodified Chromium that a person can take over at
  any moment through the viewer or RDP.

### The Chromium sandbox

Chromium isolates each site's renderer in a sandbox built from Linux user namespaces. Docker's default
seccomp profile refuses to create them, so with a plain `docker run` the sandbox **cannot** work, and
TrumanBox, which tests for it at start-up, runs Chromium with `--no-sandbox`. The state document says which:
`"sandbox": true | false`.

| How the container runs | Sandbox | What protects the profile from a malicious page |
|---|---|---|
| plain `docker run` (the quick start) | off | the renderer itself, the box's unprivileged Linux user, the container |
| `--security-opt seccomp=docker/seccomp.json` (the default in `docker/compose.yaml`, and what `install.sh` runs) | on | all of the above plus Chromium's sandbox |

Both installers download the profile next to the user's configuration (`~/.config/trumanbox/seccomp.json`,
or `%LOCALAPPDATA%\trumanbox` on Windows); if they cannot, or Docker refuses it, they say so in one line and
start the container without it.

`docker/seccomp.json` is Docker's default profile with one rule added: `clone`, `unshare` and `setns` are
allowed with any flags, which is what creating a namespace needs. The price is the reason Docker blocks them:
code in the container can reach more of the kernel's namespace code. `--cap-add SYS_ADMIN` or
`seccomp=unconfined` would also turn the sandbox on and are worse trades; do not use them for this.

Without the sandbox Chromium shows a yellow bar in every window ("You are using an unsupported command-line
flag: --no-sandbox"). TrumanBox hides that bar, and only that, with one managed policy written at start-up
(`CommandLineFlagSecurityWarningsEnabled: false` in `/etc/chromium/policies/managed/`); the trade is that
`chrome://management` then says the browser is managed. With the sandbox on that file is removed. Hiding the
bar does not make the box safer: if agents will browse pages you do not trust, run with the seccomp profile.

A second managed policy, `trumanbox-guard.json`, is always there (rewritten before every browser start): it
blocks the raw CDP port of every box on every loopback address (a page served from it could script it and
drive that browser with no password), and `file://` except each box's `downloads` and `output` folders (the
profile's `Cookies` and `Login Data` are protected by file permissions only). It applies to the person too.

## Installing and releasing

The installation steps are written once, in `install.sh` (macOS, Linux) and `install.ps1` (Windows) at the
root of the repository: check or offer Docker, run the container, `trumanbox setup` inside it, register the
`trumanbox` MCP server in Claude Code and Codex when they are installed, print what to do next. The
instructions for AI agents (`docs/install-with-your-agent.md`) and the plugin's `/trumanbox:setup` run those
scripts; the README shows the one-line form. `tests/test_plugin_files.py` fails when the scripts stop
agreeing with the daemon on the image, the setup command or the server name.

Remote access over a private network is an `install.sh` option, because the boot order is a Linux problem: a
port published on an address that does not exist yet makes Docker fail the start at boot and never retry.
`--remote tailscale` avoids the race instead of fixing it: the container stays on `127.0.0.1` and
`tailscale serve` forwards the tailnet ports to it, a setting tailscaled keeps across reboots: the panel port
over HTTPS with the tailnet's certificate (`--https`, then `TRUMANBOX_PUBLIC_SCHEME=https`) when the tailnet
issues one for the MagicDNS name (`CertDomains` in `tailscale status --json`), else raw `--tcp`; RDP always
raw `--tcp`.
`--bind <address>` publishes on `127.0.0.1` and the private address and offers
`/etc/sysctl.d/99-trumanbox.conf` (`ip_nonlocal_bind`), the one general fix for other networks. Both store
their choice in the container (published ports, `TRUMANBOX_PUBLIC_HOST`, `TRUMANBOX_PUBLIC_SCHEME`), so a
later run reads it back.
`tests/test_install_sh.py` covers the checks that run before Docker.

The version is written in `trumanbox/__init__.py` and nowhere else by hand except
`plugin/.claude-plugin/plugin.json` and the two launchers in `packaging/` (PyPI and npm), which tests compare
with it. Pushing a tag `vX.Y.Z` builds the image for amd64 and arm64 and publishes it to GHCR as `X.Y.Z`, `X.Y`
and `latest` (`.github/workflows/image.yml`), and publishes the launchers (`.github/workflows/packages.yml`);
pushing to `main` publishes `site/` to GitHub Pages (`.github/workflows/pages.yml`).

## Later

Recorded, not built:

- **Discarding single tabs** over CDP when memory is short, before putting a whole box to sleep.
- **A login check per box**: knowing that a box's session on a site has expired before an agent finds out
  in the middle of a task.

## Languages

Identifiers, tool names, tool descriptions, CLI and state files are English. User-facing strings in the panel go
through `web/i18n.js` (`en`, `es`).
