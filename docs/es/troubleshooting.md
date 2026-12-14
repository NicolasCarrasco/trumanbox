# Solución de problemas

Primero, los tres comandos que responden casi todo:

```bash
docker ps --filter name=trumanbox            # ¿está arriba el contenedor, y en qué puertos?
docker exec trumanbox trumanbox status        # ¿está arriba cada parte de cada box?
docker logs --tail 100 trumanbox             # ¿qué dice el servicio?
```

Los registros de cada box están en el volumen, en `/data/boxes/<box>/state/logs/` (`display.log`,
`browser.log`, `rdp.log`, `playwright-mcp.log`):

```bash
docker exec trumanbox tail -n 50 /data/boxes/work/state/logs/browser.log
```

## El panel no abre

- `curl http://localhost:6900/api/health` debería responder `{"ok": true, "version": "..."}`. Si no, el
  contenedor no está corriendo o el puerto no está publicado: revisa `docker ps` y `docker logs trumanbox`.
- **El puerto 6900 está ocupado.** Publica otro y avísale a TrumanBox, para que sus enlaces calcen:
  `-p 127.0.0.1:7900:6900 -e TRUMANBOX_PUBLIC_PORT=7900`.
- **La imagen no se puede bajar.** Constrúyela desde un clon del repositorio:
  `docker compose -f docker/compose.yaml up -d --build`.
- **Lo abriste desde otra máquina.** Los puertos están atados a localhost a propósito. Ver
  [Acceso remoto](remote-access.md).

## Olvidé la contraseña de administrador

```bash
docker exec -it trumanbox trumanbox passwd
```

Pide una nueva dos veces y cierra la sesión de todos. No toca las boxes, las sesiones de los sitios ni el token
de agente.

## "Too many wrong passwords"

Después de diez intentos fallidos el panel rechaza los ingresos por unos minutos. Espera cinco minutos y prueba
de nuevo.

## Una box dice "Dormida"

No pasa nada malo. Nadie la usó en 30 minutos, así que su navegador se detuvo para liberar memoria;
`trumanbox status` la muestra con `browser=DOWN`. Despierta con la siguiente llamada de un agente, visita al
visor o conexión por RDP, o con **Despertar** en su tarjeta. Para que una box no se duerma, pon **Dormir sin
uso** en `0` en sus **Ajustes**.

## Una box dice "Requiere atención" o "Sin señal"

Elige **Revivir** en su tarjeta, o:

```bash
docker exec trumanbox trumanbox revive work
```

Reinicia solo lo que está caído e imprime lo que hizo. TrumanBox hace lo mismo por su cuenta cada pocos
segundos, así que si una box se cae una y otra vez, lee su `browser.log` y su `display.log`.

- **Chromium se cae en páginas pesadas:** revisa que el contenedor se haya levantado con `--shm-size=1g`.
- **Las boxes mueren cuando hay varias ocupadas:** la máquina se quedó sin memoria. Calcula 2 GB para la primera
  box y 1 GB por cada una adicional; detén las que no estés usando.

## El agente no tiene las herramientas de TrumanBox

- Las herramientas MCP se cargan al iniciar la sesión del agente. Después de agregar el servidor `trumanbox`,
  abre una sesión nueva. Una box nueva no necesita ninguna de las dos cosas: el mismo servidor llega a todas
  las boxes, y el agente puede crearlas por su cuenta (`box_create`).
- Claude Code: `/mcp` lista los servidores y su estado. Con el plugin, ejecuta `/trumanbox:connect` otra vez si
  falta el servidor o cambió el token.
- Prueba la dirección a mano. Esto tiene que devolver la descripción del servidor, no un error:

  ```bash
  curl -s http://localhost:6900/mcp \
    -H "Authorization: Bearer $TRUMANBOX_TOKEN" \
    -H "Content-Type: application/json" -H "Accept: application/json, text/event-stream" \
    -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"check","version":"1"}}}'
  ```

## El agente recibe `401`

Falta el token o está mal. Imprime el actual con `docker exec trumanbox trumanbox token` y compáralo. Si el token
se rotó, todos los clientes necesitan el nuevo. El encabezado es exactamente `Authorization: Bearer tb_...`.

## El agente recibe `403`

Un cliente que corre en un navegador envió un `Origin` que TrumanBox no conoce. Define `TRUMANBOX_PUBLIC_HOST`
con el nombre que usas para llegar a TrumanBox, o agrega el origen del cliente a `TRUMANBOX_ALLOWED_ORIGINS`.

## Una herramienta falla con `focus_held` o `exclusive_held`

- `focus_held`: otro tiene la pantalla: una persona en el visor o conectada por RDP, u otro agente que la tomó
  con `box_focus` o `box_view`. Las herramientas `browser_*` siguen funcionando. Cierra el visor o la ventana de
  RDP, o espera: lo que retiene un agente vence solo. Dos agentes que solo están usando `screen_*` normalmente
  no ven este error: se turnan, y cada llamada espera hasta unos 20 segundos a que termine la del otro.
- `exclusive_held`: otra sesión reservó la box completa con `box_exclusive`. Se libera solo después de 30
  minutos sin uso.

## Una herramienta falla con `not_retried`

La conexión con el navegador se cortó en medio de una acción. TrumanBox revivió la box y **no** repitió la
acción, porque puede que ya se haya ejecutado. El agente tiene que mirar la página y decidir.

