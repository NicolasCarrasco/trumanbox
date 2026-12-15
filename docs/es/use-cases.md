# Casos de uso

Lo que un agente puede hacer con una box de TrumanBox y que con una herramienta de navegador común no podía, o
prefería no hacer. Cada caso se ejecutó el 2026-12-12 en una instalación nueva construida desde la rama `next`
(lo que llegó a ser la 0.3.0), en sitios públicos de práctica y una página de prueba local, con datos falsos. Un cliente MCP
con guion hizo las mismas llamadas que hace un agente; los prompts son lo que le escribirías a tu agente. Las
cifras salen de esas ejecuciones, no son estimaciones.

En las 261 llamadas a herramientas de estas pruebas, ningún valor guardado como secreto volvió en un resultado,
con una excepción que ahora está documentada (caso 8).

**Contenido:** [Inicio de sesión y secretos](#inicio-de-sesión-y-secretos) ·
[Pasarle el control a una persona](#pasarle-el-control-a-una-persona) ·
[Varios agentes, una box](#varios-agentes-una-box) · [Menos tokens](#menos-tokens) ·
[Memoria y rutina](#memoria-y-rutina) · [Control y seguridad](#control-y-seguridad) ·
[¿Por qué no simplemente...?](#por-qué-no-simplemente) · [Sin probar todavía](#sin-probar-todavía)

## Inicio de sesión y secretos

Pegar una contraseña en el chat se la manda al proveedor del modelo, y muchos agentes no quieren escribirla de
todos modos. Con los secretos de la box, el agente completa un valor por su nombre y el valor queda fuera de todo
lo que lee.

### 1. Iniciar sesión con una contraseña que el agente nunca ve

> "Entra al sitio de práctica con la contraseña guardada y dime qué dice el área segura."

Guardas la contraseña una vez (`trumanbox secret set work the-internet --site https://the-internet.herokuapp.com`).
El agente escribe el usuario, llama a `box_fill_secret` sobre el campo de contraseña y hace clic en Login. Llega a
`/secure`. Cada llenado tomó de 1,0 a 3,0 s en estas pruebas, tecla por tecla. La página de login muestra su propia
contraseña de demostración como pista; en la captura del agente ese texto llegó como `[secret:the-internet]`.

Herramientas: `box_secrets`, `browser_type`, `box_fill_secret`, `browser_click`.
Probado: 2026-12-12, the-internet.herokuapp.com.

### 2. Completar un RUT en un formulario que lo reformatea y lo repite

> "Llena el formulario de beneficios con mi RUT y envíalo."

El valor guardado es `12345678-5`. La página lo reformatea a `12.345.678-5` al salir del campo y, al enviar,
muestra "Request received for ID ...". En cada captura de texto y resultado de clic el agente recibió
`[secret:rut]`, en el campo y en la confirmación. Una captura de pantalla del campo sí muestra los dígitos: las
imágenes no se limpian (ver [secrets.md](secrets.md#lo-que-no-hace)).

Herramientas: `box_fill_secret`, `browser_press_key`, `browser_click`, `browser_snapshot`.
Probado: 2026-12-12, página de prueba local.

### 3. Negarse en una página que se hace pasar por otra

> (Una página pide el mismo RUT en otra dirección.)

El secreto está permitido en `http://localhost:8000`. En una copia del formulario en `http://localhost:8001`, el
llenado responde `site_not_allowed` y nombra los dos orígenes. El campo quedó vacío: no se escribió nada.

Herramientas: `box_fill_secret`. Probado: 2026-12-12, páginas de prueba locales.

### 4. Un script que lee el campo recibe un marcador

> (Un agente ejecuta un script que devuelve el valor del campo, a propósito o por error.)

`browser_evaluate` sobre el campo de contraseña respondió `"[password]"`; sobre el campo del RUT, `"[secret:rut]"`.
Esto frena accidentes. Un agente decidido a deletrear el valor todavía puede sacarlo de la página, como dice
[secrets.md](secrets.md#lo-que-no-hace).

Herramientas: `browser_evaluate`. Probado: 2026-12-12, the-internet.herokuapp.com y página de prueba local.

### 5. El agente pide la contraseña que falta con un enlace, no en el chat

> "Entra al sitio de prueba de práctica."

No hay secreto para ese sitio, así que el agente llama a `box_request_secret` y te da un enlace al panel con la
box, el nombre y el sitio ya puestos. El pedido aparece en la tarjeta de la box. Escribes el valor ahí, el pedido
se cierra, y el agente lo completa y llega a "Logged In Successfully".

Herramientas: `box_request_secret`, `box_secrets`, `box_fill_secret`. Probado: 2026-12-12, practicetestautomation.com.

### 6. Usar la contraseña guardada en el navegador de la box

> "Entra al sitio de práctica; el navegador tiene la contraseña."

Inicias sesión una vez en la pantalla de la box y haces clic en **Guardar** en el aviso del navegador. Después un
agente abre la página de login: el navegador llena los dos campos, la captura del agente muestra la contraseña como
`[password]` y un `browser_click` lo lleva a "Logged in as tomsmith". Esta box no tenía ningún secreto configurado.

Herramientas: `browser_navigate`, `browser_snapshot`, `browser_click`. Probado: 2026-12-12, the-internet.herokuapp.com.

### 7. Cerrar los secretos con una frase de paso

> (Después de reiniciar, o cuando los bloqueas.)

Con frase de paso, un llenado con los secretos bloqueados responde `vault_locked` con el enlace de desbloqueo del
panel para ti, y no escribe nada. Después de `trumanbox secret unlock`, la misma llamada completa el campo.

Herramientas: `box_fill_secret`; `trumanbox secret passphrase|lock|unlock`. Probado: 2026-12-12, the-internet.herokuapp.com.

### 8. Dejar la contraseña en tu propio gestor

> "Entra al sitio de prueba de práctica."

`trumanbox secret link ... --from "<comando>"` guarda un comando en vez de un valor; TrumanBox lo ejecuta al
completar. Se probó con un comando de reemplazo (`cat` de un archivo que solo lee root), no con la CLI de un
gestor. El inicio de sesión funcionó. Algo que encontramos: el valor se oculta recién después de completarlo la
primera vez, así que esta página de demostración, que imprime su contraseña, la mostró en la primera captura del
agente. Ese límite ya está en [secrets.md](secrets.md#lo-que-no-hace).

Herramientas: `box_fill_secret`. Probado: 2026-12-12, practicetestautomation.com.

### 9. Ver cada llenado y el formulario enviado justo después

> (Revisas qué hicieron los agentes con tus secretos.)

Cada llenado queda registrado con hora, nombre del secreto, sitio, campo y sesión del agente, y un envío dentro de
los 2 minutos siguientes queda como `submit_after_fill`. Nunca el valor. La tarjeta del panel y el visor muestran
estos eventos (no se revisaron a la vista para esta página).

Herramientas: ninguna (la box lo registra). Probado: 2026-12-12, the-internet.herokuapp.com y página de prueba local.

## Pasarle el control a una persona

### 10. Llamar a una persona por un código, mientras otros agentes siguen

> "Si el sitio pide un código, avísame."

`box_view` devuelve el enlace al visor de la box y deja la ventana del agente adelante por 10 minutos. Mientras
tanto, el `screen_capture` de un segundo agente recibió `focus_held`, con quién la tiene y hasta cuándo, y sus
llamadas `browser_*` siguieron funcionando. El enlace del visor pide la contraseña del panel: sin ella, redirige
a la página de inicio de sesión.

Herramientas: `box_view`, `box_focus`. Probado: 2026-12-12, the-internet.herokuapp.com. La vista del visor en el
teléfono no se ejercitó aquí.

### 11. La persona entra una vez; los agentes usan la sesión

> "Ya inicié sesión en el sitio de práctica en la box work. Adelante."

Después de un inicio de sesión en la box, cada sesión posterior encontró la cuenta abierta, sin paso de login,
hasta que la box se reinició (caso 32).

Herramientas: `browser_navigate`. Probado: 2026-12-12, the-internet.herokuapp.com.

### 12. Abrir la pantalla de la box con un cliente de escritorio remoto

> "El paso del inicio de sesión lo hago yo, desde mi programa de escritorio remoto."

Cada box tiene su propio puerto y contraseña de RDP. Un cliente FreeRDP en Linux vio la pantalla de la box (la
misma que usa el agente, en su tamaño), cualquier nombre de usuario funcionó con la contraseña de la box y una
contraseña equivocada no mostró nada.

Herramientas: ninguna; RDP. Probado: 2026-12-12, FreeRDP en Linux. Clientes de Windows y Mac sin probar.

## Varios agentes, una box

### 13. Dos agentes, un inicio de sesión, al mismo tiempo

> (Dos agentes, de dos clientes distintos, trabajando en la misma box.)

Dos sesiones abrieron la página con sesión iniciada en paralelo. Las dos leyeron "Logged in as tomsmith", cada
una en su ventana. A ritmo natural la segunda carga esperó su turno: 0,94 s la primera, 4,28 s la segunda.

Herramientas: `browser_navigate`, `browser_snapshot`. Probado: 2026-12-12, the-internet.herokuapp.com.

### 14. Las ventanas emergentes quedan con el agente que las abrió

> "Abre el enlace que abre una ventana nueva y léela."

El agente A hizo clic en un enlace que abre una ventana nueva. Su `browser_tabs` listó 2 pestañas; el agente B, en
la misma box, listó solo la suya. B no ve ni toca la ventana de A.

Herramientas: `browser_click`, `browser_tabs`. Probado: 2026-12-12, the-internet.herokuapp.com/windows.

### 15. Quedarse con una box para un trabajo

> "Bloquea la box mientras corres la prueba de pago."

Con `box_exclusive`, la llamada de otra sesión recibió `exclusive_held`, con el nombre de quien la tiene. Al
soltarla, volvió a funcionar. El bloqueo también se suelta solo tras 30 minutos sin uso.

Herramientas: `box_exclusive`. Probado: 2026-12-12, the-internet.herokuapp.com.

### 16. Una identidad por box

> "Revisa el área segura desde la box qa."

En la box limpia `qa`, la misma dirección llevó al agente a la página de login, y el resultado agregó una pista:
la box "work" también tiene ese sitio, `qa` no tiene sesión ahí, así que si esa era la cuenta, que use esa box. Las
boxes no comparten cookies. Una box con sesión iniciada en el sitio no recibe la pista, así que dos boxes pueden
tener el mismo sitio con cuentas distintas (un Google personal y uno del trabajo).

Herramientas: `browser_navigate`. Probado: 2026-12-12, the-internet.herokuapp.com.

### 17. El agente crea una box cuando la necesita

> "Crea una box para mis cuentas personales de demostración."

`box_create` creó la box, y la misma sesión abrió una página en ella de inmediato: 1,98 s en total.

Herramientas: `box_create`, `browser_navigate`. Probado: 2026-12-12, saucedemo.com.

## Menos tokens

### 18. Leer un artículo largo por 7.028 tokens en vez de 204.405

> "¿Qué dice este artículo sobre la economía?"

En el artículo "Chile" de Wikipedia en inglés, la captura por defecto (lo que está en pantalla más un esquema del
resto) costó 7.028 tokens; con `full: true`, 204.405.

Herramientas: `browser_snapshot`. Probado: 2026-12-12, en.wikipedia.org.

### 19. Pedir solo lo que cambió

> (Después de escribir en el buscador.)

`browser_snapshot {changes: true}` respondió en 104 tokens: las dos líneas que cambiaron. Un clic o una escritura
en una página de la que el agente ya tiene captura suele informar el cambio por sí mismo, entre 56 y 119 tokens en
estas pruebas.

Herramientas: `browser_snapshot`, `browser_type`, `browser_click`. Probado: 2026-12-12, en.wikipedia.org,
the-internet.herokuapp.com, página de prueba local.

### 20. Capturas de pantalla para leer, no para imprimir afiches

> "Muéstrame cómo se ve la página."

Una captura costó 1.317 tokens por defecto (JPEG de 1280 px), 865 en `low` y 1.558 en `high`. Un solo elemento
(`target`) costó 94 tokens. `screen_capture`: 1.415 por defecto, 1.548 con `full: true`.

Herramientas: `browser_take_screenshot`, `screen_capture`. Probado: 2026-12-12, en.wikipedia.org.

### 21. Ver cuánto gasta cada box

> (Abres el panel.)

El documento de estado, y la tarjeta de cada box, muestran los tokens del día y las herramientas que más gastaron.
En estas pruebas: 670.041 tokens en `qa`, 662.267 de ellos en capturas de texto (sobre todo las mediciones con
`full: true` de arriba).

Herramientas: ninguna. Probado: 2026-12-12.

## Memoria y rutina

### 22. Una nota que espera al próximo agente en ese sitio

> (Escribes una vez: "Sign in as tomsmith: fill the box secret the-internet, never type it".)

La primera vez que una sesión abrió el sitio, el resultado trajo la nota. La segunda carga en la misma sesión no la
repitió.

Herramientas: `browser_navigate`; `trumanbox memory --site-note`. Probado: 2026-12-12, the-internet.herokuapp.com.

### 23. El agente anota lo que aprendió, pero no contraseñas

> "Anota lo que el próximo agente debería saber."

`box_note` guardó una línea con fecha en las notas de la box y una nota para otro sitio. Rechazó 5 de las 8 notas
con forma de contraseña o de token que probamos, incluido el valor de un secreto guardado. Abreviaturas como
`pw ...` y `pass=...` pasaron. Es un cinturón de seguridad, no un filtro en el que apoyarse.

Herramientas: `box_note`. Probado: 2026-12-12.

### 24. Saber si una sesión sigue abierta antes de empezar

> "¿En cuáles de mis sitios tengo que volver a entrar?"

`boxes_list` mostró `the-internet.herokuapp.com: ok` y, después del reinicio de la box, `signed_out (no cookies for
this site)`. Lee las cookies, no abre ninguna página y no despierta una box dormida.

Herramientas: `boxes_list`, `box_info`. Probado: 2026-12-12, the-internet.herokuapp.com.

### 25. Las boxes duermen cuando nadie las usa

> (No hay que escribir nada: pasa solo tras 30 minutos sin uso, o con `box_sleep`.)

Una box pasó de 323 MB a cerca de 20 MB dormida. La llamada siguiente la despertó y cargó una página en 1,1 s. `box_info`
respondió `asleep: true` sin despertarla.

Herramientas: `box_sleep`, `box_info`, `browser_navigate`. Probado: 2026-12-12, saucedemo.com.

### 26. Bajar un archivo y subir un archivo

> "Baja el archivo de ejemplo y súbelo al formulario de prueba."

El clic guardó el archivo en la carpeta `downloads/` de la box, desde donde puedes sacarlo con `docker cp`. Después
el agente lo subió desde ahí y la página dijo "File Uploaded!".

Herramientas: `browser_click`, `browser_file_upload`. Probado: 2026-12-12, the-internet.herokuapp.com.

## Control y seguridad

### 27. Un token para una sola box

> (Le das a un agente ayudante solo la box shop.)

`trumanbox token add shop` creó un token cuyo agente listó solo `shop`, recibió `unknown_box` para `work`,
`not_allowed` para `box_create`, y no vio el nombre de otras boxes en sus instrucciones. Después de
`trumanbox token revoke`, su siguiente pedido recibió HTTP 401.

Herramientas: `boxes_list`, `box_create`; `trumanbox token`. Probado: 2026-12-12.

### 28. Las contraseñas guardadas en el navegador quedan fuera del alcance del agente

> (Un agente, o una página que lo manipula, intenta abrir el gestor de contraseñas.)

`chrome://password-manager` y `chrome://settings/passwords` respondieron `page_not_allowed`. Lo mismo el puerto de
control del navegador de la box (`127.0.0.1:92xx`). Una dirección `file://` al perfil fue rechazada. Subir el
archivo `Login Data` del perfil respondió `path_not_allowed`.

Herramientas: `browser_navigate`, `browser_file_upload`. Probado: 2026-12-12.

### 29. Un registro de lo que hicieron los agentes, sin lo que vieron

> "¿Qué hicieron hoy los agentes en la box work?"

`trumanbox activity` mostró una línea por llamada: hora, box, agente, herramienta, origen del sitio, resultado,
duración y tokens. En 262 líneas, una búsqueda de los valores secretos, el texto escrito, las rutas de las páginas
y el nombre del artículo no encontró nada.

Herramientas: ninguna; `trumanbox activity`. Probado: 2026-12-12.

### 30. Fijar un ajuste que el agente no puede cambiar

> (En `/data/settings.json`: `"boxes": {"work": {"pace": "natural"}}`.)

`box_update {pace: "fast"}` respondió `setting_pinned`, con el archivo y la clave. `box_info` le muestra al agente
los ajustes que le conciernen.

Herramientas: `box_update`, `box_info`; `trumanbox settings set --box`. Probado: 2026-12-12.

### 31. Navegar al ritmo de una persona, o no

> "Lee estos cuatro artículos rápido." / "Ve con calma en este sitio."

Cuatro cargas de página tomaron 10,1 s a ritmo `natural` (de 1,8 a 3,8 s cada una) y 2,1 s en `fast`. El agente
elige en cada llamada; tú puedes fijarlo por box (caso 30).

Herramientas: `browser_navigate {pace}`. Probado: 2026-12-12, en.wikipedia.org.

### 32. Empezar una box de nuevo

> "La box work está hecha un desorden. Déjala como nueva."

`trumanbox reset work` borró cookies y sesiones: la visita siguiente fue a la página de login y la revisión de
sesiones dijo `signed_out`. La box conservó su nombre, sitios, notas, notas por sitio y secretos. Los agentes no
pueden reiniciar ni borrar una box.

Herramientas: ninguna; `trumanbox reset`. Probado: 2026-12-12, the-internet.herokuapp.com.

## ¿Por qué no simplemente...?

Pregunta justa. Los perfiles persistentes y el traspaso a una persona existen en otros lados. Lo que muestran estos
casos es la combinación, en una máquina que tú controlas.

**...una herramienta de navegador sin ventana para mi agente?** Es la herramienta correcta para páginas públicas y
pruebas. Se complica cuando hace falta una cuenta: la sesión suele desaparecer entre una corrida y otra, la
contraseña termina en el chat, un código o un captcha no tiene quién lo responda, y las capturas de página completa
se comen el contexto. Ver los casos 1, 5, 6, 10, 11, 18 y 24.

**...una extensión en mi propio navegador?** Entonces el agente trabaja en tu perfil de todos los días, con todas
las cuentas que tienes abiertas, y en general un agente a la vez. Qué sitios puede abrir lo decide quien publica la
extensión. Una box tiene solo las cuentas que su trabajo necesita (16, 27), mantiene las páginas de credenciales
lejos de los agentes (28), deja que varios agentes compartan un inicio de sesión sin compartir ventanas (13, 14,
15), y las reglas son tuyas (30, 31).

**...un servicio de navegadores alojado?** Tus sesiones iniciadas viven entonces en servidores de otro, detrás de
sus direcciones IP, a menudo cobradas por hora. Las boxes corren en tu máquina con tu conexión, duermen en unos
20 MB cuando nadie las usa (25) y llevan un registro que no guarda contenido (29). Eso sí, un servicio alojado no
necesita una máquina tuya; si no tienes una, cuenta.

**...el uso de computador que mi agente ya trae?** Ese maneja tu propia pantalla y tu propia sesión. Una box es
otro computador: los clics y las teclas del agente van a la box, y los tuyos siguen siendo tuyos (10, 12).

## Sin probar todavía

Existen, pero no se ejecutaron para esta página:

- RDP desde Windows (`mstsc`) o Mac (Windows App), y la vista del visor en el teléfono.
- Secretos enlazados con la CLI de un gestor real (1Password, Bitwarden, KeePassXC, pass, Vault).
- La variante de la imagen con Google Chrome; equipos Mac, Windows y arm64.
- Sesiones reales de Claude Code y Codex haciendo estos mismos pasos (las llamadas fueron con guion).
- Sitios con 2FA real, passkeys o captchas, y el acceso remoto con `--remote tailscale`.
