# Iniciar sesión en los sitios dentro de una box

Una box nueva es como un notebook nuevo: un navegador limpio, sin cuentas. Inicias sesión una vez, a mano, y la
box se acuerda.

## Por el visor web

1. Abre el panel en <http://localhost:6900> y elige **Abrir visor** en la box
   (o entra directo a `http://localhost:6900/viewer/<box>`).
2. Estás viendo la pantalla de la box. Haz clic en la ventana de Chromium, entra al sitio e inicia sesión como
   siempre: contraseña, código de verificación, llave de acceso, "confiar en este dispositivo", todo.
3. Cuando Chromium ofrezca **guardar la contraseña**, responde **Nunca** (o simplemente cierra el globo). No
   la necesitas: la sesión se mantiene con las cookies del sitio. Y una contraseña guardada quedaría en el
   perfil de la box, que no está cifrado en disco.
4. Cuando termines, cierra la pestaña del visor. La box sigue corriendo, con la sesión iniciada.

Consejos para el visor:

- **Pegar**, en la barra, envía texto desde tu computador a la box. Tu navegador no comparte su portapapeles
  con la box, así que por ahí entra una contraseña larga o un código.
- **Ajustar a la ventana** y **Pantalla completa** ayudan en una ventana chica. Para leer letra chica, usa el
  zoom con **−**, **+** y el botón del porcentaje (de 75 a 200 %; el porcentaje vuelve a 100 %): la página se
  desplaza cuando la pantalla es más grande que la ventana, y tu navegador recuerda la elección. El tamaño de
  la pantalla de la box es fijo.
- Si un agente está trabajando en otra box mientras en esta no pasa nada, el visor lo dice y te lleva allá.
- **Muro**, en el panel, muestra todas las boxes despiertas a la vez, actualizadas cerca de una vez por
  segundo. Solo mira: no le quita la pantalla a ningún agente y no despierta nada. Haz clic en una box para
  abrir su visor y tomar el control.
- Mientras estás en el visor, la pantalla es tuya: los agentes no pueden usar el mouse y el teclado reales
  (`screen_*`), y sus herramientas de página (`browser_*`) siguen funcionando en sus propias ventanas. La
  pantalla vuelve a ellos cuando cierras el visor.
- Si la box estaba dormida, abrir el visor la despierta.

## O por RDP

La misma pantalla, en una ventana nativa de escritorio remoto, y la misma regla: mientras estás conectado la
pantalla es tuya. Ver [RDP](rdp.md).

## Cuando un agente te pide entrar

A veces los sitios vuelven a preguntar: una sesión vencida, un nuevo código, un captcha. Los agentes tienen la
instrucción de trabajar las páginas de inicio de sesión con las herramientas que tienen, y de llamar a una
persona cuando se quedan atascados o necesitan algo que solo tú tienes: una contraseña, un código que llega a
tu teléfono, una llave física. El agente llama entonces a `box_view`, que trae su ventana al frente y te da el
enlace del visor y la dirección RDP. Abre cualquiera de los dos, haz lo que pide el sitio y avísale al agente.
Sigue desde la misma página.

No pegues contraseñas en un chat. El visor es el lugar para eso.

## Qué queda guardado

| | ¿Se conserva? |
|---|---|
| Cookies y sesiones de los sitios | Sí, en el perfil de la box, en tu disco |
| Almacenamiento de los sitios, historial y permisos que diste | Sí |
| Descargas | Sí, en la carpeta de descargas de la box |
| Entre `docker stop` y `docker start`, reinicios y actualizaciones de la imagen | Sí, mientras exista el volumen `trumanbox-data` |
| Después de borrar una box | Sí, salvo que marques **Eliminar también el perfil del navegador**. Crear una box con el mismo nombre trae de vuelta las sesiones |

Un sitio igual puede cerrar una sesión por su lado (por tiempo, o con "cerrar sesión en todos los
dispositivos"). En ese caso inicias sesión de nuevo, una vez.

## Para tener presente

- **Inicias sesión en los sitios, no en el navegador.** Dentro de una box no hay sincronización de cuenta del
  navegador.
- **No guardes contraseñas en el navegador de la box.** Dentro del contenedor Chromium no tiene llavero del
  sistema, así que a su almacén de contraseñas lo protegen solo los permisos de archivo. Las cookies te
  mantienen con la sesión iniciada sin él. Para un dato que un agente debe escribir por ti, usa un
  [secreto de la box](secrets.md): lo completa por nombre sin verlo.
- **Todas las sesiones de una box son la misma persona.** Los agentes conectados a una box comparten sus cuentas.
  Usa una box por identidad o por rol.
- **Trata el perfil como un conjunto de contraseñas.** Quien puede leer `/data/boxes/<box>/profile` tiene la
  sesión iniciada en esas cuentas. Ver la sección de seguridad del
  [README](../../README.es.md#seguridad-en-simple).
