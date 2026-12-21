# Box secrets

Some forms need a value you would rather not paste into a chat: an ID number, a password, a customer number.
Box secrets let an agent fill those in **by name**. You store the value once, per box, with the sites where it
may be used; the agent asks TrumanBox to type `rut` into a field, and the value never appears in anything the
agent reads.

```bash
# store it (the value comes from a file or standard input, never from the command line)
docker exec -i trumanbox trumanbox secret set work rut --site https://app.example.com < rut.txt
# or type it without echo
docker exec -it trumanbox trumanbox secret set work shop-password --site https://shop.example.com
# or keep it in your own vault and let TrumanBox fetch it when needed (Bitwarden tested, see below)
docker exec trumanbox trumanbox secret link work shop-password --site https://shop.example.com \
  --from "op read op://Agents/Shop/password"
```

Then the agent, on that site:

```
box_fill_secret {box: "work", name: "rut", target: "e12"}
→ Filled rut into input "RUT" (e12). You never see the value: in snapshots it shows as [secret:rut].
```

The simplest way to store one is the panel: each box card has a **Secrets** button (the key icon) with the list,
a form to add or replace a value, and delete. The value goes in a password field, is sent once and is never shown
again, there or anywhere.

## When the agent needs a secret you have not stored

The agent never asks you to paste a password into the chat. To sign in once it hands you the box's screen
(`box_view`) and you type it there. When you want the secret kept in the box, or the agent will need it again
without you, it calls `box_request_secret` and gives you a link:

```
box_request_secret {box: "work", name: "shop-password", site: "https://shop.example.com",
                    note: "Admin account of the shop"}
→ Give the person this link: http://trumanbox.localhost:6900/?secrets=work&name=shop-password&site=https%3A%2F%2Fshop.example.com
```

The link opens the panel (you sign in if asked) with the form filled in: box, name and site. You type the value
and press **Store secret**; the agent then finds it with `box_secrets` and fills it with `box_fill_secret`. The
link carries no value and is useless without the panel's password. Open requests also show on the box's card
(**An agent asks for a secret**) and at the top of its Secrets screen, where you can dismiss them; storing that
secret answers the request. `box_request_secret` also serves to replace a stored value that turned out wrong.
Requests are kept for 24 hours, at most 20. The box's card shows when and for which site each one was made, with **Dismiss** next to **Store it**.

If you paste a value into the chat anyway, it has already reached the model's provider: change it on the site.

## What you can rely on

- **Only you write secrets.** With `trumanbox secret set` or `trumanbox secret link` inside the container, or
  the panel's API while you are signed in to the panel (stored secrets only: links run a command, so they are
  made from the container's shell). There is no MCP tool that stores, changes or reads a value, and the HTTP
  routes refuse the agent token, even to list names.
- **The agent sees names, not values.** `box_info` and `box_secrets` list each secret's name, kind (`stored` or
  `linked`) and sites. `box_fill_secret` answers which field it filled and whether the field now holds the
  value, never the value.
- **Every tool result is scrubbed.** Before anything goes back to the agent, TrumanBox replaces each value it
  knows of every box with `[secret:<name>]`: in snapshots, page text, `browser_evaluate` results, console
  messages, network requests, tab titles and URLs, error messages, `box_info` and `boxes_list`. It also catches
  simple variants: URL-encoded, JSON- or HTML-escaped, base64, and the value's letters and digits with or
  without dots, dashes or spaces between them (so a RUT stored as `12345678-5` is also hidden when the page
  shows `12.345.678-5`). Values of a box a box token does not reach show as `[secret]`, without a name.
- **Password fields stay hidden.** Playwright's snapshots show what a password field holds. TrumanBox reads
  the password fields of the page the call acted on and replaces their values with `[password]`, so a password
  you typed in the viewer is not read back by the agent.
- **Files are scrubbed too.** The browser tools no longer save a page snapshot to disk after every action. The
  files they do write (a snapshot or a result saved with `filename`, network response bodies, the console log)
  are written first to a folder only TrumanBox can read, scrubbed like tool results, and only then moved to the
  box's output folder; the console log never leaves that private folder and is deleted when the session ends.
