"""``trumanbox``: manage a running trumanboxd from the shell.

Meant to be run where the data directory is readable, usually inside the container::

    docker exec trumanbox trumanbox status
    docker exec -it trumanbox trumanbox passwd
    docker exec trumanbox trumanbox setup --generate --boxes work,personal --json   # first run, no browser
    docker exec trumanbox trumanbox connect-info --json                             # the same facts, later
    docker exec -i trumanbox trumanbox secret set work rut --site https://example.com < rut.txt

It talks to the local daemon over HTTP and proves who it is with the secrets file, which only
root (or the user that runs the daemon) can read.
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import secrets as _random
import shlex
import sys
import time
import urllib.error
import urllib.request

from . import api, config, secrets, vault


def _url() -> str:
    return os.environ.get("TRUMANBOX_URL", f"http://127.0.0.1:{os.environ.get('TRUMANBOX_PORT', config.DAEMON_PORT)}")


def _call(method: str, route: str, body: dict | None = None) -> dict:
    request = urllib.request.Request(
        _url() + route, method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json", "Cookie": f"{api.COOKIE}={secrets.new_session(60)}"})
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        try:
            message = json.load(exc).get("error", exc.reason)
        except ValueError:
            message = exc.reason
        sys.exit(f"trumanbox: {message}")
    except (urllib.error.URLError, OSError) as exc:
        sys.exit(f"trumanbox: the daemon does not answer at {_url()} ({getattr(exc, 'reason', exc)})")


def _boxes(names: list[str]) -> list[str]:
    known = config.load().boxes
    for name in names:
        if name not in known:
            sys.exit(f"trumanbox: no box named {name!r} (see: trumanbox status)")
    return names or sorted(known, key=lambda n: known[n].index)


def cmd_status(args) -> None:
    state = _call("GET", "/api/state")
    if args.json:
        print(json.dumps(state, indent=2))
        return
    print(f"trumanbox {state['version']}  setup {'done' if state['setup_done'] else 'PENDING'}  "
          f"sandbox {'on' if state.get('sandbox') else 'off'}")
    if not state["boxes"]:
        print("no boxes yet (trumanbox add <name>)")
    for box in state["boxes"]:
        st = box["status"]
        flags = _flags(st, down="DOWN")
        note = "  (stopped)" if st.get("stopped") else "  (asleep: wakes on use)" if st.get("asleep") else ""
        print(f"  {box['name']:<12} :{box['index']:<2} rdp {box['rdp_port']:<5} {flags}  "
              f"sessions={len(box['sessions'])}{note}")


def _flags(status: dict, down: str = "down") -> str:
    """``display=ok browser=asleep rdp=ok``: a sleeping box's browser is stopped on purpose, not down."""
    def word(key: str) -> str:
        if status[key]:
            return "ok"
        return "asleep" if key == "browser" and status.get("asleep") else down
    return " ".join(f"{key}={word(key)}" for key in ("display", "browser", "rdp"))


# What a box with a well-known name is for, when nobody said: `box_info` and the MCP instructions show
# the purpose, and an agent with several boxes picks one by it.
DEFAULT_PURPOSES = {
    "en": {
        "work": "Work accounts: company mail, documents and tools",
        "personal": "Personal accounts",
        "qa": "Clean browser with no logins, for testing",
    },
    "es": {
        "work": "Cuentas de trabajo: correo, documentos y herramientas de la empresa",
        "personal": "Cuentas personales",
        "qa": "Navegador limpio, sin sesiones iniciadas, para pruebas",
    },
}


def default_purpose(name: str, lang: str = "en") -> str:
    """The purpose of a box with a well-known name, in the language of the person (``--lang``)."""
    return DEFAULT_PURPOSES.get(lang, DEFAULT_PURPOSES["en"]).get(name, "")


