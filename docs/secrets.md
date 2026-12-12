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
# or keep it in your own vault and let TrumanBox fetch it when needed (experimental, see below)
docker exec trumanbox trumanbox secret link work shop-password --site https://shop.example.com \
  --from "op read op://Agents/Shop/password"
```

Then the agent, on that site:

```
box_fill_secret {box: "work", name: "rut", target: "e12"}
→ Filled rut into input "RUT" (e12). You never see the value: in snapshots it shows as [secret:rut].
```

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
  https page and `http://localhost`. `box_fill_secret` refuses (`site_not_allowed`) a field whose page (or
  frame) is elsewhere, and types nothing. Prefer `--site`: with `--any-site`, a page that steers the agent could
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
| API (panel session only) | `GET /api/boxes/<box>/vault`, `PUT /api/boxes/<box>/vault/<name>` `{"value": "...", "sites": ["https://..."]}` (or `"any_site": true`), `DELETE /api/boxes/<box>/vault/<name>`. No route ever answers with a value, and none makes links |

Names are lowercase letters, digits, dots, dashes and underscores, up to 40 characters. A box holds up to 50
secrets. Deleting a box deletes its secrets; resetting it keeps them, like its notes.

To move secrets to another machine, copy `/data/vault/` with its `key` (or the file named by
`TRUMANBOX_VAULT_KEY_FILE`). Without the key, the stored values cannot be opened: store them again.

## Linked secrets: bring your own vault (experimental)

A linked secret stores no value, only a command that prints it from the vault you already use. When an agent
fills it, the TrumanBox service runs the command (as its own user, never as the box's user, and never because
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
  `--shell` runs it with `/bin/sh -c` instead, for pipes and variables. Standard error is discarded.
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
- `link` runs the command once to check it works (it prints nothing of the value); `--no-check` skips that.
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

### Recipes

| Vault | Link | Credentials (env file) |
|---|---|---|
| 1Password | `--from "op read op://Vault/Item/password"` | `OP_SERVICE_ACCOUNT_TOKEN=ops_...` (a service account limited to the vaults the agent needs) |
| Bitwarden Password Manager | `--from "bw get password <item id>"` | `BW_SESSION=...` from `bw unlock --raw` (expires when the vault locks; `BITWARDENCLI_APPDATA_DIR` if its data lives elsewhere) |
| Bitwarden Secrets Manager | `--from "bws secret get <secret id>" --json-field value` (it prints JSON) | `BWS_ACCESS_TOKEN=...` (a machine account) |
| KeePassXC | `--shell --from 'printf %s "$KPXC_PASSWORD" \| keepassxc-cli show -q -s -a Password /data/vault/agents.kdbx "Shop"'` (it asks for the database password on standard input; with a key file only: `keepassxc-cli show --no-password -k /data/vault/agents.keyx -s -a Password ...` without `--shell`) | `KPXC_PASSWORD=...` |
| pass / gopass | `--from "pass show web/shop"` (or `gopass show -o web/shop`) | `PASSWORD_STORE_DIR=/data/vault/password-store`, `GNUPGHOME=/data/vault/gnupg` (a key without a passphrase, or a running agent) |
| HashiCorp Vault | `--from "vault kv get -field=password secret/shop"` | `VAULT_ADDR=https://...`, `VAULT_TOKEN=...` |

Use a vault account that holds only what the agents need (a service account, a separate collection), not your
whole vault: whoever runs `docker exec` in the container can run the same command.

## Bitwarden in the viewer

A box is a real Chromium, so you can also install the Bitwarden extension in it through the viewer, as on
your own computer: open the box's viewer, go to the Chrome Web Store, add Bitwarden, and sign in to your vault
there. Then you fill passwords yourself in the viewer when an agent hands over (`box_view`). Know what that
means: the extension, and while it is unlocked your vault, live in that box's profile, which the agent drives.
Lock it (or set a short vault timeout) when you are done, and do not do this in a box that reads untrusted
mail or pages. The agent does not use the extension; box secrets are what it fills by name.
