# Correrlo en un servidor

TrumanBox en un servidor chico en la nube (un VPS): boxes que siguen arriba cuando tu notebook duerme, a las que
llegas desde tu notebook y tu teléfono, y nunca desde internet. Esta página lleva un servidor Ubuntu o Debian
recién creado a una instalación funcionando por Tailscale en unos quince minutos. Las otras formas de entrar
están en [Acceso remoto](remote-access.md).

Estado: el instalador con `--remote tailscale` está probado en un servidor Linux amd64 (panel, visor, RDP y MCP
desde otros dispositivos de la tailnet). Este camino exacto desde un VPS nuevo, un reinicio completo del
servidor y los servidores arm64 están **sin probar todavía**.

## Qué servidor

Sirve cualquier proveedor. Lo que necesitas: una dirección IPv4 pública, **2 GB de RAM o más**, Ubuntu 24.04 o
Debian 12, y acceso por SSH con llave. No hay que abrir ningún puerto de entrada para TrumanBox.

**La memoria** es lo que define el tamaño. Medido:

| | Memoria |
|---|---|
| Una box dormida (su navegador cerrado, la pantalla se mantiene) | unos 20 MB |
| Una box activa, unas pocas pestañas normales | unos 330-440 MB |
| Una box activa, varias sesiones de agentes y pestañas pesadas | 1-2 GB |

Una box se duerme tras 30 minutos sin uso y despierta en medio segundo, así que lo que cuenta es cuántas están
**activas al mismo tiempo**. Un punto de partida seguro: 1 GB de RAM por cada dos boxes activas, más 1 GB para
el sistema, Docker y el propio TrumanBox; cuenta una box con pestañas pesadas como 1-2 GB por sí sola. O sea,
2 GB para una o dos boxes trabajando a la vez y 4 GB para cuatro a seis. En un servidor de 2 GB, un archivo de
intercambio (swap) de 2 GB evita que un momento de carga termine con el kernel cerrando un navegador:

```bash
sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
```

**CPU.** 2 vCPU alcanzan para tres o cuatro boxes. Con 1 vCPU no está medido; espera que las páginas carguen
lento.

**Disco.** La imagen pesa unos 500 MB de descarga y ocupa más una vez descomprimida. Cada box crece con su
perfil, su caché y sus descargas. 20 GB de disco es un comienzo holgado; `docker system df -v` muestra lo usado.

**Arquitectura.** La imagen se publica para amd64 y arm64, así que un servidor ARM descarga la que le toca con el
mismo comando. Probado en amd64; arm64 está sin probar todavía.

## Paso a paso

### 1. Prepara el servidor

Crea el servidor con tu llave SSH y entra. Usa un usuario normal con `sudo`, no `root`:

```bash
ssh tu-usuario@203.0.113.10    # la dirección pública del servidor, del panel del proveedor
sudo apt update && sudo apt upgrade -y
sudo apt install -y unattended-upgrades    # actualizaciones de seguridad solas
```

### 2. Docker

El instalador de TrumanBox instala Docker si falta (con el script oficial de Docker, después de preguntar una
vez). Para hacerlo tú antes:

```bash
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER    # después cierra la sesión y vuelve a entrar
```

### 3. Tailscale

Instálalo en el servidor y en cada dispositivo que vas a usar (notebook, teléfono: las apps están en las tiendas
de siempre), todos con la misma cuenta:

```bash
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up
```

`tailscale up` muestra un enlace; ábrelo para sumar el servidor a tu tailnet. En la consola de administración,
activa MagicDNS (viene activado en las tailnets nuevas) y desactiva el vencimiento de la llave de este servidor,
o se cae de la tailnet a los 180 días. `tailscale status` ya debería listar tus dispositivos.

### 4. TrumanBox

```bash
curl -fsSL https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/install.sh | sh -s -- --remote tailscale --yes
```

El contenedor escucha solo en el `127.0.0.1` del servidor, y Tailscale le reenvía los puertos 6900 y 3390-3399
desde la tailnet. Al final, la salida muestra la dirección del panel, con el nombre MagicDNS del servidor, y la
contraseña de administrador. **Guárdala ahora**: se muestra una sola vez.

### 5. Abre el panel

Desde tu notebook o tu teléfono, con Tailscale encendido:

```
https://box-server.tailnet-name.ts.net:6900
```