- **A secret fills only on its sites.** Every secret names its sites (`--site https://app.example.com`;
  `https://*.example.com` takes the domain and its subdomains), or says `--any-site` out loud, which allows any
  https page and `http://localhost`. `box_fill_secret` refuses (`site_not_allowed`) a field whose page is
  elsewhere, and types nothing. For a field inside a frame, every page from the tab down to the field must be
  among the sites (a login page framed by another site is refused). Where the focus is gets checked before every
  key, outside the page's reach: a page cannot pass itself off as an allowed site or move the focus elsewhere. Prefer `--site`: with `--any-site`, a page that steers the agent could
  have your value typed into its own form. Listings show `any_site` when it is set.
- **Typed like a person.** The value is typed key by key (each key fires the page's key handlers, so input
  masks and validators work). At natural pace it takes as long as a person typing, at most a few seconds.
  What the field held before is replaced. Nothing is submitted: the agent clicks the button itself.
- **Encrypted at rest, out of the box's reach.** Stored secrets live in `/data/vault/<box>.json` (mode 0600, in
  a 0700 directory owned by the daemon's user, not the box's Linux user, so the box's Chromium cannot read
  them). Each value is encrypted and authenticated with a key in `/data/vault/key`; set
  `TRUMANBOX_VAULT_KEY_FILE` to keep the key somewhere else than the data volume. Names, sites and link
  commands are not encrypted (links are authenticated: a command edited by hand in the file does not run).

## What it does not do

Be clear about these before you store anything:

- **Screenshots are pixels.** `screen_capture` and `browser_take_screenshot` show what the screen shows. A
  password field shows dots; an ordinary text field shows the value you filled. TrumanBox does not blur
  images. If the agent must not see a value even on screen, store it only for password fields, or ask the
  agent not to take screenshots of that page. PDFs and downloads are not scrubbed either.
- **It stops accidents, not a determined agent.** The scrubber hides the value and its simple variants. An
  agent that sets out to extract it, for example by running `browser_evaluate` to reverse it or spell it out
  character by character, can get it from the page: the value is in the page once it is typed. Inside a box the
  agent acts as you, so give a box only the secrets its job needs, and keep the ones that matter limited to
  their sites.
- **A linked secret is scrubbed once its command has run.** TrumanBox runs the command of a box's linked
  secrets when an agent first uses that box (again every 10 minutes), so results are scrubbed before the first
  fill too. If the command fails then, a page that already shows the value is not scrubbed until a fill
  succeeds.
- **Values shorter than 4 characters cannot be stored**: they cannot be told apart from ordinary text.
- **Password fields in cross-origin frames, and fields switched to "show password",** are not recognised as
  password fields. Stored secrets are still scrubbed wherever they appear.
- **The box's browser keeps what any browser keeps.** If a site puts the value in a URL, Chromium's cache and
  history in the box's profile hold that URL, as they would on your own computer. TrumanBox does not touch the
  profile.
- **The site that receives the value sees it.** That is the point: TrumanBox keeps it from the model, not
  from the site you are filling.

## Managing secrets

| Where | How |
|---|---|
| CLI | `trumanbox secret set <box> <name> (--site ORIGIN ... \| --any-site) [--stdin]`, `trumanbox secret link <box> <name> (--site ... \| --any-site) --from "COMMAND" [...]` (below), `trumanbox secret list [box] [--json]`, `trumanbox secret rm <box> <name>`. `set` reads the value from standard input (the final newline is dropped) or, on a terminal, asks for it twice without echo. Setting a name again replaces it |
| Panel | **Secrets** on each box card: list (names, kind, sites), add, replace a value, delete, the agents' open requests. Links are listed, made with the CLI |
| CLI | `trumanbox secret passphrase set\|remove`, `trumanbox secret unlock [--auto-lock N]`, `trumanbox secret lock`, `trumanbox secret status [--json]` (below) |
| API (panel session only) | `GET /api/boxes/<box>/vault` (secrets, open `requests`, `vault` status), `PUT /api/boxes/<box>/vault/<name>` `{"value": "...", "sites": ["https://..."]}` (or `"any_site": true`; 423 while locked), `DELETE /api/boxes/<box>/vault/<name>`, `DELETE /api/boxes/<box>/secret-requests/<name>`, `GET\|PATCH /api/vault`, `POST /api/vault/unlock` `{"passphrase", "auto_lock_minutes"?}`, `POST /api/vault/lock`. No route ever answers with a value, and none makes links |

