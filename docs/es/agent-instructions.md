# Instrucciones para tu agente

Versión corta: **no necesitas escribir ninguna.**

- **TrumanBox le dice al agente cómo usarlo.** Cuando un cliente MCP se conecta, el servidor `trumanbox` le envía
  sus propias instrucciones: cómo elegir una box, cómo se comparten las ventanas y la pantalla, cuándo llamar a
  una persona, qué hacer si algo se cae y que cada box tiene su propia regla de autonomía. Funciona con cualquier cliente, sin configurar nada.
- **Claude Code con el plugin recibe más.** El plugin trae una skill, `browser-boxes`, que Claude lee por su
  cuenta antes de trabajar en una box.

Así que un agente recién conectado ya conoce las reglas de la casa. Esta página es para quienes igual quieren
dejarlas fijas en un proyecto, casi siempre para decir **qué box es para qué**.

## Opcional: un bloque para `AGENTS.md` o `CLAUDE.md`

Pega esto en el `AGENTS.md` de tu proyecto (lo leen Codex CLI, Gemini CLI, Cursor y otros) o en `CLAUDE.md`
(Claude Code), y edita la tabla para que liste tus boxes. El bloque va en inglés porque lo lee el agente; el
resto dice lo mismo que el servidor ya dice.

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

## Qué cambiar y qué dejar

- **La tabla** es la parte útil: una fila por box, con la cuenta o el trabajo para el que sirve. Los agentes
  también leen el propósito de cada box con `boxes_list` y `box_info`, así que mantén los dos alineados (el propósito se
  define en el panel, en **Ajustes** de la box).
- **La línea de autonomía** describe el ajuste; no lo cambia. El ajuste vive en el panel, por box, y el agente
  lo lee con `boxes_list` o `box_info`. Es una instrucción que el agente sigue, no un candado que TrumanBox imponga.
- **No pongas contraseñas ni el token de agente aquí.** Las contraseñas se escriben a mano dentro de la box,
  desde el visor, o se guardan en los secretos de la box en el panel ([Secretos de la box](secrets.md)), que los
  agentes completan por nombre. El token va en la configuración del cliente MCP ([Conecta tu agente](connect-your-agent.md)).

## De dónde salen las instrucciones incluidas

| Qué | Quién lo recibe | Fuente |
|---|---|---|
| Instrucciones del servidor | Todo cliente MCP, al conectarse | `trumanbox/mcp/tools.py` |
| `boxes_list`, `box_info` | Cualquier agente que las llame: propósito, regla de autonomía, estado, enlace del visor, quién más está en la box (`box_info` agrega las rutas) | el mismo archivo |
| Skill `browser-boxes` | Claude Code con el plugin | `plugin/skills/browser-boxes/SKILL.md` |

Si tu agente hace algo que estas reglas debieron evitar, vale un
[issue](https://github.com/NicolasCarrasco/trumanbox/issues): el arreglo va en el texto incluido, para que le
llegue a todos.