def _box_specs(text: str, lang: str = "en") -> list[dict]:
    """``work=Company mail and docs,personal`` as ``[{name, purpose}]``. A purpose cannot hold a comma."""
    specs = []
    for item in text.split(","):
        name, _, purpose = item.partition("=")
        name, purpose = name.strip(), purpose.strip()
        if name:
            specs.append({"name": name, "purpose": purpose or default_purpose(name, lang)})
    return specs


def cmd_add(args) -> None:
    made = _call("POST", "/api/boxes", {"name": args.name,
                                        "purpose": args.purpose or default_purpose(args.name, args.lang)})
    print(f"box {made['name']} created (asleep until its first use)")
    print(f"  screen password  {made['password']}")
    print(f"  viewer           {made['viewer_url']}")
    print(f"  RDP              {made['rdp']['address']}  (user {made['rdp']['username']})")
    print("  Agents connected to the trumanbox MCP server can use it at once (no new server, no restart).")


def cmd_rm(args) -> None:
    done = _call("DELETE", f"/api/boxes/{args.name}" + ("?purge=1" if args.purge else ""))
    print(f"box {args.name} removed" + (" and its data deleted" if done.get("purged") else
                                          f"; its data stays in {config.data_dir() / 'boxes' / args.name}"))


def cmd_reset(args) -> None:
    done = _call("POST", f"/api/boxes/{args.name}/reset")
    print(f"box {args.name} reset: empty browser, same name, settings, password and ports "
          f"({_flags(done['box']['status'])})")


def cmd_memory(args) -> None:
    """Show or change what a box remembers: its notes, its sites, and what TrumanBox learned."""
    changes: dict = {}
    if args.notes_file is not None:
        changes["notes"] = (sys.stdin.read() if args.notes_file == "-" else open(args.notes_file).read()).strip()
    elif args.notes is not None:
        changes["notes"] = args.notes
    if args.sites is not None:
        changes["sites"] = [s for s in args.sites.replace(",", " ").split() if s]
    if args.site_note:
        current = next((b for b in _call("GET", "/api/state")["boxes"] if b["name"] == args.name), None)
        if current is None:
            sys.exit(f"trumanbox: no box named {args.name!r} (see: trumanbox status)")
        notes = dict(current.get("site_notes") or {})
        for site, text in args.site_note:
            notes[site] = text  # an empty text removes the site's note
        changes["site_notes"] = notes
    if changes:
        box = _call("PATCH", f"/api/boxes/{args.name}", changes)["box"]
    else:
        box = next((b for b in _call("GET", "/api/state")["boxes"] if b["name"] == args.name), None)
        if box is None:
            sys.exit(f"trumanbox: no box named {args.name!r} (see: trumanbox status)")
    if args.json:
        print(json.dumps({k: box.get(k) for k in ("name", "purpose", "notes", "sites", "site_notes", "seen_sites",
                                                   "logins", "logins_checked")}, indent=2))
        return
    print(f"box {box['name']}: {box.get('purpose') or '(no purpose set)'}")
    print(f"  sites       {', '.join(box.get('sites') or []) or '(none)'}")
    seen = [s["site"] + (f" ({s['last_used']})" if s.get("last_used") else "") for s in box.get("seen_sites") or []]
    print(f"  seen sites  {', '.join(seen) or '(none yet)'}")
    for item in box.get("logins") or []:
        until = f" until {item['expires']}" if item.get("expires") else ""
        print(f"  login       {item['site']}: {item['state']}{until} ({item.get('why', '')})")
    if box.get("logins_checked"):
        print(f"  checked     {box['logins_checked']}")
    for site, text in sorted((box.get("site_notes") or {}).items()):
        print(f"  site note   {site}: {' / '.join(text.splitlines())}")
    print("  notes" + ("" if box.get("notes") else "       (none)"))
    for line in (box.get("notes") or "").splitlines():
        print(f"    {line}")


def _lifecycle(action: str, names: list[str]) -> None:
    for name in _boxes(names):
        done = _call("POST", f"/api/boxes/{name}/{action}")
        print(f"{name}: {_flags(done['status'])}")
        for line in done.get("actions") or []:
            print(f"  {line}")


