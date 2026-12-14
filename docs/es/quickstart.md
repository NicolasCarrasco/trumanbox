# Inicio rápido

De cero a un agente trabajando en su propia box. Unos cinco minutos, casi todos de Docker bajando la imagen.

Necesitas 2 GB de memoria libre. Probado en Linux (amd64) y en Windows 11 con Docker Desktop. macOS y las
máquinas arm64 (Apple Silicon, placas y servidores ARM): la imagen está publicada, todavía sin probar; cuéntanos
cómo te va.

## Instalar: tres caminos

Elige uno. Los dos primeros hacen lo mismo, porque el asistente ejecuta el mismo instalador que la línea de
terminal.

### Pídeselo a tu asistente

Pega esto en Claude Code (terminal o aplicación de escritorio) o en Codex CLI:

```text
Instala TrumanBox en este computador siguiendo paso a paso https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/docs/install-with-your-agent.md. Usa los valores por defecto y no me preguntes nada, salvo que algo falle.
```

### Una línea en la terminal

macOS y Linux:

```bash
curl -fsSL https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/install.sh | sh
```

Windows (PowerShell):

```powershell
irm https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/install.ps1 | iex
```

El instalador revisa Docker (y pregunta una vez antes de instalarlo si falta), levanta el contenedor con sus
puertos solo en este computador, crea las boxes `work` y `personal`, conecta Claude Code y Codex CLI si están
instalados, y muestra la dirección del panel, la contraseña de administrador que generó (una sola vez:
guárdala) y qué hacer después. Ejecútalo de nuevo cuando quieras para actualizar; tus datos quedan.

