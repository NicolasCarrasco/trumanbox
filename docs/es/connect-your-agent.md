# Conecta tu agente

TrumanBox es un solo servidor MCP que llega a todas las boxes:

```
URL      http://localhost:6900/mcp
Header   Authorization: Bearer <token de agente>
```

Habla MCP por Streamable HTTP. Llama al servidor `trumanbox` para que los nombres de las herramientas se lean
igual en todos lados (`mcp__trumanbox__browser_navigate` en Claude Code). Con él el agente ve qué boxes existen
(`boxes_list`), trabaja en cualquiera (cada herramienta de navegador y de pantalla lleva un argumento `box`) y
puede crear una box nueva y usarla en el momento (`box_create`): no hay que registrar nada otra vez ni
reiniciar.

**Probados de punta a punta: Claude Code (terminal y aplicación de escritorio) y Codex CLI.** Cualquier otro
cliente que admita un servidor MCP remoto por HTTP con un encabezado propio usa el
[JSON genérico](#cualquier-otro-cliente).

Si instalaste con el instalador de una línea o por medio de tu asistente ([Inicio rápido](quickstart.md)),
Claude Code y Codex CLI ya quedaron conectados y puedes saltarte esta página.

## Consigue el token y la dirección

- En el panel: **Conecta tu agente** muestra el token, la dirección y las tres formas listas de abajo (Claude Code, Codex, JSON).
- Desde una terminal:

  ```bash
  docker exec trumanbox trumanbox token       # imprime el token de agente (tb_...)
  docker exec trumanbox trumanbox status      # lista las boxes
  ```

Los ejemplos de abajo son los que muestra el panel en **Conecta tu agente**, con el token ya puesto. Aquí
`tb_...` representa tu token.

## Claude Code

```bash
claude mcp add --transport http -s user trumanbox http://localhost:6900/mcp --header "Authorization: Bearer tb_..."
```

Con `-s user` queda disponible en todos tus proyectos. `claude mcp remove trumanbox -s user` lo deshace. Después
abre una sesión nueva: las herramientas MCP se cargan al iniciar la sesión.

**El plugin (opcional)** agrega un panel lateral con todas las boxes (`/trumanbox`) y los comandos
`/trumanbox:setup` y `/trumanbox:connect`, que hacen por ti la instalación y la línea de arriba:

```bash
claude plugin marketplace add NicolasCarrasco/trumanbox
claude plugin install trumanbox@trumanbox
```

Más en el [README del plugin](../../plugin/README.md) (en inglés).

**Autoriza las herramientas.** En una sesión normal Claude Code pregunta la primera vez que usa una box, y tú
apruebas. Una corrida no interactiva (`claude -p`) no puede preguntar, así que nombra el servidor en la línea
de comandos:

```bash
claude -p "En la box work, abre example.com y dime el título" --allowedTools "mcp__trumanbox"
```

## Codex CLI

`~/.codex/config.toml`:

```toml
[mcp_servers.trumanbox]
url = "http://localhost:6900/mcp"
bearer_token_env_var = "TRUMANBOX_TOKEN"
```

El token no va en el archivo. Déjalo en la terminal desde la que abres Codex, o en el perfil de tu shell:

```bash
export TRUMANBOX_TOKEN=tb_...
```

**Autoriza las herramientas.** En su pantalla interactiva Codex pregunta antes de cada llamada a una
herramienta MCP. `codex exec` no puede preguntar y las rechaza, salvo que la misma tabla diga además:

```toml
default_tools_approval_mode = "approve"
```

Ese interruptor es la aprobación propia de Codex. No tiene que ver con el ajuste de autonomía de la box.

## Cualquier otro cliente

Un cliente que admite un servidor MCP remoto por HTTP con encabezados propios necesita la dirección y el
encabezado `Authorization`, nada más. La pestaña **JSON** del panel tiene este bloque para partir:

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

Los clientes difieren en el nombre del archivo y de una o dos claves: revisa la documentación de tu cliente
sobre servidores MCP remotos. El proyecto solo prueba Claude Code y Codex CLI; si logras hacer funcionar otro,
un issue o un pull request con la configuración exacta le sirve al siguiente.

ChatGPT y otros clientes que se conectan desde la nube de su proveedor necesitan una dirección pública con
HTTPS, y TrumanBox escucha en localhost por diseño. Un túnel administrado está en la hoja de ruta.

## Cargar menos herramientas

El servidor ofrece 52 herramientas: 31 `browser_*` (Playwright), 5 `screen_*` y 16 de box (`boxes_list`,
`box_*`). Sus definiciones ocupan unos 13.000 tokens del contexto del agente (unos 7.800 las `browser_*`,
1.200 las `screen_*`, 4.000 las de box); sin ninguna box todavía, solo se listan las cinco de administración.

Un agente que necesita solo una parte puede pedir menos con `?tools=` en la dirección. Las de box vienen
siempre, para que pueda listar, elegir y traspasar boxes:

| Dirección | Ofrece |
|---|---|
| `http://localhost:6900/mcp` | Todo |
| `http://localhost:6900/mcp?tools=browser` | Herramientas de página y de box, sin `screen_*` |
| `http://localhost:6900/mcp?tools=screen` | Mouse y teclado reales y herramientas de box, sin `browser_*` |

```bash
claude mcp remove trumanbox -s user     # el instalador registró la completa
claude mcp add --transport http -s user trumanbox "http://localhost:6900/mcp?tools=browser" --header "Authorization: Bearer tb_..."
```

En Codex, agrega `?tools=browser` al `url` de `~/.codex/config.toml`. Volver a correr el instalador registra de
nuevo la dirección completa.

Una herramienta que queda fuera tampoco se puede llamar. Para cargarlas todas pero dejar que Claude Code use
solo algunas sin preguntar, usa un permiso más acotado: `--allowedTools "mcp__trumanbox__browser_*"` (el mismo
patrón sirve en `permissions.allow` de `settings.json`).

## Qué recibe el agente

| Herramienta | Qué hace |
|---|---|
| `boxes_list` | Todas las boxes: nombre, propósito, autonomía y su regla, estado (`running`, `asleep`, `stopped`, `down`), memoria, quién la usa, quién tiene la pantalla, dirección del visor y de RDP. Nunca despierta una box |
| `box_create {name, purpose?, autonomy?}` | Una box nueva, dormida hasta su primer uso y utilizable en la misma sesión. Nombres: minúsculas, dígitos y guiones, empezando con una letra, hasta 24 caracteres (se aceptan mayúsculas y espacios, que se guardan como minúsculas y guiones, con una `note` en el resultado); máximo 10 boxes. Errores: `invalid_name`, `box_exists`, `too_many_boxes`, `invalid_arguments` |
| `box_update {box, purpose?, sites?, autonomy?, pace?, idle_sleep_minutes?}` | Cambia los ajustes de una box; `sites` reemplaza su lista de sitios |
| `box_sleep {box}`, `box_wake {box}` | Detiene el navegador de una box para liberar memoria (`box_in_use` mientras alguien la usa), o lo inicia |
| `browser_*`, `screen_*`, `box_info`, `box_view`, `box_focus`, `box_exclusive`, `box_revive` | Las herramientas de cada box, todas con el argumento obligatorio `box`. Un nombre que no existe da el error `unknown_box`, con los nombres que sí existen |
| `box_release {box?}` | Termina el trabajo de esta sesión en esa box y cierra sus ventanas; sin `box`, en todas las boxes que la sesión tocó |

No hay herramienta para borrar una box, ni ninguna que devuelva una contraseña o el token: borrar una box
destruye las sesiones guardadas en ella, así que eso queda en tus manos, en el panel o con
`docker exec trumanbox trumanbox rm <box>`.

Mientras no hay boxes, la lista de herramientas trae solo las cinco de gestión y las instrucciones del servidor
dicen que hay que llamar a `box_create`; cuando aparece la primera box el servidor envía
`notifications/tools/list_changed` y aparece el resto.

## Herramientas de página, y el mouse y teclado reales

Un agente maneja una box de dos maneras:

- **Herramientas de página (`browser_*`)**: lo normal. El agente lee la estructura de la página y actúa sobre
  sus elementos. Preciso, rápido y barato. Mientras trabaja, el puntero de la pantalla se desliza hacia donde
  hace clic o escribe, para que puedas seguirlo (un ajuste de la box, "Mostrar el puntero del agente"; es solo
  visual).
- **Herramientas de pantalla (`screen_capture`, `screen_click`, `screen_type`, `screen_key`,
  `screen_scroll`)**: un mouse y un teclado reales sobre la pantalla de la box, guiados por capturas. Para lo
  que la estructura de la página no alcanza: diálogos del navegador, selectores de archivos, canvas, visores
  incrustados, sitios que ignoran la entrada sintética.

Las herramientas de pantalla cuestan más: en cada paso el modelo tiene que mirar una imagen, así que son más
lentas, gastan más tokens y necesitan un modelo bueno con imágenes. Úsalas en los pasos que las necesitan, no
en toda la tarea. Para pedirlas:

> En la box work, usa el mouse y el teclado reales (herramientas de pantalla) para este paso: …

El visor web y el RDP son la forma en que una **persona** tiene ese mismo mouse y teclado reales sobre esa
pantalla.

## Conviene saber

- **Un agente, varias boxes.** Un solo servidor las cubre todas. Cada box es una identidad distinta; el agente
  elige según el propósito de la box (`boxes_list`) y la nombra en el argumento `box`.
- **Varios agentes, una box.** Sin problema. Cada sesión MCP tiene sus propias ventanas en cada box que toca y
  ve solo sus pestañas. El
  mouse y el teclado reales (`screen_*`) se comparten: dos agentes se turnan solos, y cada llamada espera hasta
  unos 20 segundos a que termine la del otro.
- **Las reglas de la casa viajan con el servidor.** Todo cliente que se conecta las recibe como instrucciones
  del servidor: elige la box por su propósito, trabaja en tus propias ventanas, llama a `box_view` cuando estés
  atascado o necesites algo que solo la persona tiene, llama a `box_release` al terminar y respeta la regla de
  autonomía de la box en la que actúas (`boxes_list` y `box_info` la devuelven, porque cambia de una box a otra). El plugin de
  Claude Code además las trae como skill. Para dejarlas fijas en un proyecto, con una tabla de qué box es para
  qué, mira [Instrucciones para tu agente](agent-instructions.md).
- **La autonomía es una instrucción.** *Pregunta primero* le indica al agente que confirme antes de enviar,
  pagar, publicar o borrar; *Total* le indica que siga adelante y te cuente lo que hizo. TrumanBox no bloquea
  clics en ningún caso.
- **Una box dormida despierta con la primera llamada que necesita su navegador.** Esa llamada tarda un momento
  más. Listar las herramientas, `boxes_list` y `box_info` nunca despiertan una box.
- **Las sesiones terminan solas** después de 20 minutos sin uso (15 si no tienen ventanas abiertas), y sus
  ventanas se cierran. No mientras un pedido suyo ([desde el teléfono](handoff.md)) te espera o tú estás en la pantalla de la box.
- **Los clientes que usan la revisión más nueva de MCP, sin estado,** tienen que ponerle nombre a su sesión con
  un encabezado `Trumanbox-Session: <nombre>` (dos agentes, dos nombres). Los que todavía usan `initialize`, que
  hoy son casi todos, no necesitan nada. Detalle en [MCP.md](../MCP.md) (en inglés).
- **Cambiar el token:** `docker exec trumanbox trumanbox token --rotate` imprime uno nuevo y el anterior deja de
  funcionar. Actualiza todos los clientes.
- **Un token solo para algunas boxes:** `docker exec trumanbox trumanbox token add shop` imprime un token que
  llega solo a `shop`, con la línea para conectarlo. Úsalo en lugar del token principal, con el mismo servidor y
  la misma dirección. El agente ve solo esas boxes y no puede crear boxes. Ver
  [Boxes](boxes.md#un-token-solo-para-algunas-boxes).
- **TrumanBox en otra máquina:** usa el nombre de ese equipo en la dirección y lee antes
  [Acceso remoto](remote-access.md).