def cmd_token(args) -> None:
    action = getattr(args, "token_command", None)
    if action == "add":
        return _token_add(args)
    if action == "list":
        return _token_list(args)
    if action == "revoke":
        if not secrets.revoke_box_token(args.id):
            sys.exit(f"trumanbox: no box token {args.id!r} (see: trumanbox token list)")
        print(f"box token {args.id} revoked: agents using it are refused from their next call")
        return
    print(secrets.rotate_agent_token() if args.rotate else secrets.agent_token())


def _token_add(args) -> None:
    names = [n.strip() for item in args.boxes for n in item.split(",") if n.strip()]
    _boxes(names)  # exits when one does not exist
    try:
        made = secrets.new_box_token(names, args.label)
    except ValueError as exc:
        sys.exit(f"trumanbox: {exc}")
    cfg = config.load()
    doc = {**made, "mcp_url": api.hub_url(cfg), "server": api.HUB_SERVER,
           "commands": api.connect_commands(api.HUB_SERVER, api.hub_url(cfg), made["token"])}
    if args.json:
        print(json.dumps(doc, indent=2))
        return
    print(f"box token {made['id']} for {', '.join(made['boxes'])} (shown only this once; revoke it with "
          f"trumanbox token revoke {made['id']})")
    print(f"  token          {made['token']}")
    print(f"  MCP            {doc['mcp_url']}")
    print(f"  Claude Code    {doc['commands']['claude']}")


def _token_list(args) -> None:
    tokens = secrets.box_tokens()
    if args.json:
        print(json.dumps({"tokens": tokens}, indent=2))
        return
    print("installation token: every box (trumanbox token prints it)")
    if not tokens:
        print("no box tokens (trumanbox token add <box>)")
    for tok in tokens:
        made = time.strftime("%Y-%m-%d", time.localtime(tok["created"])) if tok.get("created") else "?"
        boxes = ", ".join(tok["boxes"]) or "(none: its boxes were deleted)"
        print(f"  {tok['id']}  {boxes:<30} made {made}  {tok['label']}")


def _read_secret_value(args) -> str:
    """The value from standard input (one line; the final newline is dropped) or, on a terminal, typed twice
    without echo. Never from the command line: it would stay in the shell history and in ``ps``."""
    if args.stdin or not sys.stdin.isatty():
        value = sys.stdin.read()
        if value.endswith("\n"):
            value = value[:-1]
        if value.endswith("\r"):
            value = value[:-1]
        return value
    value = getpass.getpass(f"Value of {args.secret} (not shown): ")
    if value != getpass.getpass("Again: "):
        sys.exit("trumanbox: the two values differ; nothing was stored")
    return value


def _where(item: dict) -> str:
    return ", ".join(item["sites"]) if item["sites"] else ("any https site" if item.get("any_site") else "nowhere")


def _read_passphrase(args, prompt: str, twice: bool = False) -> str:
    """A passphrase from standard input (one line) or typed without echo. Never from the command line."""
    if getattr(args, "stdin", False) or not sys.stdin.isatty():
        return sys.stdin.readline().rstrip("\r\n")
    value = getpass.getpass(prompt)
    if twice and value != getpass.getpass("Again: "):
        sys.exit("trumanbox: the two passphrases differ; nothing changed")
    return value


def _vault_state() -> str:
    st = vault.status()
    if not st["passphrase"]:
        return "box secrets: no passphrase (the key file opens them on their own)"
    if st["locked"]:
        return "box secrets: passphrase, locked in this process (the daemon's state: `trumanbox secret status`)"
    return "box secrets: passphrase, unlocked"


