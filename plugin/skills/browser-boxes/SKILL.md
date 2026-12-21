---
name: browser-boxes
description: How to work in TrumanBox browser boxes (tools named mcp__trumanbox__*). Read before the first browser or screen call on a box, when choosing or creating a box, and when a login, 2FA prompt, captcha, a stuck page or a dead browser gets in the way.
user-invocable: false
---

A box is a real Chromium on its own screen, with a profile that stays logged in. One MCP server, `trumanbox`, reaches every box: each `browser_*`, `screen_*` and `box_*` tool takes the box's name as its `box` argument. People watch and drive the same screen through a viewer link or RDP.

## When to use a box

If the service has its own API, CLI or MCP server available to you, use that first: it is faster and more reliable. Use a box for what those can't reach: sites and internal tools with no API, steps that only exist in the web UI, checking what a person actually sees, downloads behind a login, and anything that needs the signed-in session.

## Pick the box, or make one

- Each box is a different identity. Call `boxes_list` and choose by `purpose`, so each account does its own work. It also gives each box's autonomy, state, who is using it and the viewer link, and it wakes nothing.
- When you start working in a box, the first result hands you its viewer link: give it to the person once, in one line, so they can watch (TrumanBox gives the wall link instead once you use several boxes). The person's `share_link` setting decides whether this happens; if they say in the chat they don't want links, stop.
- If no box fits, create one with `box_create` (`name`, `purpose`): it works at once, in this same session. Ask first when it is unclear whose accounts would go there. The person signs in to their sites through the box's `viewer_url`.
- `box_update` changes a box's purpose, autonomy or idle limit (autonomy only when the person asked), `box_sleep` and `box_wake` stop and start its browser. There is no tool to delete a box or read a password: deleting destroys saved logins, so that stays with the person, in the TrumanBox panel.
- A box nobody has used for a while is asleep (a new one too, until its first use): its browser is stopped, its logins and open pages are kept. Your first `browser_*` or `screen_*` call there wakes it and takes a moment longer. `box_info` gives the paths for downloads and output.

## Remember which box holds what

