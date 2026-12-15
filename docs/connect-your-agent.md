# Connect your agent

TrumanBox is one MCP server that reaches every box:

```
URL      http://localhost:6900/mcp
Header   Authorization: Bearer <agent token>
```

It speaks MCP over Streamable HTTP. Name the server `trumanbox` so tool names read the same everywhere
(`mcp__trumanbox__browser_navigate` in Claude Code). Through it the agent sees which boxes exist
(`boxes_list`), works in any of them (every browser and screen tool takes a `box` argument) and can create a
new box and use it at once (`box_create`): nothing to register again, no restart.

**Tested end to end: Claude Code (terminal and desktop app) and Codex CLI.** Any other client that supports a
remote MCP server over HTTP with a custom header uses the [generic JSON](#any-other-client).

If you installed with the one-line installer or through your assistant ([Quick start](quickstart.md)),
Claude Code and Codex CLI are already connected and you can skip this page.

## Get the token and the URL

- In the panel: **Connect your agent** shows the token, the URL and the three ready-made forms below (Claude Code, Codex, JSON).
- From a shell:

  ```bash
  docker exec trumanbox trumanbox token       # prints the agent token (tb_...)
  docker exec trumanbox trumanbox status      # lists the boxes
  ```

The snippets below are the ones the panel shows under **Connect your agent**, with the token already filled
in. Here `tb_...` stands for your token.

## Claude Code

```bash
claude mcp add --transport http -s user trumanbox http://localhost:6900/mcp --header "Authorization: Bearer tb_..."
```

`-s user` makes it available in every project. `claude mcp remove trumanbox -s user` undoes it. Start a new
session afterwards: MCP tools load when a session starts.

**The plugin (optional)** adds a side panel with every box (`/trumanbox`) and the commands `/trumanbox:setup`
and `/trumanbox:connect`, which do the installation and the line above for you:

```bash
claude plugin marketplace add NicolasCarrasco/trumanbox
claude plugin install trumanbox@trumanbox
```

More in the [plugin's README](../plugin/README.md).

**Allow the tools.** In a normal session Claude Code asks the first time it uses a box, and you approve. A
non-interactive run (`claude -p`) cannot ask, so name the server on the command line:

```bash
claude -p "In the work box, open example.com and tell me the title" --allowedTools "mcp__trumanbox"
```

## Codex CLI

`~/.codex/config.toml`:

```toml
[mcp_servers.trumanbox]
url = "http://localhost:6900/mcp"
bearer_token_env_var = "TRUMANBOX_TOKEN"
```

The token is not in the file. Put it in the shell that starts Codex, or in your shell profile:

```bash
export TRUMANBOX_TOKEN=tb_...
```

**Allow the tools.** In its interactive screen Codex asks before each MCP tool call. `codex exec` cannot ask
and refuses them unless the same table also says:

```toml
default_tools_approval_mode = "approve"
```

That switch is Codex's own approval. It is separate from the box's autonomy setting.

## Any other client

A client that supports a remote MCP server over HTTP with custom headers needs the URL and the `Authorization`
header, nothing else. The panel's **JSON** tab has this block to start from:

```json
{
  "mcpServers": {
    "trumanbox": {
      "type": "http",
      "url": "http://localhost:6900/mcp",
      "headers": {
        "Authorization": "Bearer tb_..."
      }
    }
  }
}
```

Clients differ in the name of the file and of a key or two: check your client's documentation for remote MCP
servers. Only Claude Code and Codex CLI are tested by the project; if you get another one working, an issue or
a pull request with the exact configuration helps the next person.

ChatGPT and other clients that connect from a vendor's cloud need a public HTTPS address, and TrumanBox listens
on localhost by design. A managed tunnel is on the roadmap.

## Load fewer tools

The server offers 52 tools: 31 `browser_*` (Playwright), 5 `screen_*` and 16 box tools (`boxes_list`, `box_*`).
Their definitions take about 13,000 tokens of the agent's context (about 7,800 for `browser_*`, 1,200 for
`screen_*`, 4,000 for the box tools); with no box yet, only the five management tools are listed.

An agent that only needs part of them can ask for less with `?tools=` on the address. The box tools always
come, so it can still list, pick and hand over boxes:

| Address | Offers |
|---|---|
| `http://localhost:6900/mcp` | Everything |
| `http://localhost:6900/mcp?tools=browser` | Page tools and box tools, no `screen_*` |
| `http://localhost:6900/mcp?tools=screen` | Real mouse and keyboard and box tools, no `browser_*` |

```bash
claude mcp remove trumanbox -s user     # the installer registered the full one
claude mcp add --transport http -s user trumanbox "http://localhost:6900/mcp?tools=browser" --header "Authorization: Bearer tb_..."
```

For Codex, add `?tools=browser` to `url` in `~/.codex/config.toml`. Running the installer again registers the
full address again.

A tool left out cannot be called either. To keep every tool loaded but let Claude Code run only some without
asking, use a narrower permission instead: `--allowedTools "mcp__trumanbox__browser_*"` (the same pattern
works in `permissions.allow` in `settings.json`).

## What the agent gets

| Tool | What |
|---|---|
| `boxes_list` | Every box: name, purpose, autonomy and its rule, state (`running`, `asleep`, `stopped`, `down`), memory, who is using it, who holds the screen, viewer URL, RDP address. Never wakes a box |
| `box_create {name, purpose?, autonomy?}` | A new box, asleep until its first use and usable in the same session. Names: lowercase letters, digits and dashes, starting with a letter, up to 24 characters (capitals and spaces are accepted and stored as lowercase and dashes, with a `note` in the result); at most 10 boxes. Errors: `invalid_name`, `box_exists`, `too_many_boxes`, `invalid_arguments` |
| `box_update {box, purpose?, sites?, autonomy?, pace?, idle_sleep_minutes?}` | Change a box's settings; `sites` replaces its list of sites |
| `box_sleep {box}`, `box_wake {box}` | Stop a box's browser to free memory (`box_in_use` while somebody uses it), or start it |
| `browser_*`, `screen_*`, `box_info`, `box_view`, `box_focus`, `box_exclusive`, `box_revive` | The per-box tools, each with a required `box` argument. An unknown name is error `unknown_box`, with the names that exist |
| `box_release {box?}` | End this session's work in that box and close its windows; without `box`, in every box the session touched |

There is no tool to delete a box, and none that returns a password or the token: deleting a box destroys the
logins saved in it, so that stays with you, in the panel or with `docker exec trumanbox trumanbox rm <box>`.

With no boxes yet, the tool list is only the five management tools and the server's instructions say to call
`box_create`; when the first box appears the server sends `notifications/tools/list_changed` and the rest of
the tools show up.

## Page tools, and the real mouse and keyboard

An agent drives a box in two ways:

- **Page tools (`browser_*`)**: the default. The agent reads the structure of the page and acts on its
  elements. Precise, fast and cheap. While it works, the pointer on the screen glides to what it clicks or
  types in, so you can follow it (a box setting, "Show the agent's pointer"; it is only for show).
- **Screen tools (`screen_capture`, `screen_click`, `screen_type`, `screen_key`, `screen_scroll`)**: a real
  mouse and keyboard on the box's screen, guided by screenshots. For what the page structure cannot reach:
  browser dialogs, file pickers, canvas, embedded viewers, sites that ignore synthetic input.

The screen tools cost more: at every step the model has to look at an image, so they are slower, use more
tokens and need a model that is good with images. Use them for the steps that need them, not for the whole
task. To ask for them:

> In box work, use the real mouse and keyboard (screen tools) for this step: …

The web viewer and RDP are how a **person** gets that same real mouse and keyboard on that screen.

## Good to know

- **One agent, several boxes.** One server covers them all. Each box is a different identity; the agent picks
  by the box's purpose (`boxes_list`) and names it in the `box` argument.
- **Several agents, one box.** Fine. Each MCP session gets its own windows in each box it touches and sees
  only its own tabs. The
  real mouse and keyboard (`screen_*`) are shared: two agents take turns automatically, each call waiting up to
  about 20 seconds for the other's.
- **The house rules travel with the server.** Every client that connects receives them as the server's
  instructions: pick a box by its purpose, work in your own windows, call `box_view` when you are stuck or need
  something only the person has, call `box_release` when done, and follow the autonomy rule of the box you are
  acting in (`boxes_list` and `box_info` return it, since it differs per box). The Claude Code plugin also ships
  them as a skill. To pin them in a project, with a table of which box is for what, see
  [Instructions for your agent](agent-instructions.md).
- **Autonomy is an instruction.** *Ask first* tells the agent to confirm before it sends, pays, publishes or
  deletes; *full* tells it to carry on and report. TrumanBox does not block clicks either way.
- **A sleeping box wakes on the first call that needs its browser.** That call takes a moment longer. Listing
  the tools, `boxes_list` and `box_info` never wake a box.
- **Sessions end by themselves** after 20 minutes without use (15 if they have no windows open), and their
  windows close. Not while a request of theirs ([handoff](handoff.md)) waits for you or you are on the box's screen.
- **Clients on the newest, stateless MCP revision** must name their session with a `Trumanbox-Session: <name>`
  header (two agents need two names). Clients that still use `initialize`, which is nearly all of them today,
  need nothing. Details in [MCP.md](MCP.md), which also describes the advanced per-box endpoints
  (`/mcp/<box>`, one box's tools only).
- **Changing the token:** `docker exec trumanbox trumanbox token --rotate` prints a new one and the old one stops
  working. Update every client.
- **A token for some boxes only:** `docker exec trumanbox trumanbox token add shop` prints a token that reaches
  only `shop`, with the line to connect it. Use it in place of the main token, same server, same URL. The agent
  sees only those boxes and cannot create boxes. See [Boxes](boxes.md#a-token-for-some-boxes-only).
- **TrumanBox on another machine:** use that host's name in the URL and read [Remote access](remote-access.md)
  first.