Opciones: `--yes` (sin pregunta), `--port N` (puerto del panel, 6900 por defecto), `--remote tailscale` o
`--bind <dirección>` (entrar desde tus otros dispositivos por una red privada: ver
[Acceso remoto](remote-access.md#elige-un-camino)) y `--uninstall` (agrega `--purge`
para borrar también los datos). Van después de `sh -s --`, como en `... | sh -s -- --yes --port 7000`.
En PowerShell define antes `$env:TRUMANBOX_YES = 1` o `$env:TRUMANBOX_PORT`, o guarda el archivo y ejecuta
`.\install.ps1 -Yes`. Lee los scripts antes de ejecutarlos: [`install.sh`](../../install.sh),
[`install.ps1`](../../install.ps1).

### Docker a mano

La referencia, para quien quiere ver cada opción:

```bash
curl -fsSLO https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/docker/seccomp.json
docker run -d --name trumanbox --restart unless-stopped --shm-size=1g --security-opt seccomp=seccomp.json -p 127.0.0.1:6900:6900 -p 127.0.0.1:3390-3399:3390-3399 -v trumanbox-data:/data ghcr.io/nicolascarrasco/trumanbox:latest
```

Después abre <http://trumanbox.localhost:6900>: la primera visita muestra un asistente donde eliges la
contraseña de administrador y tus primeras boxes.

| Opción | Para qué |
|---|---|
| `--restart unless-stopped` | TrumanBox vuelve solo después de reiniciar el equipo |
| `--shm-size=1g` | Chromium guarda ahí su memoria compartida; el valor por defecto es muy chico |
| `--security-opt seccomp=seccomp.json` | Deja correr el sandbox propio de Chromium (el archivo es [`docker/seccomp.json`](../../docker/seccomp.json), que baja la primera línea) |
| `-p 127.0.0.1:6900:6900` | El panel, el visor y MCP, solo en esta máquina |
| `-p 127.0.0.1:3390-3399:3390-3399` | RDP, un puerto por box, solo en esta máquina |
| `-v trumanbox-data:/data` | Todo lo que vale la pena conservar: configuración, secretos y el perfil de cada box |

Sin `--security-opt`, la configuración por defecto de Docker bloquea el sandbox propio de Chromium y Chromium
corre sin él. El instalador y el archivo de Compose ([Construir desde el código](#construir-desde-el-código))
también lo agregan. Mantenlo siempre que una box tenga sesiones reales o los agentes abran páginas en las que
no confías. `docker exec trumanbox trumanbox status` imprime `sandbox on` o `sandbox off` en su primera línea.

## Después de instalar

### 1. Entra al panel

Abre <http://trumanbox.localhost:6900> y entra con la contraseña de administrador. (`trumanbox.localhost` es este
mismo computador: los navegadores resuelven solos cualquier nombre `*.localhost`, y `localhost:6900` a secas
también funciona.) Si la contraseña la generó el instalador, el panel te ofrece una vez cambiarla por una
tuya; **Cambiar contraseña**, en la barra de arriba, lo hace después.

La **bahía** es el inicio del panel: una tarjeta por box, con una miniatura en vivo de su pantalla, su estado,
la memoria que usa y las sesiones de agentes conectadas. Una instalación nueva muestra arriba una lista de
tres pasos que se van marcando solos a medida que haces lo que sigue.

### 2. Inicia sesión en tus cuentas

Elige **Abrir visor** en una box. Estás viendo su pantalla: una ventana de Chromium lista para usar. Entra a los
sitios para los que es esa box e inicia sesión, igual que en un notebook nuevo. Eso es todo: la box queda con
la sesión iniciada.

Más sobre este paso, incluido RDP y qué se guarda: [Iniciar sesión en los sitios](logging-in.md).

### 3. Conecta tu agente

El instalador ya lo hizo para Claude Code y Codex CLI: abre una sesión **nueva** del agente, porque las
herramientas MCP se cargan al iniciar la sesión. Si no, **Conecta tu agente** en la bahía muestra un comando
con tu token ya puesto; pégalo y abre una sesión nueva. Detalles: [Conecta tu agente](connect-your-agent.md).

### 4. Primera tarea

Pide algo que necesite un navegador:

> Usa la box work: abre example.com y dime el título de la página.

El agente llama a `boxes_list`, navega y lee la página. Abre el visor mientras trabaja y vas a ver moverse su
ventana. Cuando termina puede cerrar sus propias ventanas (`box_release`); si no lo hace, su sesión vence sola
y las ventanas se cierran en ese momento. En los dos casos la box queda con la sesión iniciada.

Después prueba algo que necesite una sesión:

> En la box work, abre mi bandeja de entrada y lista los asuntos sin leer de hoy.

¿Necesitas otra box? Pídela ("crea una box llamada compras para las cuentas de mi tienda"): el agente la crea
y te da el enlace para iniciar sesión ahí.

Si el sitio pide una contraseña o un código que solo tú tienes, el agente te da el enlace del visor y espera.
Inicia sesión, dile "listo" y continúa.

Deja una box sin uso por 30 minutos y se duerme para liberar memoria. El siguiente pedido la despierta en cerca
de medio segundo, con la sesión iniciada. Más en [Boxes](boxes.md#dormir).

## El día a día

```bash
docker exec trumanbox trumanbox status      # qué está corriendo
docker logs trumanbox                      # el registro del servicio
docker stop trumanbox                      # detener todo (los navegadores cierran bien)
docker start trumanbox                     # y volver a levantarlo
```

Para actualizar, ejecuta el instalador de nuevo. A mano: baja la imagen nueva y vuelve a crear el contenedor.
El volumen conserva tus boxes y sus sesiones:

```bash
docker pull ghcr.io/nicolascarrasco/trumanbox
docker stop trumanbox && docker rm trumanbox
# y el mismo docker run de antes
```

## Construir desde el código

```bash
git clone https://github.com/NicolasCarrasco/trumanbox
cd trumanbox
docker compose -f docker/compose.yaml up -d --build
```

El archivo de Compose construye la imagen en tu máquina, llama `trumanbox` al contenedor, publica los mismos
puertos en `127.0.0.1` y aplica `docker/seccomp.json`, así que el sandbox de Chromium queda encendido.

## Siguiente

- [Conecta tu agente](connect-your-agent.md): la configuración para Claude Code y Codex CLI, y lo que viene.
- [Boxes](boxes.md): agregar, detener, borrar y respaldar.
- [Acceso remoto](remote-access.md): entrar desde otra máquina, de forma segura.
- [Correrlo en un servidor](cloud.md): un VPS al que llegas desde tu notebook y tu teléfono por Tailscale.
