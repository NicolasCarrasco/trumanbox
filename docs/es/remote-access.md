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

Pon el servidor y tus dispositivos en la misma red privada, publica TrumanBox en la dirección privada del
servidor en vez de localhost, y dile a TrumanBox con qué nombre lo van a buscar:

```bash
docker run -d --name trumanbox --restart unless-stopped \
  --shm-size=1g --stop-timeout 30 \
  -p 100.64.0.10:6900:6900 -p 100.64.0.10:3390-3399:3390-3399 \
  -e TRUMANBOX_PUBLIC_HOST=mi-servidor \
  -v trumanbox-data:/data ghcr.io/nicolascarrasco/trumanbox
```

Agrega `--security-opt seccomp=seccomp.json`, como en el [inicio rápido](quickstart.md#docker-a-mano),
para mantener encendido el sandbox de Chromium.

Cambia `100.64.0.10` por la dirección del servidor en la red privada (`tailscale ip -4` en Tailscale) y
`mi-servidor` por el nombre o la dirección con que tus dispositivos lo encuentran. `TRUMANBOX_PUBLIC_HOST` es lo
que el panel pone en sus enlaces y comandos, y lo que aceptan las comprobaciones de origen del navegador.

**En Linux, haz que resista un reinicio.** Al arrancar, Docker puede partir antes de que la red privada tenga
su dirección. Entonces no logra publicar los puertos en esa dirección, deja TrumanBox detenido y no vuelve a
intentarlo. Permite que el sistema reserve una dirección que aún no existe, una sola vez:

```bash
echo 'net.ipv4.ip_nonlocal_bind = 1' | sudo tee /etc/sysctl.d/99-trumanbox.conf
sudo sysctl --system
```

Si ya pasó, `docker ps -a` muestra TrumanBox como `Exited` y `journalctl -u docker` muestra
`cannot assign requested address`. Ejecuta `docker restart trumanbox`; si el panel sigue sin responder, ejecuta
`docker network connect bridge trumanbox` y reinícialo otra vez.

Después, desde cualquier dispositivo de esa red: el panel en `http://mi-servidor:6900`, el RDP en
`mi-servidor:3390` y los agentes en `http://mi-servidor:6900/mcp`. La red privada cifra el tráfico y solo
sus miembros pueden conectarse.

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
