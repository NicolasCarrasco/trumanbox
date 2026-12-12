# Acceso remoto

TrumanBox publica sus puertos solo en `127.0.0.1`. Es a propósito: una box tiene la sesión iniciada en tus
cuentas, y la contraseña de su pantalla tiene 8 caracteres.

**Nunca publiques los puertos directo a internet.** Nada de `-p 6900:6900`, ni `-p 0.0.0.0:...`, ni redirigir
puertos en el router, ni una regla del firewall de la nube que abra el 6900 o el rango 3390-3399 al mundo.

Hay tres buenas formas de entrar desde otro lugar. De la más simple a la más elaborada:

## 1. Túnel SSH

No hay nada que configurar en el servidor. Desde tu propia máquina:

```bash
ssh -N -L 6900:127.0.0.1:6900 -L 3390:127.0.0.1:3390 tu-usuario@tu-servidor
```

Mientras eso corre, todo funciona como si TrumanBox fuera local: el panel en <http://trumanbox.localhost:6900>
(o `localhost:6900` a secas), el RDP en
`localhost:3390`, y los agentes de tu máquina en `http://localhost:6900/mcp`. Agrega un
`-L 3391:127.0.0.1:3391` por cada box adicional que quieras por RDP.

Ideal para: un VPS y una persona.

**En un VPS.** No hay herramientas aparte: ejecuta en el servidor, por SSH, el mismo instalador de una línea
(`curl -fsSL https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/install.sh | sh`), después abre
desde tu propia máquina el túnel de arriba (`ssh -L 6900:localhost:6900 -L 3390:localhost:3390 usuario@servidor`)
y entra en <http://trumanbox.localhost:6900> con la contraseña que mostró el instalador. El instalador publica
TrumanBox solo en el `127.0.0.1` del servidor, así que sin el túnel nadie llega. Los agentes de tu máquina se
conectan por el túnel con el comando de **Conecta tu agente** en el panel; a un agente que corre en el mismo
servidor lo conecta el instalador.

## 2. Una red privada (Tailscale, WireGuard)

Pon el servidor y tus dispositivos en la misma red privada y deja el resto al instalador. Las dos opciones de
abajo mantienen TrumanBox arriba después de reiniciar el servidor.

**Tailscale.** En el servidor, con Tailscale conectado:

```bash
curl -fsSL https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/install.sh | sh -s -- --remote tailscale
```

El contenedor se queda en `127.0.0.1`, como en una instalación normal. El instalador le pide a Tailscale que
reenvíe hacia él los puertos 6900 y 3390-3399 de la dirección del servidor en la tailnet
(`tailscale serve --bg --tcp 6900 tcp://127.0.0.1:6900`, y uno por cada puerto de RDP) y le dice a TrumanBox el
nombre MagicDNS del servidor (por ejemplo `mi-servidor.tail1234.ts.net`), para que los enlaces y comandos del
panel lo usen. Tailscale guarda los reenvíos en sus propios ajustes y los recupera después de un reinicio, y
Docker solo publica en `127.0.0.1`, que existe desde el primer instante: no hay nada que deba partir en orden.
Si este usuario no puede cambiar los ajustes de Tailscale, el instalador usa `sudo tailscale` (o ejecuta una vez
`sudo tailscale set --operator=$USER`). Solo los dispositivos de tu tailnet llegan a los reenvíos; no es
Funnel, nada sale a internet. `tailscale serve status` los muestra.

**WireGuard, una red local, o Tailscale sin `tailscale serve`.** Indica la dirección privada del servidor:

```bash
curl -fsSL https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/install.sh | sh -s -- --bind 10.8.0.1
```

TrumanBox queda publicado en `127.0.0.1` y en esa dirección. El instalador rechaza `0.0.0.0` y cualquier
dirección fuera de los rangos privados (10.x, 172.16-31.x, 192.168.x, 100.64-127.x, fc00::/7). Agrega
`--public-host mi-servidor` si tus dispositivos usan un nombre en vez de la dirección.