Names are lowercase letters, digits, dots, dashes and underscores, up to 40 characters. A box holds up to 50
secrets. Deleting a box deletes its secrets; resetting it keeps them, like its notes.

To move secrets to another machine, copy `/data/vault/` with its `key` (or the file named by
`TRUMANBOX_VAULT_KEY_FILE`, or `_key.json` and the passphrase). Without the key, the stored values cannot be
opened: store them again.

## A passphrase for the secrets (optional)

By default the key of the secrets is a random file in the data volume (`/data/vault/key`), so they open on their
own after a restart: anyone with a copy of the volume can open them too. To close that, give the secrets a
passphrase of their own. It is **not** the panel's password and is never derived from it.

```bash
docker exec -it trumanbox trumanbox secret passphrase set     # asks twice, without echo; run again to change it
docker exec -it trumanbox trumanbox secret unlock --auto-lock 60
docker exec trumanbox trumanbox secret lock
docker exec trumanbox trumanbox secret status
docker exec -it trumanbox trumanbox secret passphrase remove  # back to the key file
```

- The random data key stays the same: it is stored only wrapped (encrypted with a key derived from the
  passphrase with scrypt, or PBKDF2-SHA256 with 600,000 rounds where scrypt is missing) in `/data/vault/_key.json`,
  and the `key` file is deleted. Changing the passphrase wraps it again; no secret is re-encrypted. With only the
  volume, the stored values cannot be opened.
- **Locked after every start.** The data key lives only in the TrumanBox service's memory, from the moment you
  unlock (panel or `trumanbox secret unlock`) until you lock, the auto-lock fires, or the service restarts.
  While locked, the panel shows **Box secrets are locked** with an **Unlock** button, nothing can be stored, and
  `box_fill_secret` answers `vault_locked` with a link to the panel's unlock form for the agent to give you
  (`/?unlock=1`). The agent is told never to ask for the passphrase in the chat.
