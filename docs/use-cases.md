# Use cases

What an agent can do with a TrumanBox box that it could not do, or would rather not do, with a plain browser tool.
Every case below was run on 2026-12-12 against a fresh installation built from the `next` branch (what became
0.3.0), on public practice sites and a local test page, with fake data. A scripted MCP client made the same calls
an agent makes; the prompts are what you would type to your agent. Numbers are from those runs, not estimates.

Across the 261 tool calls of these runs, no stored secret value came back in a tool result, with one exception
that is now documented (case 8).

**Contents:** [Sign-in and secrets](#sign-in-and-secrets) ·
[Hand-off to a person](#hand-off-to-a-person) · [Many agents, one box](#many-agents-one-box) ·
[Fewer tokens](#fewer-tokens) · [Memory and routine](#memory-and-routine) ·
[Control and safety](#control-and-safety) · [Why not just...?](#why-not-just) · [Not tested yet](#not-tested-yet)

## Sign-in and secrets

Pasting a password into the chat sends it to the model's provider, and many agents decline to type one anyway.
Box secrets let the agent fill a value by name while the value stays out of everything it reads.

### 1. Sign in with a password the agent never sees

> "Sign in to the practice site with the stored password and tell me what the secure area says."

You store the password once (`trumanbox secret set work the-internet --site https://the-internet.herokuapp.com`).
The agent types the username, calls `box_fill_secret` on the password field and clicks Login. It lands on
`/secure`. Fills took 1.0 to 3.0 s in these runs, typed key by key. The login page prints its own demo password as a hint;
in the agent's snapshot that text came back as `[secret:the-internet]`.

Tools: `box_secrets`, `browser_type`, `box_fill_secret`, `browser_click`.
Tested: 2026-12-12, the-internet.herokuapp.com.

### 2. Fill a national ID number on a form that reformats it and repeats it back

> "Fill in the benefits form with my RUT and send it."

The stored value is `12345678-5`. The page reformats it to `12.345.678-5` when the field loses focus, and after
sending it prints "Request received for ID ...". In every snapshot and click result the agent got
`[secret:rut]`, for the field and for the confirmation line. A screenshot of the field shows the digits: images
are not scrubbed (see [secrets.md](secrets.md#what-it-does-not-do)).

Tools: `box_fill_secret`, `browser_press_key`, `browser_click`, `browser_snapshot`.
Tested: 2026-12-12, local test page.

### 3. Refuse a look-alike page

> (A page asks for the same ID on another address.)

The secret is allowed on `http://localhost:8000`. On a copy of the form at `http://localhost:8001`, the fill
answers `site_not_allowed` and names both origins. The field stayed empty: nothing was typed.

Tools: `box_fill_secret`. Tested: 2026-12-12, local test pages.

### 4. A script that reads the field gets a placeholder

> (An agent runs a script that returns the field's value, on purpose or by accident.)

`browser_evaluate` returning the password field's value answered `"[password]"`; on the ID field it answered
`"[secret:rut]"`. This stops accidents. An agent set on spelling the value out can still get it from the page,
as [secrets.md](secrets.md#what-it-does-not-do) says.

Tools: `browser_evaluate`. Tested: 2026-12-12, the-internet.herokuapp.com and local test page.

### 5. The agent asks for a missing password with a link, not in the chat

> "Sign in to the practice test site."

No secret exists for it, so the agent calls `box_request_secret` and gives you a panel link with the box, name
and site already filled in. The request shows on the box's card. You type the value there, the request closes,
and the agent fills it and gets "Logged In Successfully".

Tools: `box_request_secret`, `box_secrets`, `box_fill_secret`. Tested: 2026-12-12, practicetestautomation.com.

### 6. Use the password saved in the box's browser

> "Sign in to the practice site; the browser has the password."

You sign in once on the box's screen and click **Save** in the browser's bubble. Later an agent opens the login
page: the browser fills both fields, the agent's snapshot shows the password as `[password]`, and one
`browser_click` gets it to "Logged in as tomsmith". No secret was set up for this box.

Tools: `browser_navigate`, `browser_snapshot`, `browser_click`. Tested: 2026-12-12, the-internet.herokuapp.com.

### 7. Lock the secrets with a passphrase

> (After a restart, or when you lock them.)

With a passphrase set, a fill on a locked vault answers `vault_locked` with the panel's unlock link for you, and
types nothing. After `trumanbox secret unlock`, the same call fills the field.

Tools: `box_fill_secret`; `trumanbox secret passphrase|lock|unlock`. Tested: 2026-12-12, the-internet.herokuapp.com.

### 8. Keep the password in your own vault

> "Sign in to the practice test site."

`trumanbox secret link ... --from "<command>"` stores a command instead of a value; TrumanBox runs it at fill
time. Tested with a stand-in command (`cat` of a root-only file), not with a vault's CLI. The sign-in worked.
One thing we found: the value is hidden only after its first fill, so this demo page, which prints its password,
showed it in the agent's first snapshot. That limit is now in [secrets.md](secrets.md#what-it-does-not-do).

Tools: `box_fill_secret`. Tested: 2026-12-12, practicetestautomation.com.

### 9. See every fill and the form sent right after

> (You check what agents did with your secrets.)

Each fill is recorded with time, secret name, site, field and agent session, and a send within 2 minutes is
recorded as `submit_after_fill`. Never the value. The panel's card and the viewer show these events (not checked
visually for this page).

Tools: none (the box records it). Tested: 2026-12-12, the-internet.herokuapp.com and local test page.

## Hand-off to a person

### 10. Bring a person in for a code, while other agents keep working

> "If the site asks for a code, get me."

`box_view` returns the box's viewer link and keeps the agent's window on top for 10 minutes. Meanwhile a second
agent's `screen_capture` got `focus_held` with who holds it and until when, and its `browser_*` calls kept
working. The viewer link needs the panel's password: without it, it redirects to the sign-in page.

Tools: `box_view`, `box_focus`. Tested: 2026-12-12, the-internet.herokuapp.com. The phone layout of the viewer
was not exercised here.

### 11. The person signs in once; agents use the session

> "I signed in to the practice site in the work box. Go."

After one sign-in in the box, every later session found the account signed in, with no login step, until the
box was reset (case 32).

Tools: `browser_navigate`. Tested: 2026-12-12, the-internet.herokuapp.com.

### 12. Open the box's screen with a remote desktop client

> "I'll do the sign-in step myself, from my remote desktop app."

Each box has its own RDP port and password. A FreeRDP client on Linux saw the box's screen (the same one the agent
uses, at its size), any user name worked with the box's password, and a wrong password showed nothing.

Tools: none; RDP. Tested: 2026-12-12, FreeRDP on Linux. Windows and Mac clients not tested.

## Many agents, one box

### 13. Two agents, one sign-in, at the same time

> (Two agents, from two different clients, working in the same box.)

Two sessions opened the signed-in page in parallel. Both read "Logged in as tomsmith", each in its own window.
At natural pace the second page load waited its turn: 0.94 s for the first, 4.28 s for the second.

Tools: `browser_navigate`, `browser_snapshot`. Tested: 2026-12-12, the-internet.herokuapp.com.

### 14. Popups stay with the agent that opened them

> "Open the link that opens a new window and read it."

Agent A clicked a link that opens a new window. A's `browser_tabs` listed 2 tabs; agent B, in the same box,
listed only its own 1. B cannot see or touch A's popup.

Tools: `browser_click`, `browser_tabs`. Tested: 2026-12-12, the-internet.herokuapp.com/windows.

### 15. Keep a box to yourself for one job

> "Lock the box while you run the checkout test."

With `box_exclusive`, another session's call got `exclusive_held`, naming the holder. Released, it worked
again. The lock also frees itself after 30 idle minutes.

Tools: `box_exclusive`. Tested: 2026-12-12, the-internet.herokuapp.com.

### 16. One identity per box

> "Check the secure area from the qa box."

In the clean `qa` box the same address sent the agent to the login page, and the result added a hint: box "work"
also lists the site, `qa` shows no sign-in there, so if that is the account it meant, use that box. Boxes do not
share cookies. A box that is signed in to the site gets no hint, so two boxes can hold the same site with
different accounts (a personal and a work Google).

Tools: `browser_navigate`. Tested: 2026-12-12, the-internet.herokuapp.com.

### 17. The agent makes a box when it needs one

> "Make a box for my personal demo accounts."

`box_create` made the box, and the same session opened a page in it right away: 1.98 s for both.

Tools: `box_create`, `browser_navigate`. Tested: 2026-12-12, saucedemo.com.

## Fewer tokens

### 18. Read a long article for 7,028 tokens instead of 204,405

> "What does this article say about the economy?"

On the Wikipedia article "Chile", the default snapshot (what is on screen plus an outline of the rest) cost 7,028
tokens; `full: true` cost 204,405.

Tools: `browser_snapshot`. Tested: 2026-12-12, en.wikipedia.org.

### 19. Ask only for what changed

> (After typing in the search box.)

`browser_snapshot {changes: true}` answered in 104 tokens: the two lines that changed. A click or typing on a
page the agent has a snapshot of usually reports the change itself, in 56 to 119 tokens in these runs.

Tools: `browser_snapshot`, `browser_type`, `browser_click`. Tested: 2026-12-12, en.wikipedia.org,
the-internet.herokuapp.com, local test page.

### 20. Screenshots sized for reading, not for posters

> "Show me what the page looks like."

A screenshot cost 1,317 tokens at the default (1280 px JPEG), 865 at `low` and 1,558 at `high`. One element
(`target`) cost 94 tokens. `screen_capture`: 1,415 by default, 1,548 with `full: true`.

Tools: `browser_take_screenshot`, `screen_capture`. Tested: 2026-12-12, en.wikipedia.org.

### 21. See what each box costs

> (You open the panel.)

The state document, and each box's card, show today's tokens and the tools that spent most. In these runs:
670,041 tokens in `qa`, 662,267 of them from snapshots (mostly the `full: true` measurements above).

Tools: none. Tested: 2026-12-12.

## Memory and routine

### 22. A note that waits for the next agent on that site

> (You write once: "Sign in as tomsmith: fill the box secret the-internet, never type it".)

The first time a session opened the site, the result carried the note. The second page load in the same session
did not repeat it.

Tools: `browser_navigate`; `trumanbox memory --site-note`. Tested: 2026-12-12, the-internet.herokuapp.com.

### 23. The agent writes down what it learned, but not passwords

> "Remember anything the next agent should know."

`box_note` saved a dated line to the box's notes and a site note for another site. It refused 5 of the 8
password-like or token-like notes we tried, including the value of a stored secret. Abbreviations such as
`pw ...` and `pass=...` got through. It is a seatbelt, not a filter to rely on.

Tools: `box_note`. Tested: 2026-12-12.

### 24. Know if a sign-in is still there before starting

> "Which of my sites need me to sign in again?"

`boxes_list` showed `the-internet.herokuapp.com: ok` and, after the reset, `signed_out (no cookies for this
site)`. It reads cookies, opens no page and does not wake a sleeping box.

Tools: `boxes_list`, `box_info`. Tested: 2026-12-12, the-internet.herokuapp.com.

### 25. Boxes sleep when nobody uses them

> (Nothing to type: it happens on its own after 30 idle minutes, or with `box_sleep`.)

A box went from 323 MB to about 20 MB asleep. The next call woke it and loaded a page in 1.1 s. `box_info` answered
`asleep: true` without waking it.

Tools: `box_sleep`, `box_info`, `browser_navigate`. Tested: 2026-12-12, saucedemo.com.

### 26. Download a file, upload a file

> "Download the sample file and upload it to the test form."

The click saved the file to the box's `downloads/` folder, where you copy it out with `docker cp`. The agent then
uploaded it from there and the page said "File Uploaded!".

Tools: `browser_click`, `browser_file_upload`. Tested: 2026-12-12, the-internet.herokuapp.com.

## Control and safety

### 27. A token for one box

> (You give a helper agent only the shop box.)

`trumanbox token add shop` made a token whose agent listed only `shop`, got `unknown_box` for `work`,
`not_allowed` for `box_create`, and saw no other box's name in its instructions. After `trumanbox token revoke`
its next request got HTTP 401.

Tools: `boxes_list`, `box_create`; `trumanbox token`. Tested: 2026-12-12.

### 28. The browser's saved passwords stay out of the agent's reach

> (An agent, or a page steering it, tries to open the password manager.)

`chrome://password-manager` and `chrome://settings/passwords` answered `page_not_allowed`. So did the box
browser's control port (`127.0.0.1:92xx`). A `file://` URL to the profile was refused.
Uploading the profile's `Login Data` answered `path_not_allowed`.

Tools: `browser_navigate`, `browser_file_upload`. Tested: 2026-12-12.

### 29. A log of what agents did, without what they saw

> "What did the agents do in the work box today?"

`trumanbox activity` showed one line per call: time, box, agent, tool, site origin, result, duration, tokens.
Across 262 lines, a search for the secret values, the text typed, the page paths and the article name found
nothing.

Tools: none; `trumanbox activity`. Tested: 2026-12-12.

### 30. Pin a setting the agent cannot change

> (In `/data/settings.json`: `"boxes": {"work": {"pace": "natural"}}`.)

`box_update {pace: "fast"}` answered `setting_pinned`, naming the file and key. `box_info` shows the agent the
settings that concern it.

Tools: `box_update`, `box_info`; `trumanbox settings set --box`. Tested: 2026-12-12.

### 31. Browse at a person's pace, or not

> "Read these four articles quickly." / "Go easy on this site."

Four page loads took 10.1 s at `natural` (1.8 to 3.8 s each) and 2.1 s at `fast`. Agents pick per call; you can
fix it per box (case 30).

Tools: `browser_navigate {pace}`. Tested: 2026-12-12, en.wikipedia.org.

### 32. Start a box over

> "The work box is a mess. Start it over."

`trumanbox reset work` wiped cookies and logins: the next visit went to the login page and the sign-in check said
`signed_out`. The box kept its name, sites, notes, site notes and secrets. Agents cannot reset or delete a box.

Tools: none; `trumanbox reset`. Tested: 2026-12-12, the-internet.herokuapp.com.

## Why not just...?

Fair question. Persistent profiles and a human hand-off exist elsewhere. What these cases show is the
combination, on a machine you control.

**...a headless browser tool for my agent?** It is the right tool for public pages and tests. It gets harder
when you need an account: the session tends to vanish between runs, the password ends up in the chat, a code
or captcha has nobody to answer it, and full page snapshots eat the context. See cases 1, 5, 6, 10, 11, 18 and 24.

**...a browser extension in my own browser?** Then the agent works in your everyday profile, with every account
you have open, and usually one agent at a time. Which sites it may open is decided by whoever ships the extension. A box
holds only the accounts its job needs (16, 27), keeps credential pages away from agents (28), lets several
agents share one sign-in without sharing windows (13, 14, 15), and the rules are yours (30, 31).

**...a hosted browser service?** Your signed-in sessions then live on someone else's servers, behind their IP
addresses, often billed by the hour. Boxes run on your machine with your connection, sleep at about 20 MB when idle
(25), and keep a log that records no content (29). A hosted service needs no machine of your own, though; if you
have none, that counts.

**...the computer-use feature my agent already has?** That drives your own screen and your own session. A box is
another computer: the agent's clicks and keys go to the box, and yours stay yours (10, 12).

## Not tested yet

These exist but were not run for this page:

- RDP from Windows (`mstsc`) or Mac (Windows App), and the viewer's phone layout.
- Linked secrets with a real vault CLI (1Password, Bitwarden, KeePassXC, pass, Vault).
- The Google Chrome variant of the image; Mac, Windows and arm64 hosts.
- Real Claude Code and Codex sessions driving these exact steps (the calls were scripted).
- Sites with real 2FA, passkeys or captchas, and remote access with `--remote tailscale`.
