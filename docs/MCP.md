# The MCP gateway

Agents reach TrumanBox at `http://<host>:6900/mcp` with MCP over Streamable HTTP and the agent token as
`Authorization: Bearer <token>`: one server, named `trumanbox`, for every box. This file records how its
sessions work, which protocol revisions are served and why. The interfaces and the tool table are in
[ARCHITECTURE.md](ARCHITECTURE.md).

## One server, every box

`/mcp` exposes five tools that manage the installation (`boxes_list`, `box_create`, `box_update`,
`box_sleep`, `box_wake`) and every tool of a box (`browser_*`, `screen_*`, `box_info`, `box_note`, `box_secrets`,
`box_fill_secret`, `box_request_secret`, `box_handoff_status`, `box_release`,
`box_view`, `box_focus`, `box_exclusive`, `box_revive`) with one more required argument, `box`. The gateway
takes `box` out of the arguments and hands the rest to that box, so inside a box nothing changed.

- One MCP session on `/mcp` owns, per box it touches, one box session (below), opened on the first call
  that names the box. `boxes_list`, `tools/list` and `initialize` open none and wake nothing: the Playwright
  tool list comes from the cache.
- `box_release` with `box` ends this session's part in that box (its windows close, and it no longer shows
  in the panel); without `box`, in every box it used. `DELETE` and the idle limits do the same for all.
- A box made with `box_create` starts asleep and is usable at once, in the same session. Errors carry the
  codes `invalid_name`, `box_exists`, `too_many_boxes`; a wrong or missing `box` gets `unknown_box` or
  `invalid_arguments`, both listing the boxes that exist; `box_sleep` on a box somebody is using gets
  `box_in_use`.
- With no boxes, only the five management tools are listed. The server declares `tools.listChanged`, and
  the answer to the `box_create` that makes the first box carries `notifications/tools/list_changed` on
  its own response stream (session era; there is no `GET` stream). A client that ignores it still gets the
  full list on its next `tools/list`.
- No tool deletes or resets a box, reads a password or reads the token, and none stores or reads the value of
  a box secret (below).
- **Box tokens.** A client connected with a box token (`trumanbox token add <box>`) is served the same
  server limited to that token's boxes: `instructions`, `tools/list`, `boxes_list` and every `box` argument
  see only them, any other name gets `unknown_box` (listing only its boxes), `box_create` is not listed and
  answers `not_allowed`, and `/mcp/<box>` answers `404` for a box out of reach. A session is served only to
  the token that opened it: another token presenting its `Mcp-Session-Id` (or `Trumanbox-Session`) gets
  `404`. A revoked token gets `401` on its next request.
- `instructions` name every box with its purpose and autonomy, and tell the agent to pick by purpose with
  `boxes_list`, to prefer a service's own API when there is one, to follow the autonomy of the box it acts
  in, and that the person signs in through the box's viewer link.

**Advanced: one box only.** `/mcp/<box>` serves the same protocol with that box's tools and no `box`
argument (no management tools). It is what the single server is built on and it keeps working, for an
agent that should be handed exactly one box; register it by hand under any name, with the same token.
The panel, the installers and the plugin only set up `/mcp`.