- **Auto-lock** (`--auto-lock N`, or the panel's unlock form): locks again after N minutes without a fill or a
  change. 0 means only when you lock or on restart.
- **Linked secrets keep working while locked**: their values are never in the vault. Their tamper check uses a
  separate random key kept in clear in `_key.json`, and their env file (with your vault's credentials, by
  default `/data/vault/env`) is not covered by the passphrase: keep it on a mounted file outside the volume if
  that matters. Locking (by hand or auto-lock) also forgets the session keys held in memory for them
  (`trumanbox secret env`), so a Bitwarden link stops until you unlock Bitwarden again.
- **Scrubbing while locked** hides the values the service learned while it was open since its last start. After a
  restart, until you unlock, a page that shows a stored value on its own is not scrubbed.
- With a passphrase, `trumanbox secret set` hands the value to the service (which holds the key), so the vault
  must be unlocked. `rm`, `list` and `link` work while locked. If you forget the passphrase, the stored values are
  lost: delete `/data/vault/_key.json` and the box files, and store them again.

## Sensitive actions: you see when a secret is used

Each time an agent fills a box secret, TrumanBox records a **sensitive action** for that box, and another one
when the agent sends the form right after (a click, Enter or a typed submit within 2 minutes, in the same
session): the time, the secret's name, the page's origin and which agent session did it. Never a value.

- The box's **viewer** shows each new one as a banner over the screen for a few seconds: *Sensitive action:
  Claude Code filled claveunica-clave on https://accounts.claveunica.gob.cl*.
- The **panel** shows the latest on the box's card for 30 minutes, and **History** lists the recent ones
  (`GET /api/boxes/<box>/events`, panel session only).
- Nothing is blocked: you allowed it when you stored the secret for that site.
- The last 200 per box are kept in `/data/events/<box>.json`; deleting the box deletes them.
- Values the browser's own password manager fills in are not detected.

## Linked secrets: bring your own vault (experimental; Bitwarden and pass tested)

A linked secret stores no value, only a command that prints it from the vault you already use. When an agent
fills it, or first uses the box, the TrumanBox service runs the command (as its own user, never as the box's user, and never because
of anything an agent sends other than the secret's name), types what it printed, and keeps the value in memory
only: for 10 minutes after it was filled or last seen in a result, so later snapshots are still scrubbed
(`TRUMANBOX_VAULT_LINK_TTL_S`). It is never written to disk.

```bash
docker exec trumanbox trumanbox secret link <box> <name> --site https://app.example.com \
  --from "pass show web/app" [--env-file /data/vault/env] [--json-field value] [--shell] [--no-check]
```

- **The command** is split like a shell would (`shlex`) and run **without a shell**, standard input closed,
  for at most 15 s (`TRUMANBOX_VAULT_LINK_TIMEOUT_S`). Its standard output, without one final newline, is the
  value; `--json-field value` takes one field of JSON output (a dotted path such as `data.value` works).
  `--shell` runs it with `/bin/sh -c` instead, for pipes and variables. Standard error is only searched for
  words that mean "locked", never kept or shown.
- **If it fails** (exit status not 0, timeout, not installed, empty output), the agent gets
  `vault_unavailable` with the reason (for example `exit status 1`), never the command's output.
- **Credentials for the command** (a service-account token, a session key) go in an environment file:
  `KEY=value` lines, owned by the service's user and readable by it alone (`chmod 600`), or the link is
  refused. By default `/data/vault/env` (or `TRUMANBOX_VAULT_ENV_FILE`); per link with `--env-file`. The
  command gets that file and a minimal environment (`PATH`, `HOME`, `LANG`...), not the daemon's own.
  Create it from your machine without the values touching your shell history:

  ```bash
  docker exec -i trumanbox sh -c 'umask 077; cat > /data/vault/env' < my-vault.env
  ```
- **Session keys in memory.** A vault CLI that must be unlocked (Bitwarden's `BW_SESSION`, 1Password's
  `OP_SESSION_<account>`) can get its key from TrumanBox's memory instead of the env file:
  `trumanbox secret env set NAME` (typed without echo, from standard input, or `--run "COMMAND"`, which may ask
  you for a password on the terminal and whose output is kept). The name must contain SESSION, TOKEN, PASSWORD or
  SECRET. It is gone on restart, `trumanbox secret lock` or auto-lock; `trumanbox secret env list|clear`.
- **Locked vaults are told apart.** When the command fails and its standard error says the vault is locked or
  signed out, the agent gets `vault_unavailable` with `locked: true`, and is told to ask you to unlock it.
- `link` runs the command once to check it works (it prints nothing of the value), in the TrumanBox service when it
  is running; `--no-check` skips that.
  `trumanbox secret list` shows each link's command, env file and field, never what the env file holds.
- **The vault's CLI must be in the container.** The default image does not carry them. Build a small image on
  top of it and install with it (`install.sh --image my-trumanbox`, or `image:` in your compose file):

  ```dockerfile
  FROM ghcr.io/nicolascarrasco/trumanbox:latest
  RUN apt-get update && apt-get install -y --no-install-recommends pass gnupg \
      && rm -rf /var/lib/apt/lists/*
  # 1Password:  COPY op /usr/local/bin/op          (the op binary for linux/amd64 or arm64)
  # Bitwarden:  RUN npm install -g @bitwarden/cli   (bw; Node is in the image)
  #             COPY bws /usr/local/bin/bws         (Secrets Manager CLI)
  # KeePassXC:  RUN apt-get update && apt-get install -y --no-install-recommends keepassxc-minimal
  # Vault:      COPY vault /usr/local/bin/vault
  ```

  The command runs as the daemon's user (root in the container): its own files (`~/.password-store`,
  `~/.gnupg`, a `.kdbx`) go in `/data/vault/` or another place the box user cannot read.

### Bitwarden (tested)

Bitwarden's CLI (`bw`) needs your master password to unlock, and that password must never go through an agent's
chat. So you unlock it yourself, from a terminal, and TrumanBox keeps only the resulting session key, **in memory**:
never on disk, gone when TrumanBox restarts or you run `trumanbox secret lock`. Tested with Bitwarden CLI 2026.11.2
against a self-hosted Vaultwarden; Bitwarden cloud uses the same CLI and the same steps, without `bw config server`.

1. **Put `bw` in the image** (so it survives updates), and install with it:

   ```dockerfile
   FROM ghcr.io/nicolascarrasco/trumanbox:latest
   RUN npm install -g @bitwarden/cli
   ```

   `docker build -t my-trumanbox .`, then `install.sh --image my-trumanbox` (or `image:` in your compose file).
   The npm package runs on amd64 and arm64 (Node is in the image); Bitwarden's standalone `bw` binary for Linux
   is amd64 only. To try it without an image, `docker exec trumanbox npm install -g @bitwarden/cli` works until
   the container is recreated (an update).

2. **Keep `bw`'s data in the volume**, where the box's browser cannot read it, and sign in once:

   ```bash
   docker exec trumanbox sh -c 'umask 077; mkdir -p /data/vault/bitwarden; echo BITWARDENCLI_APPDATA_DIR=/data/vault/bitwarden >> /data/vault/env'
   # self-hosted or EU only: docker exec -e BITWARDENCLI_APPDATA_DIR=/data/vault/bitwarden trumanbox bw config server https://vault.example.com
   docker exec -it -e BITWARDENCLI_APPDATA_DIR=/data/vault/bitwarden trumanbox bw login
   ```

   `bw login` asks for your email, master password and two-step code on your terminal. The sign-in is kept in
   `/data/vault/bitwarden` (encrypted by Bitwarden; it survives restarts and updates).

3. **Unlock** (again after every TrumanBox restart):

   ```bash
   docker exec -it trumanbox trumanbox secret env set BW_SESSION --run "bw unlock --raw"
   ```

   `bw` asks for your master password on your terminal; the session key it prints goes straight to TrumanBox's
   memory. `trumanbox secret env list` shows it is held (the name, never the value); `trumanbox secret lock` or
   `trumanbox secret env clear` forgets it. `bw lock` (with the same `-e BITWARDENCLI_APPDATA_DIR=...`) also
   makes it useless.

4. **Link a secret to an item**, by its id (in the web vault it is the `itemId` in the address when you open the
   item; or `bw list items --search shop` once unlocked):

   ```bash
   docker exec trumanbox trumanbox secret link work shop-password --site https://shop.example.com \
     --bitwarden 2f1c5a0e-...   # add --bitwarden-field username or totp for those fields
   ```

   `--bitwarden ITEM` stands for `timeout 8 bw sync; bw get password ITEM`: `bw` never syncs on its own, so
   without it a password you changed in Bitwarden would be typed stale. A sync that fails or does not answer in
   8 s falls back to the copy `bw` already has. The check that `link` runs goes through TrumanBox (which holds the
   session key), so unlock first.

**When Bitwarden is locked** (after a restart, `secret lock`, `bw lock`), `box_fill_secret` types nothing and
answers `vault_unavailable` with `locked: true` and a message that tells the agent to ask you to unlock it, and
never to ask for your master password in the chat. TrumanBox runs `bw` with `BW_NOINTERACTION=true`, so a locked
`bw` says so instead of waiting for a password.

**What was measured** (throwaway Vaultwarden, fake account and items): a fill takes about 1.5 s (`sync` ≈ 0.8 s,
`get` ≈ 0.7 s); the page received the right password (checked on the page by comparing a hash, OK/FAIL only);
every MCP result, the saved snapshot and the console log showed `[secret:<name>]` or `[password]`, never the
value; a password changed from another client was filled new on the next fill; with the server not answering,
the fill still worked from `bw`'s copy in about 9 s; after a restart the fill was refused as locked.

**Unattended (API key) login.** `bw login --apikey` with `BW_CLIENTID` and `BW_CLIENTSECRET` (from the web vault,
Settings, Security, Keys) signs in without the two-step prompt, but it does **not** unlock: `bw unlock` still
needs the master password. Unlocking without you would mean keeping the master password next to the vault's
data (`bw unlock --passwordenv`), which gives whoever copies the volume your whole vault. Not recommended. The API
key is fine for step 2 if your two-step method is awkward on a terminal. If you need TrumanBox to fill secrets
after unattended restarts, use **Bitwarden Secrets Manager** (`bws`, a machine-account token limited to the
secrets you choose, below) or stored secrets with no passphrase.

Use a Bitwarden account or organization collection that holds only what the agents need: while it is unlocked,
anyone who can run `docker exec` in the container (root there can read TrumanBox's memory) can read that whole
vault, as with any session key.

### Recipes

| Vault | Link | Credentials (env file) |
|---|---|---|
| 1Password | `--from "op read op://Vault/Item/password"` | `OP_SERVICE_ACCOUNT_TOKEN=ops_...` (a service account limited to the vaults the agent needs) |
| Bitwarden Password Manager (tested) | `--bitwarden <item id>` (above) | `BITWARDENCLI_APPDATA_DIR=/data/vault/bitwarden`; the session key with `trumanbox secret env set BW_SESSION --run "bw unlock --raw"`, in memory only |
| Bitwarden Secrets Manager | `--from "bws secret get <secret id>" --json-field value` (it prints JSON) | `BWS_ACCESS_TOKEN=...` (a machine account) |
| KeePassXC | `--shell --from 'printf %s "$KPXC_PASSWORD" \| keepassxc-cli show -q -s -a Password /data/vault/agents.kdbx "Shop"'` (it asks for the database password on standard input; with a key file only: `keepassxc-cli show --no-password -k /data/vault/agents.keyx -s -a Password ...` without `--shell`) | `KPXC_PASSWORD=...` |
| pass / gopass | `--from "pass show web/shop"` (or `gopass show -o web/shop`) | `PASSWORD_STORE_DIR=/data/vault/password-store`, `GNUPGHOME=/data/vault/gnupg` (a key without a passphrase, or a running agent) |
| HashiCorp Vault | `--from "vault kv get -field=password secret/shop"` | `VAULT_ADDR=https://...`, `VAULT_TOKEN=...` |

Use a vault account that holds only what the agents need (a service account, a separate collection), not your
whole vault: whoever runs `docker exec` in the container can run the same command.

## Passwords saved in the box's browser

The box runs an ordinary Chromium (or Google Chrome), so its own password manager works as on your computer:
you sign in once through the viewer and click **Save** when the browser offers it. You can also import a CSV
(Password Manager, Settings, Import passwords: the file has to be inside the box, so download it there, and
tick "Delete the file" when it is done), or sign the box's Chrome in to a Google account with password sync.

**What the agent can do with them.** It signs in without ever being given the password. Tested with Debian's
Chromium and Google Chrome:

- When one saved login matches the page, the browser fills the username and password as the page loads. The
  agent clicks the sign-in button (`browser_click`) and is in.
- When it does not (several accounts for the site, a field the page draws late), the suggestion list is part
  of the browser, not of the page: `browser_press_key` does not open it. The agent clicks the field and opens
  it with the real keyboard: `screen_click` on the field, `screen_key {keys: "Down"}`, then
  `screen_key {keys: "Return"}`.
- The browser fills a saved password only on the site it was saved for, as a box secret with `--site` does.

**What the agent sees.** Snapshots show a filled password field as `[password]`; screenshots show dots. A
script can still read the field's value (`browser_evaluate`: Playwright runs scripts as a user gesture, so the
browser releases the value): TrumanBox replaces the plain value with `[password]`, but an agent that sets out to
transform it first (reverse it, spell it out) gets it. This is the same limit as box secrets: it stops
accidents, not a determined agent.

**What TrumanBox closes to agents.** On Linux the browser shows every saved password in clear, with no system
password, to whoever opens `chrome://password-manager`, and a script run in that page or in `chrome://settings`
can read them all through the browser's private APIs. So, for agents only (the person in the viewer opens all of
these as usual):