(Cámbiala por la dirección que mostró el instalador.) Entra, abre una box e inicia sesión en tus sitios. Es
`https` cuando la tailnet tiene HTTPS Certificates activado, y `http` si no; en los dos casos Tailscale cifra el
tráfico entre tus dispositivos (ver [Acceso remoto](remote-access.md#tailscale-recomendado)).

### 6. Conecta tu agente

El instalador conecta un agente solo cuando Claude Code o Codex corren en el mismo servidor. El tuyo
probablemente corre en tu notebook: en el panel, abre **Conecta tu agente** y copia el comando de tu cliente. Ya
trae la dirección del servidor. Para Claude Code se ve así:

```bash
claude mcp add --transport http -s user trumanbox https://box-server.tailnet-name.ts.net:6900/mcp --header "Authorization: Bearer tb_..."
```

Para Codex y otros clientes MCP, la misma dirección y el mismo encabezado: ver
[Conecta tu agente](connect-your-agent.md). Abre una sesión nueva del agente y pídele «Lista mis boxes». Para un
agente que solo debe usar una box, créale su propio token: `docker exec trumanbox trumanbox token add <box>` en
el servidor.

### 7. Firewall

Docker publica TrumanBox solo en `127.0.0.1`, y Tailscale no necesita puertos de entrada. Así que la única puerta
pública es SSH. Cierra todo lo demás:

```bash
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw allow OpenSSH
sudo ufw allow in on tailscale0
sudo ufw enable
```

Si tu proveedor también tiene un firewall en la nube, deja pasar ahí solo TCP 22.

**O ningún puerto público**, con Tailscale SSH: `sudo tailscale set --ssh`, agrega una regla `ssh` para el
servidor en la política de tu tailnet si no tiene, y comprueba que `ssh tu-usuario@box-server` funciona por la
tailnet **desde una terminal nueva** antes de ejecutar `sudo ufw delete allow OpenSSH`. Deja la consola web del
proveedor como camino de vuelta.

Por qué no abrir el 6900 «solo un rato»: Docker escribe sus propias reglas de firewall, y un puerto publicado en
`0.0.0.0` se salta `ufw` por completo. El panel controla navegadores con la sesión iniciada en tus cuentas; no
tiene nada que hacer en internet. Por eso el instalador se niega a publicarlo ahí.

## Actualizar

Ejecuta de nuevo la misma línea del instalador. Descarga la imagen nueva, rehace el contenedor y conserva el
volumen, la contraseña, el token y los reenvíos de Tailscale (recuerda `--remote tailscale`). Las boxes se
reinician, así que hazlo cuando ningún agente esté a mitad de una tarea. Más en [Actualizar](updating.md).

El servidor: `unattended-upgrades` se encarga de las actualizaciones de seguridad; reinícialo de vez en cuando
por un kernel nuevo (existe `/var/run/reboot-required` cuando lo pide). Tailscale puede actualizarse solo:
`sudo tailscale set --auto-update`. Después de un reinicio, el panel debería responder de nuevo en menos de un
minuto; si no, ver [Si TrumanBox se detuvo tras un reinicio](remote-access.md#si-trumanbox-se-detuvo-tras-un-reinicio).

## Respaldos

Todo está en el volumen de Docker `trumanbox-data`: las boxes, **sus cookies y sesiones iniciadas**, la
contraseña de administrador, los tokens de agente y la bóveda de secretos. Una copia es una copia de tus cuentas,
así que **guarda los respaldos cifrados**, y nunca en un bucket público.

En el servidor, detén TrumanBox para que los navegadores escriban sus cookies en disco, y escribe un archivo
cifrado:

```bash
docker stop trumanbox
docker run --rm -v trumanbox-data:/data:ro busybox tar czf - -C /data . \
  | gpg --symmetric --cipher-algo AES256 -o trumanbox-$(date +%F).tgz.gpg
docker start trumanbox
```

`gpg` pide una frase de paso; guárdala en otro lugar que no sea el servidor. Saca el archivo del servidor
(`scp tu-usuario@box-server:trumanbox-*.tgz.gpg .`). Para restaurar, en un volumen vacío de este u otro
servidor:

```bash
docker volume create trumanbox-data
gpg -d trumanbox-2026-01-31.tgz.gpg | docker run --rm -i -v trumanbox-data:/data busybox tar xzf - -C /data
```

Después ejecuta el instalador (con `--remote tailscale` en un servidor nuevo). Algunos sitios pueden pedirte
iniciar sesión de nuevo desde una dirección nueva;
eso lo deciden ellos. Las instantáneas (snapshots) del disco completo que ofrece el proveedor también sirven, y
guardan las mismas cookies: trátalas igual. Sin cifrar y con más detalle:
[Respaldar y restaurar](boxes.md#respaldar-y-restaurar).

## La frase de paso de la bóveda

Los secretos de la box (contraseñas y números de identificación que un agente completa sin verlos) van cifrados
en el volumen, pero por defecto la llave también está en el volumen. En un servidor, donde el disco, sus
instantáneas y tus respaldos quedan en manos de otros, define una frase de paso:

```bash
docker exec -it trumanbox trumanbox secret passphrase set
```

Así, una copia del volumen no abre los secretos guardados. El costo: después de cada reinicio (una
actualización, un reinicio del servidor) la bóveda queda bloqueada hasta que la desbloqueas en el panel o con
`docker exec -it trumanbox trumanbox secret unlock`; mientras tanto, los agentes que necesitan un secreto reciben
un enlace para desbloquearla y te lo pasan. Las cookies y las sesiones iniciadas no quedan cubiertas por la frase
de paso. Detalles: [Secretos de la box](secrets.md#una-frase-de-paso-para-los-secretos-opcional).

## Lista de comprobación

- [ ] `docker ps` muestra `127.0.0.1:` delante de cada puerto de TrumanBox, nunca `0.0.0.0:`.
- [ ] Desde un teléfono con datos móviles y Tailscale **apagado**, `http://<dirección pública>:6900` no carga.
- [ ] `sudo ufw status` deja pasar solo SSH y `tailscale0` (o nada público, con Tailscale SSH).
- [ ] La contraseña de administrador está guardada en tu gestor de contraseñas.
- [ ] La bóveda tiene frase de paso, y los respaldos van cifrados y guardados fuera del servidor.
