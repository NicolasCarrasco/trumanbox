# Instructions for your agent

Short version: **you do not need to write any.**

- **TrumanBox tells the agent how to use it.** When an MCP client connects, the `trumanbox` server sends its own
  instructions: how to choose a box, how windows and the screen are shared, when to call a person, what to do
  when something is down, and that each box has its own autonomy rule. This works with any client, with nothing to configure.
- **Claude Code with the plugin gets more.** The plugin ships a `browser-boxes` skill that Claude reads on its
  own before working in a box.

So a fresh agent already knows the house rules. This page is for people who want to pin them in a project
anyway, usually to say **which box is for what**.

## Optional: a block for `AGENTS.md` or `CLAUDE.md`

Paste this into your project's `AGENTS.md` (Codex CLI, Gemini CLI, Cursor and others read it) or `CLAUDE.md`
(Claude Code), and edit the table so it lists your boxes. The rest says the same thing the server already says.

```markdown
## Browser boxes (TrumanBox)

Each TrumanBox box is a real Chromium on its own screen, signed in to its own accounts.
One MCP server, `trumanbox`, reaches all of them: every browser and screen tool takes a `box`
argument. Use the box that matches the account:

| Box | Use it for |
|---|---|
| `work` | Work mail and docs |
| `qa` | Clean browser for testing, no logins |

- If the service has its own API, CLI or MCP server available to you, use that first: it is faster
  and more reliable. Use a box for what those can't reach: sites and internal tools with no API,
  steps that only exist in the web UI, checking what a person actually sees, downloads behind a
  login, and anything that needs the signed-in session.
- Start with `boxes_list`: it gives every box's purpose, autonomy setting, state and who is using it,
  without waking any. Choose by purpose. `box_info` gives the details of one box.
- If no box fits and I ask for one, create it with `box_create` (name, purpose) and use it right
  away. `box_update` changes a box's purpose, sites or settings; `box_sleep` and `box_wake` stop and start
  its browser. Deleting a box is mine to do, in the panel.
- You work in your own windows and only see tabs you opened. Other sessions may share the box.
- When you start working in a box, give me its viewer link once so I can watch (the wall link if you
  use several boxes); TrumanBox hands it to you in the first result. If I say I don't want links, stop.
- Prefer `browser_*`. Use `screen_*` (real mouse and keyboard) when the page cannot be driven through
  the DOM: native dialogs, file pickers, canvas, browser UI.
- Sign-in pages and verification steps are part of the work. If you are stuck, or need something only
  I can do (a code sent to my phone, a sign-in), call `box_view`, give me the viewer link, say what you
  need and wait: I do it there, on the same screen.
- Never ask me to type or paste a password, ID number or code into the chat. Check `box_secrets`; if
  the one you need is stored, fill it with `box_fill_secret`. If not, hand me the screen
  (`box_view {ask: "takeover"}`) and I type it there. Use `box_request_secret` (a form that stores it in
  the box) only when I ask to store it.
- If a tool fails or hangs: `box_revive`, then `browser_snapshot` before repeating any action.
- Pick the box by its `sites` and `seen_sites` (`boxes_list`); if two boxes hold the same site
  with different accounts, the box I named wins. Read its notes (`box_notes` in
  `box_info`) before you start. After a handoff or a discovery, save one short line with `box_note`
  (never a password, code or token). If `logins` says a site you need is `signed_out` or `expiring`,
  tell me first.
- Work in one tab: `browser_navigate` reuses the current one. Close tabs you are done with.
- `browser_snapshot` is compact (what is on screen); ask `full: true` only to read a whole page. For a
  screenshot of one part, pass `target` or `region`. A site's note reaches you when you open it; before
  confirming an account chooser or sign-in, check on screen that the selected account is the right one.
- Never switch Chrome profiles or turn Chrome sync on or off. If the account looks wrong, tell me.
- When you finish, call `box_release`. It closes your windows and keeps the logins.
- Follow the autonomy setting of the box you are acting in (`boxes_list` and `box_info` return it).
  `ask`: before you send, pay, publish or delete anything, say exactly what you are about to do and
  wait for my yes. `full`: carry the task through and report.
- Browse at a person's pace: read a page before clicking, a few seconds between page loads on one
  site, no parallel hammering of one site. Boxes pace themselves (`natural`); switch a box or a single
  call to `fast` for local pages, docs and bulk reading of public pages. If a site pushes back
  ("unusual traffic", a 403 or 429, a captcha that keeps coming back), stop and ask me with `box_view`
  instead of retrying.
```

## What to change, and what to leave

- **The table** is the useful part: one row per box, with the account or the job it is for. Agents also read
  each box's purpose through `boxes_list` and `box_info`, so keep the two in line (the purpose is set in the panel, under the
  box's **Settings**).
- **The autonomy line** describes the setting; it does not set it. The setting lives in the panel, per box, and
  the agent reads it from `boxes_list` or `box_info`. It is an instruction the agent follows, not a lock TrumanBox enforces.
- **Do not put passwords or the agent token here.** Passwords go into the box by hand, through the viewer, or
  into the box's secrets in the panel ([Box secrets](secrets.md)), which agents fill by name. The token goes into the MCP client's configuration ([Connect your agent](connect-your-agent.md)).

## Where the built-in instructions come from

| What | Who gets it | Source |
|---|---|---|
| Server instructions | Every MCP client, on connecting | `trumanbox/mcp/tools.py` |
| `boxes_list`, `box_info` | Any agent that calls them: purpose, autonomy rule, state, viewer link, who else is on the box (`box_info` adds the paths) | the same file |
| `browser-boxes` skill | Claude Code with the plugin | `plugin/skills/browser-boxes/SKILL.md` |

If your agent does something these rules should have prevented, that is worth an
[issue](https://github.com/NicolasCarrasco/trumanbox/issues): the fix belongs in the built-in text, so everybody
gets it.
