# Boxes

A box is one small computer: a screen, a Chromium with its own profile, a downloads folder and its own Linux
user. Rule of thumb: **one box per identity or role**. Every agent session in a box acts as the same person.

You manage boxes from the panel (the **bay**, at <http://localhost:6900>) or from a shell with the `trumanbox`
command inside the container. Both do the same things.

## Create a box

Panel: **Add box**, then a name, a purpose and its autonomy.

```bash
docker exec trumanbox trumanbox add ads "Ad accounts"
```

The command prints the box's screen password, its viewer link, its RDP address and the line that connects
Claude Code to it.

- **Name:** lowercase letters, digits and hyphens, starting with a letter, up to 24 characters. It is what
  agents pass as the `box` argument, the viewer address (`/viewer/ads`) and the RDP username.
- **Purpose:** one line that says what the box is for ("Work mail and docs", "Clean browser for testing").
  Agents read it through `boxes_list` and `box_info` to choose the right box, so write it for them.
- An installation holds up to 10 boxes.

After creating a box, connect your agent to it ([Connect your agent](connect-your-agent.md)) and sign in to its
sites ([Logging in](logging-in.md)).

## See what is running

```bash
docker exec trumanbox trumanbox status
```

```
trumanbox 0.1.0  setup done  sandbox off
  work         :1  rdp 3390  display=ok browser=ok rdp=ok  sessions=1
  qa           :2  rdp 3391  display=ok browser=ok rdp=ok  sessions=0
```

`sessions` counts the agents connected right now. A sleeping box shows `browser=DOWN` here until its next use;
the panel shows it as **Sleeping**. `--json` prints the full state.

## Autonomy

An agent in a box can do whatever the accounts signed in there can do. Each box has an autonomy setting that
every agent connecting to it is told about:

- **Ask first** (the default) tells the agent to say what it is about to do and wait for your yes before it
  sends, pays, publishes or deletes. Reading, searching and filling in drafts need no confirmation.
- **Full** tells the agent to carry the task through on its own and report what it did.

Change it in the panel: **Settings** on the box's card. A running agent picks up the change on its next
`box_info`. The setting is an instruction the agent reads, not a lock on the browser: TrumanBox does not inspect
or block clicks. The firm control is which accounts you sign in to in which box. Give a box the accounts you
would give a new colleague, and no more.

## Box memory: notes, sites and sign-ins

Agents start every session from zero. So that they do not have to guess which box holds which account, each
box keeps a small memory that every agent reads:

- **Sites**: the domains the box is signed in to, or meant for (`mail.google.com`, `github.com`). Agents
  choose the box by them: before opening a site they pick the box whose sites include it. If an agent opens a
  site in the wrong box, the tool result tells it which box the site belongs to.
- **Notes**: free text for the agents: which account is signed in, what a site asks for ("the bank sends a
  code by SMS"), what to avoid. Agents add a dated line when they learn something (`box_note`). Notes never
  hold passwords, codes or tokens: TrumanBox refuses text that looks like one.
- **Seen sites**, learned on its own: the sites agents used in the box with a signed-in session, and the
  well-known sites (Google, GitHub, Microsoft, LinkedIn...) you signed in to through the viewer.
- **Sign-ins**: for each of the box's sites, whether the sign-in is still there: *signed in*, *expires soon*
  (within 48 hours), *signed out* or *unknown*. TrumanBox reads it from the box's cookies, without opening any
  page and without waking a sleeping box. It checks again when the box wakes up and otherwise at most once an
  hour. When a site needs you, the box's card says **Sign in again** and agents tell you before they start.

- **Site notes**: one short note per site that an agent gets the first time it opens that site in a session,
  for example `accounts.google.com: sign in as ana@example.com with the password saved in the browser`. Agents
  add them too (`box_note` with `scope: "site"`). Same rule as notes: never a password, code or token. Agents are
  also told to check on screen that the selected account is the right one before confirming a sign-in.

Edit sites and notes in the panel (**Settings** on the box's card), or from the command line:

```bash
docker exec trumanbox trumanbox memory personal --sites "mail.google.com, github.com" --notes "Personal Gmail"
docker exec trumanbox trumanbox memory personal --site-note accounts.google.com "Pick ana@example.com"
docker exec trumanbox trumanbox memory personal          # what the box remembers, and its sign-ins
```

Resetting a box keeps its sites and notes (they say what the box is for) and forgets what was learned.
Nothing here signs in for you or keeps a session alive: it only tells you, and the agent, in time.

## Pace

A box browses at a person's pace by default (**Natural**): a few seconds between page loads of the same site, a
moment before a click, and typing time, so sites treat it like a person working. Each agent has its own window
and its own pacing: agents working side by side in one box only share the pause when they load pages of the
same site, which is what it is for, and the agent that waited is told so. When an agent already takes
that long between steps, as models usually do, nothing is added. **Fast** adds no pauses. Agents are told to
use natural on signed-in and sensitive sites and fast for local pages, documentation and bulk reading of public
pages, and they may switch it themselves, for the box or for one action. Change it in **Settings** on the box's
card. Details: [MCP.md](MCP.md#natural-pace).

## Chrome profiles and sync

A Chrome **profile** is a separate set of cookies, logins, bookmarks, saved passwords and extensions. One box's
browser can hold several: Chrome makes a new one when you sign in to Google and accept "create a profile", or
add a person from the profile menu. Agents always act in exactly one of them.

- **TrumanBox pins one profile per box.** The browser starts with that profile, and before an agent opens a
  tab TrumanBox brings it back to the front, so opening another profile's window by hand does not move the
  agents. The first time, the pin is the profile the browser used last (or `Default`), so nothing changes
  for a box you already had.
- **See and change it.** When a box has more than one profile, its card says so ("2 Chrome profiles · agents
  use ana@example.com") and has a menu to pick another. Changing it restarts that box's browser; logins are
  kept. **Settings** on the card shows the Google account the profile is signed in to Chrome with, if any.
  Agents read the same thing in `box_info` (`chrome_profile`, `chrome_profiles`) and are told never to switch
  profiles or turn sync on or off.
- **Sync is allowed.** Signing in to Chrome and turning on sync brings your bookmarks and saved passwords into
  the box, and also your **extensions**. An extension can read the pages the agent works on, so a box that
  syncs runs whatever extensions that account has installed.
- **Signing in to Google without a second profile.** Signing in on a site (Gmail, YouTube) is enough for that
  site. If Chrome then offers to "turn on sync" or to "create a profile" for the account and you do not want
  that, decline: the login stays in the box's current profile.
- **Turn sync off for a box.** **Settings** → untick **Allow Chrome sync and new profiles**. That box's browser
  then runs with sync off (`--disable-sync`) and offers no new profiles (the `BrowserAddPersonEnabled` setting,
  written to that box's own `Local State`). Chrome's policy files would do the same but are shared by every
  box, so TrumanBox does not use them for this. It never signs anyone out of Google.

## Token use

What an agent pays to drive a box is mostly page snapshots and images. TrumanBox keeps both small by default
and leaves the full version one argument away:

- `browser_snapshot` shows what is on screen (plus a little below), the headings of the rest of the page as an
  outline, and cuts long lists after 10 items. `full: true` gives the whole page; `changes: true` only what
  changed since the agent's last snapshot. The refs are the same either way.
- After a click, typing or a key on a page the agent has a snapshot of, the result says in a few lines what
  changed on it, so it often needs no new snapshot.
- Screenshots are 1280 px on the long edge, as JPEG (**Normal**). `quality: "low"` is 1024 px, `"high"` the
  full resolution PNG. An agent can capture one element (`target`) or a rectangle (`region`): sharper and
  cheaper. `screen_capture` is the same, and `screen_click` takes coordinates on the image the agent got. Set
  the box's default in **Settings** (**Screenshots for agents**).
- The page is never resized for this: the person watching sees the same screen.

Measured with the same 27 calls (open, snapshot, click, snapshot again, screenshot on five public pages, and
one `screen_capture`), in tokens as a model counts them (text about 4 characters per token; images
width x height / 750 after the API scales them down):

| Page (public, Dec 2026) | Before | After | What changed most |
|---|---:|---:|---|
| Wikipedia article (Chile) | 412,562 | 13,683 | Snapshot 206,109 → 7,028: the article is 100 screens long |
| News homepage (BBC) | 31,654 | 7,829 | Snapshots 11,601 → 3,499 and 18,232 → 2,913 |
| GitHub repository page | 25,549 | 8,760 | Snapshot 20,827 → 4,509 |
| GitHub sign-in form | 2,758 | 2,777 | Already small; the click now also says what changed (+408), so the second snapshot is not needed |
| Hacker News front page | 26,445 | 4,857 | Snapshots 11,187 → 1,686 and 13,546 → 1,811 |
| One screenshot (any page) | 1,623 | 1,317 | 1599x912 PNG → 1280x737 JPEG (bytes: 30 to 650 KB → 20 to 135 KB) |
| One `screen_capture` | 1,548 | 1,414 | 1600x1000 PNG → 1280x800 JPEG |
| **All 27 calls** | **500,553** | **39,357** | **−92 %** (without the Wikipedia article: 87,991 → 25,674, −71 %) |

How the screenshot size was chosen: the same page captured at 1024, 1240, 1280 and 1600 px, in color and in
grayscale, checked with OCR on a form, a sign-in page and a wide table. At 1280 px the text stays readable
(93 to 96 % of the words OCR reads at full size on the table and sign-in page; 75 % on the form, which has
few and tiny words) for 19 % fewer tokens; at 1024 px it drops to 38 % on the sign-in page. Grayscale costs the same tokens (they count pixels) and saved no
bytes. Re-laying out the page at 1280x800 instead of scaling the image gave sharper text but more tokens
(1,366) and changes what the person sees, so TrumanBox scales the image. If you prefer crisp text for agents
at the same cost, set `TRUMANBOX_SCREEN=1280x800`: every box's screen, the viewer and RDP get smaller.

The panel shows on each box's card an estimate of the tokens agents spent there today and the tools that
spent most. Each tool result also carries its estimate in `_meta` (`trumanbox/tokens`), which agents do not see.

## Stop, start, revive

Panel: **Stop**, **Start** and **Revive** on the box's card.

```bash
docker exec trumanbox trumanbox down ads      # stop it; it stays stopped until you start it
docker exec trumanbox trumanbox up ads        # start it
docker exec trumanbox trumanbox revive ads    # restart only what is down
```

`up` and `down` without a name act on every box. A stopped box uses no memory, keeps its profile, and stays
stopped until you start it (a sleeping box, below, wakes by itself).

TrumanBox checks every box every few seconds and restarts whatever died, so **Revive** is rarely needed by hand.
Agents have the same button as a tool, `box_revive`.

## Sleep

A box nobody has used for 30 minutes goes to sleep: its browser exits and frees its memory, while its screen
and RDP stay up. Logins are kept, because they live in the profile on disk. The box wakes by itself on the next
use: any agent tool call, a person opening the viewer or connecting over RDP, or **Wake** on its card.

- **What it saves.** In one measurement, a box with three tabs went from about 440 MB awake to about 15 MB
  asleep.
- **How fast it wakes.** About half a second until the browser answers, plus the time the pages take to load.
  Over RDP you see the empty screen for a moment first.
- **What comes back.** The windows that were open, signed in and reloaded. A half-filled form or a scroll
  position is not kept.
- **What keeps a box awake.** A person connected to its screen, or an agent session with windows open. A box
  never falls asleep under an agent that is in the middle of something.

To change it:

- Per box: **Settings** → **Sleep when idle**, in minutes. `0` means the box never sleeps.
- For the whole installation: `-e TRUMANBOX_IDLE_SLEEP_MINUTES=60` (or `0` to turn sleeping off).
- By hand: `docker exec trumanbox trumanbox sleep ads`.

## Reset a box

Wipes a box and brings it back empty: logins, cookies, history, downloads and files the tools wrote are
deleted; the name, purpose, autonomy, sleep setting, RDP port and RDP password stay, so nothing that points at
the box has to change. Agents working in it are disconnected, and the box comes back asleep until its first use.

- Panel: **Delete** on the box's card, then **Reset box** under "Or start over", and click it once more to
  confirm.
- Command line: `docker exec trumanbox trumanbox reset ads`.

It cannot be undone. Agents cannot do it: no MCP tool resets or deletes a box.

## Delete a box

Panel: **Delete**. By default the box disappears from the bay but **its browser profile stays on disk**, so
creating a box with the same name later brings the logins back. Tick **Also delete the browser profile** to
remove logins, cookies and downloads for good.

```bash
docker exec trumanbox trumanbox rm ads            # keeps the profile
docker exec trumanbox trumanbox rm ads --purge    # deletes profile, downloads and output; cannot be undone
```

## Where the data lives

Everything is in the `trumanbox-data` Docker volume, mounted at `/data` in the container:

```
/data/config.toml              boxes and settings
/data/secrets.json             admin password hash, agent token, box passwords
/data/boxes/<name>/profile/    the browser profile: cookies, logins, site storage
/data/boxes/<name>/downloads/  what the browser downloads
/data/boxes/<name>/output/     screenshots, PDFs and files written by agent tools
/data/boxes/<name>/state/      runtime state and logs
/data/boxes/<name>/memory.json the box's sites and notes, and what was learned (seen sites, sign-ins)
```

To get a file out of a box:

```bash
docker cp trumanbox:/data/boxes/work/downloads/report.pdf .
```

## Passwords and the token

| Secret | Where to see it | How to change it |
|---|---|---|
| Admin password (panel and viewer) | You chose it in the wizard | `docker exec -it trumanbox trumanbox passwd` (signs everyone out) |
| Agent token (all boxes) | Panel → **Connect your agent**, or `docker exec trumanbox trumanbox token` | `docker exec trumanbox trumanbox token --rotate`, then update every agent |
| Box token (some boxes) | Shown once, when it is made: `docker exec trumanbox trumanbox token add <box>` | `trumanbox token revoke <id>`, and make a new one |
| Box password (RDP) | Panel → the box's **Connect** | Generated per box, 8 characters |

### A token for some boxes only

The agent token reaches every box. To give an agent only the boxes its job needs, make it a **box token**:

```bash
docker exec trumanbox trumanbox token add shop                    # one box
docker exec trumanbox trumanbox token add shop ads --label "ads agent"
docker exec trumanbox trumanbox token list                         # id, boxes, label; never the token
docker exec trumanbox trumanbox token revoke 3f9a1c2e              # refused from the next call on
```

`token add` prints the token once, with the line that connects Claude Code (`--json` adds the other clients).
Connect the agent exactly as with the main token, to the same `trumanbox` server: only the token changes.
With a box token an agent sees only those boxes (the others do not exist for it), cannot create boxes, and can
still use, describe, tune, wake and put to sleep its own. Deleting a box takes it out of every token, so a box
made later with the same name is not handed to an old token. Rotating the main token leaves box tokens alone.
The panel does not list box tokens yet; the API does (`GET /api/tokens`).

## Back up and restore

The volume is the whole installation. It also holds your logins, so **treat a backup like a file full of
passwords**: store it encrypted.

Back up (stop first, so the browsers write their cookies to disk):

```bash
docker stop trumanbox
docker run --rm -v trumanbox-data:/data:ro -v "$PWD":/backup busybox \
  tar czf /backup/trumanbox-backup.tgz -C /data .
docker start trumanbox
```

Restore, into an empty volume on this or another machine:

```bash
docker run --rm -v trumanbox-data:/data -v "$PWD":/backup busybox \
  tar xzf /backup/trumanbox-backup.tgz -C /data
# then the same docker run you used to install
```

Moving to another server is a backup there and a restore here. Sites may ask you to sign in again when they see
a new address; that is their decision, not something a backup can carry.

## Settings

Most settings also live in a file you can edit from the panel (**Settings**), with `trumanbox settings`, or by
hand: see [settings.md](settings.md), which also covers the activity log. The environment variables below win over
the file. Set them with `-e` on `docker run` (or under `environment:` in Compose):

| Variable | Default | What |
|---|---|---|
| `TRUMANBOX_SCREEN` | `1600x1000` | Size of every box's screen |
| `TRUMANBOX_IDLE_SLEEP_MINUTES` | `30` | Minutes without use before a box sleeps; `0` disables sleeping |
| `TRUMANBOX_BROWSER` | `chromium` | `chrome`, or an absolute path, to use another browser you added to the image |
| `TRUMANBOX_PACE` | empty | `fast` turns natural pace off for every box (see [Pace](#pace)) |
| `TZ` | UTC | Time zone inside the boxes, for example `America/New_York` |
| `TRUMANBOX_PUBLIC_HOST` | `localhost` | Name people and agents use to reach this host; shown in links and commands |
| `TRUMANBOX_PUBLIC_PORT` | `6900` | Host port of the panel, if you publish it elsewhere |
| `TRUMANBOX_PUBLIC_RDP_BASE` | `3389` | Host RDP port of box N is this plus N |
| `TRUMANBOX_PUBLIC_SCHEME` | `http` | `https` when a TLS proxy stands in front of the panel |
| `TRUMANBOX_ALLOWED_ORIGINS` | empty | Extra browser origins allowed to call the API and MCP, comma separated |
