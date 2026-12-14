# Settings and the activity log

TrumanBox keeps your preferences in one JSON file, `settings.json`, like the settings file of an editor.
Everything has a sensible default, so the file can stay empty. It sits in TrumanBox's data directory: `/data/settings.json` inside the container, which is the `trumanbox-data` volume.

En español: [es/settings.md](es/settings.md).

## Three ways to change a setting

Pick whichever suits you. They all write the same file.

**1. The panel.** Open the panel and click **Settings**. The form covers the common settings, for every box or for
one box. Below it, the whole file is shown as JSON: you can edit it there, **Check** it and **Save** it. Only someone signed in to the panel can see or change settings. An agent's token gets `401`.

**2. The command line**, on any host OS, through Docker:

```sh
docker exec trumanbox trumanbox settings show                  # every setting, its value and where it comes from
docker exec trumanbox trumanbox settings get activity.max_mb
docker exec trumanbox trumanbox settings set activity.max_days 14
docker exec trumanbox trumanbox settings set pace fast --box work   # only for box "work"
docker exec trumanbox trumanbox settings unset pace --box work
docker exec trumanbox trumanbox settings validate              # exit code 1 when something is wrong
docker exec trumanbox trumanbox settings path                  # /data/settings.json
```

This works the same in PowerShell on Windows and in a terminal on macOS or Linux. `set` takes JSON or plain text:
`true`, `15`, `fast`, `'["chrome://gpu"]'` (on Windows: `"[\"chrome://gpu\"]"`), `null`.

**3. The file itself.** The image has no text editor, so copy the file out, edit it with any editor, and copy it
back. Then check it:

```sh
docker cp trumanbox:/data/settings.json .
# edit settings.json
docker cp settings.json trumanbox:/data/settings.json
docker exec trumanbox trumanbox settings validate
```

The file starts with a `"$schema"` line. Editors that read JSON Schema (VS Code, JetBrains, Zed and others) use it to
complete keys and flag wrong values as you type. The schema is [settings.schema.json](settings.schema.json).

## When changes apply

TrumanBox checks the file for changes whenever it reads a setting. You don't need to restart anything. A few settings
take effect a little later:

- `screen` applies the next time the box starts: `trumanbox down work && trumanbox up work`.
- At the top level, `pace`, `autonomy`, `show_pointer` and `image_quality` are defaults for new boxes. Boxes you already have keep their
  own values. To change an existing box, use its settings in the panel or set the key under `boxes`.

## Where a value comes from

When the same setting is set in more than one place, the first match in this list wins:

1. An environment variable, `TRUMANBOX_*` (column "Environment" below). You set these where the container is started, for
   example `-e TRUMANBOX_ACTIVITY_MAX_MB=50`, and they win over everything else.
2. `settings.json`, under `"boxes": {"<box>": {...}}`, for that one box.
3. `settings.json`, at the top level.
4. What the panel or an agent stored for a box: its pace, autonomy and idle limit, kept in `config.toml`.
5. The default.

A box setting written in `settings.json` under `boxes` is fixed. The panel's box settings can't change it, and
neither can an agent's `box_update` (it answers with the error code `setting_pinned`), until you remove it from the
file. Pace is normally the agent's to switch. Pin it only if you want it to stay put.

`trumanbox settings show` and the panel show where each value comes from: environment, settings.json (this box),
settings.json, panel / config.toml, or default.

## Mistakes never stop TrumanBox

- An unknown key is a **warning**. It stays in the file and is ignored. This lets you keep notes or settings for a newer version.
- A wrong value (`"pace": "warp"`, `"activity.max_mb": -1`) is an **error** for that key only. TrumanBox logs it once
  and uses the next source from the list above. All other keys keep working.
- A file that is not valid JSON counts as empty until you fix it. It is logged once.
- The panel and `trumanbox settings set` won't save a wrong value. `trumanbox settings validate` (or the panel's
  **Check**) lists every problem.

## Every setting

