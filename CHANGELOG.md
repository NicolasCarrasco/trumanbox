# Changelog

Notable changes to TrumanBox. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and
versions follow [Semantic Versioning](https://semver.org/). Before 1.0, minor versions may change interfaces;
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) always describes the current ones.

## [Unreleased]

## [0.3.2] - 2026-12-21

### Fixed

- **The viewer no longer hangs on phones whose video decoder does not answer.** noVNC tests the device's
  H.264 decoder while it loads, and where that test never finishes the viewer stayed on a black screen. A
  box's screen does not use H.264, so the viewer now skips the test.
- **A viewer that never connects says so.** A connection that hung without failing left the viewer on its
  spinner over a black screen, for good and with no trace anywhere. The viewer now gives a connection 12 s,
  tries once more on its own, and then shows what happened with **Reconnect now**, **Open in the browser**
  (Android) and **Copy the link**. It also tells the server where it stopped (`state`, `novnc` or `screen`),
  which is logged with the browser's name; the log has a line too when a person opens the viewer, when they
  leave, and when a viewer is refused or cannot reach the screen.
- **`box_view` from an agent that works in lanes.** It answered "this session has no window yet" when the page
  was in a lane, so the agent opened a second window to show. `box_view`, `box_focus` and the `screen_*` tools
  now take `lane`: the screen stays the session's and the window put on top is that lane's. Without `lane`, a
  session with no window of its own shows the lane it used last. A lane is no longer ended for being idle
  while its session waits for the person.
- **The window the person was asked into stays on top until they answer.** A session that called
  `box_view {ask}` held the screen for the box's `focus_minutes`; after that, any other session's new window
  covered the page the person was about to open. The hold now lasts while the request is unanswered, and when
  the person arrives the screen becomes theirs with that same window kept on top. If they leave before
  answering (a closed tab, a phone that slept), the screen goes back to the session that waits.
- **Who has the screen is in the log.** One line each time a box's screen changes hands (which session or
  person, why, and why it ended), so "the windows stepped on each other" can be read afterwards. The hold of a
  single `screen_*` call is not logged.

### Changed

- **A password goes on the screen, not through a form.** The instructions sent an agent that needed a password
  to `box_request_secret`, a panel form that stores it in the box: more steps than typing it once. They now
  say: hand the person the screen (`box_view` with ask `takeover`) and they type it there; `box_request_secret`
  only when the person asks to store it or the agent will need it again without them; and `code` is for short
  one-time codes, never a password.
- `box_handoff_status` suggests `wait: 90` (it was 120): several clients cut a tool call at exactly 120 s and
  moved it to the background.
- **A wait for the person ends when their page moves on.** People sign in and tell the agent in the chat, or
  just leave, without tapping **Done**: the agent stayed in `box_handoff_status {wait}` until its seconds ran
  out, again and again. For a `takeover` or a `code`, the wait now watches the page the person was asked to
  work in and comes back, still `pending`, with `page_moved_to` (origin and path, no query string) once that
  page has settled somewhere else; the agent looks and goes on, or waits again.
- **An agent is told when the browser has a saved password for a site.** An empty sign-in form reads the same
  whether or not the box's browser has a password for it, so agents probed the form or sent for the person.
  The first time a session opens such a site, the result says so. Only which sites: user names and passwords
  are never read.
- **Less waiting for nothing.** The instructions and `browser_wait_for` now say that `browser_navigate` and
  `browser_click` already wait for the page, so a pause of a fixed number of seconds after them is wasted
  (measured in a real session: 18 such pauses, two and a half minutes), and that a task with several sign-ins
  should ask the person for all of theirs in one message.
- **`--remote tailscale` serves the panel over HTTPS.** The panel, the viewer and MCP were forwarded as raw TCP,
  so their address started with `http://`. Tailscale encrypts that traffic between devices, but some browsers
  refuse a plain `http` address on a private name (the one inside the Claude desktop app answered
  `ERR_BLOCKED_BY_CLIENT`) and others warn. When the tailnet issues a certificate for the machine's MagicDNS
  name (HTTPS Certificates on in its DNS settings), the installer now runs `tailscale serve --https` for the
  panel port and sets `TRUMANBOX_PUBLIC_SCHEME=https`, so every link and command reads
  `https://<machine>.<tailnet>.ts.net:6900`. Without a certificate it keeps the TCP forward. RDP stays raw TCP.
  Running the installer again with `--remote tailscale` switches an existing install, replacing its own TCP
  forward (and back, if HTTPS is turned off); `--uninstall` removes either kind, and only its own.

### Added

- **Every agent of a box, not only the one on top.** A box has one screen, so its picture in the panel and on the
  Wall only showed the window on top: when two agents worked in the same box, the other one worked out of sight.
  When a box has two or more sessions with a window, its card and its Wall tile now show one small picture per
  session under the screen, labeled with the client, whether it is working and whether it has the screen. The
  pictures are captured from Chromium (the tab each session used last), so they show a window that sits under
  another one or under a person in the viewer, and they raise nothing. They refresh every 4 seconds while the
  panel is open. New route for the panel only: `GET /api/boxes/<box>/sessions/<id>/screenshot.jpg`.

## [0.3.1] - 2026-12-14

### Added