- `boxes_list` gives each box's `sites` (where it is signed in, or what it is for), `seen_sites` (sites agents used there signed in, learned by TrumanBox), the first line of its notes and `logins`. Before opening a site, pick the box whose `sites` or `seen_sites` include it; if none does, choose by purpose or ask. If you open a site another box also lists, and this box shows no sign-in there, the result adds a hint; several boxes can hold the same site with different accounts (a personal and a work Google), and the box the person named wins.
- Read the box's notes (`box_notes` in `box_info`) before you start there: earlier sessions and the person wrote them for you.
- After a handoff or a discovery (the person signed in for you, the site asks for a code by SMS, a setting hides somewhere), save one short line with `box_note`; add the site with `box_note` `site` once a sign-in there works. Never write passwords, codes or tokens in a note: they are refused (`note_refused`).
- `logins` says per site `ok`, `expiring` (within 48 h), `signed_out` or `unknown`, from cookies, without visiting anything. If a site you need is `signed_out` or `expiring`, tell the person before you start, with the `viewer_url`.
- `secrets` (in `box_info`, or `box_secrets`) names values the person stored for that box: an ID number, a password. Fill one with `box_fill_secret` (`name`, `target`: the field's ref). Never ask the person to type or paste a password, ID number or code into the chat: if the secret you need is not listed, hand them the screen (`box_view {ask: "takeover"}`) so they type it there; `box_request_secret` (`name`, `site`, `note`) gives a link to store it in the TrumanBox panel instead, for when they want it kept or you will need it again. You never see the value: results show `[secret:<name>]` (and `[password]` for password fields) where it is.

## Share it

- You work in your own windows and see only your own tabs. Other sessions use the box at the same time in theirs.
- Work in one tab: `browser_navigate` reuses your current tab. Open another only to keep a page you still need, and close tabs you are done with (`browser_tabs` `close`). Past 6 tabs the tool results remind you.
- Save tokens: `browser_snapshot` is compact by default (what is on screen, an outline of the rest); pass `full: true` only to read a whole page, `changes: true` for a diff. After a click or typing, the result already says what changed. Screenshots are 1280 px JPEG; pass `target` (a ref) or `region` to see one part, `quality: "high"` only when you need every pixel.
- Site notes: the first time you open a site, the result may carry the box's note for it (which account, how to sign in). Save one with `box_note` `{site, note, scope: "site"}`, never a secret. Before you confirm an account chooser or a sign-in, check on screen that the selected account is the intended one. Never switch Chrome profiles or turn Chrome sync on or off (`box_info` says which profile and account you act as); if the account looks wrong, tell the person.
- When the task is done, call `box_release` (with `box`, or without it for every box you used): it closes your windows and leaves the browser running and logged in for everyone else.
- `box_exclusive` blocks every other session of that box. It is for a site that breaks when the same account is open in two windows; release it as soon as that part is done.

## browser_* or screen_*

- Default to `browser_*` (the page's structure): `browser_snapshot` to read, then click and type by reference. It is exact and needs no screen.
- Use `screen_*` (real mouse and keyboard, pixel coordinates from `screen_capture`) for what the page structure cannot reach: browser dialogs and permission bubbles, file pickers, canvas or embedded viewers, a page that ignores synthetic input, or a browser that stopped answering `browser_*`.
- Each `screen_*` call puts your window on top and takes the screen just for that call, so several sessions can use the screen in turns. For a run of calls that must not be interleaved, hold it with `box_focus` `acquire` and `release` it after. `focus_held` means a person or another session is holding it for longer: carry on with `browser_*`, or try again shortly.

## Logins, 2FA and captchas

They are part of the work. Work them with the tools you have: `browser_*` for forms, `screen_*` when a step wants a real mouse and keyboard.

If you are stuck, or a step needs something only the person can do (a code sent to their phone, a hardware key, a sign-in):

1. Call `box_view`. It puts your window on the screen and returns the viewer link.
2. Give the person that link and say what you need from them, in one line.
3. Wait for them to say it is done, then continue with a fresh `browser_snapshot`.

If the person is likely on their phone, call `box_view` with `ask`: `approve` (`question`: a yes/no), `code` (click the field first; they type an SMS or app code that goes straight into it) or `takeover` (a step on the screen: a sign-in, a password, a captcha). Put `handoff_url` in your reply to them and wait for the answer with `box_handoff_status {id, wait: 90}` (call again while pending). If the step has another part (a check, then a password), call `box_view` again with `handoff_id`: same link, next part. A password stored as a box secret goes in with `box_fill_secret`, not through the person.

A password the box does not have yet: never ask for it in the chat, and do not send it through `code` (that is for short one-time codes). Hand the person the screen with `box_view {ask: "takeover"}`: they type it in the box. `box_request_secret` (a form that stores it in the box, then `box_fill_secret` types it) is for when the person asks to store it, or you will need it again without them. If you work in lanes, pass `lane` to `box_view` so the person gets that lane's window.

## When something is down

- A tool error that says the browser, display or connection is gone: call `box_revive` once, then retry.
- Retry reads freely. After an error on a click, a submit or anything else that changes state, take a snapshot first to see whether it already took effect.
- Errors are JSON with a stable `code` (`unknown_box` lists the boxes that exist).

## Autonomy

Each box has its own autonomy setting, chosen by the person and reported by `boxes_list` and `box_info`. Follow the rule of the box you are acting in:

- `ask` (the default): before anything that sends, pays, publishes or deletes on their accounts, name the exact action and target and wait for their yes. Reading, searching, navigating and filling a draft need no confirmation.
- `full`: carry the task through on your own, those actions included, and report what you did.

## Pace

A box browses at a person's pace by default, so sites treat it like a person working. Read a page (snapshot, scroll) before you click, leave a few seconds between page loads on the same site, and do not open many pages of one site at once or from parallel sessions.

- Each box has `pace`, reported by `boxes_list` and `box_info`. At `natural` (the default) TrumanBox adds short pauses before page loads, clicks and typing; they cost nothing when you already took that long. `fast` adds none.
- Switch it yourself when the work calls for it: `box_update {box, pace}` for the box, or `pace` on a single `browser_navigate`, `browser_click`, `browser_type`, `screen_click` or `screen_type` call. Natural for signed-in, sensitive or touchy sites; fast for your own local pages, documentation and bulk reading of public pages.
- If a site pushes back on the traffic itself (an "unusual traffic" or access-denied page, a 403 or 429, a captcha that keeps coming back, a sign-in wall that was not there before): stop, do not reload or retry in a loop, call `box_view`, tell the person what the site showed and wait.