**Fewer tools.** Both endpoints take `?tools=browser`, `?tools=screen` or both, comma-separated: the client is
offered only those groups, plus the box tools, which always come (`http.tool_groups`, `http.offered`). A tool
left out is unknown to that client (`-32602` on `tools/call`); an unknown group is a `400`. Without the
parameter, everything is offered. Counts and sizes: [connect-your-agent.md](connect-your-agent.md#load-fewer-tools).

## What a session is

A box session is what one MCP client holds on one box (through `/mcp`, or directly on `/mcp/<box>`). It owns the windows it opened, may hold the screen
focus or the exclusive lock, and lazily gets one `@playwright/mcp` process connected to its own filtered
CDP endpoint (loopback only). Ending a session closes its windows, never the browser's last one.

A session ends:

- on `DELETE`;
- after `session_idle_minutes` without a call (default 20), if it has windows open. Not while the person
  may be working in them: a handoff of the session (`box_view {ask}`) still waiting for an answer, or a person
  holding the box's screen (viewer or RDP), keeps it open; and the clock counts from the last of the session's
  calls (any call naming that box, `box_handoff_status` included, and a call still running such as a `wait`),
  the end of its last handoff (answered or expired) and the person's last input on that screen. Ending a
  session whose handoff is still open, or that expired unanswered, is logged;
- sooner, when its client has plainly left it behind: when a client starts a new session on a box and
  already holds three or more sessions there that have been quiet for 2 minutes, only the two most
  recently used of those stay. "The same client" is the same `clientInfo.name` from the same remote
  address. `claude -p` never says goodbye, so without this every run left a session and its windows in
  the box for the full idle time. A session used in the last 2 minutes, with a call running or waiting for
  the person (above), is never ended this way, and neither is one a stateless client named itself (`Trumanbox-Session`);
- after 15 minutes without a call (`TRUMANBOX_EMPTY_SESSION_IDLE_S`), if it holds nothing: no windows and no
  Playwright process. Most clients never send `DELETE`, so this is how their sessions end. A client that
  is still there gets `404` on its next request and initializes again, having lost nothing.

After 10 quiet minutes a session's Playwright process is stopped to save memory; its windows stay and the
next call starts a new one. A session with no windows never keeps its box awake (ARCHITECTURE.md, "Sleep"),
and a tool call that needs the browser wakes a sleeping box first: `browser_*`, `screen_*`, `box_view`,
`box_focus` and `box_revive`. `box_info`, `box_release` and `box_exclusive` do not (`box_info` answers
`asleep: true`). Measured on the development container: the browser answers about 0.6 s after the call
that wakes it; the windows it had come back within the next 3 s.

### Lanes: subagents that share a session

Subagents an agent starts (Claude Code's, for example) send their calls through their parent's MCP
connection, so to TrumanBox they are one session: one set of windows and one active tab. Two of them working
in the same box at once would switch each other's tab and navigate each other's pages. A **lane** keeps them
apart: every `browser_*` tool and `box_release` take an optional `lane`, any short name (up to 64 characters).

- Windows and the active tab belong to (session, lane). Each lane gets its own windows and its own Playwright
  process, opened on its first call; a popup belongs to the lane of the tab that opened it (`openerId`).
- No `lane` is the session itself, exactly as before lanes existed.
- `box_release {lane}` closes only that lane's windows (and stops its Playwright); the other lanes and the
  session's own windows stay. `box_release` without `lane` closes everything of the session, lanes included.
  On `/mcp`, `box_release {lane}` without `box` does it in every box the session used.
- The screen focus, the exclusive lock and handoffs stay the session's: a lane shares them with its session.
- `box_info` counts the lanes' windows in `my_windows` and lists them in `my_lanes` (`{lane: windows}`);
  `boxes_list` marks them `yours` with their `lane`; the panel lists each lane as a session of its own. A lane
  ends like any session (idle limits, `DELETE`), and its session's end ends it. At most 16 lanes per session
  and box (`TRUMANBOX_MAX_LANES`; past that, `too_many_lanes`).
- The instructions tell the agent: "If you split work across subagents that use the same box, give each its
  own lane (any short name)." The orchestrating agent passes the name on to each subagent.

## What the agent is told

`initialize` (and `server/discover`) return `instructions` written for the box (and a "Pace" section: see
"Natural pace"): how windows and the screen
are shared, that logins, verification steps and captchas are worked with the tools at hand (`browser_*`,
`screen_*`) and that `box_view` brings the person in when the agent is stuck or needs a secret only they
have, and the box's autonomy rule (`ask`: confirm before sending, paying, publishing or deleting; `full`:
proceed and report). `box_info` returns `autonomy` and `autonomy_rule` as they are at that moment. This is
guidance for the model, not enforcement.

The box memory (ARCHITECTURE.md, "Box memory and sign-ins") is part of what the agent is told, in its own
block of the instructions: pick the box whose `sites` or `seen_sites` include the site, read its notes before
starting, save what it learned with `box_note` (never a secret), register a box's site with `box_note {site}`
(adds one) or `box_update {box, sites}` (the whole list), tell the person first when a site it needs
is `signed_out` or `expiring`, and work in one tab. The single server's list of boxes carries each box's sites;
`/mcp/<box>` adds the box's sites and the first line of its notes. Results of `browser_*` calls may carry one
more text item from TrumanBox: the viewer link to give the person, the first time the session works in the box (or
the wall's, once, when it goes on to a second box; setting `share_link`), a hint when another box also lists a
just-opened site and this one shows no sign-in there, a reminder past 6 tabs, and the box's
note for a site (`site_notes`), the first time the session lands on it (once per session and note). Agents add
site notes with `box_note {site, note, scope: "site"}` (same secret checks as notes), and are told to check on
screen that the selected account is the intended one before confirming an account chooser or a sign-in.

## Box secrets: opaque output

The person stores values per box ([secrets.md](secrets.md), `trumanbox/vault.py`); agents fill them by name.

- `box_secrets` (and `secrets` in `box_info` and `boxes_list`) lists names, kinds (`stored`, `linked`) and
  sites (or `any_site`). When a box the client
  reaches has secrets, the `instructions` carry one more line naming them and telling the agent to fill them
  with `box_fill_secret`. Always, secrets or not, they carry the rule never to ask the person to paste a
  password or ID number into the chat, and to hand them the screen (`box_view {ask: "takeover"}`) for one that
  is not stored; `box_request_secret` is for a secret the person wants kept. With a vault
  passphrase and the vault locked, `box_secrets` adds `vault_locked: true` and `unlock_url`.
- `box_request_secret {name, site, note?}`: records a request (`vault.request_secret`, in
  `/data/vault/_requests.json`: box, name, origin, note, time; never a value) and answers `{box, name, site, url,
  already_stored, message}`. `url` is the panel at `people_url` with `?secrets=<box>&name=<name>&site=<origin>`:
  the form, filled in, behind the panel's login. The message tells the agent to give the person the link and
  never to ask for the value in the chat. Wakes nothing, opens no session; a box token reaches only its boxes.
  A note that holds a stored value is refused.
- `box_view {ask?, question?, handoff_id?, lane?}`: the window put on the screen is the session's, or with
  `lane` that lane's (without one, when the session has no window of its own, the lane it used last);
  `box_focus` and the `screen_*` tools take `lane` the same way. While a handoff of the session is pending its
  hold of the screen does not run out, so the person finds that window on top whenever they open the link.
  With `ask` (`approve`, `code` or `takeover`) it also records a handoff request
  (`trumanbox/handoff.py`, in `/data/handoff/requests.json`: box, kind, the agent's one line, the page's origin,
  session, time, status) and answers `handoff_id` and `handoff_url`, the page `/h/<id>` behind the panel's login,
  made for a phone. The agent puts that link in its reply to the person. With `handoff_id` it reopens that
  request of the same box (pending again, new line, `kind` changed if `ask` is given) instead of making a new
  one: a step in parts keeps one link, and the person's page, which keeps polling after an answer, shows the next
  part. See [handoff.md](handoff.md).
- `box_handoff_status {id, wait?}`: with `wait` (seconds, at most 120) the call holds while the request is
  pending, looking once a second, and answers as soon as it changes; the SSE keep-alive covers the wait.
  For a `takeover` or a `code` the wait also ends, still `pending`, with `page_moved_to` (origin and path) when
  the page the person was asked to work in has settled somewhere else: they did the step and did not tap Done.
  `{id, box, kind, text, site, status, note, at, answered_at, message}`, status
  `pending`, `approved`, `denied`, `done` or `expired` (after 30 min). Never a code's value: a code typed on the
  page goes into the box's focused field and is scrubbed from results as `[code]` for 10 minutes. Only the
  panel session answers (`POST /api/handoff/<id>`, `POST /api/handoff/<id>/code`): an agent token gets 401, so an
  agent cannot approve its own request. Wakes nothing, opens no session.
- Every fill is a **sensitive action** (`trumanbox/alerts.py`): the box's `/data/events/<box>.json` gets
  `{at, kind: "secret_filled", secret, origin, who, field}`, and `kind: "submit_after_fill"` when the same session
  clicks, presses Enter or types with `submit` within 2 minutes. The viewer and the panel show them; nothing is
  blocked.
- `box_fill_secret {name, target, element?, pace?}`: one `browser_evaluate` through the session's Playwright
  checks that `target` (a ref or a CSS selector) is a text field, focuses it, selects what it holds and returns
  its frame's origin; that origin must pass the secret's sites (`vault.site_allows`). The value is then typed
  over a CDP connection of TrumanBox's own (`windows.type_into_focused`: `Input.dispatchKeyEvent` key by key,
  at the box's pace, as `screen_type`), never through Playwright, so it is in no Playwright code, log or
  answer. The field is checked afterwards (letters and digits compared, so a page that reformats still
  counts): `holds_value` true, false, or null inside a frame.
- **Every tool result is scrubbed** where it leaves the gateway (`http._call_tool`), for both endpoints and
  both protocol eras, and so are the `instructions`: `scrub.Scrubber` replaces the stored values of every box
  (named only for boxes the connection reaches) and their variants in every string of the result, skipping
  base64 payloads (`data`, `blob`: images). If the vault cannot be checked the result is withheld
  (`scrub_failed`).
- **Password fields.** After a `browser_*` call whose result shows a textbox with a value, or that may carry a
  field's value (`browser_evaluate`, console, network), the gateway reads the
  values of the password fields of the session's current tab over CDP (document, open shadow roots,
  same-origin frames) and replaces them with `[password]`.
- `box_note` refuses a note that contains a stored value (`note_refused`).
- **Files.** Playwright runs with `--snapshot-mode none` (no page snapshot written after each action) and
  `--output-dir` set to a per-session spool in `/data/vault/spool/` (daemon only). After each call
  (`tools._publish_outputs`) new files there are scrubbed (text files: snapshots, network bodies) and moved to
  the box's `output/`, and the file links in the result are rewritten to their new place; text too big to
  scrub stays in the spool; `console-*.log` stays there, scrubbed, and the spool is deleted with the session.
  A text file a result links to by an explicit `filename` is scrubbed in place. Images, PDFs and downloads are
  not touched.
- **Linked secrets** (`trumanbox secret link`, experimental): `box_fill_secret` runs the link's command in a
  thread of the daemon (`vault.reveal_for_fill`) and keeps the value in memory for the scrubber
  (`vault.LINK_TTL_S`, renewed each time the scrubber finds it). A failure is `vault_unavailable`, with the
  reason and never the command's output.

## Natural pace

A box browses at a person's pace by default, so sites treat it like a person working, and when a site pushes
back the agent stops and asks you instead of retrying. Two layers, both in `trumanbox/mcp/pace.py`:

- **What the agent is told.** The server `instructions` carry a "Pace" section (kept apart from the rest of
  the text): read a page before clicking, leave a few seconds between page loads on the same site, do not open
  many pages of one site at once or from several sessions, and on an "unusual traffic" or access-denied page,
  a 403 or 429, a captcha that keeps coming back or a new sign-in wall, stop, call `box_view` and wait instead
  of retrying in a loop. `box_info` and `boxes_list` return the box's `pace` (`box_info` also `pace_rule`).
- **What the gateway does.** Each box has `pace`: `natural` (default) or `fast`. At `natural`, before the
  tool runs:

| Tool | Pause |
|---|---|
| `browser_navigate`, `browser_navigate_back` | Starts at least 1.5 to 4 s (random each time) after the previous navigation to the same site in the box started (the site is the host without subdomains: `mail.google.com` counts as `google.com`; back counts as the site of the page the session is on). Sessions loading the same site queue up; sessions on different sites do not wait for each other. One that waited for others gets a line saying how many agents are using that site in the box, and to use another box for another account or a long task |
| `browser_click`, `screen_click` | At least 150 to 600 ms after the same session's previous paced action ended (each agent's own window: another agent's clicks do not count) |
| `browser_type` | Waits as long as typing would take, 30 to 120 ms per character, then fills the field as before |
| `screen_type`, `box_fill_secret` | Types key by key with 30 to 120 ms between keys (`screen_type`: 12 ms at `fast`; `box_fill_secret`: none) |

  Typing takes at most 5 s per call (longer text types faster). A pause that has already passed costs
  nothing: an agent that takes a few seconds per turn, as models do, rarely waits at all. `fast` adds no
  pause. The numbers are constants at the top of `pace.py`.

The agent may change pace on the fly: `box_update {box, pace}` for a whole box (unlike autonomy, the agent
may switch this on its own), or `pace: "natural" | "fast"` on a single `browser_navigate`,
`browser_navigate_back`, `browser_click`, `browser_type`, `screen_click` or `screen_type` call (it is taken
out before the call reaches Playwright). It is told to use `natural` for sites where the box is signed in,
sensitive accounts and sites that pushed back, and `fast` for its own local pages, documentation and bulk
reading of public pages. People set it in the panel (box **Settings**) or with `PATCH /api/boxes/<box>`
`{"pace": "fast"}`. `TRUMANBOX_PACE=fast` in the container's environment makes every box fast.

This is courtesy, not disguise: the pauses change how often the box acts, not what the browser is or says about
itself. Nothing guarantees that a site will not block an agent.

## Token use

All in `trumanbox/mcp/lean.py` (text only) and `tools._lean`, `tools._screenshot` (browser side). Measured
before and after, per page, in [boxes.md](boxes.md#token-use).

- **Compact snapshots.** `browser_snapshot` without `full`, `target`, `depth`, `filename` or `boxes` asks
  Playwright for the whole snapshot with `boxes: true` and shows: the elements whose box crosses the viewport
  (plus a quarter of a viewport below; the height comes from `Page.getLayoutMetrics`), the headings outside it
  as an outline (40 at most), runs of 16 or more siblings of one role cut to 10 with a line that says how to see
  them (`target` the list's ref), no `[cursor=pointer]`, no boxes, lines cut at 400 characters and link
  addresses at 100. A first line says how many elements were left out above and below. Because the snapshot
  underneath is a whole one, every ref stays valid. `full: true` returns Playwright's answer untouched.
- **Diffs.** Each whole snapshot is kept per session (in memory, without boxes). `changes: true` answers only
  the changed lines (with the line above each change for context), "No changes", or the compact snapshot when
  more than 60 lines changed or there is nothing to compare. After `browser_click`, `browser_type`,
  `browser_press_key`, `browser_select_option`, `browser_fill_form`, `browser_hover`, `browser_drag`,
  `browser_handle_dialog`, `browser_file_upload` and `browser_mouse_click_xy` on the page of that last snapshot
  (same address without `#`), TrumanBox takes a new snapshot and adds "What changed on the page" (40 lines at
  most), "no change", or "the page changed (N lines)". Not on another page, nor on a page whose snapshot passed
  300,000 characters.
- **No code in answers.** Playwright runs with `--codegen none`: the "Ran Playwright code" section is gone.
- **Screenshots.** `browser_take_screenshot` takes `quality` (`low` 1024 px JPEG 60, `normal` 1280 px JPEG 70,
  `high` as Playwright takes it; default: the box's `image_quality`) and `region` `{x, y, width, height}` in
  viewport CSS pixels. Below `high`, TrumanBox captures over its own CDP connection (`windows.capture`:
  `Page.captureScreenshot` with a clip and a scale), so the page is never resized or re-laid out and the person
  watching sees nothing change. With `target` the element is scrolled into view if it is off screen and clipped
  (to the viewport). The image is also saved in the box's `output/`. `fullPage`, `filename`, `type`, `high` and
  elements inside frames go to Playwright, as before.
- **screen_capture** takes `quality` or `full: true`; below `high` it is scaled with netpbm to fit 1280 (1024)
  px and encoded as JPEG (`runtime.screen_image`). The session keeps the scale, and `screen_click` maps the
  coordinates of that image to the screen (`screen_point` in the answer).
- **Counting.** Every result leaving `http._call_tool` gets `_meta: {"trumanbox/tokens": {text, image, total}}`
  (text: characters / 4; images: width x height / 750 after fitting 1568 px and 1.15 megapixels, as the Claude
  API bills), and the total is added to the box's count for the day (`mcp/tally.py`, `<data>/usage.json`,
  written at most every 30 s), which the state document carries as `tokens` and the panel shows on the card.
- The scrubber and the password masking still run on everything, after these changes: a diff or a compact
  snapshot that shows a field's value is masked like a full one.

## Protocol revisions

Checked against the specification at modelcontextprotocol.io, against Claude Code 2.1.341 and against the
OpenAI Codex CLI 0.172 (December 2026).

| Revision | Shape | Served |
|---|---|---|
| 2025-03-26, 2025-06-18, 2025-11-25 | `initialize` mints `Mcp-Session-Id`; `DELETE` ends the session | Yes, the default |
| 2026-07-28 | Stateless: no `initialize`, no session id; metadata in `_meta` and mirrored headers | Only with a `Trumanbox-Session` header |

The 2026-07-28 revision removed protocol-level sessions, and a stateless client sends nothing that tells
two of its processes apart. TrumanBox cannot work that way by default: two agents with the same token would
share windows without knowing it. So:

- **Session-era clients** work as the specification of their revision says. An unknown or expired session
  id gets `404`, and the client initializes again.
- **Clients that speak both eras** (Claude Code does) open with a stateless `server/discover`. Without a
  `Trumanbox-Session` header TrumanBox answers `400` with JSON-RPC error `-32000`, exactly what a session-era
  server answers to a request without a session id. That is not one of the stateless-era errors, so the
  client falls back to `initialize` and gets a session of its own.
- **Stateless-only clients** name their session themselves: every request carries
  `Trumanbox-Session: <name>` (letters, digits, `. _ : @ -`, up to 64). Requests with the same name on the
  same box are the same session. They are then served per 2026-07-28: `server/discover`, `tools/list`,
  `tools/call`, header validation (`-32020`), unsupported version (`-32022`), unknown method (`404`).
  Two agents need two names.

What Claude Code 2.1.341 does over HTTP, as observed:

1. `POST server/discover` with `MCP-Protocol-Version: 2026-07-28` and `Mcp-Method`.
2. On the refusal above: `POST initialize` asking for `2025-11-25`, then `notifications/initialized`.
3. `GET` for a server stream (answered `405`: TrumanBox never sends unsolicited messages), `tools/list`.
4. `tools/call` with `Accept: application/json, text/event-stream`.
5. It does **not** send `DELETE` when it exits. Idle expiry is how its sessions end, so agents are told to
   call `box_release` when they finish.

If the stateless probe is answered instead, Claude Code stays stateless and sends no session or process
identity at all; that is why the header is required.

What the Codex CLI 0.172 (`codex-mcp-client`) does, as observed with `tests/test_mcp_codex_e2e.py`:

1. `POST initialize` straight away (no stateless probe); it settles on `2025-06-18`.
2. `notifications/initialized`, a `GET` (answered `405`), `tools/list`.
3. `tools/call` with SSE accepted.
4. `DELETE` when it exits: its session ends at once and its windows close.

Nothing in the gateway had to change for it. Its whole configuration, in `~/.codex/config.toml`, with the
token in the environment (`export TRUMANBOX_TOKEN=tb_...`), is the same as in the README:

```toml
[mcp_servers.trumanbox]
url = "http://localhost:6900/mcp"
bearer_token_env_var = "TRUMANBOX_TOKEN"
```

The end-to-end test registers one box's endpoint instead (`/mcp/<box>`, the advanced single-box variant above):
that table gets the tools of that box only, with no `boxes_list` or `box_create`.

In the interactive TUI Codex asks before each MCP tool call. `codex exec` cannot ask and refuses them
("MCP tool call requires approval, but approval policy is never") unless the server's table also says
`default_tools_approval_mode = "approve"`. That switch is Codex's own approval, separate from the box's
autonomy setting.

## Transport details

- `tools/call` is answered as a short SSE stream when the client accepts it, with a comment line every 15 s.
  A slow call (up to `TRUMANBOX_CALL_TIMEOUT_S`, default 300) does not trip HTTP idle timeouts, and a client
  that closes the stream cancels its call. Everything else is plain JSON.
- `notifications/cancelled` (session era) cancels the named call.
- `GET` is `405`. Batches are refused (removed from the protocol in 2025-06-18).
- `Origin`, when present, must be `localhost`, `trumanbox.localhost`, a loopback address, the configured `public_host`, or listed
  in `TRUMANBOX_ALLOWED_ORIGINS` (comma separated); otherwise `403`. The `Host` header is not trusted.
- `initialize` and `tools/list` never start a browser or Node: the Playwright tool list is cached per
  `@playwright/mcp` version in `<data>/cache/`.
- The `Mcp-Session-Id` is a credential. Panels and state files show a short public id derived from it.

## Errors

Tool failures are results with `isError: true` whose text (and `structuredContent`) is a JSON object with a
stable `code`:

| Code | Meaning |
|---|---|
| `focus_held` | A person, or another session's `box_focus`/`box_view`, holds the screen (the short hold of another session's `screen_*` call is waited for, up to 20 s). The error has `holder`, `holder_kind` (`person` or `agent`), `until` and `remaining_s`. `browser_*` tools still work. `box_view` does not fail against a person: their hold stays and your window comes up for them |
| `exclusive_held` | Another session locked the box |
| `not_retried` | The connection broke during an action. The box was revived; the action was not repeated |
| `still_failing` | The browser was lost again right after a revive |
| `call_timeout` | No answer within the limit; the call was cut |
| `revive_failed`, `box_down`, `screen_failed` | The runtime could not bring the box or its screen up |
| `cancelled` | The client cancelled the call |
| `unknown_box`, `invalid_name`, `box_exists`, `too_many_boxes`, `box_in_use` | From the single server: see "One server, every box" |
| `not_allowed` | `box_create` with a box token: a box token cannot create boxes |
| `note_refused`, `notes_full` | `box_note`: the text looks like a password, code or token; the notes would pass 2000 characters (rewrite them with `replace`) |
| `unknown_secret`, `site_not_allowed`, `not_a_field`, `fill_failed`, `fill_lost_focus`, `secret_unavailable`, `vault_unavailable` | `box_fill_secret`: no secret by that name (the answer lists them); the field's page is not one of the secret's sites; the target is not a text field or is read-only; the field could not be reached; the page moved the focus before typing; the stored value does not open (key missing or file changed); a linked secret's command failed. Nothing is typed in any of these |
| `vault_locked` | `box_fill_secret` on a stored secret while the vault has a passphrase and is locked: the message carries `unlock_url` (the panel's unlock form) for the person. Nothing is typed |
| `scrub_failed` | The result could not be checked for stored secrets, so it was withheld |
| `setting_pinned` | `box_update` on a value the person fixed for that box in settings.json ([settings.md](settings.md)) |
| `invalid_arguments`, `playwright_error`, `playwright_missing`, `too_many_sessions`, `internal_error` | As named |

After a failure only read-only or idempotent tools are retried, once: `browser_navigate`,
`browser_snapshot`, `browser_take_screenshot`, `browser_tabs` with `list`, and tools Playwright marks
`readOnlyHint`.

## What the gateway needs from the runtime

Chromium must run with `--disable-backgrounding-occluded-windows --disable-renderer-backgrounding`.
Sessions' windows overlap on one screen; without those flags a covered window stops rendering and
Playwright clicks on it time out.

## Tests

```
python3 -m venv .venv && .venv/bin/pip install aiohttp pytest pytest-asyncio
npm install                                   # @playwright/mcp, pinned in package.json
.venv/bin/python -m pytest                    # everything that needs no container and no model
TRUMANBOX_E2E_CLAUDE=1 .venv/bin/python -m pytest tests/test_mcp_claude_e2e.py -s    # real Claude Code, one model call
TRUMANBOX_E2E_CODEX=1 .venv/bin/python -m pytest tests/test_mcp_codex_e2e.py -s      # real Codex CLI, one model call
TRUMANBOX_LIVE_URL=http://127.0.0.1:6900 TRUMANBOX_LIVE_CONTAINER=trumanbox \
  .venv/bin/python -m pytest tests/test_runtime_live.py -s    # a running container: both protocol eras, sleep and wake, RDP
```

The browser tests start their own Chrome or Chromium on Xvfb (display `:61`, CDP port `9461`, HTTP port
`16961`; see `tests/mcp_support.py` to change them) and need `xdotool`, `xwd` and `xwininfo`.
