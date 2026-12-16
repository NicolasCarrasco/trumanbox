<p align="center">
  <img src="site/assets/readme-header.png" alt="TrumanBox: un robot grande se asoma a una caja donde un robot chico trabaja en su propio computador" width="560">
</p>

<h1 align="center">TrumanBox</h1>

[![Indexed on TensorBlock MCP Index](https://mcp-index.tensorblock.co/v1/servers/github-nicolascarrasco-trumanbox-ae7be923/badge.svg)](https://www.tensorblock.co/mcp/servers/github-nicolascarrasco-trumanbox-ae7be923)

<p align="center"><strong>Tu agente de IA, con su propio computador.</strong><br>
Muchos escritorios aislados y con sesión iniciada en una sola máquina, un endpoint MCP para agentes compatibles con MCP,<br>
y tú puedes mirar, aprobar un pedido o tomar el control. De código abierto.</p>

<p align="center">
  <a href="LICENSE"><img alt="Licencia: Apache-2.0" src="https://img.shields.io/badge/license-Apache--2.0-blue"></a>
  <a href="#inicio-rápido"><img alt="Corre con Docker" src="https://img.shields.io/badge/runs%20with-Docker-2496ED?logo=docker&logoColor=white"></a>
  <a href="docs/es/connect-your-agent.md"><img alt="Habla MCP por HTTP" src="https://img.shields.io/badge/speaks-MCP%20over%20HTTP-6f42c1"></a>
  <img alt="Funciona con Chromium" src="https://img.shields.io/badge/runs%20on-Chromium-4285F4">
  <a href="https://glama.ai/mcp/servers/NicolasCarrasco/trumanbox"><img alt="TrumanBox MCP server on Glama" src="https://glama.ai/mcp/servers/NicolasCarrasco/trumanbox/badges/score.svg"></a>
</p>

<p align="center"><sub>por <a href="https://nicocarrasco.dev">Nicolás Carrasco</a> · Santiago, Chile</sub></p>

<p align="center"><em>Primeras versiones: lo uso a diario y todavía tiene bordes por pulir. Issues y aportes, muy bienvenidos.</em></p>

<p align="center">
  <a href="README.md">English</a> ·
  <a href="docs/es/quickstart.md">Inicio rápido</a> ·
  <a href="docs/es/README.md">Documentación</a> ·
  <a href="docs/es/use-cases.md">Casos de uso</a> ·
  <a href="docs/ARCHITECTURE.md">Arquitectura</a> ·
  <a href="https://nicocarrasco.dev/trumanbox/">Sitio web</a>
</p>

<p align="center"><a href="https://nicocarrasco.dev/trumanbox/demo/"><img src="site/assets/og.png" alt="TrumanBox: dale a cada agente de IA su propio computador" width="820"></a></p>
<p align="center"><sub><a href="https://nicocarrasco.dev/trumanbox/demo/?lang=es">Mira el recorrido animado de 40 segundos</a> · <a href="https://nicocarrasco.dev/trumanbox/demo/">in English</a></sub></p>

Una **box** es un computador pequeño y real en tu propia máquina: una pantalla, teclado y mouse de verdad, un
Chromium de verdad, sesiones guardadas y una carpeta de descargas. Los agentes lo manejan por
[MCP](https://modelcontextprotocol.io). Tú miras esa misma pantalla, o la tomas, desde un visor web o desde un
cliente de escritorio remoto común.

Piénsalo como un hipervisor, pero de navegadores para agentes: una capa que corre muchas boxes lado a lado,
mantiene separadas las sesiones de cada una, duerme las que no se usan y las despierta cuando se necesitan. Es
una analogía, no son máquinas virtuales: cada box es un usuario Linux con su propia pantalla y su Chromium,
dentro de un solo contenedor.

TrumanBox no trae un agente propio. Se suma al que ya usas, como Claude Code o Codex.

## Hecho para tus cuentas de verdad

- **Las claves no pasan por el chat.** Cada box guarda las suyas, amarradas a su sitio. El agente pide una por
  su nombre, la box la escribe y el agente nunca la ve.
- **Tu propia conexión.** Corre en tu máquina o tu servidor, y las boxes salen por la red de esa máquina, no
  por la de un servicio de navegadores en la nube.
- **Escribe los códigos de verificación desde tu teléfono.** Te llega un enlace a la pantalla de la box:
  escribes el código, tocas Listo y el agente sigue. El código nunca pasa por el chat.
- **Tareas delicadas, con tu sí.** En modo `ask`, el agente tiene la instrucción de esperar tu sí antes de
  pagar, enviar o borrar. Es una instrucción al agente, no un candado.

## Nuevo en 0.3.0

- **Claves por box:** guardadas en la box, amarradas a su sitio, el agente las usa por nombre y nunca las ve.
- **Enlace de traspaso:** abre la pantalla de la box en tu teléfono, con el pedido arriba y un botón Listo.
- **Tokens por box:** cada agente con un token que llega solo a sus boxes.
- **WebGL con la GPU del equipo** (Linux; por software en lo demás): los sitios que exigen WebGL, algunos bancos entre ellos, ahora cargan.
- **Un perfil de Chrome por box:** sus propios marcadores y una identidad por box.
- **Cerca de 92 % menos tokens** en nuestra prueba de 27 llamadas ([cifras](docs/es/boxes.md#uso-de-tokens)), y `?tools=browser|screen` para cargar solo las herramientas que usas.
- **Las ventanas quedan abiertas** mientras terminas un paso que el agente te pasó.

Todo está en el [CHANGELOG](CHANGELOG.md) y en las [notas de la versión](https://github.com/NicolasCarrasco/trumanbox/releases/tag/v0.3.0).
Casi todo salió de quienes lo probaron y escribieron, y de usarlo a diario. Sigan escribiendo: los issues y
correos se leen.

## La idea

<p align="center"><img src="site/assets/truman-boxes.gif" alt="Un robot trabaja dentro de su propia caja, una persona mira desde afuera y alguien se asoma desde una caja aún más grande" width="560"></p>

Cada agente vive en su propia caja: su pantalla, sus sesiones, su mundo. Tú miras desde afuera y entras cuando
levanta la mano. Y quién sabe quién está mirando tu caja.

## Para quién es

TrumanBox es para agentes que trabajan todo el día, no para una tarea suelta. Si le pides a un agente que abra
una página una vez, el navegador que ya trae la app de escritorio de Claude o Codex alcanza.

Se gana su lugar cuando corres **varios agentes al mismo tiempo**, sobre cuentas que deben seguir con la sesión
iniciada y separadas entre sí, sin ceder tu propia pantalla.

Lo que tienes acá y un navegador incorporado no te da:

- **Cuentas separadas, lado a lado.** Trabajo, personal y cada cliente viven en boxes distintas. Un agente en
  una no llega a las otras.
- **Pestañas con dueño.** Varios agentes comparten una box sin ver ni cerrar las pestañas del otro.
- **Un escritorio completo, no una pestaña.** Mouse y teclado reales en una pantalla real, carpeta de
  descargas y escritorio remoto (RDP) para ti.
- **No vive en tu notebook.** Ponlo en un servidor y las boxes siguen encendidas, con la sesión iniciada,
  cuando cierras la tapa. Miras o entras desde cualquier navegador, incluido el teléfono.
- **Cualquier agente.** Las mismas boxes sirven para Claude Code, Codex y cualquier otro cliente MCP.

**Una mañana concreta.** Un agente descarga las facturas del mes pasado del portal de un proveedor, en la box
del trabajo. Otro revisa la cuenta de anuncios de un cliente, en la box de ese cliente. Un tercero responde
mensajes de clientes en la box de mensajes. Los tres corren a la vez, en una máquina que queda encendida. Tú
sigues trabajando en tu navegador, y cuando el portal del proveedor pide un código, abres el enlace en el
teléfono y lo escribes.

## Qué obtienes

- **Un computador real por agente.** Cada box tiene su pantalla, su perfil de navegador, su carpeta de descargas
  y su usuario de Linux. En un contenedor caben muchas boxes.
- **Sesiones que se quedan.** Inicias sesión en un sitio una vez dentro de la box, como en un notebook nuevo. La
  sesión queda guardada en tu disco y la semana siguiente sigue ahí.
- **Dos formas de manejarlo.** Control rápido a nivel de página con las herramientas de Playwright (`browser_*`),
  o mouse y teclado reales sobre la pantalla (`screen_*`) para lo que la estructura de la página no alcanza.
- **Varios agentes por box, sin pisarse.** Cada sesión de agente trabaja en sus propias ventanas y no puede ver
  ni tocar las pestañas de otra. Las ventanas emergentes son de quien las abrió.
- **Siempre encendido, liviano sin uso.** Las boxes se supervisan y se reviven solas. Una box que nadie usa
  hace 30 minutos se duerme (de cerca de 434 MB a cerca de 20 MB) y despierta en cerca de medio segundo al
  siguiente uso.
- **Tuyo, y privado.** Un contenedor en tu propio computador o servidor. Tus sesiones y archivos se quedan ahí:
  TrumanBox no envía nada hacia afuera (solo el panel le pregunta a GitHub, desde tu navegador y una vez al día,
  si hay una versión nueva; [se puede apagar](docs/es/updating.md#hay-una-versión-nueva)). Solo en localhost por
  defecto, sin cuenta en la nube, sin telemetría, y cada línea se puede leer.

## Una box por perfil

Una box es como un perfil de navegador que nunca se cierra. Si ya mantienes perfiles de navegador separados
(trabajo, personal, uno para un cliente), ya sabes cómo organizar tus boxes: la misma división, solo que cada
uno vive en su propio computador siempre encendido, que tus agentes pueden usar. No se importa nada; inicias
sesión una vez, dentro de la box.

Dicho de otro modo, una box es un perfil de Chromium persistente y con la sesión iniciada para Claude Code, Codex
o cualquier agente MCP: la misma idea que un perfil de Chrome aparte para tu agente, pero en una máquina siempre
encendida, aislado de tu navegador y compartible por varios agentes a la vez. No se puede importar un perfil de
Chrome existente.

- **Tu perfil de trabajo.** El correo de la empresa, el calendario, los documentos y las herramientas internas
  que no tienen API quedan con la sesión iniciada. Los agentes ordenan la bandeja de entrada, bajan las facturas
  del mes a la carpeta de descargas y llenan los reportes.
- **Tu mensajería y tu correo, siempre abiertos.** WhatsApp Web, tu correo y tus conversaciones quedan abiertos
  en una box, como en un segundo computador. Vinculas WhatsApp Web una vez con el código QR, igual que cualquier
  otro dispositivo, y un agente puede leer, redactar y responder: en *Pregunta primero* se le indica que espere
  tu sí antes de enviar; en *Total*, que envíe por su cuenta. WhatsApp ve la box como un dispositivo vinculado
  más, y se aplican sus condiciones.
- **Un perfil por cliente o por marca.** Cuentas de anuncios, el CMS de un cliente, paneles de redes sociales:
  cada identidad en su propia box, con varios agentes trabajando en la misma box a la vez, cada uno en sus
  ventanas.

También sirve para: una box `qa` limpia, sin sesiones, para probar un sitio de staging; portales
administrativos sin API; y varios agentes compartiendo una misma sesión iniciada.

**Lo que la API no puede, lo hace la box.** El agente saca los números por la API y después abre el panel en
una box para revisar lo que ve una persona, o para terminar el paso que solo existe en la interfaz web.

## Inicio rápido

Tres caminos; elige uno. Los dos primeros hacen lo mismo, porque el asistente ejecuta el mismo instalador.

**1. Pídeselo a tu asistente.** Pega esto en Claude Code (terminal o aplicación de escritorio) o en Codex CLI.
Cerca de un minuto después te muestra una dirección y una contraseña:

```text
Instala TrumanBox en este computador siguiendo paso a paso https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/docs/install-with-your-agent.md. Usa los valores por defecto y no me preguntes nada, salvo que algo falle.
```

**2. Una línea en la terminal.**

```bash
curl -fsSL https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/install.sh | sh      # macOS, Linux
```

```powershell
irm https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/install.ps1 | iex           # Windows
```

El instalador revisa Docker (y pregunta una vez antes de instalarlo), levanta el contenedor solo en este
computador, crea las boxes `work` y `personal`, conecta Claude Code y Codex CLI si están instalados, y muestra
la dirección del panel y la contraseña de administrador que generó (una sola vez: guárdala). Ejecútalo de
nuevo para actualizar; tus datos quedan. Opciones: `--yes`, `--port N`, `--remote tailscale`, `--bind <dirección>`, `--uninstall`. Léelo antes si quieres:
[`install.sh`](install.sh), [`install.ps1`](install.ps1). En un VPS: [Correrlo en un servidor](docs/es/cloud.md).

**3. Docker a mano.** La referencia, con el sandbox de Chromium encendido donde el equipo lo permita (el archivo de perfil lo deja correr; ver
[Seguridad](#seguridad-en-simple)):

```bash
curl -fsSLO https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/docker/seccomp.json
docker run -d --name trumanbox --restart unless-stopped --shm-size=1g --security-opt seccomp=seccomp.json -p 127.0.0.1:6900:6900 -p 127.0.0.1:3390-3399:3390-3399 -v trumanbox-data:/data ghcr.io/nicolascarrasco/trumanbox:latest
```

Opcional: `-e TZ=America/Santiago` (tu zona horaria; sin ella las boxes dicen UTC) y, en Linux con GPU,
`--device /dev/dri` (WebGL en la GPU en vez de por software). El instalador agrega los dos solo.

`docker exec trumanbox trumanbox status` debería decir `sandbox on` (un equipo que bloquea los espacios de
nombres de usuario lo deja apagado). Después abre <http://trumanbox.localhost:6900>: un asistente te pide una contraseña de administrador y tus
primeras boxes, y el panel muestra el comando que conecta tu agente.

**Con cualquiera de los tres**, quedan tres cosas:

1. Abre <http://trumanbox.localhost:6900> y entra. (`trumanbox.localhost` es este mismo computador: los
   navegadores resuelven solos cualquier nombre `*.localhost`, y `localhost:6900` a secas también funciona.)
2. Abre cada box una vez e inicia sesión a mano en sus sitios, igual que en un notebook nuevo. La box queda con
   la sesión iniciada.
3. Abre una sesión nueva del agente para que carguen las herramientas de TrumanBox y pídele algo: *"Lista mis
   boxes"*, o *"En la box work, abre mi bandeja de entrada y lista los asuntos sin leer de hoy."* ¿Necesitas
   otra box? Pídela: *"crea una box llamada compras para las cuentas de mi tienda"*. Sin servidor MCP nuevo ni
   reinicio.

Qué hace cada opción, el sandbox y los comandos del día a día: [docs/es/quickstart.md](docs/es/quickstart.md).

**Mantente al día.** Cuando sale una versión, el panel muestra un botón de versión nueva (tu navegador le pregunta a
GitHub como máximo una vez al día; sin telemetría; `"update_check": false` lo apaga). En GitHub, **Watch → Custom →
Releases** te avisa por correo de cada versión. Actualizar es ejecutar el instalador otra vez: se conservan las
boxes, las sesiones y los ajustes, y tu agente puede hacerlo ([docs/es/updating.md](docs/es/updating.md)).

## Funciona con

TrumanBox es un servidor MCP estándar por HTTP (Streamable HTTP) con un token: un solo servidor, `trumanbox`,
que llega a todas las boxes y le permite al agente listarlas, crearlas y administrarlas.

| Cliente | Cómo |
|---|---|
| **Claude Code**, en la terminal y en la aplicación de escritorio | El instalador lo conecta. Probado de punta a punta. Un plugin opcional agrega un panel lateral |
| **Codex CLI** | El instalador lo conecta (`~/.codex/config.toml`). Probado de punta a punta |
| Cualquier otro cliente MCP | El JSON genérico: [docs/es/connect-your-agent.md](docs/es/connect-your-agent.md#cualquier-otro-cliente). El proyecto todavía no lo prueba |
| ChatGPT | Necesita una dirección pública: llega con un túnel administrado (ver la [hoja de ruta](#hoja-de-ruta)) |

El panel los muestra en **Conecta tu agente**, con tu token ya puesto. Aquí `tb_...` representa el token de
agente (también lo imprime `docker exec trumanbox trumanbox token`). El servidor se llama `trumanbox`, así que
las herramientas se leen `mcp__trumanbox__browser_navigate`.

<details open>
<summary><strong>Claude Code</strong></summary>

```bash
claude mcp add --transport http -s user trumanbox http://localhost:6900/mcp --header "Authorization: Bearer tb_..."
```

`-s user` deja TrumanBox disponible en todos tus proyectos.

Las corridas no interactivas (`claude -p`) no pueden pedir permiso, así que autoriza sus herramientas:
`--allowedTools "mcp__trumanbox"`.

Plugin opcional, para tener un panel lateral con todas las boxes junto a la conversación
([plugin/README.md](plugin/README.md)):

```bash
claude plugin marketplace add NicolasCarrasco/trumanbox
claude plugin install trumanbox@trumanbox
```
</details>

<details open>
<summary><strong>Codex CLI</strong></summary>

`~/.codex/config.toml`:

```toml
[mcp_servers.trumanbox]
url = "http://localhost:6900/mcp"
bearer_token_env_var = "TRUMANBOX_TOKEN"
```

El token queda fuera del archivo. Déjalo en la terminal desde la que abres Codex, o en el perfil de tu shell:

```bash
export TRUMANBOX_TOKEN=tb_...
```

Codex pregunta antes de cada llamada a una herramienta. `codex exec` no puede preguntar, así que para corridas
sin supervisión agrega `default_tools_approval_mode = "approve"` a la misma tabla.
</details>

<details>
<summary><strong>Cualquier otro cliente (JSON)</strong></summary>

```json
{"mcpServers": {"trumanbox": {"type": "http", "url": "http://localhost:6900/mcp", "headers": {"Authorization": "Bearer tb_..."}}}}
```
</details>

No tienes que enseñarle a tu agente a usar una box: el servidor le envía sus propias instrucciones al cliente que
se conecte. Si igual quieres dejar las reglas de la casa en un proyecto (qué box es para qué), hay un bloque
listo para pegar en `AGENTS.md` o `CLAUDE.md` en [docs/es/agent-instructions.md](docs/es/agent-instructions.md).

## Tres puertas a una misma pantalla

Cada box tiene una sola pantalla. Agentes y personas llegan a esa misma pantalla, cada uno por su puerta.

| Puerta | Para | Dirección | Se entra con |
|---|---|---|---|
| **MCP** | Agentes | `http://localhost:6900/mcp` (cada herramienta lleva un `box`) | El token de agente |
| **Visor web** | Personas | `http://localhost:6900/viewer/<box>` | La contraseña de administrador del panel |
| **RDP** | Personas | `localhost:3390` la primera box, `3391` la segunda… | Usuario: el nombre de la box. Contraseña: la propia de la box |

Nada se reinicia cuando entras. Ves las ventanas del agente tal como están. Al entrar por el visor web o por
RDP la pantalla es tuya mientras te quedes; mientras tanto cada sesión de agente sigue trabajando en sus
ventanas con las herramientas `browser_*`, que van por DevTools y no necesitan la pantalla. Cuando sale la
última persona, la pantalla vuelve a los agentes.

**RDP en 20 segundos.** La dirección y la contraseña de cada box están en el panel, en **Conectar**.

- **Windows:** presiona <kbd>Win</kbd>+<kbd>R</kbd>, ejecuta `mstsc /v:localhost:3390` y escribe el nombre de
  la box y su contraseña.
- **macOS:** instala **Windows App**, la aplicación gratuita de Microsoft, elige **Add PC**, pon
  `localhost:3390` como nombre del PC y conéctate con el nombre de la box y su contraseña.
- **Linux:** Remmina, o `xfreerdp /v:localhost:3390 /u:work /p:<contraseña> /cert:tofu`.

La primera conexión te pide aceptar un certificado: es autofirmado y se genera en tu máquina la primera vez que
arranca TrumanBox. El RDP está probado con FreeRDP en Linux; los pasos de `mstsc` y de Windows App son los
habituales de esos clientes, y las guías probadas para ellos llegan próximamente. Más en
[docs/es/rdp.md](docs/es/rdp.md).

## Qué pueden hacer los agentes

El servidor `trumanbox` le da al agente todas las herramientas de
[Playwright MCP](https://github.com/microsoft/playwright-mcp) en cada box, filtradas para que cada sesión vea
solo sus pestañas, más las propias. Cada herramienta de box lleva un argumento `box`.

**52 herramientas en total**: 31 `browser_*` (Playwright), 5 `screen_*` y 16 para encontrar, administrar y usar
boxes (`boxes_list`, `box_*`). Sus definiciones ocupan unos 13.000 tokens de contexto: unos 7.800 las
`browser_*`, 1.200 las `screen_*` y 4.000 las de box. Para cargar menos, agrega `?tools=browser` o
`?tools=screen` a la dirección del servidor (`http://localhost:6900/mcp?tools=browser`); las de box vienen
siempre. Para que Claude Code use solo las de página sin preguntar: `--allowedTools "mcp__trumanbox__browser_*"`.
Más en [docs/es/connect-your-agent.md](docs/es/connect-your-agent.md#cargar-menos-herramientas).

| Herramientas | Qué hacen |
|---|---|
| `browser_navigate`, `browser_snapshot`, `browser_click`, `browser_type`, `browser_fill_form`, `browser_tabs`, `browser_take_screenshot`, `browser_file_upload`, `browser_pdf_save`, … | Control a nivel de página con Playwright: leer la estructura de la página, hacer clic y escribir por referencia, manejar pestañas, diálogos, subidas de archivos, consola y red |
| `screen_capture`, `screen_click`, `screen_type`, `screen_key`, `screen_scroll` | Mouse y teclado reales sobre la pantalla de la box. Llegan a los diálogos del navegador, selectores de archivos y canvas, y siguen funcionando cuando la conexión de DevTools se cae. Dos agentes en una misma box se turnan solos |
| `boxes_list` | Todas las boxes: nombre, propósito, autonomía, estado (activa, dormida, detenida), memoria, quién la usa, enlace del visor y dirección RDP. Nunca despierta una box |
| `box_create`, `box_update`, `box_sleep`, `box_wake` | Crear una box y usarla en la misma sesión, cambiar su propósito, sus sitios o sus ajustes, detener o iniciar su navegador. No hay herramienta para borrar una box ni para leer una contraseña: eso queda en el panel |
| `box_info` | Nombre, propósito y ajuste de autonomía de la box, los [ajustes](docs/es/settings.md) que los agentes pueden leer, dónde quedan las descargas y los archivos generados, el enlace del visor, la dirección RDP y quién más la está usando |
| `box_secrets`, `box_fill_secret` | [Secretos de la box](docs/es/secrets.md): los nombres de los datos que guardaste para una box, y completar uno en un campo por nombre. El agente nunca ve el valor: cada resultado de herramienta se limpia de él, y tu visor muestra cada uso como acción delicada |
| `box_request_secret` | Pedirte un secreto que la box no tiene: devuelve un enlace al formulario del panel, ya lleno, donde escribes el valor. Las contraseñas nunca pasan por el chat |
| `box_view` | Traspaso a una persona: trae la ventana del agente al frente, retiene la pantalla y devuelve el enlace del visor y la dirección RDP. Con `ask` (`approve`, `code`, `takeover`) devuelve además una página pensada para tu teléfono |
| `box_handoff_status` | Leer tu respuesta a un pedido de `box_view`: pendiente, aprobado, rechazado, listo o vencido. Nunca un código |
| `box_focus`, `box_exclusive` | Tomar o devolver la pantalla; en casos raros, reservar la box para una sola sesión |
| `box_revive` | Revisa la pantalla y el navegador y reinicia solo lo que está caído, sin tocar el perfil |
| `box_release` | Cierra las ventanas de la sesión cuando termina el trabajo, en una box o en todas |

Después de una caída solo se reintentan las llamadas de lectura o las que se pueden repetir sin riesgo. Un clic
nunca se repite a ciegas.

## Cómo funciona

Un contenedor. Adentro, cada box es un usuario de Linux con una pantalla.

```
            tú                                      tus agentes
 pestaña del    cliente RDP                    cualquier cliente MCP
  navegador         │                                  │
        │           │                                  │
  :6900 /viewer   :3390, :3391…                  :6900 /mcp      
────────┼───────────┼──────────────────────────────────┼──────────  solo 127.0.0.1
        │           │                                  │
        │         xrdp                  un Playwright MCP por sesión
        │           │                                  │
        │           │                      filtro de DevTools: cada sesión
        │           │                      ve solo sus pestañas
        ▼           ▼                                  ▼
   ┌────────── box "work" (su propio usuario de Linux) ──────────┐
   │   pantalla (Xvnc)  ◄────────  Chromium + perfil guardado    │
   └─────────────────────────────────────────────────────────────┘
   box "qa", box "ads" …                      todo en el volumen /data
```

Sin magia y sin nada propietario: Chromium, una pantalla virtual, el servidor Playwright MCP detrás de un filtro,
y xrdp. Un servicio pequeño en Python sirve el panel, el visor y MCP en un solo puerto y mantiene vivas las boxes.
El contrato completo está en [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) y el detalle de MCP en
[docs/MCP.md](docs/MCP.md) (ambos en inglés).

## Requisitos

| | |
|---|---|
| **Memoria** | Regla práctica: 2 GB para la primera box y 1 GB más por cada box adicional |
| **CPU** | 2 vCPU alcanzan para tres o cuatro boxes |
| **Docker** | Cualquier Docker Engine reciente. Los comandos de arriba ya traen `--shm-size=1g` |
| **Boxes** | Hasta 10 por contenedor |

Medido en el sistema del que nació TrumanBox: una box sin uso ocupa entre 110 y 360 MB de memoria; una con varias
sesiones y pestañas pesadas, entre 1 y 2 GB. Una box dormida conserva solo su pantalla: en una medición, una box
con tres pestañas pasó de cerca de 434 MB despierta a cerca de 20 MB dormida, y despertó en cerca de medio
segundo.

### Dónde corre

**Probado en Linux (amd64) y en Windows 11 con Docker Desktop.** macOS y arm64: publicados, todavía sin probar.

| Dónde | Cómo | Estado |
|---|---|---|
| Linux amd64 (notebook, servidor, VPS) | Docker Engine | Probado. RDP probado con FreeRDP |
| macOS | Docker Desktop; RDP con Windows App | Todavía sin probar. La imagen corre en Apple Silicon (arm64, fila de abajo) y el instalador soporta macOS: cuéntanos cómo te fue |
| Windows 11 | Docker Desktop con WSL2 | Probado: instalación, panel, visor y agentes. RDP con `mstsc`: próximamente |
| Linux arm64, Apple Silicon | Docker Engine o Docker Desktop | Imagen arm64 publicada desde la 0.2.0; todavía sin probar en una máquina real: cuéntanos cómo te fue |
| Desde otro dispositivo | Tailscale (`--remote tailscale`), tu LAN o WireGuard (`--bind`), un túnel SSH, o un túnel HTTPS con control de identidad, solo para el panel | [docs/es/remote-access.md](docs/es/remote-access.md) |
| Un VPS | Docker, Tailscale y el instalador, paso a paso | [docs/es/cloud.md](docs/es/cloud.md) |

Si pruebas una de las filas sin probar, cuéntanos cómo te fue: ese reporte vale mucho
ahora.

## Seguridad, en simple

- **Las cookies son credenciales.** La carpeta de perfil de una box es tan sensible como todas las contraseñas de
  las cuentas que tienen sesión ahí. Quien la copia queda con la sesión iniciada, sin contraseña ni segundo factor.
- **Solo localhost por defecto.** Todos los puertos publicados escuchan en `127.0.0.1`. Desde otra máquina, usa
  Tailscale, un túnel SSH o un proxy inverso con TLS. No publiques los puertos en internet.
  Ver [docs/es/remote-access.md](docs/es/remote-access.md).
- **El token es obligatorio.** Los agentes se identifican con un token; el panel y el visor, con la contraseña
  de administrador. No hay modo anónimo.
- **Una identidad por box.** Todas las sesiones de una box actúan como la misma persona. Identidades distintas van
  en boxes distintas; cada box corre con su propio usuario de Linux y no puede leer el perfil de otra.
- **Un agente en una box puede hacer todo lo que esa cuenta puede hacer.** Cada box tiene un ajuste de
  autonomía: *pregunta primero* (por defecto) le indica al agente que te consulte antes de enviar, pagar,
  publicar o borrar; *total* le indica que siga adelante y te cuente lo que hizo. Es una instrucción que el
  agente lee, no un candado que TrumanBox imponga. El control firme es en qué box inicias sesión con qué cuentas.
- **La contraseña de RDP tiene 8 caracteres.** Es el límite del protocolo VNC que hay debajo. Es aleatoria, y es
  una razón más para no dejar el RDP en redes públicas.
- **Las cookies no se cifran en disco.** Dentro del contenedor Chromium no tiene llavero del sistema, así que al
  perfil lo protegen solo los permisos de archivo. Usa un disco cifrado en notebooks y VPS.
- **El sandbox de Chromium depende de cómo levantes el contenedor.** Con un `docker run` sin `--security-opt`, el perfil
  seccomp por defecto de Docker bloquea los espacios de nombres de usuario que el sandbox necesita, así que
  Chromium corre sin él, y TrumanBox oculta la barra de advertencia que Chromium mostraría. Lo que queda entre una
  página hostil y el perfil de una box es el proceso de renderizado de Chromium, el usuario de Linux sin
  privilegios de la box y el contenedor. Con el comando recomendado, o con Compose, el
  [`docker/seccomp.json`](docker/seccomp.json) incluido deja correr el sandbox: mantenlo siempre que una box tenga sesiones
  reales. `trumanbox status` dice cuál es el
  caso: `sandbox on` o `sandbox off`.
- **Sin camuflaje y sin solucionador de captchas.** El navegador es un Chromium sin modificar y TrumanBox no
  esconde la automatización. Cuando un captcha detiene al agente, una persona toma la pantalla.

Qué puede y qué no puede hacer un agente en una box, qué cuentas poner en cada una y la inyección de
instrucciones desde correos y páginas: [docs/es/security.md](docs/es/security.md).

¿Encontraste una vulnerabilidad? Repórtala en privado: [SECURITY.md](SECURITY.md).

## Comparación

Ninguna de las ideas por separado es nueva: los perfiles compartidos, las vistas en vivo y el traspaso a una
persona ya existen en otros lados. TrumanBox las junta en un solo contenedor en tu máquina y suma RDP a la misma
pantalla del agente.

| | TrumanBox | Navegadores en la nube | Playwright MCP solo | Tu propio Chrome + una extensión |
|---|---|---|---|---|
| En tu máquina | Sí, un contenedor | Casi nunca; algunos publican un núcleo abierto | Sí | Sí, es tu navegador de todos los días |
| Sesiones que persisten | Sí, perfil en tu disco | Sí, guardadas donde el proveedor | Sí, con una carpeta de datos | Sí, tus sesiones reales |
| Varios agentes aislados en un perfil | Sí, cada uno en sus ventanas | Depende del proveedor | No, los clientes que comparten perfil chocan | En parte, y en el navegador que tú también usas |
| Traspaso a una persona | Visor o RDP | Enlaces de vista en vivo; lo hacen bien | Solo si la ventana está frente a ti | Ya estás ahí |
| RDP a la misma pantalla | Sí | No | No | No aplica |
| Precio | Gratis; pagas la máquina | Por uso, normalmente con un plan gratis | Gratis | Gratis o incluido |
| Elígelo cuando | Corres agentes a diario sobre cuentas tuyas, en tu hardware | Necesitas cientos de navegadores a pedido y ningún servidor que cuidar | Un agente, un navegador, tu máquina (TrumanBox lo usa por dentro) | Quieres ayuda en el navegador que ya tienes abierto |

Son categorías, no productos: cada herramienta es distinta y cambia rápido. Si una celda quedó vieja, abre un
issue.

## Preguntas frecuentes

**¿Es un navegador en la nube?**
No. Corre en tu máquina o en tu servidor, y TrumanBox no se comunica con nadie: no hay cuenta que crear ni
telemetría. Solo el panel, desde tu navegador, le pregunta a GitHub una vez al día si hay una versión nueva (se
puede apagar). Lo que un agente lee en una box llega al modelo de ese agente, como cualquier otra cosa que lea.

**¿Chromium o Chrome?**
Chromium por defecto: el paquete `chromium` de Debian, una compilación común. Google Chrome es opcional
(agrégalo a la imagen y define `TRUMANBOX_BROWSER=chrome`). Inicias sesión en los sitios, no en el navegador.

**¿Cómo inicio sesión en mis cuentas dentro de una box?**
Abres la box en el visor o por RDP e inicias sesión a mano, una vez. La sesión queda guardada en el perfil de la
box. Ver [docs/es/logging-in.md](docs/es/logging-in.md).

**¿Pueden dos agentes usar la misma box al mismo tiempo?**
Sí. Cada sesión tiene sus ventanas y ve solo sus pestañas. Comparten las sesiones de la box, así que actúan como la
misma persona. Para identidades distintas, boxes distintas.

**¿Qué pasa con una box que nadie está usando?**
A los 30 minutos se duerme: su navegador se cierra y libera la memoria, y las sesiones quedan en disco. La
siguiente llamada de un agente, visita al visor o conexión por RDP la despierta en cerca de medio segundo. Sus
pestañas vuelven recargadas, así que un formulario a medio llenar no se conserva. El límite es un ajuste, por
box o para toda la instalación.

**¿Qué pasa cuando un sitio pide contraseña, código de verificación o captcha?**
Cuando el agente se queda atascado, o necesita algo que solo tú tienes, llama a `box_view`, te da el enlace del
visor y espera. Haces ese paso a mano y el agente continúa desde la misma página.

**¿Evita la detección de bots?**
No. Es un Chromium sin modificar con tu sesión normal, y los términos de cada sitio valen para ti.

**¿Puedo entrar desde mi teléfono o desde otro computador?**
Sí, por una red privada como Tailscale (el instalador la configura con `--remote tailscale`), un túnel SSH o un
proxy inverso con TLS. Nunca abriendo los puertos. Ver [docs/es/remote-access.md](docs/es/remote-access.md).

**Quedó detenido después de reiniciar el servidor.**
En Linux, cuando se publica en una dirección de Tailscale o WireGuard, Docker puede partir antes de que esa
dirección exista. Vuelve a ejecutar el instalador con `--remote tailscale` o `--bind <dirección>`, que lo
resuelven: ver [las preguntas frecuentes](docs/es/faq.md#trumanbox-quedó-detenido-después-de-reiniciar-el-servidor-por-qué).

**¿Dónde están mis datos y cómo los respaldo?**
En el volumen de Docker `trumanbox-data`: configuración, secretos y el perfil de cada box. Respaldar ese volumen
es respaldar todo. Ver [docs/es/boxes.md](docs/es/boxes.md#respaldar-y-restaurar).

Más en [docs/es/faq.md](docs/es/faq.md).

## Hoja de ruta

- **Un escritorio completo por box.** Archivos, una terminal, cualquier aplicación, no solo el navegador.
- **Cuentas de RDP por usuario.** Un usuario y una contraseña reales por box en vez de la de 8 caracteres.
- **Un túnel administrado** para el acceso remoto, y con él ChatGPT y otros clientes que se conectan desde la nube.
- **Plantillas de box.** Partir una box desde una configuración conocida.
- **Memoria por box.** Notas que la box guarda sobre sus cuentas y costumbres, para el agente que la use después.

## Construido sobre código abierto

Dentro de una box no hay nada exótico. TrumanBox conecta entre sí proyectos de código abierto muy conocidos:

| Proyecto | Qué hace aquí |
|---|---|
| [Chromium](https://www.chromium.org/) | El navegador de cada box, sin modificar (el paquete `chromium` de Debian) |
| [Playwright](https://playwright.dev/) y [Playwright MCP](https://github.com/microsoft/playwright-mcp), de Microsoft | Las herramientas `browser_*` que llaman los agentes; un proceso de Playwright MCP por sesión de agente, que maneja Chromium por DevTools |
| [noVNC](https://novnc.com/) | El visor web: la pantalla de una box en una pestaña del navegador |
| [TigerVNC](https://tigervnc.org/) | La pantalla misma: una pantalla virtual (Xvnc) por box |
| [xrdp](https://www.xrdp.org/) | La puerta RDP a esa misma pantalla |
| [Docker](https://www.docker.com/) | Un contenedor y un volumen lo contienen todo |

Lo que TrumanBox pone encima: las boxes, el aislamiento entre sesiones de agentes, el foco de la pantalla y el
traspaso a una persona, la reparación automática, el dormir, el panel y el plugin de Claude Code. Las licencias
están en [NOTICE](NOTICE).

## Contribuir

Un reporte de error con un caso que falla vale oro. También los reportes desde las plataformas sin probar
(arm64, macOS, `mstsc`, Windows App) y las configuraciones que funcionen de clientes MCP
distintos de Claude Code y Codex CLI. Parte por
[CONTRIBUTING.md](CONTRIBUTING.md) (en inglés); el archivo de arquitectura es el contrato entre las partes.

## Comentarios

La barra de arriba del panel tiene un botón **Dar estrella** y un menú **Comentarios** con estos mismos
enlaces. Solo abren GitHub en una pestaña nueva: TrumanBox no envía nada a ninguna parte.

- **Algo se rompió:** [abre un issue](https://github.com/NicolasCarrasco/trumanbox/issues/new?template=bug_report.yml).
- **Una idea:** [Ideas](https://github.com/NicolasCarrasco/trumanbox/discussions/new?category=ideas) en Discussions.
- **Cómo te fue:** [Show and tell](https://github.com/NicolasCarrasco/trumanbox/discussions/new?category=show-and-tell). Para qué lo usas, qué
  funcionó y qué no. Eso decide lo que viene (se puede escribir en español).
- **Una estrella** en [el repo](https://github.com/NicolasCarrasco/trumanbox) ayuda a que otros lo encuentren. **Watch → Custom → Releases** te avisa
  cuando sale una versión nueva, y nada más.

## Licencia

[Apache-2.0](LICENSE). Chromium y Chrome son marcas de Google LLC; Windows es una marca del grupo de empresas
Microsoft. Todas las marcas y logotipos pertenecen a sus respectivos dueños. TrumanBox es un proyecto
independiente de código abierto, sin afiliación con ellos ni respaldo de su parte.

---

Creado por [Nicolás Carrasco](https://nicocarrasco.dev), a partir del trabajo diario de coordinar un equipo de
agentes que necesitaban, cada uno, un computador propio.