En Linux, Docker puede partir al arrancar antes de que la red privada tenga su dirección. Entonces no logra
publicar los puertos en ella, deja TrumanBox detenido y no vuelve a intentarlo. Por eso, con `--bind` el
instalador ofrece escribir un ajuste del sistema que permite a Docker reservar una dirección que aún no existe
(`/etc/sysctl.d/99-trumanbox.conf` con `net.ipv4.ip_nonlocal_bind = 1`, con sudo). Responde que sí, o `--yes`
lo responde por ti. Si respondes que no, muestra los dos comandos para ejecutarlos después:

```bash
echo 'net.ipv4.ip_nonlocal_bind = 1' | sudo tee /etc/sysctl.d/99-trumanbox.conf
sudo sysctl --system
```

Si vuelves a ejecutar el instalador, conserva la dirección y el nombre. `--local` vuelve a este computador
solamente: publica solo en `127.0.0.1` y quita los reenvíos de Tailscale que creó. `--uninstall` también los
quita. Las opciones del instalador son para macOS y Linux; en Windows, usa el comando de abajo.

**A mano.** Lo mismo que `--bind`, escrito completo (agrega `--security-opt seccomp=seccomp.json`, como en el
[inicio rápido](quickstart.md#docker-a-mano), para mantener encendido el sandbox de Chromium):

```bash
docker run -d --name trumanbox --restart unless-stopped \
  --shm-size=1g --stop-timeout 30 \
  -p 127.0.0.1:6900:6900 -p 127.0.0.1:3390-3399:3390-3399 \
  -p 100.64.0.10:6900:6900 -p 100.64.0.10:3390-3399:3390-3399 \
  -e TRUMANBOX_PUBLIC_HOST=mi-servidor \
  -v trumanbox-data:/data ghcr.io/nicolascarrasco/trumanbox
```

Cambia `100.64.0.10` por la dirección privada del servidor y `mi-servidor` por el nombre o la dirección con que
tus dispositivos lo encuentran. `TRUMANBOX_PUBLIC_HOST` es lo que el panel pone en sus enlaces y comandos, y lo
que aceptan las comprobaciones de origen del navegador. En Linux, agrega el ajuste del sistema de arriba para
que resista un reinicio.

**Si ya pasó** (TrumanBox detenido tras un reinicio): `docker ps -a` lo muestra como `Exited` y
`journalctl -u docker` muestra `cannot assign requested address`. Ejecuta `docker restart trumanbox`; si el
panel sigue sin responder, ejecuta `docker network connect bridge trumanbox` y reinícialo otra vez. Después
ejecuta el instalador con `--remote tailscale`, o sin opciones para que te ofrezca el ajuste, y no volverá a
pasar.

Después, desde cualquier dispositivo de esa red: el panel en `http://mi-servidor:6900`, el RDP en
`mi-servidor:3390` y los agentes en `http://mi-servidor:6900/mcp`. El instalador muestra estas direcciones. La
red privada cifra el tráfico y solo sus miembros pueden conectarse.

Ideal para: teléfonos, varios dispositivos, un equipo chico que ya comparte una red de Tailscale.

## 3. Un proxy inverso con TLS

Para el panel, el visor y MCP (puerto 6900) detrás de un proxy que tú controlas. Deja TrumanBox en localhost y
que el proxy termine el TLS. Con Caddy:

```
trumanbox.example.com {
    reverse_proxy 127.0.0.1:6900
}
```

Requisitos para cualquier proxy:

- Reenviar **WebSockets** (el visor usa uno) y no acumular las respuestas en un búfer (MCP responde las
  llamadas a herramientas como un flujo).
- Pasar el encabezado `Host` original y definir `X-Forwarded-Proto: https` (Caddy hace las dos cosas por
  defecto).
- Permitir solicitudes largas: una llamada a una herramienta puede durar hasta cinco minutos.
- Levantar TrumanBox con
  `-e TRUMANBOX_PUBLIC_SCHEME=https -e TRUMANBOX_PUBLIC_HOST=trumanbox.example.com -e TRUMANBOX_PUBLIC_PORT=443`,
  para que todos los enlaces y comandos que muestra el panel empiecen con `https://trumanbox.example.com`.
- Poner tu propio control de acceso por delante (un proxy con identidad, una VPN, una lista de direcciones
  permitidas). La contraseña de administrador y el token de agente pasan a ser una segunda capa, no la única.

**El RDP no pasa por un proxy HTTP.** A distancia usa el visor web, o llega al RDP con la opción 1 o la 2.

Ideal para: quien ya tiene un proxy con inicio de sesión único y quiere el visor en una pestaña desde cualquier
parte.

## Desde el teléfono

El visor web funciona en un teléfono o una tableta: abre el panel por cualquiera de las opciones de arriba, inicia
sesión y abre una box. La página llena la pantalla en vertical y en horizontal, y una barra abajo tiene los
controles táctiles.

| Gesto | Qué hace |
| --- | --- |
| Tocar | Clic izquierdo donde tocaste |
| Mantener un dedo (medio segundo) | Doble clic; un anillo se llena bajo el dedo y el teléfono vibra cuando sale |
| Arrastrar un dedo | Desplaza la página en la box. Cambia **Desplazar** a **Seleccionar** en la barra para arrastrar (seleccionar texto, mover cosas) |
| Pellizcar | Acerca o aleja la vista alrededor de tus dedos. Solo tu vista: la pantalla de la box no cambia |
| Arrastrar dos dedos | Mueve la vista acercada |
| Tocar dos veces con dos dedos | Vuelve a ajustar a la ventana (el botón de ajustar de la barra de arriba hace lo mismo) |
| **Clic derecho** en la barra | El próximo toque es un clic derecho |
| **Seleccionar**, después mantener y mover | Apretar, mantener, mover y soltar, en pasos cortos: deslizadores y arrastrar y soltar |
| **Fijar** en la barra | Dos dedos dejan de hacer zoom, para que un arrastre no se tome como pellizco |
| **2×** en la barra | El doble del tamaño ajustado alrededor de tu último toque; otra vez para ajustar |

El botón del teclado abre el teclado del teléfono; lo que escribes va a la box, con tildes y `ñ` (las letras fuera del ASCII simple pasan por el portapapeles de la box, así que reemplazan lo que tenía). La barra
también tiene Enter, Borrar, Tab y Esc, que a algunos teclados de teléfono les faltan. Para pegar un texto largo,
usa **Pegar** en la barra de arriba.

Cuando un agente te pide algo puntual (una aprobación, un código, un paso en la pantalla), puede mandarte una
página más corta hecha para eso: ver [Responderle a un agente desde el teléfono](handoff.md).

## Conectar agentes desde otra máquina

Usa el nombre remoto en la dirección y conserva el encabezado:

```
http://mi-servidor:6900/mcp
Authorization: Bearer tb_...
```

Con el plugin de Claude Code, define la opción `url` con esa dirección y usa el ayudante descrito en el
[README del plugin](../../plugin/README.md) para escribir el token en la terminal y no pegarlo en un chat.

Si a un cliente que corre en un navegador se le responde `403`, el origen de su página no es uno que TrumanBox
conozca: agrégalo a `TRUMANBOX_ALLOWED_ORIGINS` (separados por coma, por ejemplo `https://app.example.com`).

## Lista de comprobación

- [ ] `docker ps` muestra `127.0.0.1:` o una dirección privada delante de cada puerto de TrumanBox, nunca
      `0.0.0.0:`.
- [ ] El disco del servidor está cifrado, o aceptas que una copia del disco es una copia de tus sesiones.
- [ ] La contraseña de administrador es larga y no la usas en otro lado.
- [ ] Nadie fuera de tu red privada puede abrir `http://<dirección pública>:6900`.

ChatGPT y otros clientes que se conectan desde la nube de su proveedor necesitan una dirección pública con
HTTPS. TrumanBox no la trae, así que no funcionan de fábrica; un túnel administrado está en la hoja de ruta.
