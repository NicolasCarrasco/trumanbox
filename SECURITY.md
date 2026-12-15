# Security policy

TrumanBox holds browser profiles that are signed in to real accounts. Security reports are taken seriously and
handled first.

This page is for reporting vulnerabilities. For how to use TrumanBox safely (what an agent can and cannot do,
which accounts to put in which box, prompt injection), see [docs/security.md](docs/security.md).

## Reporting a vulnerability

**Please do not open a public issue.** Report privately through GitHub Security Advisories:

<https://github.com/NicolasCarrasco/trumanbox/security/advisories/new>

Include what you can of:

- the version (`docker exec trumanbox trumanbox status`, first line) and how TrumanBox is deployed;
- what an attacker needs to start from (network position, a token, a malicious page open in a box…);
- steps to reproduce, or a proof of concept;
- what they gain.

TrumanBox is maintained by one person. You can expect an acknowledgement within a few days, an honest assessment,
and credit in the advisory and the changelog unless you prefer otherwise. Please give a reasonable time for a
fix before publishing details.

## Supported versions

TrumanBox is pre-1.0. Security fixes go into the latest release and the `main` branch only.

| Version | Supported |
|---|---|
| Latest release | Yes |
| `main` | Yes |
| Anything older | No |

## Threat model, in short

What TrumanBox protects, and how. The full contract is in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

**What is at stake.** A box's profile directory contains session cookies. Whoever can read it, or drive the
box's browser, acts as the accounts signed in there, without a password or second factor.

**Trust boundaries.**

| Boundary | Protection |
|---|---|
| Network → TrumanBox | Published ports bind to `127.0.0.1` by default. Remote access is meant to go through a private network, an SSH tunnel or a TLS reverse proxy |
| Panel and viewer | One admin password (hashed at rest), a server-side session cookie (`HttpOnly`, `SameSite=Strict`), login rate limiting |
| Agents → MCP and API | A bearer token on every request. There is no anonymous mode |
| Web pages → TrumanBox (CSRF, DNS rebinding) | `Origin` is validated on state-changing routes, the viewer websocket and MCP; first-run setup only answers to known host names |
| Box ↔ box | Each box runs as its own Linux user; its profile is private to that user (`0700`), and its screen requires that box's X authority and password |
| Session ↔ session in one box | A DevTools filter gives each MCP session only its own tabs. This is isolation against accidents, not a security boundary: all sessions of a box share one identity by design |
| RDP | Per-box password, forwarded to the box's VNC screen. Chromium's DevTools port and the VNC port are never published outside the container |

**Known limits, stated plainly.**

- The RDP password is 8 random characters, the limit of VNC authentication. Do not expose RDP to untrusted
  networks.
- Chromium runs with `--password-store=basic`: cookies are not encrypted at rest beyond file permissions. Use
  disk encryption.
- Under Docker's default seccomp profile Chromium runs with `--no-sandbox`. A renderer exploit in a hostile page
  is then contained by the box's unprivileged Linux user and the container, not by Chromium's sandbox. A seccomp
  profile that allows user namespaces turns the sandbox on.
- The main agent token reaches every box: anyone holding it can drive all of them. Box tokens
  (`trumanbox token add <box>`) limit an agent to some boxes; the limit is enforced by the daemon on every MCP
  and API request, and only a SHA-256 of each box token is stored.
- Secrets (`secrets.json`) and profiles live in the data volume. Root on the host, and anyone with access to
  the Docker socket, can read them.
- An agent connected to a box can do whatever that box's accounts can do, including being steered by content
  it reads (prompt injection). Keep sensitive accounts in boxes that only trusted tasks use.

**In scope for reports:** authentication or origin-check bypass, one box reading another's data, one MCP
session reaching another session's tabs in a way the filter should prevent, escaping a box's Linux user,
secrets in logs or API responses, weaknesses in password or token handling, anything that makes the default
installation reachable from outside the machine.

**Out of scope:** installations whose ports were deliberately published to the internet; what an agent does
with accounts it was given; vulnerabilities in Chromium, Docker or other upstream projects themselves (report
those upstream; tell us if TrumanBox needs to pin or patch).
