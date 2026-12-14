# Ajustes y registro de actividad

TrumanBox guarda tus preferencias en un solo archivo JSON, `settings.json`, como el archivo de ajustes de un editor.
Todo tiene un valor razonable por defecto, así que el archivo puede quedar vacío. Vive en el directorio de datos de TrumanBox: `/data/settings.json` dentro del contenedor, es decir, en el volumen `trumanbox-data`.

In English: [../settings.md](../settings.md).

## Tres formas de cambiar un ajuste

Elige la que te acomode. Las tres escriben el mismo archivo.

**1. El panel.** Abre el panel y haz clic en **Ajustes**. El formulario tiene los ajustes comunes, para todas las boxes o para una sola. Debajo aparece el archivo completo en JSON: puedes editarlo ahí, **Revisarlo** y **Guardarlo**. Solo quien inició sesión en el panel puede ver o cambiar los ajustes. El token de un agente recibe `401`.

**2. La línea de comandos**, en cualquier sistema, a través de Docker:

```sh
docker exec trumanbox trumanbox settings show                  # cada ajuste, su valor y de dónde sale
docker exec trumanbox trumanbox settings get activity.max_mb
docker exec trumanbox trumanbox settings set activity.max_days 14
docker exec trumanbox trumanbox settings set pace fast --box work   # solo para la box "work"
docker exec trumanbox trumanbox settings unset pace --box work
docker exec trumanbox trumanbox settings validate              # sale con código 1 si algo está mal
docker exec trumanbox trumanbox settings path                  # /data/settings.json
```

Funciona igual en PowerShell en Windows y en una terminal de macOS o Linux. `set` acepta JSON o texto simple:
`true`, `15`, `fast`, `'["chrome://gpu"]'` (en Windows: `"[\"chrome://gpu\"]"`), `null`.

**3. El archivo mismo.** La imagen no trae editor de texto, así que copia el archivo afuera, edítalo con cualquier editor y
vuelve a copiarlo. Después revísalo:

```sh
docker cp trumanbox:/data/settings.json .
# edita settings.json
docker cp settings.json trumanbox:/data/settings.json
docker exec trumanbox trumanbox settings validate
```

El archivo parte con una línea `"$schema"`. Los editores que leen JSON Schema (VS Code, JetBrains, Zed y otros) la usan para
completar claves y marcar valores incorrectos mientras escribes. El esquema es [settings.schema.json](../settings.schema.json).

## Cuándo se aplican los cambios

TrumanBox revisa si el archivo cambió cada vez que lee un ajuste. No hace falta reiniciar nada. Algunos ajustes tardan un poco más en aplicarse:

- `screen` se aplica la próxima vez que la box inicia: `trumanbox down work && trumanbox up work`.
- En el nivel superior, `pace`, `autonomy`, `show_pointer` e `image_quality` son los valores por defecto de las boxes nuevas. Las boxes que ya tienes
  conservan los suyos. Para cambiar una box existente, usa sus ajustes en el panel o pon la clave dentro de `boxes`.

## De dónde sale un valor

Si el mismo ajuste está definido en más de un lugar, gana el primero de esta lista:

1. Una variable de entorno `TRUMANBOX_*` (columna "Entorno" más abajo). Estas se definen donde se inicia el contenedor, por
   ejemplo `-e TRUMANBOX_ACTIVITY_MAX_MB=50`, y ganan sobre todo lo demás.
2. `settings.json`, dentro de `"boxes": {"<box>": {...}}`, para esa box.
3. `settings.json`, en el nivel superior.
4. Lo que el panel o un agente guardó para una box: su ritmo, autonomía y límite de inactividad, en `config.toml`.
5. El valor por defecto.

Un ajuste de box escrito en `settings.json` dentro de `boxes` queda fijo. Ni los ajustes de la box en el panel ni el
`box_update` de un agente pueden cambiarlo (responde con el código `setting_pinned`) hasta que lo saques del archivo.
Normalmente el ritmo lo cambia el agente. Fíjalo solo si quieres que se quede como está.

`trumanbox settings show` y el panel muestran de dónde sale cada valor: entorno, settings.json (esta box),
settings.json, panel / config.toml o valor por defecto.

## Un error nunca detiene a TrumanBox

- Una clave desconocida es un **aviso**. Se queda en el archivo y se ignora. Así puedes guardar notas o ajustes de una versión más nueva.
- Un valor incorrecto (`"pace": "warp"`, `"activity.max_mb": -1`) es un **error** solo para esa clave. TrumanBox lo registra en el log
  una vez y usa la siguiente fuente de la lista de arriba. El resto de las claves sigue funcionando.
- Un archivo que no es JSON válido cuenta como vacío hasta que lo arregles. Se registra una vez.
- El panel y `trumanbox settings set` no guardan un valor incorrecto. `trumanbox settings validate` (o **Revisar** en el
  panel) lista todos los problemas.