def cmd_secret_passphrase(args) -> None:
    """Protect the box secrets with a passphrase, change it, or remove it (back to a key file)."""
    try:
        if args.passphrase_command == "remove":
            vault.remove_passphrase(_read_passphrase(args, "Current vault passphrase: "))
            print("box secrets: passphrase removed; the key file opens them on their own again")
            return
        current = _read_passphrase(args, "Current vault passphrase: ") if vault.passphrase_mode() else None
        new = _read_passphrase(args, "New vault passphrase (not the panel's password): ", twice=True)
        first = current is None
        vault.set_passphrase(new, current)
    except vault.VaultError as exc:
        sys.exit(f"trumanbox: {exc}")
    print("box secrets: " + ("protected by the passphrase. They are locked now and after every restart: unlock "
                             "them in the panel or with `trumanbox secret unlock`" if first else "passphrase changed"))


def cmd_secret(args) -> None:
    action = args.secret_command
    if action == "passphrase":
        return cmd_secret_passphrase(args)
    if action == "unlock":
        if not vault.passphrase_mode():
            sys.exit("trumanbox: the box secrets have no passphrase: they are always open")
        body = {"passphrase": _read_passphrase(args, "Vault passphrase: ")}
        if args.auto_lock is not None:
            body["auto_lock_minutes"] = args.auto_lock
        st = _call("POST", "/api/vault/unlock", body)
        print("box secrets unlocked" + (f"; they lock again after {st['auto_lock_minutes']} min unused"
                                        if st.get("auto_lock_minutes") else ""))
        return
    if action == "lock":
        _call("POST", "/api/vault/lock", {})
        print("box secrets locked")
        return
    if action == "status":
        st = _call("GET", "/api/vault")
        print(json.dumps(st, indent=2) if args.json else
              "no passphrase: the secrets open on their own" if not st["passphrase"] else
              ("locked" if st["locked"] else "unlocked")
              + (f", auto-lock after {st['auto_lock_minutes']} min unused" if st["auto_lock_minutes"] else ""))
        return
    if action == "list":
        names = _boxes([args.box] if args.box else [])
        out = {name: vault.backend().list(name) for name in names}
        if args.json:
            print(json.dumps({"backend": vault.backend().name, "boxes": out}, indent=2))
            return
        print(_vault_state())
        for name in names:
            print(f"box {name}: " + ("no secrets" if not out[name] else f"{len(out[name])} secret(s)"))
            for item in out[name]:
                print(f"  {item['name']:<24} {item['kind']:<7} {_where(item)}")
                if item["kind"] == "linked":
                    command = item["command"][0] if item.get("shell") else shlex.join(item["command"])
                    extra = "".join(f" {k}={item[k]}" for k in ("env_file", "json_field") if item.get(k))
                    print(f"  {'':<24} from: {command}{' (shell)' if item.get('shell') else ''}{extra}")
        return
    _boxes([args.box])
    if action == "rm":
        if not vault.backend().remove(args.box, args.secret):
            sys.exit(f"trumanbox: box {args.box} has no secret named {args.secret!r}")
        print(f"secret {args.secret} removed from box {args.box}")
        return
    sites = [x for item in (args.site or []) for x in item.replace(",", " ").split() if x]
    try:
        vault.check_name(args.secret)
        if action == "link":
            command = [args.from_] if args.shell else shlex.split(args.from_)
            saved = vault.backend().link(args.box, args.secret, command, sites, any_site=args.any_site,
                                         shell=args.shell, env_file=args.env_file, json_field=args.json_field)
            if not args.no_check:
                try:
                    vault.backend().reveal(args.box, saved["name"])  # runs the command once; prints nothing of it
                except vault.VaultError as exc:
                    vault.backend().remove(args.box, saved["name"])
                    sys.exit(f"trumanbox: the link was not kept: {exc}")
            print(f"secret {saved['name']} linked in box {args.box} (experimental); TrumanBox runs the command each "
                  f"time an agent fills it, on: {_where(saved)}" + ("" if args.no_check else "; the command works"))
            return
        vault.check_name(args.secret)
        vault._sites(sites, args.any_site)  # refuse before asking for the value
        value = _read_secret_value(args)
        if vault.passphrase_mode():
            # The key lives only in the daemon's memory: it encrypts the value (and refuses while locked).
            body = {"value": value, **({"any_site": True} if args.any_site else {"sites": sites})}
            del value
            saved = _call("PUT", f"/api/boxes/{args.box}/vault/{args.secret}", body)["secret"]
        else:
            saved = vault.backend().put(args.box, args.secret, value, sites, any_site=args.any_site)
    except vault.VaultError as exc:
        sys.exit(f"trumanbox: {exc}")
    print(f"secret {saved['name']} stored in box {args.box}; agents may fill it on: {_where(saved)}")


