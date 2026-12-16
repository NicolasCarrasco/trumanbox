# Acceso remoto

TrumanBox publica sus puertos solo en `127.0.0.1`. Es a propósito: el panel y el visor controlan navegadores con
la sesión iniciada en tus cuentas. Quien llegue a ellos puede leer tu correo, comprar con tus tarjetas y publicar
a tu nombre. La contraseña de administrador y las contraseñas de pantalla de 8 caracteres son una cerradura, no
un muro.

**Nunca publiques los puertos 6900 ni 3390-3399 a internet.** Nada de `-p 6900:6900`, ni `-p 0.0.0.0:...`, ni
redirigir puertos en el router, ni una regla del firewall de la nube que los abra al mundo. Hay bots que recorren
cada dirección pública en minutos; una página de inicio de sesión delante de un navegador con la sesión iniciada
es justo lo que buscan.

Entra por una red privada. ¿Lo vas a correr en un VPS? Parte por [Correrlo en un servidor](cloud.md).

## Elige un camino

| Dónde corren tus agentes | Dónde estás tú | Usa |
|---|---|---|
| En la misma máquina que TrumanBox | En esa máquina | Nada. La instalación por defecto |
| En la misma máquina (un servidor) | En cualquier parte, de vez en cuando, una persona | [Túnel SSH](#túnel-ssh) |
| En tu notebook, con TrumanBox en un computador de la casa o la oficina | En la misma red de la casa u oficina | [Misma red (LAN)](#misma-red-lan): `--bind <dirección en la LAN>` |
| En tu notebook, con TrumanBox en un VPS o un servidor de la casa | En cualquier parte, notebook y teléfono | [Tailscale](#tailscale-recomendado): `--remote tailscale`. **Lo recomendado** |
| Varias personas o varias máquinas con agentes | En cualquier parte | [Tailscale con etiquetas y reglas de acceso](#un-equipo-en-tailscale), o [WireGuard](#wireguard) administrado por ti |
| Quieres correr tú el servidor de coordinación | En cualquier parte | [Headscale, NetBird o ZeroTier](#otras-vpn-en-malla-zerotier-netbird-headscale) |
| Solo el panel y el visor, desde un navegador sin app de VPN | En cualquier parte | [Un túnel HTTPS con control de identidad](#panel-y-visor-por-un-túnel-https). Los agentes siguen en una red privada |
| En la nube de un proveedor (tareas de Codex en la nube, runners de CI, agentes alojados) | No es tu máquina | [Agentes que corren en la nube](#agentes-que-corren-en-la-nube) |

Estado: la instalación por defecto, el túnel SSH y `--remote tailscale` (panel, visor, RDP y MCP desde otros
dispositivos de la tailnet) están probados en Linux amd64. Los caminos marcados más abajo como **sin probar
todavía** siguen la documentación de cada herramienta y no se han recorrido de punta a punta con TrumanBox.

## Túnel SSH

No hay nada que configurar en el servidor. Desde tu propia máquina:

```bash
ssh -N -L 6900:127.0.0.1:6900 -L 3390:127.0.0.1:3390 tu-usuario@tu-servidor
```

Mientras eso corre, todo funciona como si TrumanBox fuera local: el panel en <http://trumanbox.localhost:6900>
(o `localhost:6900` a secas), el RDP en `localhost:3390`, y los agentes de tu máquina en
`http://localhost:6900/mcp`. Agrega un `-L 3391:127.0.0.1:3391` por cada box adicional que quieras por RDP.

En un VPS no hay herramientas aparte: ejecuta en el servidor, por SSH, el instalador normal de una línea, abre el
túnel de arriba y entra con la contraseña que mostró el instalador. Los agentes de tu máquina se conectan por el
túnel con el comando de **Conecta tu agente** en el panel; a un agente que corre en el mismo servidor lo conecta
el instalador.

Ideal para: una persona que entra al servidor de vez en cuando. Desde un teléfono es incómodo.

## Tailscale (recomendado)

Tailscale pone tus dispositivos en una misma red privada (una tailnet), con un nombre para cada uno, y funciona
detrás de cualquier router sin abrir puertos. Es gratis para uso personal. En el servidor, con Tailscale
instalado y con la sesión iniciada (`curl -fsSL https://tailscale.com/install.sh | sh` y después
`sudo tailscale up`):

```bash
curl -fsSL https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/install.sh | sh -s -- --remote tailscale
```

El contenedor se queda en `127.0.0.1`, como en una instalación normal. El instalador le pide a Tailscale que
reenvíe hacia él los puertos 6900 y 3390-3399 de la dirección del servidor en la tailnet
(`tailscale serve --bg --https=6900 http://127.0.0.1:6900` para el panel,
`tailscale serve --bg --tcp 3390 tcp://127.0.0.1:3390` y uno más por cada puerto de RDP) y le dice a TrumanBox el
nombre MagicDNS del servidor (por ejemplo `box-server.tailnet-name.ts.net`), para que los enlaces y comandos del
panel lo usen. Tailscale guarda los reenvíos en sus propios ajustes y los recupera después de un reinicio, y
Docker solo publica en `127.0.0.1`, que existe desde el primer instante: no hay nada que deba partir en orden.
Si este usuario no puede cambiar los ajustes de Tailscale, el instalador usa `sudo tailscale` (o ejecuta una vez
`sudo tailscale set --operator=$USER`). Solo los dispositivos de tu tailnet llegan a los reenvíos; no es
Funnel, nada sale a internet. `tailscale serve status` los muestra.

Después, desde tu notebook o tu teléfono con Tailscale encendido:

- el panel en `https://box-server.tailnet-name.ts.net:6900`;
- el RDP en `box-server.tailnet-name.ts.net:3390` (3391 para la segunda box, y así);
- los agentes en `https://box-server.tailnet-name.ts.net:6900/mcp` (ver
  [Conectar agentes desde otra máquina](#conectar-agentes-desde-otra-máquina)).

El instalador muestra estas direcciones. El panel, el visor y MCP van por HTTPS con un certificado real para el
nombre `ts.net` del servidor, que entrega Tailscale, así que los navegadores (también el de la app de Claude) y
los teléfonos los abren sin aviso. Para eso la tailnet necesita **HTTPS Certificates** activado (consola de
administración, página DNS; con MagicDNS). Sin eso el instalador reenvía el panel como TCP a secas y las
direcciones empiezan con `http://`: el tráfico igual va cifrado por Tailscale entre los dispositivos, pero
algunos navegadores rechazan o advierten una dirección `http`. Actívalo y vuelve a ejecutar el instalador con
`--remote tailscale` para cambiarlo. El RDP sigue en TCP: trae su propio cifrado.

Dos detalles:

- **Desde el mismo servidor**, usa `localhost:6900`. Una petición del servidor a su propia dirección en la
  tailnet no pasa por `tailscale serve`.
- **Vencimiento de la llave.** Tailscale cierra la sesión de los dispositivos a los 180 días por defecto. Desactiva
  el vencimiento de la llave del servidor en la consola de administración, o ponle una etiqueta (abajo); los
  dispositivos con etiqueta no vencen.

### Un equipo en Tailscale

Todos los de la tailnet pueden llegar al servidor, salvo que tus reglas de acceso digan otra cosa. En un equipo,
ponle una etiqueta al servidor y deja pasar solo a las personas y máquinas de agentes que lo necesitan. En el
servidor:

```bash
sudo tailscale up --advertise-tags=tag:trumanbox
```

En la política de la tailnet (consola de administración, **Access controls**), algo así:

```json
{
  "groups":    { "group:box-users": ["ana@example.com", "luis@example.com"] },
  "tagOwners": { "tag:trumanbox": ["autogroup:admin"], "tag:agents": ["autogroup:admin"] },
  "acls": [
    { "action": "accept", "src": ["group:box-users"], "dst": ["tag:trumanbox:6900,3390-3399"] },
    { "action": "accept", "src": ["tag:agents"],      "dst": ["tag:trumanbox:6900"] }
  ]
}
```

Las personas llegan al panel, al visor y al RDP; las máquinas con `tag:agents`, solo a MCP. Júntalo con las
reglas que ya tienes: cuando editas la política, lo que no está permitido queda negado. Dentro de TrumanBox, dale
a cada agente un token que llegue solo a sus boxes (`docker exec trumanbox trumanbox token add <box>`, ver
[Boxes](boxes.md#un-token-solo-para-algunas-boxes)), y recuerda que todos los que tienen la contraseña del panel
actúan como la persona con sesión iniciada en cada box. Reglas por etiqueta: **sin probar todavía**.

## Misma red (LAN)

TrumanBox en un computador de escritorio o un servidor chico de la casa o la oficina, y tú en un notebook en la
misma red. Dale al instalador la dirección del equipo en esa red:

```bash
curl -fsSL https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/install.sh | sh -s -- --bind 192.168.1.20
```

El panel queda en `http://192.168.1.20:6900`. Reserva esa dirección para el equipo en el router (reserva DHCP),
o puede cambiar y TrumanBox no partirá (ver
[Si TrumanBox se detuvo tras un reinicio](#si-trumanbox-se-detuvo-tras-un-reinicio)). Cualquiera en esa red llega
a la página de inicio de sesión del panel, así que úsalo en redes de confianza, no en el Wi-Fi compartido de una
oficina ni en un café. En una LAN el tráfico no va cifrado. Si algo de eso es un problema, usa Tailscale.

## WireGuard

La VPN la administras tú: un servidor, un par de llaves por dispositivo, sin servicios de terceros. Configura
WireGuard con su propia guía (<https://www.wireguard.com/quickstart/>); un esquema común le da al servidor
`10.8.0.1` en `wg0` y a cada dispositivo un `10.8.0.x`. Después, en el servidor:

```bash
curl -fsSL https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/install.sh | sh -s -- --bind 10.8.0.1
```

Los dispositivos conectados a la VPN abren `http://10.8.0.1:6900`. Agrega `--public-host box-server` si conocen
el servidor por un nombre. El puerto UDP de WireGuard (51820 por defecto) es el único que el servidor abre a
internet, y no responde nada sin una llave válida. Con TrumanBox: **sin probar todavía**.

## Otras VPN en malla (ZeroTier, NetBird, Headscale)

Cualquier red privada que le dé al servidor una dirección privada funciona con `--bind`. **Sin probar todavía**
con ninguna de ellas.

- **ZeroTier**: usa la dirección que recibe el servidor en tu red (por ejemplo `10.147.17.5`):
  `--bind 10.147.17.5`. Elige un rango privado en los ajustes de la red.
- **NetBird**: las direcciones están en `100.64.0.0/10`: `--bind 100.92.x.y`.
- **Headscale** (un servidor de código abierto para las apps de Tailscale): prueba primero
  `--remote tailscale`. Si `tailscale serve` es rechazado, usa `--bind` con la dirección `100.x.y.z` del servidor.

El instalador rechaza `0.0.0.0` y cualquier dirección fuera de los rangos privados (10.x, 172.16-31.x,
192.168.x, 100.64-127.x, fc00::/7).

## Publicar en una dirección privada (`--bind`)

Lo que hace `--bind`, para la LAN, WireGuard y las otras VPN de arriba. TrumanBox queda publicado en `127.0.0.1`
y en la dirección que indicaste. Agrega `--public-host mi-servidor` si tus dispositivos usan un nombre en vez de
la dirección.

En Linux, Docker puede partir al arrancar antes de que la red privada tenga su dirección. Entonces no logra
publicar los puertos en ella, deja TrumanBox detenido y no vuelve a intentarlo. Por eso, con `--bind` el
instalador ofrece escribir un ajuste del sistema que permite a Docker reservar una dirección que aún no existe
(`/etc/sysctl.d/99-trumanbox.conf` con `net.ipv4.ip_nonlocal_bind = 1`, con sudo). Responde que sí, o `--yes`
lo responde por ti. Si respondes que no, muestra los dos comandos para ejecutarlos después:

```bash
echo 'net.ipv4.ip_nonlocal_bind = 1' | sudo tee /etc/sysctl.d/99-trumanbox.conf
sudo sysctl --system
```

`--remote tailscale` no lo necesita: el contenedor se queda en `127.0.0.1`.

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

### Si TrumanBox se detuvo tras un reinicio

`docker ps -a` lo muestra como `Exited` y `journalctl -u docker` muestra `cannot assign requested address`.
Ejecuta `docker restart trumanbox`; si el panel sigue sin responder, ejecuta
`docker network connect bridge trumanbox` y reinícialo otra vez. Después ejecuta el instalador con
`--remote tailscale`, o con `--bind` y respondiendo que sí al ajuste, y no volverá a pasar.

## Panel y visor por un túnel HTTPS

Para cuando quieres el panel y el visor en una pestaña del navegador desde cualquier parte, sin app de VPN en ese
dispositivo. Solo pasa el puerto 6900; el RDP no cruza un túnel ni un proxy HTTP, así que usa el visor, o el RDP
por una de las redes privadas de arriba. **El control de identidad delante no es opcional.** Sin él, publicaste
el panel en internet, que es justo lo que esta página dice que no hagas.

**Cloudflare Tunnel con Access** (**sin probar todavía**). `cloudflared` en el servidor abre una conexión de
salida hacia Cloudflare, así que no se abre ningún puerto. En el panel de Cloudflare (Zero Trust):

1. **Access** → **Applications**: agrega una aplicación self-hosted para `trumanbox.example.com`, con una
   política que deje pasar solo tus correos (código de un solo uso o tu proveedor de identidad). Hazlo primero,
   para que el nombre nunca quede accesible sin ella.
2. **Networks** → **Tunnels**: crea un túnel, ejecuta en el servidor el comando de instalación de `cloudflared`
   que te muestra y agrega un nombre público `trumanbox.example.com` que apunte a `http://127.0.0.1:6900`.
3. Levanta TrumanBox para que sus enlaces usen esa dirección (ver los ajustes del proxy inverso, abajo):
   `TRUMANBOX_PUBLIC_SCHEME=https`, `TRUMANBOX_PUBLIC_HOST=trumanbox.example.com`, `TRUMANBOX_PUBLIC_PORT=443`.

Deja a los agentes fuera del túnel: se conectan por Tailscale, un túnel SSH o localhost. MCP detrás de Access
necesitaría tokens de servicio de Access en cada cliente, y dejar `/mcp` fuera de Access lo pondría en internet
protegido solo por el token de agente.

**Un proxy inverso con TLS** que tú controlas, por ejemplo Caddy:

```
trumanbox.example.com {
    reverse_proxy 127.0.0.1:6900
}
```

Requisitos para cualquier proxy o túnel:

- Reenviar **WebSockets** (el visor usa uno) y no acumular las respuestas en un búfer (MCP responde las
  llamadas a herramientas como un flujo).
- Pasar el encabezado `Host` original y definir `X-Forwarded-Proto: https` (Caddy hace las dos cosas por
  defecto).
- Permitir solicitudes largas: una llamada a una herramienta puede durar hasta cinco minutos.
- Levantar TrumanBox con
  `-e TRUMANBOX_PUBLIC_SCHEME=https -e TRUMANBOX_PUBLIC_HOST=trumanbox.example.com -e TRUMANBOX_PUBLIC_PORT=443`
  (el [comando a mano](#publicar-en-una-dirección-privada---bind) sin las líneas de la dirección privada), para
  que todos los enlaces y comandos que muestra el panel empiecen con `https://trumanbox.example.com`.
- Poner tu propio control de acceso por delante (un proxy con identidad como Cloudflare Access, una VPN, una
  lista de direcciones permitidas). La contraseña de administrador y el token de agente pasan a ser una segunda
  capa, no la única.

## Agentes que corren en la nube

Las tareas de Codex en la nube, los runners de CI y las plataformas de agentes alojados corren en máquinas de
otros. Ahí `localhost` no es tu servidor, y tu tailnet no es su red. Hay dos caminos, ambos **sin probar
todavía**:

- **Sumar el runner a tu tailnet.** Instala Tailscale en el runner e inicia su sesión con una llave de
  autenticación efímera, preaprobada y con la etiqueta `tag:agents` (consola de Tailscale, **Settings** →
  **Keys**; GitHub Actions tiene una acción oficial de Tailscale para esto). Con las reglas de
  [Un equipo en Tailscale](#un-equipo-en-tailscale), llega a MCP y a nada más, y desaparece de la tailnet al
  terminar el trabajo. Los contenedores sin `/dev/net/tun` necesitan el modo de red en espacio de usuario de
  Tailscale, y entonces el cliente MCP tiene que pasar por su proxy. Dale un [token de box](boxes.md) para una
  sola box, guardado como secreto de la plataforma, no en el repositorio.
- **Una dirección pública con HTTPS**, como en la sección del túnel, con un control de identidad que deje pasar
  a una máquina (tokens de servicio). Es más difícil hacerlo bien; mejor la tailnet.

Si una plataforma alojada deja que su agente use tu propio servidor MCP depende de esa plataforma. ChatGPT y
otros clientes que se conectan desde la nube de su proveedor necesitan una dirección pública con HTTPS:
TrumanBox no la trae, así que no funcionan de fábrica. Un túnel administrado está en la hoja de ruta.

## Desde el teléfono

El visor web funciona en un teléfono o una tableta: abre el panel por cualquiera de las opciones de arriba, inicia
sesión y abre una box. La página llena la pantalla en vertical y en horizontal, y una barra abajo tiene los
controles táctiles. Con Tailscale, instala su app en el teléfono y abre la dirección MagicDNS del panel.

| Gesto | Qué hace |
| --- | --- |
| Tocar | Clic izquierdo donde tocaste |
| Mantener un dedo (medio segundo) | Doble clic; un anillo se llena bajo el dedo y el teléfono vibra cuando sale |
| Arrastrar un dedo | Desplaza la página en la box. Cambia **Desplazar** a **Seleccionar** en la barra para arrastrar (seleccionar texto, mover cosas) |
| Pellizcar | Acerca o aleja la vista alrededor de tus dedos, hasta ver la pantalla entera. Solo tu vista: la pantalla de la box y la página que muestra no cambian |
| Arrastrar dos dedos | Mueve la vista acercada |
| Tocar dos veces con dos dedos | Vuelve a ajustar a la ventana (el botón de ajustar de la barra de arriba hace lo mismo) |
| **Clic derecho** en la barra | El próximo toque es un clic derecho |
| **Seleccionar**, después mantener y mover | Apretar, mantener, mover y soltar, en pasos cortos: deslizadores y arrastrar y soltar |
| **Fijar** en la barra | Dos dedos dejan de hacer zoom, para que un arrastre no se tome como pellizco |
| **2×** en la barra | El doble del tamaño ajustado alrededor de tu último toque; otra vez para ajustar |

**Teclado** en la barra abre el teclado del teléfono (después de tocar un campo de texto en la box, un botón **Escribir aquí** también lo ofrece); lo que escribes va a la box, con sugerencias y autocorrector incluidos, con tildes y `ñ` (las letras fuera del ASCII simple pasan por el portapapeles de la box, así que reemplazan lo que tenía). La barra
también tiene Enter, Borrar, Tab y Esc, que a algunos teclados de teléfono les faltan. Para pegar un texto largo,
usa **Pegar** en la barra de arriba.

Cuando un agente te pide algo puntual (una aprobación, un código, un paso en la pantalla), puede mandarte una
página más corta hecha para eso: ver [Responderle a un agente desde el teléfono](handoff.md).

## Conectar agentes desde otra máquina

Usa el nombre remoto en la dirección y conserva el encabezado:

```
https://box-server.tailnet-name.ts.net:6900/mcp
Authorization: Bearer tb_...
```

**Conecta tu agente**, en el panel, muestra los comandos completos para Claude Code y Codex con esta dirección ya
puesta. El token se obtiene en el servidor con `docker exec trumanbox trumanbox token`, o crea uno por agente que
llegue solo a algunas boxes con `docker exec trumanbox trumanbox token add <box>`. Más en
[Conecta tu agente](connect-your-agent.md).

Con el plugin de Claude Code, define la opción `url` con esa dirección y usa el ayudante descrito en el
[README del plugin](../../plugin/README.md) para escribir el token en la terminal y no pegarlo en un chat.

Si a un cliente que corre en un navegador se le responde `403`, el origen de su página no es uno que TrumanBox
conozca: agrégalo a `TRUMANBOX_ALLOWED_ORIGINS` (separados por coma, por ejemplo `https://app.example.com`).

## Lista de comprobación

- [ ] `docker ps` muestra `127.0.0.1:` o una dirección privada delante de cada puerto de TrumanBox, nunca
      `0.0.0.0:`.
- [ ] Desde un dispositivo fuera de tu red privada (un teléfono con datos móviles),
      `http://<dirección pública>:6900` no carga.
- [ ] El disco del servidor está cifrado, o aceptas que una copia del disco es una copia de tus sesiones.
- [ ] La contraseña de administrador es larga y no la usas en otro lado.
- [ ] Los respaldos del volumen van cifrados ([Correrlo en un servidor](cloud.md#respaldos)).