## Todos los ajustes

| Clave | Tipo | Por defecto | Por box | Entorno | Qué hace |
|---|---|---|---|---|---|
| `pace` | `natural` \| `fast` | `"natural"` | sí | `TRUMANBOX_PACE` | Qué tan rápido manejan los agentes el navegador de una box nueva. `natural` deja pausas cortas, como lo haría una persona; `fast` no deja ninguna. Por box, fija el ritmo de esa box. `TRUMANBOX_PACE=fast` hace rápidas todas las boxes. |
| `autonomy` | `ask` \| `full` | `"ask"` | sí | | La autonomía de una box nueva. Con `ask`, los agentes confirman antes de enviar, pagar, publicar o borrar; con `full`, siguen adelante. Por box, fija la autonomía de esa box. |
| `show_pointer` | true/false | `true` | sí | `TRUMANBOX_SHOW_POINTER` | Mueve el puntero de la pantalla hacia lo que clickea un agente, para que puedas seguirlo. En el nivel superior es el valor por defecto de las boxes nuevas. `TRUMANBOX_SHOW_POINTER=0` lo apaga en todas. |
| `image_quality` | `low` \| `normal` \| `high` | `"normal"` | sí | | Las capturas que reciben los agentes de una box nueva: `low` es un JPEG de 1024 px, `normal` uno de 1280 px, `high` tamaño completo. Un agente igual puede pedir otra calidad en una llamada. Por box, fija el ajuste de esa box (**Capturas para agentes**). |
| `idle_sleep_minutes` | entero 0–10080 | `30` | sí | `TRUMANBOX_IDLE_SLEEP_MINUTES` | Minutos sin uso antes de que una box detenga su navegador para liberar memoria. Las sesiones se conservan. `0` es nunca. |
| `screen` | texto `ANCHOxALTO` | `"1600x1000"` | sí | `TRUMANBOX_SCREEN` | El tamaño en píxeles de la pantalla de una box; la ventana del navegador la llena. Se aplica cuando la box vuelve a iniciar. |
| `memory_pressure_percent` | entero 0–100 | `80` | | `TRUMANBOX_MEMORY_PRESSURE_PERCENT` | Cuando el contenedor usa más que esta proporción de su memoria, las boxes sin uso se duermen antes. `0` lo desactiva. |
| `locale` | `auto` \| `en` \| `es` | `"auto"` | | `TRUMANBOX_LOCALE` | El idioma del panel cuando el navegador no tiene uno guardado. `auto` sigue al navegador. |
| `share_link` | `always` \| `when_needed` \| `never` | `"always"` | | `TRUMANBOX_SHARE_LINK` | Si los agentes te dan el enlace para mirar. `always`: cuando un agente empieza a trabajar en una box, te da una vez el enlace del visor de esa box, o el del muro (`/#wall` en el panel: todas las boxes despiertas lado a lado) cuando trabaja en varias. `when_needed`: solo cuando te necesita ahí (iniciar sesión, un código, una decisión). `never`: solo si lo pides. Lo que le digas al agente en el chat manda sobre este ajuste. |
| `update_check` | true/false | `true` | | `TRUMANBOX_UPDATE_CHECK` | Deja que el panel le pregunte a GitHub, desde tu navegador y como mucho una vez al día, si hay una versión más nueva. GitHub ve tu IP y nada más; el servidor de TrumanBox no hace ninguna petición. `false` (o `TRUMANBOX_UPDATE_CHECK=0`) lo apaga; **Buscar actualizaciones**, abajo en el panel, sigue funcionando al hacer clic. Ver [actualizar](updating.md#hay-una-versión-nueva). |
| `allow_run_code` | true/false | `false` | | `TRUMANBOX_ALLOW_RUN_CODE` | Ofrece a los agentes `browser_run_code_unsafe`, que ejecuta código fuera de la página con todos los poderes del navegador y puede llegar a las contraseñas guardadas. Déjalo apagado salvo que sepas para qué lo necesitas. |
| `agent_allow_pages` | lista de textos | `[]` | | `TRUMANBOX_AGENT_ALLOW_PAGES` (separadas por comas) | Páginas del navegador que los agentes pueden abrir además de las incluidas (pestaña nueva, historial, descargas, versión), por ejemplo `chrome://gpu`. Las páginas que muestran credenciales guardadas siguen cerradas para los agentes, pongas lo que pongas aquí. |
| `alerts.enabled` | true/false | `true` | sí | `TRUMANBOX_ALERTS` | Registra las [acciones sensibles](secrets.md) (un agente llenó un secreto de la box, o envió el formulario justo después) y las muestra en el visor y el panel. |
| `vault.auto_lock_minutes` | entero 0–10080, o `null` | `null` | | `TRUMANBOX_VAULT_AUTO_LOCK_MINUTES` | Solo con frase de paso. Bloquea los secretos de las boxes tras estos minutos sin uso; `0` nunca los bloquea. `null` mantiene lo que elegiste al desbloquear. |
| `activity.enabled` | true/false | `true` | sí | `TRUMANBOX_ACTIVITY` | Enciende o apaga el [registro de actividad](#registro-de-actividad). |
| `activity.max_mb` | número 1–1024 | `15` | | `TRUMANBOX_ACTIVITY_MAX_MB` | El espacio máximo que puede ocupar el registro de actividad. Las líneas más antiguas se borran primero. |
| `activity.max_days` | entero 1–365 | `7` | | `TRUMANBOX_ACTIVITY_MAX_DAYS` | Cuántos días se guarda una línea de actividad. |

Los ajustes marcados como de seguridad (`allow_run_code`, `agent_allow_pages`, `alerts.enabled`,
`vault.auto_lock_minutes`) solo los cambias tú, nunca un agente. Los agentes ni siquiera pueden leerlos.

### Un ejemplo

```json
{
  "$schema": "https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/docs/settings.schema.json",
  "idle_sleep_minutes": 60,
  "screen": "1920x1080",
  "activity": { "max_mb": 30, "max_days": 14 },
  "boxes": {
    "qa":    { "pace": "fast", "activity": { "enabled": false } },
    "banco": { "autonomy": "ask", "idle_sleep_minutes": 10 }
  }
}
```

Una clave con punto en la tabla, como `activity.max_mb`, es un objeto anidado en el archivo: `{"activity": {"max_mb": 30}}`.

### Qué ven los agentes

`box_info` trae un objeto `settings` con los valores de esa box que los agentes pueden leer: `pace`, `autonomy`,
`show_pointer`, `image_quality`, `idle_sleep_minutes`, `screen`, `share_link` y `activity.enabled`. Los agentes no pueden cambiar los ajustes. La única
excepción es el ritmo de la box, que un agente puede cambiar (`box_update`) salvo que lo hayas fijado.

## Registro de actividad

El registro de actividad guarda una línea por cada llamada que hace un agente a una herramienta, en cualquier box y desde cualquier cliente MCP. Sirve
para ver qué hizo un agente, en qué orden y dónde falló. Está hecho para guardar lo mínimo posible:

```json
{"time":"2026-12-12T15:04:05.123Z","box":"work","session":"a1b2c3d4","client":"claude-code 2.1","tool":"browser_click","origin":"https://mail.example.com","role":"button","result":"ok","ms":412,"tokens":830}
```

| Se guarda | Nunca se guarda |
|---|---|
| Hora, box, id de la sesión, nombre y versión del cliente MCP (con lo que parezca un correo o un número largo enmascarado) | Texto escrito, valores de formularios, valores de secretos |
| Nombre de la herramienta | Texto de la página, snapshots, capturas, archivos |
| Solo el **origen** del sitio: `https://mail.example.com` | Rutas, consultas (`?…`), fragmentos (`#…`), usuarios en la URL |
| El **rol** del elemento (`button`, `link`, `textbox`…) | El nombre o la etiqueta del elemento ("Pagar $4.500 a…") |
| En `box_fill_secret` y `box_request_secret`: el **nombre** del secreto | Su valor |
| En subidas de archivos: cuántos archivos | Nombres y rutas de los archivos |
| Resultado: `ok`, o `error` con su código (`page_not_allowed`, `timeout`…); duración en ms; una estimación aproximada de tokens de la respuesta | Cookies, tokens, código pasado a `browser_evaluate` |

Antes de escribir cada línea, TrumanBox la pasa además por el filtro de secretos de las boxes, así que el valor de un secreto guardado nunca llega al disco, ni por accidente.

**Dónde vive:** en `/data/activity/`, en unos pocos archivos que solo el usuario de TrumanBox puede leer (modo 0600). El total no pasa de
`activity.max_mb` (15 MB por defecto, unas 100.000 llamadas): cuando el archivo más nuevo se llena, empieza otro y
se borran los más antiguos. Los archivos con más de `activity.max_days` días (7 por defecto) también se borran.

**Cómo verlo:**

- En el panel, **Actividad**. Puedes filtrar por box, agente y herramienta, o ver solo los errores. Cada tarjeta de box también tiene un botón de Actividad que abre el registro ya filtrado por esa box. **Descargar** guarda en JSONL lo que estás viendo; **Borrar** lo elimina todo, o solo las líneas de esa box.
- Desde la línea de comandos:

  ```sh
  docker exec trumanbox trumanbox activity                      # las últimas 50 llamadas
  docker exec trumanbox trumanbox activity --box work --errors --since 2h
  docker exec trumanbox trumanbox activity --follow             # en vivo, Ctrl+C lo detiene
  docker exec trumanbox trumanbox activity --json > actividad.jsonl
  ```

**Para apagarlo:** `trumanbox settings set activity.enabled false`, o solo para una box, con `--box <nombre>`.