def cmd_passwd(args) -> None:
    if args.stdin:
        password = sys.stdin.readline().rstrip("\n")
    else:
        password = getpass.getpass("New admin password: ")
        if password != getpass.getpass("Again: "):
            sys.exit("trumanbox: the two passwords differ")
    try:
        secrets.set_admin_password(password)
    except ValueError as exc:
        sys.exit(f"trumanbox: {exc}")
    print("admin password changed; everyone is signed out of the panel")


def _print_info(info: dict, as_json: bool) -> None:
    if as_json:
        print(json.dumps(info, indent=2))
        return
    if info.get("admin_password"):
        print(f"admin password   {info['admin_password']}   (generated; shown only this once)")
    print(f"panel            {info['panel_url']}")
    print(f"agent token      {info['agent_token']}")
    print(f"MCP (every box)  {info['mcp_url']}")
    print(f"  Claude Code    {info['commands']['claude']}")
    if not info["boxes"]:
        print("no boxes yet (trumanbox add <name>)")
    for box in info["boxes"]:
        rdp = box["rdp"]
        state = "" if "up" not in box else "  (ready: its browser starts on first use)" if box["up"] \
            else "  (still starting)"
        print(f"box {box['name']}{state}")
        print(f"  viewer   {box['viewer_url']}")
        print(f"  RDP      {rdp['address']}  user {rdp['username']}  password {rdp['password']}")
    print("Claude Code plugin:")
    for line in info["commands"]["plugin"].splitlines():
        print(f"  {line}")


def cmd_connect_info(args) -> None:
    if not secrets.setup_done():
        sys.exit("trumanbox: setup has not been done yet (trumanbox setup --generate, or open the panel)")
    _print_info(api.connect_info(config.load()), args.json)


def cmd_setup(args) -> None:
    """First-run setup without the browser wizard: the admin password and the first boxes."""
    if secrets.setup_done():
        sys.exit("trumanbox: setup was already done (trumanbox connect-info prints how to connect; "
                 "trumanbox passwd changes the admin password)")
    generated = None
    if args.generate:
        password = generated = _random.token_urlsafe(18)
    else:
        try:
            source = sys.stdin if args.admin_password_file == "-" else open(args.admin_password_file)
            with source:
                password = source.readline().rstrip("\r\n")
        except OSError as exc:
            sys.exit(f"trumanbox: cannot read the admin password: {exc}")
    _call("POST", "/api/setup", {"admin_password": password, "generated": bool(generated),
                                 "boxes": _box_specs(args.boxes, args.lang)})

    up: dict[str, bool] = {}
    deadline = time.monotonic() + max(0, args.wait)
    while True:  # the daemon starts the boxes one by one; an agent's next step is to use them
        state = _call("GET", "/api/state")
        # Ready: its screen is up and its browser answers, or waits asleep for the first use.
        up = {box["name"]: bool(box["status"]["display"] and (box["status"]["browser"] or box["status"]["asleep"]))
              for box in state["boxes"]}
        if all(up.values()) or time.monotonic() >= deadline:
            break
        time.sleep(1)
    info = api.connect_info(config.load())
    for box in info["boxes"]:
        box["up"] = up.get(box["name"], False)
    if generated:
        info = {"admin_password": generated, **info}
    _print_info(info, args.json)


