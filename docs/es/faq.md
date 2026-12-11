# Preguntas frecuentes

## ¿Qué es exactamente una box?

Un usuario de Linux, una pantalla virtual y un Chromium con su propio perfil, dentro del contenedor de
TrumanBox. Desde afuera se comporta como un computador pequeño: tiene una pantalla que puedes mirar, teclado y
mouse, un navegador que conserva las sesiones y una carpeta de descargas.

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
con su proveedor de modelos, como siempre. Las capturas y el contenido de las páginas que lee un agente llegan
al modelo de ese agente, igual que cualquier otra cosa que lea.

## ¿Qué agentes funcionan?

Claude Code, en la terminal y en la aplicación de escritorio, y Codex CLI: los dos están probados de punta a
punta y el instalador los conecta. TrumanBox habla MCP estándar por HTTP con un token, así que cualquier otro
cliente que admita un servidor MCP remoto puede usar el JSON genérico de
[Conecta tu agente](connect-your-agent.md#cualquier-otro-cliente); el proyecto todavía no los prueba. ChatGPT
necesita una dirección pública y llega con el túnel administrado de la hoja de ruta.

## ¿Chromium o Chrome? ¿Funciona el video con DRM?

Chromium por defecto: el paquete `chromium` de Debian, una compilación común, que se actualiza al reconstruir
la imagen. Viene sin Widevine, así que lo esperable es que el video protegido con DRM no se reproduzca. Google
Chrome es opcional: agrégalo a la imagen y define `TRUMANBOX_BROWSER=chrome`.

## ¿Cuántas boxes puedo correr?

Hasta 10 por contenedor. El límite real es la memoria: como regla práctica, calcula 2 GB para la primera box y
1 GB por cada una adicional. Medido en el sistema del que nació TrumanBox, una box sin uso ocupa entre 110 y
360 MB, y una con pestañas pesadas, entre 1 y 2 GB.

## ¿Qué pasa con una box que nadie está usando?

Se duerme a los 30 minutos: su navegador se cierra y libera la memoria, y las sesiones quedan en disco. En una
medición, una box con tres pestañas pasó de cerca de 440 MB a cerca de 15 MB. Cualquier llamada de un agente,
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

## ¿Qué hace el agente cuando se topa con un inicio de sesión, un código o un captcha?

Trabaja la página con las mismas herramientas que cualquier otra. Cuando se queda atascado, o necesita algo que
solo tú tienes (una contraseña, un código en tu teléfono), te la entrega: `box_view` trae su ventana al frente y
te da el enlace del visor y la dirección RDP; tú haces ese paso y el agente sigue. TrumanBox no trae
solucionador de captchas ni camuflaje.

## ¿Puede un agente hacer daño?

Un agente en una box puede hacer todo lo que pueden hacer las cuentas con sesión ahí. Cada box tiene un ajuste
de autonomía: *pregunta primero* le indica al agente que te consulte antes de enviar, pagar, publicar o borrar,
y *total* le indica que siga adelante. Es una instrucción que el agente lee, no un candado. El control firme es
qué cuentas pones en qué box.

## ¿Los sitios lo detectan como automatización?

TrumanBox no intenta esconderse. Es un Chromium sin modificar, en una pantalla común, con tu sesión de siempre, manejado
por el protocolo de DevTools. Los términos de cada sitio valen para ti, hagas clic tú o tu agente.

## ¿Funciona en Mac, en Windows, en una Raspberry Pi?

Está probado en Linux (amd64). macOS y Windows con Docker Desktop llegan próximamente, y también arm64 (Apple
Silicon, placas y servidores ARM): todas las dependencias tienen versión arm64, y la primera imagen publicada
la va a incluir. Si pruebas alguno antes, cuéntanos cómo te va.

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
