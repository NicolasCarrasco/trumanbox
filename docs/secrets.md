# Box secrets

Some forms need a value you would rather not paste into a chat: an ID number, a password, a customer number.
Box secrets let an agent fill those in **by name**. You store the value once, per box; the agent asks
TrumanBox to type `rut` into a field, and the value never appears in anything the agent reads.

```bash
# store it (the value comes from a file or standard input, never from the command line)
docker exec -i trumanbox trumanbox secret set work rut --site https://app.example.com < rut.txt
# or type it without echo
docker exec -it trumanbox trumanbox secret set work shop-password --site https://shop.example.com
```

Then the agent, on that site:

```
box_fill_secret {box: "work", name: "rut", target: "e12"}
→ Filled rut into input "RUT" (e12). You never see the value: in snapshots it shows as [secret:rut].
```

## What you can rely on

- **Only you write secrets.** With `trumanbox secret set` inside the container, or the panel's API while you
  are signed in to the panel. There is no MCP tool that stores, changes or reads a value, and the HTTP routes
  refuse the agent token, even to list names.
- **The agent sees names, not values.** `box_info` and `box_secrets` list each secret's name and its sites.
  `box_fill_secret` answers which field it filled and whether the field now holds the value, never the value.
- **Every tool result is scrubbed.** Before anything goes back to the agent, TrumanBox replaces each stored
  value of every box with `[secret:<name>]`: in snapshots, page text, `browser_evaluate` results, console
  messages, network requests, tab titles and URLs, error messages, `box_info` and `boxes_list`. It also catches
  simple variants: URL-encoded, JSON- or HTML-escaped, base64, and the value's letters and digits with or
  without dots, dashes or spaces between them (so a RUT stored as `12345678-5` is also hidden when the page
  shows `12.345.678-5`). Values of a box a box token does not reach show as `[secret]`, without a name.
- **Password fields stay hidden.** Playwright's snapshots show what a password field holds. TrumanBox reads
  the password fields of the page the call acted on and replaces their values with `[password]`, so a password
  you typed in the viewer is not read back by the agent.
- **A secret fills only on its sites.** With `--site https://app.example.com`, `box_fill_secret` refuses
  (`site_not_allowed`) any field whose page (or frame) has another origin, and types nothing.
  `https://*.example.com` takes the domain and its subdomains. A secret without sites fills on any https page
  and on `http://localhost`; set a site for anything that matters, so a page that steers the agent cannot have
  your value typed into its own form.
- **Typed like a person.** The value is typed key by key (each key fires the page's key handlers, so input
  masks and validators work). At natural pace it takes as long as a person typing, at most a few seconds.
  What the field held before is replaced. Nothing is submitted: the agent clicks the button itself.
- **Encrypted at rest, out of the box's reach.** Secrets live in `/data/vault/<box>.json` (mode 0600, in a
  0700 directory owned by the daemon's user, not the box's Linux user, so the box's Chromium cannot read them).
  Each value is encrypted and authenticated with a key in `/data/vault/key`; set `TRUMANBOX_VAULT_KEY_FILE` to
  keep the key somewhere else than the data volume. Names and sites are not encrypted.

## What it does not do

Be clear about these before you store anything:

- **Screenshots are pixels.** `screen_capture` and `browser_take_screenshot` show what the screen shows. A
  password field shows dots; an ordinary text field shows the value you filled. TrumanBox does not blur
  images. If the agent must not see a value even on screen, store it only for password fields, or ask the
  agent not to take screenshots of that page.
- **It stops accidents, not a determined agent.** The scrubber hides the value and its simple variants. An
  agent that sets out to extract it, for example by running `browser_evaluate` to reverse it or spell it out
  character by character, can get it from the page: the value is in the page once it is typed. Inside a box the
  agent acts as you, so give a box only the secrets its job needs, and keep the ones that matter limited to
  their sites.
- **Files on disk are not scrubbed.** What the browser tools save (snapshot files, PDFs, downloads, files
  written with a `filename` argument) is saved as it is, in the box's output and downloads folders. An agent
  that can read those folders by other means (a shell on the same machine) can read what they hold.
- **Values shorter than 4 characters cannot be stored**: they cannot be told apart from ordinary text.
- **Password fields in cross-origin frames, and fields switched to "show password",** are not recognised as
  password fields. Stored secrets are still scrubbed wherever they appear.
- **The site that receives the value sees it.** That is the point: TrumanBox keeps it from the model, not
  from the site you are filling.

## Managing secrets

| Where | How |
|---|---|
| CLI | `trumanbox secret set <box> <name> [--site ORIGIN ...] [--stdin]`, `trumanbox secret list [box] [--json]`, `trumanbox secret rm <box> <name>`. `set` reads the value from standard input (the final newline is dropped) or, on a terminal, asks for it twice without echo. Setting a name again replaces the value and the sites |
| API (panel session only) | `GET /api/boxes/<box>/vault`, `PUT /api/boxes/<box>/vault/<name>` `{"value": "...", "sites": ["https://..."]}`, `DELETE /api/boxes/<box>/vault/<name>`. No route ever answers with a value |

Names are lowercase letters, digits, dots, dashes and underscores, up to 40 characters. A box holds up to 50
secrets. Deleting a box deletes its secrets; resetting it keeps them, like its notes.

To move secrets to another machine, copy `/data/vault/` with its `key` (or the file named by
`TRUMANBOX_VAULT_KEY_FILE`). Without the key, the values cannot be opened: store them again.

## Bitwarden

**Today, by hand.** A box is a real Chromium, so you can install the Bitwarden extension in it through the
viewer, as on your own computer: open the box's viewer, go to the Chrome Web Store, add Bitwarden, and sign in
to your vault there. Then you fill passwords yourself in the viewer when an agent hands over (`box_view`).
Know what that means: the extension, and while it is unlocked your vault, live in that box's profile, which
the agent drives. Lock it (or set a short vault timeout) when you are done, and do not do this in a box that
reads untrusted mail or pages. The agent does not use the extension; box secrets are what it fills by name.

**Later, as a store.** The store behind box secrets is an interface (`trumanbox.vault.Backend`: `list`,
`reveal`, `put`, `remove`), chosen with `TRUMANBOX_VAULT_BACKEND` (today only `local`). A Bitwarden backend
would map a box's secrets to the items of one Bitwarden folder or collection and read them with the `bw` CLI
(`bw get item`), with the session key held by the daemon, never by the box. Open questions before building
it: unlocking after a restart without leaving the master password on disk, and caching so the scrubber does
not call `bw` on every tool result. It is not built.