def _secret_sites(parser) -> None:
    where = parser.add_mutually_exclusive_group(required=True)
    where.add_argument("--site", action="append", metavar="ORIGIN",
                       help="only fill it on this site, e.g. https://app.example.com (repeat for more; "
                            "https://*.example.com takes subdomains)")
    where.add_argument("--any-site", action="store_true",
                       help="fill it on any https page (a page that steers the agent could have it typed into "
                            "its own form: prefer --site)")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="trumanbox", description="Manage TrumanBox boxes.")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("status", help="what is running")
    p.add_argument("--json", action="store_true")
    p.set_defaults(run=cmd_status)

    p = sub.add_parser("add", help="create a box and start it")
    p.add_argument("name")
    p.add_argument("purpose", nargs="?", default="")
    p.add_argument("--lang", choices=sorted(DEFAULT_PURPOSES), default="en",
                   help="language of the default purpose of work, personal and qa (default en)")
    p.set_defaults(run=cmd_add)

    p = sub.add_parser("rm", help="remove a box (keeps its profile unless --purge)")
    p.add_argument("name")
    p.add_argument("--purge", action="store_true", help="also delete the profile, downloads and output")
    p.set_defaults(run=cmd_rm)

    p = sub.add_parser("memory", help="show or change what a box remembers: notes, sites, sign-ins")
    p.add_argument("name")
    p.add_argument("--notes", help="replace the notes with this text (\"\" empties them)")
    p.add_argument("--notes-file", metavar="FILE", help="replace the notes with the file's text (- reads stdin)")
    p.add_argument("--sites", help="replace the sites: domains separated by commas or spaces (\"\" empties them)")
    p.add_argument("--site-note", nargs=2, action="append", metavar=("SITE", "TEXT"),
                   help="set the note agents get when they open SITE (\"\" removes it); repeatable")
    p.add_argument("--json", action="store_true")
    p.set_defaults(run=cmd_memory)

    p = sub.add_parser("reset", help="wipe a box (logins, cookies, downloads) and start it again as new, "
                                     "with the same name, settings, password and ports")
    p.add_argument("name")
    p.set_defaults(run=cmd_reset)

    for action, verb, text in (("up", "start", "start boxes (all when none is named)"),
                               ("down", "stop", "stop boxes (all when none is named)"),
                               ("revive", "revive", "restart whatever is down in a box"),
                               ("sleep", "sleep", "stop a box's browser until its next use (frees memory)")):
        p = sub.add_parser(action, help=text)
        p.add_argument("boxes", nargs="+" if action in ("revive", "sleep") else "*", metavar="box")
        p.set_defaults(run=lambda a, verb=verb: _lifecycle(verb, a.boxes))

    p = sub.add_parser("setup", help="first-run setup without the browser: admin password and first boxes")
    how = p.add_mutually_exclusive_group(required=True)
    how.add_argument("--admin-password-file", metavar="FILE",
                     help="read the admin password from the first line of FILE (- for standard input)")
    how.add_argument("--generate", action="store_true", help="make up an admin password and print it once")
    p.add_argument("--boxes", default="work", metavar="NAMES",
                   help='boxes to create, comma separated, each "name" or "name=what it is for" '
                        '(default: work; "" for none)')
    p.add_argument("--lang", choices=sorted(DEFAULT_PURPOSES), default="en",
                   help="language of the default purposes of work, personal and qa: the one the person "
                        "writes in (default en)")
    p.add_argument("--wait", type=int, default=90, metavar="SECONDS",
                   help="how long to wait for the boxes to come up (default 90; 0 does not wait)")
    p.add_argument("--json", action="store_true", help="print one JSON document")
    p.set_defaults(run=cmd_setup)

    p = sub.add_parser("connect-info", help="how to reach every box: addresses, passwords, token, commands")
    p.add_argument("--json", action="store_true", help="print one JSON document")
    p.set_defaults(run=cmd_connect_info)

    p = sub.add_parser("token", help="print the agent token; add, list and revoke box tokens")
    p.add_argument("--rotate", action="store_true",
                   help="replace the installation's token; connected agents must be updated")
    p.set_defaults(run=cmd_token)
    tokens = p.add_subparsers(dest="token_command", metavar="{add,list,revoke}")
    t = tokens.add_parser("add", help="make a token that reaches only these boxes (shown once)")
    t.add_argument("boxes", nargs="+", metavar="box")
    t.add_argument("--label", default="", help="a note for you: which agent holds it")
    t.add_argument("--json", action="store_true", help="print one JSON document")
    t = tokens.add_parser("list", help="the box tokens: id, boxes, label (never the token)")
    t.add_argument("--json", action="store_true", help="print one JSON document")
    t = tokens.add_parser("revoke", help="delete a box token")
    t.add_argument("id")

    p = sub.add_parser("secret", help="store values agents fill in by name without seeing them (box secrets)")
    p.set_defaults(run=cmd_secret)
    vaults = p.add_subparsers(dest="secret_command",
                              metavar="{set,link,list,rm,passphrase,unlock,lock,status}", required=True)
    t = vaults.add_parser("set", help="store or replace a secret; the value is read from standard input or "
                                      "typed without echo, never taken from the command line")
    t.add_argument("box")
    t.add_argument("secret", metavar="name", help="lowercase letters, digits, dots, dashes, underscores")
    _secret_sites(t)
    t.add_argument("--stdin", action="store_true", help="read the value from standard input even on a terminal")
    t = vaults.add_parser("link", help="experimental: fill a secret from your own vault (1Password, Bitwarden, "
                                       "pass...) by running a command that prints it; no value is stored")
    t.add_argument("box")
    t.add_argument("secret", metavar="name", help="lowercase letters, digits, dots, dashes, underscores")
    _secret_sites(t)
    t.add_argument("--from", dest="from_", required=True, metavar="COMMAND",
                   help='the command, e.g. "pass show web/shop" (split like a shell would, but run without one)')
    t.add_argument("--shell", action="store_true", help="run COMMAND with /bin/sh -c (pipes, variables)")
    t.add_argument("--env-file", metavar="FILE", help="KEY=value file with the command's credentials, readable "
                                                       "only by TrumanBox's user (default: TRUMANBOX_VAULT_ENV_FILE, "
                                                       "or /data/vault/env)")
    t.add_argument("--json-field", metavar="FIELD", help="the command prints JSON: take this field (dotted path)")
    t.add_argument("--no-check", action="store_true", help="do not run the command once now to check it works")
    t = vaults.add_parser("list", help="names and sites of the secrets (never the values)")
    t.add_argument("box", nargs="?")
    t.add_argument("--json", action="store_true")
    t = vaults.add_parser("rm", help="delete a secret")
    t.add_argument("box")
    t.add_argument("secret", metavar="name")
    t = vaults.add_parser("passphrase", help="protect the box secrets with a passphrase of their own (not the "
                                             "panel's password): locked after every restart until unlocked")
    phrases = t.add_subparsers(dest="passphrase_command", metavar="{set,remove}", required=True)
    for verb, text in (("set", "set it, or change it (asks for the current one)"),
                       ("remove", "go back to a key file that opens the secrets on its own")):
        q = phrases.add_parser(verb, help=text)
        q.add_argument("--stdin", action="store_true",
                       help="read the passphrase(s) from standard input, one per line (current first)")
    t = vaults.add_parser("unlock", help="unlock the box secrets in the running daemon (with a passphrase)")
    t.add_argument("--auto-lock", type=int, metavar="MINUTES",
                   help="lock again after this many minutes without a fill or a change (0: never)")
    t.add_argument("--stdin", action="store_true", help="read the passphrase from standard input")
    t = vaults.add_parser("lock", help="lock the box secrets now (with a passphrase)")
    t = vaults.add_parser("status", help="whether the box secrets have a passphrase and are locked")
    t.add_argument("--json", action="store_true")

    p = sub.add_parser("passwd", help="set the admin password of the panel")
    p.add_argument("--stdin", action="store_true", help="read the password from standard input")
    p.set_defaults(run=cmd_passwd)

    args = parser.parse_args(argv)
    args.run(args)


if __name__ == "__main__":
    main()
