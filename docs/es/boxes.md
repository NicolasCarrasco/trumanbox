# Boxes

Una box es un computador pequeño: una pantalla, un Chromium con su propio perfil, una carpeta de descargas y su
propio usuario de Linux. La regla: **una box por identidad o por rol**. Todas las sesiones de agentes de una box
actúan como la misma persona.

Las boxes se administran desde el panel (la **bahía**, en <http://localhost:6900>) o desde una terminal con el
comando `trumanbox` dentro del contenedor. Los dos hacen lo mismo.

## Crear una box

Panel: **Agregar box**, y luego un nombre, un propósito y su autonomía.

```bash
docker exec trumanbox trumanbox add ads "Cuentas de publicidad"
```

El comando imprime la contraseña de pantalla de la box, el enlace de su visor, su dirección RDP y la línea que
conecta Claude Code con ella.

- **Nombre:** minúsculas, números y guiones, empezando con una letra, hasta 24 caracteres. Es lo que los
  agentes pasan en el argumento `box`, la dirección del visor (`/viewer/ads`) y el usuario de RDP.
- **Propósito:** una línea que dice para qué es la box ("Correo y documentos del trabajo", "Navegador limpio
  para pruebas"). Los agentes la leen con `boxes_list` y `box_info` para elegir la box correcta, así que escríbela para ellos.
- Una instalación admite hasta 10 boxes.

Después de crear una box, conecta tu agente ([Conecta tu agente](connect-your-agent.md)) e inicia sesión en sus
sitios ([Iniciar sesión](logging-in.md)).

## Ver qué está corriendo

```bash
docker exec trumanbox trumanbox status
```

```
trumanbox 0.1.0  setup done  sandbox off
  work         :1  rdp 3390  display=ok browser=ok rdp=ok  sessions=1
  qa           :2  rdp 3391  display=ok browser=ok rdp=ok  sessions=0
```

`sessions` cuenta los agentes conectados en este momento. Una box dormida aparece aquí con `browser=DOWN` hasta
su siguiente uso; el panel la muestra como **Dormida**. Con `--json` imprime el estado completo.

## Autonomía

Un agente en una box puede hacer todo lo que pueden hacer las cuentas que tienen sesión ahí. Cada box tiene un
ajuste de autonomía, y a todo agente que se conecta se le informa cuál es:

- **Pregunta primero** (por defecto) le indica al agente que diga lo que está por hacer y espere tu sí antes de
  enviar, pagar, publicar o borrar. Leer, buscar y llenar borradores no necesita confirmación.
- **Total** le indica al agente que lleve la tarea hasta el final por su cuenta y te cuente lo que hizo.

Se cambia en el panel: **Ajustes** en la tarjeta de la box. Un agente que ya está trabajando ve el cambio en su
siguiente `box_info`. El ajuste es una instrucción que el agente lee, no un candado sobre el navegador: TrumanBox
no inspecciona ni bloquea clics. El control firme es en qué box inicias sesión con qué cuentas. Dale a una box
las cuentas que le darías a un colega nuevo, y nada más.

## La memoria de la box: notas, sitios y sesiones

Los agentes empiezan cada sesión desde cero. Para que no tengan que adivinar qué box tiene qué cuenta, cada
box guarda una memoria pequeña que todo agente lee:

- **Sitios**: los dominios donde la box tiene la sesión iniciada, o para los que existe (`mail.google.com`,
  `github.com`). Los agentes eligen la box por ellos: antes de abrir un sitio toman la box cuyos sitios lo
  incluyen. Si un agente abre un sitio en la box equivocada, el resultado de la herramienta le dice a qué box
  pertenece.
- **Notas**: texto libre para los agentes: qué cuenta está iniciada, qué pide un sitio ("el banco manda un
  código por SMS"), qué evitar. Los agentes agregan una línea con fecha cuando aprenden algo (`box_note`). Las
  notas nunca guardan contraseñas, códigos ni tokens: TrumanBox rechaza el texto que parece uno.
- **Sitios vistos**, aprendidos solos: los sitios que los agentes usaron en la box con la sesión iniciada, y
  los sitios conocidos (Google, GitHub, Microsoft, LinkedIn...) donde iniciaste sesión desde el visor.
- **Sesiones**: para cada sitio de la box, si la sesión sigue ahí: *iniciada*, *vence pronto* (en menos de 48
  horas), *cerrada* o *desconocida*. TrumanBox lo lee de las cookies de la box, sin abrir ninguna página y sin
  despertar una box dormida. Vuelve a revisar cuando la box despierta y, si no, como mucho una vez por hora.
  Cuando un sitio te necesita, la tarjeta de la box dice **Vuelve a iniciar sesión** y los agentes te avisan
  antes de empezar.

- **Notas por sitio**: una nota corta por sitio que un agente recibe la primera vez que abre ese sitio en una
  sesión, por ejemplo `accounts.google.com: entra como ana@example.com con la contraseña guardada en el
  navegador`. Los agentes también las agregan (`box_note` con `scope: "site"`). La misma regla que las notas:
  nunca una contraseña, un código ni un token. Además se les pide revisar en pantalla que la cuenta elegida es
  la correcta antes de confirmar un inicio de sesión.

Los sitios y las notas se editan en el panel (**Ajustes** en la tarjeta de la box) o desde la línea de
comandos:

```bash
docker exec trumanbox trumanbox memory personal --sites "mail.google.com, github.com" --notes "Gmail personal"
docker exec trumanbox trumanbox memory personal --site-note accounts.google.com "Elige ana@example.com"
docker exec trumanbox trumanbox memory personal          # lo que la box recuerda, y sus sesiones
```

Restablecer una box conserva sus sitios y notas (dicen para qué es la box) y olvida lo aprendido. Nada de esto
inicia sesión por ti ni mantiene viva una sesión: solo te avisa a ti, y al agente, a tiempo.

## Ritmo natural

Una box navega por defecto al ritmo de una persona (**Natural**), así los sitios la tratan como a alguien
trabajando, y cuando un sitio pone reparos el agente se detiene y te pregunta en vez de reintentar.

- **Lo que se le dice al agente.** Las instrucciones del servidor MCP traen una sección "Pace": leer la página
  antes de hacer clic, dejar unos segundos entre páginas del mismo sitio, no abrir muchas páginas de un sitio a
  la vez, y ante una página de "tráfico inusual" o acceso denegado, un 403 o 429, un captcha que vuelve o un
  inicio de sesión que antes no estaba, detenerse, llamar a `box_view` y esperarte en vez de reintentar.
  `box_info` y `boxes_list` informan el `pace` de la box.
- **Lo que hace TrumanBox.** En `natural`, antes de cada acción: una navegación empieza al menos 1,5 a 4 s
  (al azar) después de la anterior en la misma box; un clic espera 150 a 600 ms desde la acción anterior;
  `browser_type` tarda lo que tardaría escribir (30 a 120 ms por carácter) y `screen_type` escribe tecla a
  tecla con esa pausa. Escribir toma como máximo 5 s por llamada. Una pausa que ya pasó no cuesta nada: un
  agente que se toma unos segundos por paso, como suelen hacerlo los modelos, casi nunca espera. En `fast` no
  hay pausas.

El agente puede cambiarlo sobre la marcha: para toda la box con `box_update` (a diferencia de la autonomía,
este ajuste lo puede cambiar por su cuenta) o para una sola acción con el argumento `pace` de
`browser_navigate`, `browser_click`, `browser_type`, `screen_click` o `screen_type`. Se le indica usar
`natural` en sitios con sesión iniciada, cuentas delicadas y sitios que pusieron reparos, y `fast` para sus
páginas locales, documentación y lectura masiva de páginas públicas. Tú lo cambias en **Ajustes**, en la
tarjeta de la box. `TRUMANBOX_PACE=fast` lo apaga en todas. Es cortesía, no disfraz: las pausas cambian cada
cuánto actúa la box, no lo que el navegador es ni lo que dice de sí mismo.

## Perfiles de Chrome y sincronización

Un **perfil** de Chrome es un conjunto aparte de cookies, sesiones, marcadores, contraseñas guardadas y
extensiones. El navegador de una box puede tener varios: Chrome crea uno nuevo cuando inicias sesión en Google
y aceptas "crear un perfil", o cuando agregas una persona desde el menú de perfiles. Los agentes siempre actúan
en uno solo.

- **TrumanBox fija un perfil por box.** El navegador arranca con ese perfil, y antes de que un agente abra una
  pestaña TrumanBox lo vuelve a poner al frente, así que abrir a mano una ventana de otro perfil no mueve a los
  agentes. La primera vez, el perfil fijado es el que el navegador usó por última vez (o `Default`), así que en
  una box que ya tenías no cambia nada.
- **Verlo y cambiarlo.** Cuando una box tiene más de un perfil, su tarjeta lo dice ("2 perfiles de Chrome · los
  agentes usan ana@example.com") y trae un menú para elegir otro. Al cambiarlo, el navegador de esa box se
  reinicia; las sesiones se mantienen. **Ajustes** en la tarjeta muestra la cuenta de Google con la que el
  perfil inició sesión en Chrome, si la hay. Los agentes leen lo mismo en `box_info` (`chrome_profile`,
  `chrome_profiles`) y tienen la instrucción de no cambiar de perfil ni activar o desactivar la sincronización.
- **La sincronización está permitida.** Iniciar sesión en Chrome y activar la sincronización trae a la box tus
  marcadores y contraseñas guardadas, y también tus **extensiones**. Una extensión puede leer las páginas en las
  que trabaja el agente, así que una box que sincroniza corre las extensiones que tenga esa cuenta.
- **Iniciar sesión en Google sin un segundo perfil.** Iniciar sesión en un sitio (Gmail, YouTube) basta para ese
  sitio. Si después Chrome ofrece "activar la sincronización" o "crear un perfil" para la cuenta y no lo quieres,
  recházalo: la sesión queda en el perfil actual de la box.
- **Desactivar la sincronización en una box.** **Ajustes** → desmarca **Permitir la sincronización de Chrome y
  perfiles nuevos**. El navegador de esa box corre entonces sin sincronización (`--disable-sync`) y no ofrece
  perfiles nuevos (el ajuste `BrowserAddPersonEnabled`, escrito en el `Local State` de esa box). Los archivos de
  políticas de Chrome harían lo mismo, pero los comparten todas las boxes, así que TrumanBox no los usa para
  esto. Nunca cierra la sesión de Google de nadie.

## Uso de tokens

Lo que un agente paga por manejar una box son sobre todo los snapshots de la página y las imágenes. TrumanBox
los mantiene chicos por defecto y deja la versión completa a un argumento de distancia:

- `browser_snapshot` muestra lo que está en pantalla (y un poco más abajo), los títulos del resto de la página
  como índice, y corta las listas largas tras 10 elementos. `full: true` da la página entera; `changes: true`
  solo lo que cambió desde el último snapshot del agente. Las refs son las mismas en ambos casos.
- Tras un clic, escribir o una tecla en una página de la que el agente tiene snapshot, el resultado dice en
  pocas líneas qué cambió, así que muchas veces no necesita otro snapshot.
- Las capturas miden 1280 px en el lado largo, en JPEG (**Normal**). `quality: "low"` son 1024 px y `"high"`
  el PNG a resolución completa. El agente puede capturar un elemento (`target`) o un rectángulo (`region`): más
  nítido y más barato. `screen_capture` funciona igual, y `screen_click` recibe coordenadas de la imagen que
  recibió el agente. El valor por defecto de la box está en **Ajustes** (**Capturas para agentes**).
- La página nunca se redimensiona para esto: la persona que mira ve la misma pantalla.

Medido con las mismas 27 llamadas (abrir, snapshot, clic, otro snapshot y captura en cinco páginas públicas,
más un `screen_capture`), en tokens como los cuenta un modelo (texto: unos 4 caracteres por token; imágenes:
ancho x alto / 750 después de que la API las achica):

| Página (públicas, dic. 2026) | Antes | Después | Lo que más cambió |
|---|---:|---:|---|
| Artículo de Wikipedia (Chile) | 412.562 | 13.683 | Snapshot 206.109 → 7.028: el artículo mide 100 pantallas |
| Portada de noticias (BBC) | 31.654 | 7.829 | Snapshots 11.601 → 3.499 y 18.232 → 2.913 |
| Página de un repositorio en GitHub | 25.549 | 8.760 | Snapshot 20.827 → 4.509 |
| Formulario de inicio de sesión de GitHub | 2.758 | 2.777 | Ya era chico; el clic ahora además dice qué cambió (+408), así que el segundo snapshot sobra |
| Portada de Hacker News | 26.445 | 4.857 | Snapshots 11.187 → 1.686 y 13.546 → 1.811 |
| Una captura (cualquier página) | 1.623 | 1.317 | PNG de 1599x912 → JPEG de 1280x737 (de 30 a 650 KB → de 20 a 135 KB) |
| Un `screen_capture` | 1.548 | 1.414 | PNG de 1600x1000 → JPEG de 1280x800 |
| **Las 27 llamadas** | **500.553** | **39.357** | **−92 %** (sin el artículo de Wikipedia: 87.991 → 25.674, −71 %) |

Cómo se eligió el tamaño de las capturas: la misma página a 1024, 1240, 1280 y 1600 px, en color y en
escala de grises, revisada con OCR en un formulario, una página de inicio de sesión y una tabla ancha. A 1280 px
el texto se sigue leyendo (93 a 96 % de las palabras que el OCR lee a tamaño completo en la tabla y el inicio de
sesión; 75 % en el formulario, de pocas palabras y muy chicas) con 19 % menos tokens; a 1024 px cae a 38 % en el
inicio de sesión. La escala de grises cuesta los
mismos tokens (cuentan píxeles) y no ahorró bytes. Rediseñar la página a 1280x800 en vez de achicar la imagen
dio texto más nítido pero más tokens (1.366) y cambia lo que ve la persona, así que TrumanBox achica la imagen.
Si prefieres texto nítido para los agentes al mismo costo, usa `TRUMANBOX_SCREEN=1280x800`: la pantalla de
cada box, el visor y el RDP quedan más chicos.

El panel muestra en la tarjeta de cada box una estimación de los tokens que gastaron los agentes ahí hoy y las
herramientas que más gastaron. Cada resultado lleva además su estimación en `_meta` (`trumanbox/tokens`), que
los agentes no ven.

## Detener, iniciar, revivir

Panel: **Detener**, **Iniciar** y **Revivir** en la tarjeta de la box.

```bash
docker exec trumanbox trumanbox down ads      # la detiene; queda detenida hasta que la inicies
docker exec trumanbox trumanbox up ads        # la inicia
docker exec trumanbox trumanbox revive ads    # reinicia solo lo que está caído
```

`up` y `down` sin nombre actúan sobre todas las boxes. Una box detenida no usa memoria, conserva su perfil y
queda detenida hasta que la inicies (una box dormida, más abajo, despierta sola).

TrumanBox revisa cada box cada pocos segundos y reinicia lo que se haya caído, así que **Revivir** casi nunca
hace falta a mano. Los agentes tienen el mismo botón como herramienta: `box_revive`.

## Dormir

Una box que nadie ha usado en 30 minutos se duerme: su navegador se cierra y libera la memoria, mientras su
pantalla y su RDP siguen arriba. Las sesiones de los sitios se conservan, porque viven en el perfil, en el
disco. La box despierta sola con el siguiente uso: cualquier llamada de un agente, una persona que abre el visor
o se conecta por RDP, o **Despertar** en su tarjeta.

- **Cuánto ahorra.** En una medición, una box con tres pestañas pasó de cerca de 440 MB despierta a cerca de
  15 MB dormida.
- **Qué tan rápido despierta.** Cerca de medio segundo hasta que el navegador responde, más lo que tarden las
  páginas en cargar. Por RDP ves primero la pantalla vacía por un momento.
- **Qué vuelve.** Las ventanas que estaban abiertas, con la sesión iniciada y recargadas. Un formulario a medio
  llenar o la posición en la página no se conservan.
- **Qué mantiene despierta una box.** Una persona conectada a su pantalla, o una sesión de agente con ventanas
  abiertas. Una box nunca se duerme mientras un agente está en medio de algo.

Para cambiarlo:

- Por box: **Ajustes** → **Dormir sin uso**, en minutos. `0` significa que la box no duerme nunca.
- Para toda la instalación: `-e TRUMANBOX_IDLE_SLEEP_MINUTES=60` (o `0` para apagar el dormir).
- A mano: `docker exec trumanbox trumanbox sleep ads`.

## Restablecer una box

Borra el contenido de una box y la deja como nueva: se eliminan las sesiones, cookies, historial, descargas y
archivos que generaron las herramientas; se conservan el nombre, el propósito, la autonomía, el ajuste para
dormir, el puerto RDP y la contraseña RDP, así que nada de lo que apunta a la box tiene que cambiar. Los agentes
que trabajan en ella se desconectan, y la box vuelve dormida hasta su primer uso.

- Panel: **Eliminar** en la tarjeta de la box, luego **Restablecer box** en "O empezar de cero", y un clic más
  para confirmar.
- Línea de comandos: `docker exec trumanbox trumanbox reset ads`.

No se puede deshacer. Los agentes no pueden hacerlo: ninguna herramienta MCP restablece ni borra una box.

## Borrar una box

Panel: **Eliminar**. Por defecto la box desaparece de la bahía pero **su perfil de navegador queda en el
disco**, así que crear después una box con el mismo nombre trae de vuelta las sesiones. Marca **Eliminar también
el perfil del navegador** para borrar sesiones, cookies y descargas de forma definitiva.

```bash
docker exec trumanbox trumanbox rm ads            # conserva el perfil
docker exec trumanbox trumanbox rm ads --purge    # borra perfil, descargas y archivos generados; no se puede deshacer
```

## Dónde viven los datos

Todo está en el volumen de Docker `trumanbox-data`, montado en `/data` dentro del contenedor:

```
/data/config.toml              boxes y ajustes
/data/secrets.json             hash de la contraseña de administrador, token de agente, contraseñas de las boxes
/data/boxes/<nombre>/profile/    el perfil del navegador: cookies, sesiones, almacenamiento de los sitios
/data/boxes/<nombre>/downloads/  lo que descarga el navegador
/data/boxes/<nombre>/output/     capturas, PDF y archivos que escriben las herramientas de los agentes
/data/boxes/<nombre>/state/      estado de ejecución y registros
/data/boxes/<nombre>/memory.json los sitios y notas de la box, y lo aprendido (sitios vistos, sesiones)
```

Para sacar un archivo de una box:

```bash
docker cp trumanbox:/data/boxes/work/downloads/informe.pdf .
```

## Contraseñas y token

| Secreto | Dónde se ve | Cómo se cambia |
|---|---|---|
| Contraseña de administrador (panel y visor) | La elegiste en el asistente | `docker exec -it trumanbox trumanbox passwd` (cierra la sesión de todos) |
| Token de agente (todas las boxes) | Panel → **Conecta tu agente**, o `docker exec trumanbox trumanbox token` | `docker exec trumanbox trumanbox token --rotate`, y luego actualizar cada agente |
| Token de box (algunas boxes) | Se muestra una vez, al crearlo: `docker exec trumanbox trumanbox token add <box>` | `trumanbox token revoke <id>`, y crear otro |
| Contraseña de la box (RDP) | Panel → **Conectar** en la box | Se genera por box, de 8 caracteres |

### Un token solo para algunas boxes

El token de agente llega a todas las boxes. Para darle a un agente solo las boxes que su trabajo necesita, crea
un **token de box**:

```bash
docker exec trumanbox trumanbox token add shop                    # una box
docker exec trumanbox trumanbox token add shop ads --label "agente de anuncios"
docker exec trumanbox trumanbox token list                         # id, boxes, etiqueta; nunca el token
docker exec trumanbox trumanbox token revoke 3f9a1c2e              # se rechaza desde la llamada siguiente
```

`token add` imprime el token una sola vez, con la línea que conecta Claude Code (`--json` agrega los demás
clientes). El agente se conecta igual que con el token principal, al mismo servidor `trumanbox`: solo cambia el
token. Con un token de box el agente ve solo esas boxes (las demás no existen para él), no puede crear boxes y
sí puede usar, describir, ajustar, despertar y dormir las suyas. Borrar una box la saca de todos los tokens, así
que una box creada después con el mismo nombre no queda al alcance de un token viejo. Cambiar el token principal
no toca los tokens de box. El panel todavía no lista los tokens de box; la API sí (`GET /api/tokens`).

## Respaldar y restaurar

El volumen es la instalación completa. También guarda tus sesiones, así que **trata un respaldo como un archivo
lleno de contraseñas**: guárdalo cifrado.

Respaldar (primero detén, para que los navegadores escriban sus cookies en el disco):

```bash
docker stop trumanbox
docker run --rm -v trumanbox-data:/data:ro -v "$PWD":/backup busybox \
  tar czf /backup/trumanbox-backup.tgz -C /data .
docker start trumanbox
```

Restaurar, en un volumen vacío, en esta máquina o en otra:

```bash
docker run --rm -v trumanbox-data:/data -v "$PWD":/backup busybox \
  tar xzf /backup/trumanbox-backup.tgz -C /data
# y luego el mismo docker run que usaste para instalar
```

Mudarse a otro servidor es un respaldo allá y una restauración acá. Los sitios pueden pedirte iniciar sesión de
nuevo al ver una dirección distinta; esa decisión es de ellos y un respaldo no la puede llevar consigo.

## Ajustes

La mayoría de los ajustes también vive en un archivo que puedes editar desde el panel (**Ajustes**), con
`trumanbox settings` o a mano: ver [settings.md](settings.md), que además explica el registro de actividad. Las
variables de entorno de abajo ganan sobre el archivo. Se definen con `-e` en `docker run` (o en `environment:` con Compose):

| Variable | Por defecto | Qué es |
|---|---|---|
| `TRUMANBOX_SCREEN` | `1600x1000` | Tamaño de la pantalla de todas las boxes |
| `TRUMANBOX_IDLE_SLEEP_MINUTES` | `30` | Minutos sin uso antes de que una box se duerma; `0` apaga el dormir |
| `TRUMANBOX_BROWSER` | `chromium` | `chrome`, o una ruta absoluta, para usar otro navegador que agregaste a la imagen |
| `TRUMANBOX_PACE` | vacío | `fast` apaga el ritmo natural en todas las boxes (ver [Ritmo natural](#ritmo-natural)) |
| `TZ` | UTC | Zona horaria dentro de las boxes, por ejemplo `America/Santiago` |
| `TRUMANBOX_PUBLIC_HOST` | `localhost` | Nombre con que personas y agentes llegan a este equipo; aparece en enlaces y comandos |
| `TRUMANBOX_PUBLIC_PORT` | `6900` | Puerto del panel en el equipo, si lo publicas en otro |
| `TRUMANBOX_PUBLIC_RDP_BASE` | `3389` | El puerto RDP de la box N en el equipo es este número más N |
| `TRUMANBOX_PUBLIC_SCHEME` | `http` | `https` cuando hay un proxy con TLS delante del panel |
| `TRUMANBOX_ALLOWED_ORIGINS` | vacío | Orígenes de navegador adicionales que pueden llamar a la API y a MCP, separados por comas |