- **Lanes, for subagents that share a box.** Subagents an agent starts (Claude Code's, for example) talk to
  TrumanBox through their parent's MCP connection, so they were one session: one set of windows and one active
  tab, and two of them in the same box switched each other's tab and navigated each other's pages. Every
  `browser_*` tool and `box_release` now take an optional `lane` (any short name): windows and the active tab
  belong to (session, lane), each lane gets its own Playwright, and a popup joins its opener's lane.
  `box_release {lane}` closes only that lane's windows; without `lane`, and with no lane at all, everything
  works as before. The server instructions say: "If you split work across subagents that use the same box, give
  each its own lane (any short name)." `box_info` adds `my_lanes`. See
  [docs/MCP.md](docs/MCP.md#lanes-subagents-that-share-a-session).
- **Ready for the official MCP registry.** A `server.json` at the root of the repository describes the image
  (`ghcr.io/nicolascarrasco/trumanbox`, `docker run` arguments, the `/mcp` endpoint and its bearer header), and
  the image carries the label `io.modelcontextprotocol.server.name` the registry checks. Published as `io.github.NicolasCarrasco/trumanbox`.

### Fixed

- **The viewer on a phone, from a tester's report (Android, Chrome, Samsung S24 Ultra).** The **−** button stopped
  at 75 %; it now steps down through 67, 50, 33 and 25 %, with fitting the window as one of the stops (a desktop
  screen fits a phone at about 30 %), and pinching out reaches the same floor (25 %, or less if fitting needs it).
  The Enter of Android keyboards with suggestions (Gboard, Samsung) was lost while a word was still being
  composed (typing "ok" and pressing Enter sent "ok" only); it now reaches the box. The keyboard button says
  **Keyboard**, and right after a tap on a text field in the box (its pointer turns into an I-beam) a **Type here**
  button offers the phone's keyboard. A quick tap that wanders up to 24 px as the thumb lifts is still a click
  where it went down (before, past 10 px it was a small scroll and the click was lost). A pinch that starts on the
  top or bottom bar no longer zooms the page itself, Safari included.
- **`box_view` works while a person is on the screen.** With the viewer open (it holds the screen), an agent's
  `box_view` failed with `focus_held` and its window stayed behind another session's, exactly when the person was
  there to look. Now the person keeps the screen, the agent's window comes up for them and stays on top while
  other sessions work, the handoff is made and the link returned (`focus: "person"`); reopening a handoff with
  `handoff_id` works the same way. `box_focus` and the `screen_*` tools still give way to the person, and
  `focus_held` now says whether a person or an agent holds the screen and for how many more minutes
  (`holder_kind`, `remaining_s`).
- **Uninstalling no longer removes another install's Tailscale forwards.** `--uninstall` (and `--local`) took
  away every `tailscale serve` forward on the panel port and 3390-3399, so uninstalling a second install (another
  `--name` and `--port`) cut remote access to the first. The installer now records the ports it forwards and
  removes only those, while they still point at this install; with no record (installs before 0.3.1) it removes
  nothing and prints the `tailscale serve --tcp=PORT off` commands to run by hand.

## [0.3.0] - 2026-12-14

### Added

- **Agents hear about a new version too.** When the panel's daily look at GitHub finds a newer release, the
  panel hands it to the server (`PUT /api/update-seen`, the panel's only: agent and box tokens get `401`), which
  keeps it in `<data>/update.json`. Each MCP session is told once, on its first `boxes_list` or `box_info`, to
  mention it to the person and leave the update to them; `boxes_list` also carries `update: {version, url}`.
  The server still never calls out, and `update_check: false` silences both. See
  [docs/updating.md](docs/updating.md#how-you-hear-about-new-versions).
- **`box_update` takes `sites`**: the whole list of a box's sites (it replaces the list; `[]` empties it), the
  same as the panel and `PATCH /api/boxes/<box>`. Before, an agent could only add one with `box_note`, as a side
  effect. The tool descriptions and the server instructions now say how to register a site.
- **Bitwarden, tested, for linked secrets.** `trumanbox secret link <box> <name> --site ... --bitwarden <item id>`
  (`--bitwarden-field username|totp` for those) syncs and fills from your own Bitwarden. You unlock it yourself
  with `trumanbox secret env set BW_SESSION --run "bw unlock --raw"`: `bw` asks for the master password on your
  terminal and TrumanBox keeps only the session key, in memory (gone on restart and `trumanbox secret lock`). When
  it is locked, `box_fill_secret` answers `vault_unavailable` with `locked: true` and tells the agent to ask you to
  unlock it. Tested end to end against a throwaway Vaultwarden; Bitwarden cloud takes the same steps. Step by step
  in [docs/secrets.md](docs/secrets.md#bitwarden-tested).
- **`trumanbox secret env set|list|clear`**: session keys for any linked secret's command (`OP_SESSION_...`,
  `VAULT_TOKEN`...) held in memory instead of the env file. Linked commands now run with `BW_NOINTERACTION=true`,
  and a link's check runs in the TrumanBox service, which holds those keys.
- **Chrome profiles: one pinned per box, shown in the panel.** A box's browser can hold several Chrome profiles
  (Chrome makes one when you sign in to Google and accept "create a profile"). Before, TrumanBox did not choose:
  agents landed in whichever profile was used last, and opening another profile's window through the viewer
  moved them there. Now each box pins one (`chrome_profile`): the browser starts with `--profile-directory`, and
  before an agent opens a tab the pinned profile is brought back to the front (Chrome opens new tabs in the
  profile of the window used last). When a box has more than one profile its card says which one agents use and
  lets you pick another (that restarts its browser; logins are kept). `box_info` and the panel's state carry
  `chrome_profile` (folder, name, signed-in account) and `chrome_profiles`. See
  [docs/boxes.md](docs/boxes.md#chrome-profiles-and-sync).
- **Chrome sync off for one box.** **Settings** → **Allow Chrome sync and new profiles** (`chrome_sync`, on by
  default). Off, that box's browser runs with `--disable-sync` and offers no new profiles (written to the box's own
  `Local State`: Chrome's policy files are shared by every box). It never signs anyone out of Google.
- **Agents give you the link to watch.** When an agent starts working in a box, the first result it gets carries
  the box's viewer link with a line asking it to pass the link on once; if it goes on to a second box, it gets
  the wall's link once instead. This works the same with any model or MCP client. The new setting `share_link`
  (panel: **Send me the link when an agent starts**) picks `always` (default), `when_needed` (only when the agent
  needs you: a sign-in, a code, a decision) or `never` (only if you ask). The server's instructions say the same
  in one sentence, and what you tell the agent in the chat wins.
- **WebGL in the boxes.** Before, the boxes had no WebGL at all, and some sites (bank logins among them) treated them
  as bots. Now the box's Chromium renders WebGL through ANGLE on Mesa: on the real GPU when the container has one (on
  Linux the installer passes `/dev/dri` when there is one, and the box's screen gets DRI3), in software otherwise
  (Docker Desktop on Mac and Windows, servers without a graphics card). `--no-gpu` or `TRUMANBOX_GPU=off` leaves the
  GPU out.
- **The boxes use the machine's time zone.** The installer passes it to the container (`TZ`); before, every box
  said UTC.
- **`pipx install trumanbox` and `npx trumanbox`.** A small launcher on PyPI and npm: `trumanbox install` downloads
  and runs the official installer, and any other command runs inside the container. TrumanBox itself still runs
  in Docker. Published by `.github/workflows/packages.yml` on version tags once the PyPI and npm accounts are
  set up (repository variable `PUBLISH_LAUNCHERS`); until then, use the one-line installer.
- **The panel says when a new version is out.** Once a day at most, your browser asks GitHub for the latest
  release (no cookies, no referrer; the server makes no request). If it is newer, a small **v0.X.Y available**
  button appears in the top bar, opening what's new and the command to update; **Remind me later** hides that
  version for 7 days. Turn it off with `"update_check": false` in settings.json or `TRUMANBOX_UPDATE_CHECK=0`.
- **Handoffs that read right and finish on their own.** From a real use: the person tapped Done before doing the
  step, a check followed by a password needed a second link, and the agent had to keep asking for the answer.
  A `takeover` link now opens the box's screen directly, with the request on top (in up to two lines) and
  **Done, back to the agent**, which answers without leaving the screen. `box_handoff_status {id, wait: 120}`
  waits for the answer in the call itself. `box_view {handoff_id}` reopens the same request for the next part:
  one link, and the open page shows the new step with a short vibration.
- **Feedback in the panel.** A **Star** button in the top bar links to the repository (no star count is fetched),
  and a **Feedback** button next to it opens a short menu: report a problem (an issue with your version filled
  in), suggest an idea, tell us how it went, follow releases. On narrow screens Star moves into that menu.
  Once the three first steps are done, the bay shows one quiet line asking for a star; closing it (or following
  it) hides it for good in that browser. Links only: nothing is sent from the panel or the daemon.
- **Load fewer tools.** `?tools=browser` or `?tools=screen` on the MCP address (`/mcp` or `/mcp/<box>`) offers
  only that group plus the box tools, which always come: of about 13,000 tokens of tool definitions,
  `browser` alone leaves about 11,700 and `screen` alone about 5,100. The README now gives the count (52) and the size of each group, and shows the
  narrower Claude Code permission `mcp__trumanbox__browser_*`. See "Load fewer tools" in
  `docs/connect-your-agent.md`.
- **Answer an agent from your phone.** `box_view` takes an optional `ask`: `approve` (a yes/no `question`),
  `code` (a one-time code, such as an SMS from your bank) or `takeover` (a step on the screen). The agent gets a
  short link, `/h/<id>`, behind the panel's login: a page made for a phone with the question, the box and site,
  a live picture of the screen and large buttons. A code you type there goes straight into the box's focused
  field (optionally followed by Enter), is never stored, and shows as `[code]` in tool results for 10 minutes.
  The agent reads the answer with the new `box_handoff_status {id}` (`pending`, `approved`, `denied`, `done`,
  `expired` after 30 min). Only the panel session answers: an agent token gets `401`, so an agent cannot
  approve itself. The agent puts the link in its reply to you; open requests also show on the box's card, and
  the panel's tab blinks and the phone vibrates when one arrives.
  The viewer gains **Lock** (two fingers stop zooming), a **2×** zoom around the last touch, and in **Select** mode hold-then-move
  drags in small steps, for sliders and drag and drop. See [docs/handoff.md](docs/handoff.md).
- **The viewer on a phone.** Touch input of its own instead of noVNC's: a tap is a left click where the finger
  was, holding a finger half a second is a double click (with a ring and a short vibration), one finger scrolls
  the page in the box (or drags, with **Select** in the new bottom bar), pinch zooms the view around the fingers
  and two fingers move it, a two-finger double tap fits it again. **Right click** in the bar makes the next tap a
  right click. A keyboard button opens the phone's keyboard and types into the box, accents and `ñ` included
  (those go through the box's clipboard, as with `screen_type`), next to Enter, Backspace, Tab and Esc keys. The
  page fills the screen in portrait and landscape without the browser zooming it. Desktop mouse and keyboard are
  unchanged. See "On a phone" in `docs/remote-access.md`.
- **Far fewer tokens per task, with the visual still there.** On the same 27 calls over five public pages
  (open, snapshot, click, snapshot again, screenshot) an agent now reads about 39,000 tokens instead of 500,000
  (−92 %; −71 % without one very long Wikipedia article). `browser_snapshot` is compact by default: what is on
  screen, an outline of the headings elsewhere, long lists cut after 10 items, no pointer marks; `full: true`
  gives the whole page and `changes: true` only what changed since the last snapshot, with the same refs. After a
  click, typing or a key, the result says in a few lines what changed on the page. Answers no longer carry the
  "Ran Playwright code" section. Screenshots are 1280 px JPEG by default (`quality`: `low`, `normal`, `high`,
  per call or as the box's **Screenshots for agents** setting, `image_quality` in the API), and an agent can
  capture one element (`target`) or a rectangle (`region`); the page is never resized, so the person watching
  sees no change. `screen_capture` is scaled the same way (`full: true` for every pixel) and `screen_click`
  takes coordinates on that image. Measurements, and how 1280 px was chosen (OCR on a form, a sign-in page and
  a table; grayscale saves nothing): [docs/boxes.md](docs/boxes.md#token-use).
- **Tokens on the panel.** Each tool result carries an estimate of what it costs the model in `_meta`
  (`trumanbox/tokens`), and each box's card shows the tokens agents spent there today and the tools that spent
  most (`tokens` in the state document).
- **Site notes.** A box keeps one short note per site ("sign in with the password saved in the browser, account
  ana@example.com"); an agent gets it the first time it opens that site in a session. The person writes them
  in the box's settings, with `trumanbox memory <box> --site-note SITE TEXT` or `PATCH` `site_notes`; agents with
  `box_note {site, note, scope: "site"}`. Same secret checks as the box notes. Agents are also told to check on
  screen that the selected account is the intended one before confirming an account chooser or a sign-in.
- **Settings file: `/data/settings.json`.** One JSON file for your preferences, with a JSON Schema
  (`docs/settings.schema.json`, referenced by `"$schema"`) so editors complete keys and flag mistakes. Global keys
  and per-box overrides (`"boxes": {"<box>": {...}}`). It brings in existing knobs: pace, autonomy and pointer of new
  boxes, the screenshot quality agents get (`image_quality`), sleep timeout, screen size (now also per box), memory pressure, panel language, `allow_run_code`,
  `agent_allow_pages`, sensitive-action alerts on or off, vault auto-lock, and the activity log. Order: `TRUMANBOX_*`
  > settings.json per box > settings.json > what the panel or an agent stored > default; every existing environment
  variable keeps working. A box value set in the file is pinned: the panel and `box_update` cannot change it (HTTP
  `409`, MCP `setting_pinned`). Changes apply without a restart (the file is re-read when it changes; `screen` when the
  box starts again). Unknown keys warn and wrong values fall back, each logged once; nothing in the file can stop the
  daemon. Edit it in the panel's new **Settings** view (a form for the common keys, for all boxes or one, and the raw
  JSON with **Check**), with `trumanbox settings show|get|set|unset|path|validate`, or in the volume. Panel session
  only: an agent token gets `401`. Agents read the values that concern them in `box_info` (`settings`), never a
  security setting. See [docs/settings.md](docs/settings.md).
- **Activity log, privacy first.** One JSON line per MCP tool call, from any client: time, box, session, client
  name, tool, the site's origin only (scheme and host: no path, query or fragment), the element's role (`button`, not
  its label), the secret's name for `box_fill_secret`, the number of uploaded files, result (`ok` or the error code),
  duration and a rough token estimate. Never typed text, form values, secret values, page text, snapshots,
  screenshots, full URLs, cookies, tokens, upload paths or evaluated code; every line also goes through the
  stored-secret scrubber. Kept in `/data/activity/` (0600) within `activity.max_mb` (15 MB) and `activity.max_days`
  (7). The panel's **Activity** view (global, or per box from each card) filters by box, agent, tool and errors,
  downloads JSONL and clears; `trumanbox activity [--box] [--since] [--errors] [--follow] [--json]` on the command line.
- **Box secrets: the agent fills a value by name and never sees it.** You store a value per box (an ID number,
  a password) with `trumanbox secret set <box> <name> --site https://...` (or an explicit `--any-site`), which reads it from standard input
  or a hidden prompt, or with the panel session's `PUT /api/boxes/<box>/vault/<name>`; agents cannot store,
  change or read one (no MCP tool, and the routes refuse the agent token). The new `box_fill_secret {name,
  target}` types it key by key into a field at natural pace and answers which field it filled, never the value;
  it refuses (`site_not_allowed`) a page outside the secret's sites. `box_secrets`, `box_info` and `boxes_list`
  show names and sites only. Every tool result, on both endpoints, is scrubbed of stored values and simple
  variants (URL-encoded, escaped, base64, with or without dots and dashes) as `[secret:<name>]`, and the
  values of the page's password fields as `[password]`. Values are encrypted at rest in `/data/vault/`, out of
  the box user's reach. Files the browser tools write are scrubbed before they reach the box's `output/`, and
  no page snapshot is saved after every action any more. Screenshots are not scrubbed: see
  [docs/secrets.md](docs/secrets.md), which also covers using the Bitwarden extension through the viewer.
- **Box secrets in the panel, and agents ask for them with a link.** Each box card has **Secrets**: the list
  (names, kind, sites; never values), a form to add or replace a value in a password field, and delete; linked
  secrets are listed. The new MCP tool `box_request_secret {name, site, note?}` is how an agent asks for a
  password or ID number it needs: it answers with a panel link (`/?secrets=<box>&name=...&site=...`, behind the
  panel's login, no value in it) that opens the form filled in, and tells the agent to give it to the person and
  never ask for the value in the chat. Open requests show on the box card and the Secrets screen until the secret
  is stored or dismissed. The server instructions, `box_secrets`, `box_view` and the plugin's skill now tell
  agents to go through `box_secrets` and `box_request_secret` instead of asking for credentials.
- **Optional vault passphrase, separate from the panel's password.** `trumanbox secret passphrase set` keeps the
  random data key only wrapped with a key derived from your passphrase (scrypt, or PBKDF2-SHA256), so a copy of
  the volume no longer opens the stored values; changing it re-wraps the key. The vault is then locked after
  every start: unlock it in the panel (with an optional auto-lock after N minutes unused) or with `trumanbox
  secret unlock`; `trumanbox secret lock` and `status` too. While locked, `box_fill_secret` answers
  `vault_locked` with the panel's unlock link for the person; linked secrets keep working. See
  [docs/secrets.md](docs/secrets.md).
- **Sensitive actions you can see.** Each time an agent fills a box secret, and when it sends the form right
  after, the box records an event (time, secret name, site, agent session; never the value; last 200 in
  `/data/events/`). The box's viewer shows it as a banner over the screen, and the panel shows the latest on
  the card with a **History** list. Nothing is blocked.
- **Linked secrets (experimental): bring your own vault.** `trumanbox secret link <box> <name> --site ...
  --from "op read op://..."` stores only a command; TrumanBox runs it when an agent fills the secret (no shell,
  15 s, credentials from an env file only the service reads) and keeps the value in memory, never on disk.
  Recipes for 1Password, Bitwarden (`bw`, `bws` with `--json-field`), KeePassXC, pass/gopass and HashiCorp
  Vault, and how to add their CLIs in a derived image, in [docs/secrets.md](docs/secrets.md).
- **Box memory: agents know which box holds which account.** Each box keeps `sites` (the domains it is signed
  in to or meant for) and `notes` for agents, in `boxes/<name>/memory.json`. The person edits them in the
  panel's box settings, with `PATCH /api/boxes/<box>` or `trumanbox memory <box>`; agents add a dated line or a
  site with the new `box_note` tool, which refuses text that looks like a password, code or token.
  `boxes_list`, `box_info` and the server instructions show them, and tell agents to pick the box whose sites
  include the site they are about to open. TrumanBox also learns `seen_sites` on its own: the sites agents used
  in a box with a signed-in session. Opening a site that belongs to another box adds a note to the result.
- **Sign-in check.** `logins` in `boxes_list`, `box_info` and the state document says for each of a box's sites
  whether its sign-in is `ok`, `expiring` (within 48 h), `signed_out` or `unknown`, read from cookies: over CDP
  on a running box, from the profile's cookie database on a sleeping one, which stays asleep. No page is
  loaded. It runs when a box wakes and at most hourly otherwise; the panel's card says **Sign in again** when a
  site needs the person.
- **Tab hygiene.** `browser_tabs` says the list holds only the session's own tabs and that `browser_navigate`
  reuses the current one; past 6 tabs (`TRUMANBOX_TAB_SOFT_CAP`) results remind the agent to close some. The
  instructions say to work in one tab.

- **Remote access that survives reboots, from the installer** (macOS and Linux). `--remote tailscale` keeps
  TrumanBox on `127.0.0.1` and has Tailscale forward ports 6900 and 3390-3399 to it (`tailscale serve`), with
  the MagicDNS name as `TRUMANBOX_PUBLIC_HOST`: no boot race, nothing to set in the system. `--bind <address>`
  publishes on a private address too (WireGuard, a LAN; public addresses and `0.0.0.0` are refused) and offers
  the `net.ipv4.ip_nonlocal_bind` setting that keeps it starting after a reboot. `--public-host` names it,
  `--local` undoes both, re-runs and updates keep them, and `--uninstall` removes the Tailscale forwards.
- **Box tokens: one agent, only the boxes it needs.** `trumanbox token add <box...>` (or `POST /api/tokens`)
  makes an agent token that reaches only those boxes. An agent holding it sees no other box, over MCP or the
  HTTP API, and cannot create boxes. Only a SHA-256 of each is stored, so it is shown once; `trumanbox token
  list` and `trumanbox token revoke <id>` manage them. The existing agent token keeps reaching every box,
  unchanged. No panel screen for box tokens yet.
- **Docs: running it on a server, and choosing a private network.** New
  [docs/cloud.md](docs/cloud.md) (and `docs/es/cloud.md`): a fresh Ubuntu or Debian VPS step by step, with sizing
  from measured memory, Docker, Tailscale, `--remote tailscale`, connecting an agent over the tailnet, `ufw`,
  updates, encrypted backups of the volume and the vault passphrase. [docs/remote-access.md](docs/remote-access.md)
  now opens with a table (where your agents run, where you are, what to use) and covers the LAN, WireGuard,
  ZeroTier, NetBird and Headscale, a team on Tailscale with tags, an HTTPS tunnel with an identity check for the
  panel only, and agents that run in a vendor's cloud. Untested paths are marked as such.
- **Reset a box in one step.** `trumanbox reset <box>`, `POST /api/boxes/<box>/reset`, or **Reset box** in the
  panel's delete dialog wipes logins, cookies, history and downloads and brings the box back empty with the
  same name, settings, ports and RDP password.

### Security

- **`GET /api/boxes/<box>/screenshot.png` with a token is refused (`credentials_page_open`) while a page with
  saved credentials is open in the box**, the same rule as `screen_capture`. The panel still shows it to you.
- Requests that reach a box-scoped route with neither the panel's session nor a valid token see no boxes
  (before, the fallback was every box; every such route already checked who was asking first).
- **Agents can no longer open the browser's password manager.** On Linux the box's browser shows saved
  passwords in clear to anyone who opens `chrome://password-manager`, and a script in that page or in
  `chrome://settings` reads them all; an agent could do both. Now `browser_navigate`, new tabs and popups to
  internal pages are refused (`page_not_allowed`) except new tab, history, downloads and version (more with
  `TRUMANBOX_AGENT_ALLOW_PAGES`), and so is `passwords.google.com`; an agent tab that gets there another way is
  closed. `screen_*` tools wait while a tab shows saved credentials (`credentials_page_open`), and one that
  brings such a page up gets it closed and the clipboard emptied. The person opens all of them in the viewer
  as before. Agents still sign in with the browser's saved passwords (autofill). See "Passwords saved in the
  box's browser" in [docs/secrets.md](docs/secrets.md).
- `browser_file_upload` refuses files in the box's profile and state folders (`path_not_allowed`): an agent
  could upload `Login Data` into a page and read it.
- `browser_run_code_unsafe` is no longer offered: its code could reach Node's modules from the Playwright
  process and read any file of the service, the vault's key included. `TRUMANBOX_ALLOW_RUN_CODE=1` restores it.
- **`box_fill_secret` checks the site where it types, not where the page says it is.** A page of any site could
  answer the fill probe in an allowed site's name (it runs among the page's own scripts) and get the secret
  typed into its own field; a page could also frame an allowed login page and move the focus to a field of its
  own. Now, before the first key and before every key, the origins of every document from the tab down to the
  focused field are read in an isolated world the page cannot touch, and all of them must be among the
  secret's sites: a field inside a frame needs the framing page's site allowed too. The alert and the answer
  name the origin really typed into.
- **No page may reach a box browser's control port.** Every box's Chromium answers raw CDP on
  `127.0.0.1:92xx` with no password; an agent that opened it in a tab could script it from there and drive
  any box's browser (cookies, saved passwords, the pages kept from agents), a box token's limits included. Agent
  navigations to it are refused under any spelling of loopback, and a managed browser policy blocks it in
  every tab and frame, for the person too.
- **`file://` is blocked in the box's browser except its `downloads` and `output` folders** (managed policy).
  Through the address bar (`screen_*`) an agent could download the profile's `Cookies` or `Login Data` and
  upload them to any page.

### Changed

- **A sleeping box is about 20 MB.** Measured again: the screen keeps about 19 MB of its own memory, plus shared
  libraries counted once for all boxes. The README and docs said 12-15 MB.
- **README headline:** "Your AI agent, with its own computer.", and a line saying these are early versions.
- **The viewer on a phone takes one row at the top, not two.** On a narrow or short touch screen the bar keeps
  back, the box's state as a dot and its name, and during a handoff a hand button and **Done** (one tap, always in
  the same place); zoom, paste, full screen, language and theme go in a "More" menu. The agent's request opens
  whole over the top of the screen (no longer cut to two lines, and the picture does not shrink), folds away when
  you touch the screen, and comes back with the hand button. The desktop bar is unchanged.
- **Agents are told which Chrome profile and account they act as.** One line in `box_info`, and the instructions
  say: never switch Chrome profiles or turn sync on or off; if the account looks wrong, tell the person.
- **First start after the update pins the profile the box already used.** A box with no pin gets the profile
  Chrome used last (`Local State`'s `profile.last_used`) if that folder exists, else `Default`; saved in
  `config.toml`.
- **A secret request says when and where, and goes after a day.** The box's card shows how long ago an agent asked
  and for which site, with **Dismiss** next to **Store it**; open requests now expire after 24 hours instead of 7
  days. From a real case: a request left open after the person typed the value another way looked, two days later,
  like something odd going on.
- **A (?) on the card's requests.** The secret request and the handoff on a box's card each have a small (?)
  that opens one paragraph saying what it means and what to do. Tap or click; no hover needed.
- **The Docker reference turns Chromium's sandbox on.** The `docker run` in the README and the quick start now
  downloads `docker/seccomp.json` and passes `--security-opt seccomp=seccomp.json`, as the installer and Compose
  already did. Without it Chromium runs unsandboxed, which is not what a box with real sign-ins should do.
- **macOS and arm64 are called what they are: published, not tested yet.** `install.sh` on macOS prints a note
  first (and asks at a terminal, unless `--yes`); the guide for agents says the same before the download.
- **Docs caught up with the release.** The Codex example in `docs/MCP.md` uses `/mcp` like the README (the
  single-box form is labeled as such), and the quick start no longer says the image is not published.
- **Boxes browse at a person's pace by default** (`pace: natural`). Before a page load, a click or typing,
  TrumanBox now leaves the pause a person would: a navigation starts at least 1.5 to 4 s after the previous one
  to the same site in that box, a click waits 150 to 600 ms after the same agent's previous action, and typing
  takes 30 to 120 ms per character (at most 5 s per call; `screen_type` really types key by key at that speed).
  Each agent has its own window and its own pacing: agents in one box only share the pause between page loads
  when they are on the same site, and one that waited for others is told how many agents use that site there
  and to use another box for another account or a long task. A pause that has already passed costs nothing,
  so an agent that takes its time between steps rarely waits. Agents are told to
  read before clicking, not to hammer one site, and to stop and ask you through `box_view` instead of retrying
  when a site pushes back; `box_info` and `boxes_list` report `pace`. Agents may switch it themselves: per box
  with `box_update {pace}`, or per call with a `pace` argument on `browser_navigate`, `browser_navigate_back`,
  `browser_click`, `browser_type`, `screen_click` and `screen_type`. **To keep the old speed:** set the box to
  **Fast** in the panel (**Settings**), `PATCH /api/boxes/<box>` with `{"pace": "fast"}`, or turn pacing off for
  every box with `-e TRUMANBOX_PACE=fast`.
- Deleting a box takes it out of every box token, so a box made later with the same name is not reached by an
  old token.
- Running the installer again keeps an image built on this machine (for example a variant with another
  browser) instead of replacing it with the published one; `--image` still chooses another.

### Fixed

- **A sign-in in progress lost to the idle limit.** An agent asked for a takeover (`box_view {ask}`) and waited
  in `box_handoff_status {wait}` while you signed in from your phone in its window; at 20 minutes the session
  ended as idle and closed that window, 2FA page and all. Calls through `/mcp` that need no browser
  (`box_handoff_status`, `box_note`, `box_secrets`, `box_request_secret`) did not count as use of the agent's
  session in the box. Now they do, and a session is not ended for being idle while its handoff waits for you,
  while you hold the box's screen (viewer or RDP), or within the idle limit of your last input there; once the
  handoff is answered or expires, the idle clock counts from then. A client coming back no longer ends such a
  session as left behind. A box with a handoff waiting is not put to sleep, idle or under memory pressure, and
  `box_sleep` refuses it. A session that ends with its handoff still open, or after it expired unanswered, says
  so in the log.

- **"Continue with Google" that opened nothing (x.com and other sites).** Many sites lay Google's sign-in
  iframe, transparent, over their own button. The snapshot offers the button inside that iframe; an agent's
  click there is ignored by Google, opens no popup, and leaves the page's button dead for every later click,
  the person's in the viewer included, until the page is reloaded. Not a TrumanBox fault (plain Playwright on
  plain Chrome does the same), and popups themselves were never blocked; the server instructions now tell
  agents to click the site's own button, which opens the popup as usual.
- **`logins` no longer comes back empty for a box that is signed in.** It covered only the box's `sites`, so a
  box signed in to Google that nobody had registered answered `logins: []` in `boxes_list` and `box_info`, and
  an agent asked the person to sign in for nothing. It now also lists the box's `seen_sites`, judged by the same
  cookie check and marked `"seen": true` (up to 10; 5 in `boxes_list`); a seen site that loses its sign-in stays
  as `signed_out`. Still read from the cookies without waking a sleeping box. `logins_checked` now has seconds,
  so a check right after another (a site was just added) shows it ran.
- **The browser guard policy is written for Google Chrome too.** Its package creates no `/etc/opt/chrome`, so with
  the Chrome image the policy that keeps agent tabs off the boxes' debugging ports and other boxes' files was only
  written for Chromium. TrumanBox's own filter on agent actions was not affected.
- **A box whose windows did not come back gets a blank one again.** TrumanBox read Chrome's DevTools HTTP answers
  until the connection closed, and Chrome keeps it open: every read waited for the timeout and gave up, so the
  check that opens a blank window after an empty restore never did anything. Answers are now read by their length.
- **A site listed by another box no longer pushes the agent to the wrong account.** Opening `docs.google.com`
  in a box signed in to a work Google account returned "belongs to box personal ... use box "personal" instead",
  because `personal` lists `google.com`. Now nothing is said when the box the agent is in is signed in to that
  site (or learned a sign-in there before), and otherwise it is a hint, once per session: another box also
  lists the site; use it if that is the account you meant. Two boxes can hold the same site with different
  accounts.
- **`install.sh --uninstall` only removes the Claude Code connection of the install it removes.** Before, removing a
  second install (another `--name` and port) also took away the connection to the first one.
- **The installer no longer hangs at the end on a Linux desktop.** It opens the panel with `xdg-open` in the
  background now; before, it waited for the browser it started, so a run over remote desktop or from an agent
  never finished (the container was up and working all along).
- `browser_snapshot`, `browser_take_screenshot` and the other tools that take a `filename` write that file in
  the box's `output` folder under its own name, scrubbed like every other file; a path elsewhere on the machine
  is no longer followed. `browser_file_upload` takes files from the box's `downloads` and `output` folders only.
- A box token's reach is checked again on every request of an open MCP session, so a box taken out of the
  token (deleted, perhaps made again with the same name) stops being reachable from sessions already open.
- A linked secret is fetched when an agent first uses the box (then every 10 minutes), so a page that shows
  its value is scrubbed before the first fill too.
- `screen_click` before any `screen_capture` takes coordinates of the image a capture would give, as after one;
  it no longer depends on the order of the calls. A box with its own screen size maps clicks correctly.
- `browser_type` and other actions on a very long page answered with an empty text; they now say they were
  done and how to see what changed.
- Box notes refuse short forms of a password (`pw Hunter2!`, `pass=...`) and say "API key or token" for a
  GitHub or similar token instead of "one-time code".
- `PUT /api/settings` checks every key it sets or removes before writing anything; a bad key no longer leaves
  half the change written. `trumanbox settings set --box` no longer prints the note meant for the top level.
- The activity log and the sensitive-action history name a session with the same id.
- Token counts on the panel only count boxes that exist and the token reaches.
- Running the installer again on a stopped container keeps its `--bind` address (it was read from the running
  container only).
- A box whose browser could not reopen its last windows (a restored page that took it down) started blank and
  lost its session cookies, the logins without an expiry date, for good. Boxes are now set to "continue where
  you left off", which is what makes Chromium and Google Chrome keep those cookies, and the blank start sets
  the old window list aside instead. Sleep, wake and container restarts already kept them, and still do.
- Analytics and tracking cookies (`optimizelySession`, `rl_session`, `ajs_user_id`, `_hjSession...`, `amplitude...`,
  `intercom-session-...` and the like) no longer count as a sign-in: an anonymous visit put the site in
  `seen_sites` as `ok`. The panel now warns about `signed_out` or `expiring` only for a box's own sites, not
  for seen ones.
- Running the installer again keeps `--no-gpu` (it re-added `/dev/dri` on a machine with a GPU); `--gpu` turns it
  back on. Installations made before the GPU option still get the GPU on update.
- A `trumanbox secret link` over an existing secret that fails its check (Bitwarden locked, say) puts the
  previous one back instead of deleting it.
- A linked command that is not installed in the container (exit status 127) now says so and points to
  [docs/secrets.md](docs/secrets.md).
- `pipx`'s `trumanbox install` runs the installer from a private temporary folder instead of straight from
  `/tmp`, where another user could have planted the `docker/seccomp.json` it looks for next to itself.

## [0.2.0] - 2026-12-10

### Changed

- **The project is now called TrumanBox.** It was published as KittyBox for a few hours; the name was too close
  to another project in the same field. Everything that carried the name changed with it: the repository, the
  image (`ghcr.io/nicolascarrasco/trumanbox`), the command (`trumanbox`), the container and volume names, the
  `TRUMANBOX_*` variables, the MCP server name (`trumanbox`) and the address (`trumanbox.localhost`).
- New agent tokens start with `tb_`. Tokens created before keep working.
- The mascot is a robot.

### Updating from KittyBox 0.1.0

Run the installer again. It finds the old container, keeps its boxes, logins, password and port, replaces the
container and connects Claude Code under the new name. Other agents need their connection entry renamed by
hand: the panel shows the new one under **Connect your agent**.

## [0.1.0] - 2026-12-10

Published as KittyBox.

The first public version.

### Added

- **Wall.** The panel's **Wall** shows every awake box at once, refreshed about once a second from
  screenshots: it takes no screen from an agent and wakes nothing. One to three columns, full screen.
- **Zoom in the viewer.** Fit, 100 % and steps from 75 to 200 %, with scrolling; remembered per browser.
- **The agent's pointer.** Before a page tool clicks, hovers, types or drags, the pointer on the screen glides
  to the element, so people watching can follow. Only for show; per box (`show_pointer`) and
  `TRUMANBOX_SHOW_POINTER=0`.
- **Updates.** Running the installer again updates and says `Updated: <old> -> <new>`; the data directory
  carries a `schema` number and is migrated on start (with a `.bak` copy); the panel has "Check for updates"
  (asked from the browser, on click). `docs/updating.md`.
- **Friendlier box names.** `box_create` and the API take any case and spaces (`"My Shop"` is stored as
  `my-shop`) and say so in a `note`; `purpose` is optional.
- **"An agent is working in another box".** The viewer points to the box where the agent is working.
- **Boxes.** Many boxes in one container; each is a Linux user with its own screen (Xvnc), a Chromium with a
  persistent profile, a downloads folder and an output folder. Up to 10 per installation.
- **Browser.** Debian's `chromium` package by default. Another browser, such as Google Chrome, can be added to
  the image and selected with `TRUMANBOX_BROWSER`.
- **MCP gateway.** One server at `/mcp` over Streamable HTTP with a bearer token reaches every box: each
  tool takes a `box` argument, and `boxes_list`, `box_create`, `box_update`, `box_sleep` and `box_wake` let
  an agent see and manage the boxes by itself (it cannot delete one or read a password). The Playwright MCP
  tools, filtered so each session only sees its own tabs; popups belong to the session that opened them.
  Listing tools or boxes wakes nothing. `/mcp/<box>` serves one box alone (advanced).
- **One-line install.** `install.sh` (macOS, Linux) and `install.ps1` (Windows) check or offer Docker, start
  the container, do the first-run setup and connect Claude Code and Codex. They are the only place the
  steps live: the instructions for AI agents and the plugin's `/trumanbox:setup` run them.
- **A friendly address.** People open `http://trumanbox.localhost:6900`; agents and RDP keep `localhost`.
- **A password you own.** After an install that generated the admin password, the first sign-in offers to
  choose your own, and the panel has "Change password".
- **First steps.** A checklist in the bay (sign in to a box, connect your agent, ask it something) that
  ticks itself and can be dismissed.
- **Box and screen tools.** `box_info`, `box_view`, `box_focus`, `box_exclusive`, `box_revive`, `box_release`,
  and real mouse and keyboard with `screen_capture`, `screen_click`, `screen_type`, `screen_key`,
  `screen_scroll`. Two agents using `screen_*` on one box take turns (a call waits up to about 20 s).
- **Web panel.** First-run setup wizard, the bay with live thumbnails and memory per box, one "Connect your agent"
  section with a ready-to-paste snippet for Claude Code, Codex and any client that reads an `mcpServers`
  JSON, English and Spanish.
- **Web viewer.** noVNC on a box's screen, behind the panel's sign-in, with a paste helper.
- **RDP.** One port per box (3390 and up), landing on the same screen the agent drives.
- **A person takes the screen.** Entering by the web viewer or by RDP takes the screen focus for as long as the
  person stays; agents keep working in their own windows with `browser_*`.
- **Supervision.** Boxes are checked every few seconds and only what is down is restarted. After a crash, only
  read-only or idempotent tool calls are retried.
- **Sleep when idle.** A box nobody uses stops its browser after 30 minutes (configurable per box and per
  installation) and wakes on the next agent call, viewer visit, RDP connection or start. Logins are kept and
  open tabs come back reloaded. One measurement: about 440 MB awake, about 15 MB asleep, about 0.5 s to wake.
- **Autonomy per box.** *Ask first* (default) or *full*. It is an instruction passed to every agent that
  connects, not an enforced gate.
- **Chromium sandbox profile.** `docker/seccomp.json` (Docker's default profile plus `clone`, `unshare` and
  `setns`) lets Chromium run its own sandbox. `docker/compose.yaml` applies it; with a plain `docker run` the
  sandbox is off and its warning bar is hidden by policy.
- **`trumanbox` CLI.** `status`, `add`, `rm`, `up`, `down`, `revive`, `sleep`, `token`, `passwd`, and, for
  installs without a browser, `setup` (first-run setup: admin password and first boxes) and `connect-info`
  (addresses, passwords, token and commands for every box).
- **Install with your agent.** `docs/install-with-your-agent.md` is a page an AI coding agent follows from one
  pasted prompt: it checks Docker, starts the container, runs the setup, registers the boxes as MCP servers
  and hands the person the panel address and the generated admin password.
- **Logins are flushed on stop.** A box's browser is closed cleanly when the box or the container stops, so a
  login made seconds before `docker stop` is kept.
- **Claude Code plugin.** `/trumanbox:setup`, `/trumanbox:connect`, a usage skill and a side panel.
- **Docker image and Compose file.** Ports publish on `127.0.0.1` only. The Dockerfile and the release workflow
  target linux/amd64 and linux/arm64.
- **Documentation** in English and Spanish, including an optional block of agent instructions for `AGENTS.md`
  or `CLAUDE.md`.

### Tested

- Linux amd64, in Docker.
- Windows 11 with Docker Desktop (WSL2): install by the assistant and by `install.ps1`, panel, viewer, agents.
- Clients: Claude Code (plugin and plain MCP) and OpenAI Codex CLI, end to end.
- RDP: FreeRDP.

### Known limits

- Coming soon, not yet tested: linux/arm64 (no arm64 image has been built or run), macOS, the `mstsc` and Windows App RDP clients, and guides for Gemini CLI, Cursor, VS Code, OpenCode,
  Cline and `mcp-remote`.
- The plugin's side panel is covered by automated tests on mock data and has had little live use.
- ChatGPT needs a public HTTPS endpoint; it comes with the managed tunnel on the roadmap.
- Chromium's sandbox is off under Docker's default seccomp profile (plain `docker run`).
- RDP passwords are 8 characters (VNC authentication).

[Unreleased]: https://github.com/NicolasCarrasco/trumanbox/compare/v0.3.2...main
[0.3.2]: https://github.com/NicolasCarrasco/trumanbox/releases/tag/v0.3.2
[0.3.1]: https://github.com/NicolasCarrasco/trumanbox/releases/tag/v0.3.1
[0.3.0]: https://github.com/NicolasCarrasco/trumanbox/releases/tag/v0.3.0
