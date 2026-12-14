# Preguntas frecuentes

## ¿Qué es exactamente una box?

Un usuario de Linux, una pantalla virtual y un Chromium con su propio perfil, dentro del contenedor de
TrumanBox. Desde afuera se comporta como un computador pequeño: tiene una pantalla que puedes mirar, teclado y
mouse, un navegador que conserva las sesiones y una carpeta de descargas.

## ¿Hay un contenedor por agente?

No. Un contenedor tiene muchas boxes. Cada box es su propio usuario de Linux con su pantalla, su navegador y su
perfil, así que los agentes en boxes distintas no se ven entre sí. Es mucho más liviano que un contenedor por
agente, y cualquier cantidad de agentes puede usar las mismas boxes.

## ¿Esto no lo hace ya la app de escritorio de Claude, o Codex?

Para una tarea a la vez, sí, y si eso te alcanza no necesitas TrumanBox. Es para el caso que no cubren: varios
agentes trabajando al mismo tiempo, cada uno en su computador aislado con sus propias cuentas, en una máquina
que queda encendida, sin ocupar tu pantalla ni tu mouse. Las mismas boxes sirven para Claude Code, Codex o
cualquier otro cliente MCP.

Lo que tienes acá y un navegador incorporado no te da:

- **Cuentas separadas, lado a lado.** Trabajo, personal y cada cliente viven en boxes distintas. Un agente en
  una no llega a las otras.
- **Pestañas con dueño.** Varios agentes comparten una box sin ver ni cerrar las pestañas del otro.
- **Un escritorio completo, no una pestaña.** Mouse y teclado reales en una pantalla real, carpeta de
  descargas y escritorio remoto (RDP) para ti.
- **No vive en tu notebook.** Ponlo en un servidor y las boxes siguen encendidas, con la sesión iniciada,
  cuando cierras la tapa. Miras o entras desde cualquier navegador, incluido el teléfono.
- **Cualquier agente.** Las mismas boxes sirven para Claude Code, Codex y cualquier otro cliente MCP.

Un caso concreto: un agente saca facturas del portal de un proveedor en la box del trabajo, otro revisa la
cuenta de anuncios de un cliente en la box de ese cliente, y un tercero responde mensajes en otra box. Todo a
la vez, mientras tú usas tu navegador. Cuando un sitio pide un código, lo escribes desde el teléfono y el
agente sigue.

## ¿Se envía algo a la nube?