| Key | Type | Default | Per box | Environment | What it does |
|---|---|---|---|---|---|
| `pace` | `natural` \| `fast` | `"natural"` | yes | `TRUMANBOX_PACE` | How fast agents drive the browser of a new box. `natural` leaves short pauses, the way a person would; `fast` leaves none. Per box, it pins that box's pace. `TRUMANBOX_PACE=fast` makes every box fast. |
| `autonomy` | `ask` \| `full` | `"ask"` | yes | | The autonomy of a new box. With `ask`, agents confirm before they send, pay, publish or delete; with `full`, they go ahead. Per box, it pins that box's autonomy. |
| `show_pointer` | true/false | `true` | yes | `TRUMANBOX_SHOW_POINTER` | Moves the screen's pointer to whatever an agent clicks, so you can follow along. At the top level it is the default for new boxes. `TRUMANBOX_SHOW_POINTER=0` turns it off everywhere. |
| `image_quality` | `low` \| `normal` \| `high` | `"normal"` | yes | | The screenshots agents get from a new box: `low` is a 1024 px JPEG, `normal` a 1280 px JPEG, `high` full size. An agent can still ask for another quality on a single call. Per box, it pins that box's setting (the box's **Screenshots for agents**). |
| `idle_sleep_minutes` | integer 0–10080 | `30` | yes | `TRUMANBOX_IDLE_SLEEP_MINUTES` | Minutes without use before a box stops its browser to free memory. Logins are kept. `0` means never. |
| `screen` | text `WIDTHxHEIGHT` | `"1600x1000"` | yes | `TRUMANBOX_SCREEN` | The size of a box's screen in pixels; the browser window fills it. Applies when the box starts again. |
| `memory_pressure_percent` | integer 0–100 | `80` | | `TRUMANBOX_MEMORY_PRESSURE_PERCENT` | When the container uses more than this share of its memory, idle boxes go to sleep early. `0` turns this off. |
| `locale` | `auto` \| `en` \| `es` | `"auto"` | | `TRUMANBOX_LOCALE` | The panel's language when the browser has no saved choice. `auto` follows the browser. |
| `share_link` | `always` \| `when_needed` \| `never` | `"always"` | | `TRUMANBOX_SHARE_LINK` | Whether agents give you the link to watch. `always`: when an agent starts working in a box it gives you the box's viewer link once, or the wall link (`/#wall` in the panel: every awake box side by side) once it works in several boxes. `when_needed`: only when it needs you there (a sign-in, a code, a decision). `never`: only if you ask. What you tell the agent in the chat wins over this setting. |
| `update_check` | true/false | `true` | | `TRUMANBOX_UPDATE_CHECK` | Lets the panel ask GitHub, from your browser and at most once a day, whether a newer version exists. GitHub sees your IP and nothing else; the TrumanBox server makes no request. `false` (or `TRUMANBOX_UPDATE_CHECK=0`) stops it; **Check for updates** at the bottom of the panel still works on click. See [updating](updating.md#is-there-a-new-version). |
| `allow_run_code` | true/false | `false` | | `TRUMANBOX_ALLOW_RUN_CODE` | Offers agents `browser_run_code_unsafe`, which runs code outside the page with the browser's full powers and can reach saved passwords. Leave it off unless you know why you need it. |
| `agent_allow_pages` | list of texts | `[]` | | `TRUMANBOX_AGENT_ALLOW_PAGES` (comma separated) | Browser pages agents may open on top of the built-in ones (new tab, history, downloads, version), for example `chrome://gpu`. Pages that show saved credentials stay closed to agents whatever you put here. |
| `alerts.enabled` | true/false | `true` | yes | `TRUMANBOX_ALERTS` | Records [sensitive actions](secrets.md) (an agent filled a box secret, or sent the form right after) and shows them in the viewer and the panel. |
| `vault.auto_lock_minutes` | integer 0–10080, or `null` | `null` | | `TRUMANBOX_VAULT_AUTO_LOCK_MINUTES` | Only with a vault passphrase. Locks the box secrets after this many minutes without use; `0` never locks. `null` keeps what you chose when unlocking. |
| `activity.enabled` | true/false | `true` | yes | `TRUMANBOX_ACTIVITY` | Turns the [activity log](#activity-log) on or off. |
| `activity.max_mb` | number 1–1024 | `15` | | `TRUMANBOX_ACTIVITY_MAX_MB` | The most space the activity log may take. The oldest lines go first. |
| `activity.max_days` | integer 1–365 | `7` | | `TRUMANBOX_ACTIVITY_MAX_DAYS` | How many days an activity line is kept. |

Settings marked as security settings (`allow_run_code`, `agent_allow_pages`, `alerts.enabled`,
`vault.auto_lock_minutes`) can be changed only by you, never by an agent. Agents can't even read them.

### An example

```json
{
  "$schema": "https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/docs/settings.schema.json",
  "idle_sleep_minutes": 60,
  "screen": "1920x1080",
  "activity": { "max_mb": 30, "max_days": 14 },
  "boxes": {
    "qa":   { "pace": "fast", "activity": { "enabled": false } },
    "bank": { "autonomy": "ask", "idle_sleep_minutes": 10 }
  }
}
```

A dotted key in the table, such as `activity.max_mb`, is a nested object in the file: `{"activity": {"max_mb": 30}}`.

### What agents see

`box_info` has a `settings` object with the values for that box that agents are allowed to read: `pace`, `autonomy`,
`show_pointer`, `image_quality`, `idle_sleep_minutes`, `screen`, `share_link` and `activity.enabled`. Agents can't change settings. The only
exception is the box's pace, which an agent may switch (`box_update`) unless you pinned it.

## Activity log

The activity log keeps one line for each tool call an agent makes, in any box and from any MCP client. Use it to see what
an agent did, in what order, and where it failed. It is built to keep as little as possible:

```json
{"time":"2026-12-12T15:04:05.123Z","box":"work","session":"a1b2c3d4","client":"claude-code 2.1","tool":"browser_click","origin":"https://mail.example.com","role":"button","result":"ok","ms":412,"tokens":830}
```

| Kept | Never kept |
|---|---|
| Time, box, session id, the MCP client's name and version (with anything that looks like an email address or a long number masked) | Typed text, form values, secret values |
| Tool name | Page text, snapshots, screenshots, files |
| Site **origin** only: `https://mail.example.com` | Paths, queries (`?…`), fragments (`#…`), user names in URLs |
| The element's **role** (`button`, `link`, `textbox`…) | The element's name or label ("Pay $4,500 to…") |
| For `box_fill_secret` and `box_request_secret`: the secret's **name** | Its value |
| For uploads: how many files | File names and paths |
| Result: `ok`, or `error` with its code (`page_not_allowed`, `timeout`…); duration in ms; a rough token estimate of the answer | Cookies, tokens, code passed to `browser_evaluate` |

Each line is also run through the box-secret scrubber before it is written, so a stored secret value never lands on
disk, even by accident.

**Where it lives:** `/data/activity/`, as a few files that only TrumanBox's own user can read (mode 0600). The total stays under
`activity.max_mb` (15 MB by default, roughly 100,000 calls): when the newest file fills up, a new one starts and
the oldest are deleted. Files older than `activity.max_days` (7 by default) are deleted as well.

**How to see it:**

- In the panel, **Activity**. You can filter by box, agent and tool, or show errors only. Each box card also has an Activity button that opens the log already filtered to that box. **Download** saves what you see as JSONL; **Clear** deletes all of it, or just that box's lines.
- From the command line:

  ```sh
  docker exec trumanbox trumanbox activity                      # the last 50 calls
  docker exec trumanbox trumanbox activity --box work --errors --since 2h
  docker exec trumanbox trumanbox activity --follow             # live, Ctrl+C stops
  docker exec trumanbox trumanbox activity --json > activity.jsonl
  ```

**To turn it off:** `trumanbox settings set activity.enabled false`, or for one box only, with `--box <name>`.