- `browser_navigate`, new tabs and popups to the browser's own pages are refused (`page_not_allowed`), except
  the new tab page, history, downloads and version. That covers `chrome://password-manager`, `chrome://settings`
  (autofill, payment methods, addresses), extension pages and `passwords.google.com`. A tab of the agent that
  gets there another way (going back in history, a redirect, keys typed on the screen) is closed at once, and
  nothing on it is read or clicked meanwhile.
- While any tab of the box shows saved credentials (a person using the password manager, for example), the
  `screen_*` tools wait (`credentials_page_open`), so a screenshot never shows them. A `screen_*` call that
  brings one up (the address bar, the browser's menu) gets that tab closed and the clipboard emptied ("Copy
  password" is one key away).
- `browser_file_upload` refuses files in the box's profile (`path_not_allowed`): `Login Data` and `Cookies`
  hold the saved passwords and sessions.
- `browser_run_code_unsafe` is not offered: its code runs in the Playwright process, outside the page, and can
  read any file the TrumanBox service can (other boxes, the vault's key). The setting `allow_run_code`
  ([settings.md](settings.md), or `TRUMANBOX_ALLOW_RUN_CODE=1`) offers it again, only for agents you trust with
  the whole installation.

The setting `agent_allow_pages` (or `TRUMANBOX_AGENT_ALLOW_PAGES`, comma-separated, for example
`chrome-extension://<id>`) opens more internal
pages to agents. Credential pages cannot be opened this way. A browser policy (`URLBlocklist`) would have been
simpler, but it blocks those pages for the person too.

**What it does not cover.** Know these before you save passwords that matter in a box:

- **On disk they are as good as plain text.** A box's browser keeps saved passwords (synced ones included)
  in its profile, encrypted with Chromium's fixed "basic" key, because a container has no system keyring.
  Whoever can read the profile (a shell in the container, the data volume, a backup of it) can read them. Box
  secrets, by contrast, are encrypted with a key the box cannot read.
- **A synced Google account brings all of its passwords.** Signing the box's Chrome in to your Google account
  with sync puts every password of that account in the box, and the agent can sign in to any of those sites.
  Prefer a box without sync, saving only what its job needs, or turn off password sync for that box (Chrome
  settings, You and Google, Sync).
- **Browser bubbles are not pages.** The "Save password?" bubble has a button that shows the password just
  typed, and the key icon in the address bar lists the logins saved for the site. TrumanBox cannot tell those
  apart on the screen; an agent using `screen_*` right after you typed a new password could click them.
- **The clipboard is shared.** If you copy a password in the viewer, the agent can paste it into a page.
  TrumanBox empties the clipboard only when it closed a credential page itself.
- `passwords.google.com` asks for the Google password before it shows anything; the box may have that password
  saved, so it is closed to agents anyway. Other Google account pages (`myaccount.google.com`) are not.

**Browser passwords or box secrets?**

| | Saved in the box's browser | Box secret |
|---|---|---|
| How you add one | Click Save in the viewer, import a CSV, or sync | `trumanbox secret set` or the panel, or a link to your own vault |
| What the agent does | Opens the login page; the browser fills it | `box_fill_secret {name, target}` |
| Fills | Username and password, on the site it was saved for | Any field (password, ID number, customer number), on the sites you list |
| At rest | Profile, fixed public key | `/data/vault/`, key out of the box's reach; linked secrets never on disk |
| Results scrubbed | Password fields (`[password]`) | The value and its variants, anywhere |

Use the browser's own passwords for the everyday logins of a box whose accounts you already trust it with:
they need no setup and also serve you in the viewer. Use box secrets for values that matter more, for values
that are not passwords, and when you want them encrypted out of the box's reach or kept in your own vault.

## Bitwarden in the viewer

A box is a real Chromium, so you can also install the Bitwarden extension in it through the viewer, as on
your own computer: open the box's viewer, go to the Chrome Web Store, add Bitwarden, and sign in to your vault
there. Then you fill passwords yourself in the viewer when an agent hands over (`box_view`). Know what that
means: the extension, and while it is unlocked your vault, live in that box's profile, which the agent drives.
Lock it (or set a short vault timeout) when you are done, and do not do this in a box that reads untrusted
mail or pages. The agent does not use the extension; box secrets are what it fills by name.