## El RDP no conecta

- **Puerto:** la primera box es el `3390` y la segunda el `3391`. `trumanbox status` muestra el de cada box.
- **Usuario y contraseña:** el usuario es el nombre de la box; la contraseña son los 8 caracteres propios de la box
  (panel → **Conectar**), no la de administrador.
- **Aviso de certificado:** es lo esperado; el certificado es autofirmado. Acéptalo.
- **La parte `rdp` está caída:** `trumanbox status` muestra `rdp=DOWN`. Revive la box.
- **Los puertos 3390-3399 están ocupados en el equipo:** publica otro rango y dile a TrumanBox la base, que es
  uno menos que el primer puerto: `-p 127.0.0.1:13390-13399:3390-3399 -e TRUMANBOX_PUBLIC_RDP_BASE=13389`.
- **Desde otra máquina:** el RDP está atado a localhost. Usa un túnel SSH o una red privada
  ([Acceso remoto](remote-access.md)).

## El visor muestra una pantalla negra o "Se perdió la conexión con la pantalla"

Elige **Reconectar ahora**. Si sigue caída, revive la box. Detrás de un proxy inverso, revisa que reenvíe
WebSockets.

## No puedo pegar en el visor

Usa **Pegar** en la barra del visor: tu navegador no comparte su portapapeles con la box. Por RDP, el
portapapeles funciona como lo maneje tu cliente RDP.

## Un sitio cierra la sesión de la box una y otra vez

Es decisión del sitio (sesión vencida, una ubicación nueva, "cerrar sesión en todos los dispositivos"). Inicia
sesión de nuevo por el visor. Si pasa justo después de mudar TrumanBox a otro servidor, el sitio notó la
dirección nueva.

## Un sitio dice que el navegador no es compatible, o rechaza una clave correcta

Algunos sitios (entre ellos los de bancos) revisan si hay WebGL y a un navegador sin él lo tratan como bot. Desde
la 0.3.0 las boxes siempre tienen WebGL: en la GPU del equipo cuando el contenedor la tiene, y por software si no.
En Linux el instalador pasa `/dev/dri` si existe (se revisa con `docker exec trumanbox ls /dev/dri`); con
`docker compose`, descomenta `devices` en `compose.yaml`. Docker Desktop en Mac y Windows no puede pasar una GPU,
así que ahí WebGL va por software: funciona, más lento. Si tu TrumanBox es más antigua, actualízala con el instalador.

## Una box no llega a un servicio de mi propia máquina

Dentro de una box, `localhost` es el contenedor, no tu computador. Un servidor de desarrollo en el puerto 3000
de tu máquina no está en `http://localhost:3000` para el navegador de la box.

- **Docker Desktop (macOS, Windows):** usa `http://host.docker.internal:3000`.
- **Linux:** vuelve a crear el contenedor con una opción más, `--add-host=host.docker.internal:host-gateway`, y
  usa la misma dirección. Sin volver a crearlo, tu máquina está en la dirección de la puerta de enlace del
  puente de Docker, normalmente `172.17.0.1`
  (`docker network inspect bridge --format '{{(index .IPAM.Config 0).Gateway}}'`).

En Linux, además, el servicio tiene que escuchar en esa interfaz: un servidor atado solo a `127.0.0.1` no se
alcanza desde un contenedor. Levántalo en `0.0.0.0` (o en la dirección del puente) y cuida tu firewall.

## El sandbox de Chromium está apagado

`trumanbox status` imprime `sandbox off` cuando el contenedor se levantó con el `docker run` simple. El sandbox
propio de Chromium necesita espacios de nombres de usuario sin privilegios, que el perfil seccomp por defecto de
Docker bloquea, así que TrumanBox inicia Chromium con `--no-sandbox` y oculta la barra amarilla de advertencia
que Chromium mostraría en cada ventana. Cada box sigue siendo su propio usuario de Linux sin privilegios dentro
del contenedor.

Para encender el sandbox, vuelve a crear el contenedor con el perfil que trae TrumanBox. Es el perfil por defecto
de Docker con una regla más: se permiten `clone`, `unshare` y `setns`, que es lo que hace falta para crear un
espacio de nombres.

```bash
curl -fsSLO https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/docker/seccomp.json
docker stop trumanbox && docker rm trumanbox
docker run -d --name trumanbox --restart unless-stopped \
  --shm-size=1g --stop-timeout 30 \
  --security-opt seccomp=seccomp.json \
  -p 127.0.0.1:6900:6900 -p 127.0.0.1:3390-3399:3390-3399 \
  -v trumanbox-data:/data ghcr.io/nicolascarrasco/trumanbox
```

`docker/compose.yaml` aplica el mismo perfil por defecto. TrumanBox prueba los espacios de nombres de usuario al
arrancar y usa el sandbox cuando funcionan; ahí `trumanbox status` imprime `sandbox on`. El costo: el código
dentro del contenedor alcanza más del código de espacios de nombres del kernel, y por eso Docker bloquea esas
llamadas por defecto. No uses `--cap-add SYS_ADMIN` ni `seccomp=unconfined` para esto; entregan mucho más.

## Sigo sin resolverlo

Abre un issue con la salida de los tres comandos del principio (antes, quita tokens y contraseñas):
<https://github.com/NicolasCarrasco/trumanbox/issues>.