No. TrumanBox corre en tu máquina o en tu servidor, y TrumanBox por sí mismo no se comunica con nadie: no hay
cuenta ni telemetría. El único tráfico es el de los navegadores de tus boxes, más el de tus agentes hablando
con su proveedor de modelos, como siempre, más el panel preguntándole a GitHub desde tu navegador, una vez al
día, si hay una versión nueva ([se puede apagar](updating.md#hay-una-versión-nueva)). Las capturas y el contenido de las páginas que lee un agente llegan
al modelo de ese agente, igual que cualquier otra cosa que lea.

## ¿Qué agentes funcionan?

Claude Code, en la terminal y en la aplicación de escritorio, y Codex CLI: los dos están probados de punta a
punta y el instalador los conecta. TrumanBox habla MCP estándar por HTTP con un token, así que cualquier otro
cliente que admita un servidor MCP remoto puede usar el JSON genérico de
[Conecta tu agente](connect-your-agent.md#cualquier-otro-cliente); el proyecto todavía no los prueba. ChatGPT
necesita una dirección pública y llega con el túnel administrado de la hoja de ruta.

## ¿Mi agente puede usar un perfil de Chrome con la sesión iniciada? ¿Puedo importar el mío?

Eso es una box: un perfil de Chromium persistente, con sus propias cookies y sesiones, que Claude Code, Codex o
cualquier cliente MCP puede usar, y que varios agentes pueden compartir a la vez. Lo llenas iniciando sesión a
mano, una vez, en el visor web o por RDP ([iniciar sesión](logging-in.md)). No se puede importar un perfil de
Chrome existente: nada de tu navegador de todos los días llega a la box, así que el agente solo ve las cuentas
que pusiste ahí.

## ¿Chromium o Chrome? ¿Funciona el video con DRM?

Chromium por defecto: el paquete `chromium` de Debian, una compilación común, que se actualiza al reconstruir
la imagen. Viene sin Widevine, así que lo esperable es que el video protegido con DRM no se reproduzca. Google
Chrome es opcional: agrégalo a la imagen y define `TRUMANBOX_BROWSER=chrome`.

## ¿Cuántas boxes puedo correr?

Hasta 10 por contenedor. El límite real es la memoria: como regla práctica, calcula 2 GB para la primera box y
1 GB por cada una adicional. Medido en el sistema del que nació TrumanBox, una box sin uso ocupa entre 110 y
360 MB, y una con pestañas pesadas, entre 1 y 2 GB.

## ¿Cómo crece la memoria al sumar agentes?

Pagas por las boxes despiertas, no por las que existen. Las boxes nacen dormidas y se vuelven a dormir cuando
nadie las usa. Medido en una box con tres pestañas: cerca de 434 MB despierta, cerca de 15 MB dormida, y cerca de
medio segundo para despertar hasta que el navegador responde. Varios agentes que comparten una box comparten su
navegador: suman pestañas, no navegadores.

## ¿Qué pasa con una box que nadie está usando?

Se duerme a los 30 minutos: su navegador se cierra y libera la memoria, y las sesiones quedan en disco. En una
medición, una box con tres pestañas pasó de cerca de 434 MB a cerca de 15 MB. Cualquier llamada de un agente,
abrir el visor, conectarse por RDP o **Despertar** la trae de vuelta en cerca de medio segundo, con sus pestañas
recargadas (un formulario a medio llenar no se conserva). El límite se cambia por box o para toda la
instalación: [Boxes](boxes.md#dormir).

## ¿Pueden varios agentes compartir una box?

Sí. Cada sesión de agente trabaja en sus ventanas y no puede ver ni tocar las pestañas de otra; las ventanas
emergentes son de la sesión que las abrió. Eso sí, comparten las cuentas de la box, así que actúan como la misma
persona. El mouse y el teclado reales también se comparten, y los agentes se turnan solos para usarlos.

## ¿Conviene usar una sola box para todo?

No. Una box por identidad o por rol: las cuentas del trabajo, las personales, una limpia para pruebas, una por
cliente. Evita que un agente use la cuenta equivocada, y borrar una box elimina exactamente una identidad.

## ¿Cómo dejo una box limpia, como nueva?

Restablécela. Un paso, un par de segundos:

```bash
docker exec trumanbox trumanbox reset ads    # borra sesiones, cookies, historial y descargas; no se puede deshacer
```

En el panel: **Eliminar** en la tarjeta de la box, luego **Restablecer box** en "O empezar de cero", y confirma.
La box vuelve vacía, con el mismo nombre, propósito, autonomía, puerto RDP y contraseña RDP, dormida hasta su
primer uso. Los agentes que trabajaban en ella se desconectan. Los agentes no pueden hacerlo por su cuenta: no hay
herramienta MCP para restablecer ni borrar una box. Ver [Boxes](boxes.md#restablecer-una-box).

## ¿Las sesiones sobreviven a reiniciar el contenedor?

Sí. Los perfiles viven en el volumen `trumanbox-data`, así que `docker restart`, un reinicio de la máquina o una
actualización de la imagen los conservan. Cuando el contenedor se detiene, primero se cierra Chromium de forma
limpia, que es cuando escribe en disco las cookies recientes. Una box que estaba despierta vuelve con las
pestañas que una persona dejó abiertas.

## ¿Qué hace el agente cuando se topa con un inicio de sesión, un código o un captcha?

Trabaja la página con las mismas herramientas que cualquier otra. Cuando se queda atascado, o necesita algo que
solo tú tienes (una contraseña, un código en tu teléfono), te la entrega: `box_view` trae su ventana al frente y
te da el enlace del visor y la dirección RDP; tú haces ese paso y el agente sigue en la misma pestaña, con la
misma sesión. Nada se reinicia. TrumanBox no trae solucionador de captchas ni camuflaje.

## ¿Puede un agente hacer daño?

Un agente en una box puede hacer todo lo que pueden hacer las cuentas con sesión ahí. Cada box tiene un ajuste
de autonomía: *pregunta primero* le indica al agente que te consulte antes de enviar, pagar, publicar o borrar,
y *total* le indica que siga adelante. Es una instrucción que el agente lee, no un candado. El control firme es
qué cuentas pones en qué box. Más en [Usar TrumanBox con seguridad](security.md).

## Si un agente queda comprometido, ¿llega a todas mis cuentas?

Con el token de agente principal, sí: ese token llega a todas las boxes. Por eso conviene darle a cada agente un
**token de box** que llegue solo a las boxes que su trabajo necesita
(`docker exec trumanbox trumanbox token add shop`). Un agente con ese token no ve las demás boxes, ni por MCP ni
por la API, y no puede crear boxes nuevas. Si una página maliciosa lo desvía, o el token se filtra, el daño se
queda en las cuentas de esas boxes; revoca el token con `trumanbox token revoke <id>` y
[restablece](#cómo-dejo-una-box-limpia-como-nueva) la box si quieres partir de cero. Las cuentas que pones en
cada box siguen siendo el límite firme. Ver [Un token por agente](security.md#un-token-por-agente).

## ¿Los sitios lo detectan como automatización?

TrumanBox no intenta esconderse. Es un Chromium sin modificar, en una pantalla común, con tu sesión de siempre, manejado
por el protocolo de DevTools. Los términos de cada sitio valen para ti, hagas clic tú o tu agente.

## ¿Los sitios van a bloquear a mi agente?

A veces, y nada garantiza que no. Lo que ayuda: una box es un navegador de verdad, con tu sesión y tu propia
IP, y por defecto navega al ritmo de una persona ([Ritmo natural](boxes.md#ritmo-natural)): unos segundos
entre páginas, un momento antes de cada clic, el tiempo de escribir. Muchas veces esa es la diferencia entre un
script que recibe un 403 y una box que lee la misma página. Si un sitio igual pone reparos (una página de
"tráfico inusual", un captcha que vuelve, un 403 o 429), al agente se le indica detenerse y pedirte ayuda con
el enlace del visor en vez de reintentar. TrumanBox no trae trucos para no ser detectado ni resolvedores de
captchas.

## ¿Qué hace con robots.txt?

Nada especial. Una box es un navegador común: abre lo que el agente le pide, igual que si tú escribieras la
dirección, y no lee ni aplica robots.txt. Respetar los términos de cada sitio, y robots.txt si lo usas para
recorrer sitios, le corresponde a quien lo usa.

## ¿Funciona en Ubuntu, en Windows o WSL, en Mac, en una Raspberry Pi?

Linux amd64 con Docker Engine es el camino principal y está probado; Ubuntu no se distingue de cualquier otra
distribución acá. Windows 11 con Docker Desktop, que corre sobre WSL2, también está probado: instalación, panel,
visor y agentes. El RDP desde Windows con `mstsc` todavía no se prueba. La imagen
para macOS y arm64 (Apple Silicon, placas y servidores ARM) está publicada desde la 0.2.0, pero todavía sin
probar en una máquina real. Si pruebas una, cuéntanos cómo te va.

## ¿Se puede correr sin Docker?

El código no exige Docker: es un servicio en Python más Xvnc, xrdp, Chromium y Node. En una máquina Linux se
puede correr nativo, pero ese camino todavía no está documentado, y el aislamiento entre boxes depende de que
el servicio corra como root para crear un usuario por box. Docker es la forma con soporte.

## ¿Cómo actualizo?

Baja la imagen nueva y vuelve a crear el contenedor con el mismo `docker run` con que instalaste. El volumen `trumanbox-data`
conserva las boxes, las sesiones y los secretos. Ver [Inicio rápido](quickstart.md#el-día-a-día).

## ¿Cómo lo mudo a otra máquina?

Respalda el volumen, restáuralo allá y levanta el contenedor. Ver [Boxes](boxes.md#respaldar-y-restaurar).

## ¿Es seguro ponerlo en un VPS?

Sí, si los puertos se quedan en localhost y llegas por un túnel SSH o una red privada, y si el disco está
cifrado o aceptas lo que significa una copia del disco. Ver [Acceso remoto](remote-access.md).

## TrumanBox quedó detenido después de reiniciar el servidor. ¿Por qué?

Pasa en Linux cuando TrumanBox se publica en la dirección de una red privada (Tailscale, WireGuard) en vez de
localhost. Al arrancar, Docker puede partir antes de que esa red tenga su dirección, no logra publicar los
puertos en ella, deja el contenedor detenido y no vuelve a intentarlo. `docker ps -a` lo muestra como `Exited`.

Vuelve a ejecutar el instalador con la opción de acceso remoto, que lo resuelve:

- En Tailscale, `--remote tailscale`: TrumanBox se queda en `127.0.0.1` y Tailscale le reenvía sus puertos, así
  que no hay orden de arranque que pueda fallar.
- En WireGuard u otra red privada, `--bind <dirección>`: el instalador ofrece el ajuste del sistema que permite
  a Docker reservar una dirección que aún no existe (`net.ipv4.ip_nonlocal_bind = 1`).

Las instalaciones que se quedan en `127.0.0.1` (el instalador sin opciones, un túnel SSH, un proxy inverso) no
se ven afectadas. Para recuperarlo ahora, y si el panel sigue sin responder tras reiniciarlo, ver
[Acceso remoto](remote-access.md#si-trumanbox-se-detuvo-tras-un-reinicio).

## ¿Está encendido el sandbox de Chromium?

Depende de cómo levantes el contenedor. Con el `docker run` simple, no: la configuración por defecto de Docker
lo bloquea, y TrumanBox oculta la barra de advertencia que Chromium mostraría. Con el comando recomendado o con
Compose, sí: el perfil `docker/seccomp.json` incluido lo deja correr. `docker exec trumanbox trumanbox status`
imprime cuál es el caso. Ver
[Solución de problemas](troubleshooting.md#el-sandbox-de-chromium-está-apagado).

## ¿Por qué la contraseña de RDP tiene solo 8 caracteres?

El RDP de una box es un puente hacia su pantalla VNC, y la autenticación de VNC solo usa 8 caracteres. La
contraseña es aleatoria y el RDP escucha solo en localhost. Las cuentas de RDP por usuario están en la hoja de
ruta.

## ¿Es gratis? ¿Cuál es la trampa?

Es Apache-2.0 y no hay edición de pago. Lo mantiene una sola persona, y las contribuciones son bienvenidas:
mira [CONTRIBUTING.md](../../CONTRIBUTING.md) (en inglés).

## ¿Por qué el nombre?

Truman es el robot de los dibujos. Cada box es el pequeño mundo donde trabaja, y tú puedes mirar cuando quieras.
