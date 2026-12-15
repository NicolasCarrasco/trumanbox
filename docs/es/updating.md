# Actualizar

Actualizar es ejecutar el instalador otra vez. Descarga la imagen más nueva y vuelve a crear el contenedor.
Tus boxes, sus sesiones y descargas, la contraseña de administración, el token del agente y todos los ajustes
viven en el volumen de Docker (`trumanbox-data`), y el volumen se conserva.

Las boxes se reinician durante la actualización (sus páginas abiertas vuelven), así que hazlo cuando ningún
agente esté en medio de una tarea.

## Tres maneras

**Pídeselo a tu agente.** Pega:

```text
Actualiza TrumanBox en este computador siguiendo https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/docs/install-with-your-agent.md#updating
```

**Una línea en una terminal.** macOS y Linux:

```bash
curl -fsSL https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/install.sh | sh
```

Windows (PowerShell):

```powershell
irm https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/install.ps1 | iex
```

Al final imprime `Actualizado: <anterior> -> <nueva>`. Si esa línea no aparece, ya tenías la versión más nueva.

**Docker a mano.** Descarga la imagen, elimina el contenedor (no el volumen) y vuelve a levantarlo con el
mismo comando con que lo instalaste ([inicio rápido](quickstart.md)):

```bash
docker pull ghcr.io/nicolascarrasco/trumanbox
docker rm -f trumanbox
docker run -d --name trumanbox ...   # las mismas opciones de antes, con -v trumanbox-data:/data
```

Después abre una sesión nueva de tu agente si las herramientas cambiaron.

## ¿Hay una versión nueva?

El panel te avisa. Como mucho una vez al día, cuando lo abres, tu navegador le pregunta a GitHub por la última
versión; si es más nueva que la tuya, aparece un botón discreto **v0.X.Y disponible** en la barra de arriba, con
las novedades y el comando para actualizar. **Recordármelo después** esconde esa versión por 7 días. GitHub ve
tu dirección IP y nada más (sin cookies, sin referrer, nada de tus boxes), y el servidor de TrumanBox no hace
ninguna petición.

Para apagarlo, pon `"update_check": false` en los [ajustes](settings.md) (o `TRUMANBOX_UPDATE_CHECK=0` en el
contenedor). **Buscar actualizaciones**, abajo en el panel, sigue preguntándole a GitHub, solo cuando haces clic.
`trumanbox status`, `/api/health` y el `boxes_list` del agente dicen qué versión está corriendo.

### Cómo te enteras de una versión nueva

- **El panel**: el botón **v0.X.Y disponible** de arriba, o **Buscar actualizaciones** abajo.
- **Tu agente**: cuando el panel ve una versión más nueva, se lo cuenta al servidor de TrumanBox, y cada sesión
  de agente lo menciona una vez (en su primer `boxes_list` o `box_info`, que además trae un campo `update`). El
  agente te avisa y te deja a ti la actualización: nunca corre el instalador por su cuenta, porque las boxes se
  reinician. Con `update_check` apagado, el panel no informa nada y los agentes no dicen nada.
- **Correo de GitHub**: en el [repositorio](https://github.com/NicolasCarrasco/trumanbox), **Watch** →
  **Custom** → **Releases**.
- **Un lector de feeds**: <https://github.com/NicolasCarrasco/trumanbox/releases.atom>.

## Fijar una versión

El instalador usa `:latest`. Para quedarte en una versión, nómbrala:

```bash
TRUMANBOX_IMAGE=ghcr.io/nicolascarrasco/trumanbox:0.3.1 sh install.sh
```

(PowerShell: `$env:TRUMANBOX_IMAGE = "ghcr.io/nicolascarrasco/trumanbox:0.3.1"` antes de la línea.)

## Volver a la versión anterior

Ejecuta el instalador con la etiqueta anterior, como arriba. Si la versión nueva cambió el formato de los
datos, dejó la configuración antigua junto a la nueva, como `config.toml.bak-<número>` en el volumen: un
TrumanBox más antiguo se niega a partir con datos escritos por uno más nuevo y lo dice en
`docker logs trumanbox`. Detén el contenedor, vuelve a poner ese archivo como `config.toml` e inicia la versión
anterior.

## Cómo se numeran las versiones

[Versionado semántico](https://semver.org/lang/es/). Antes de la 1.0, un cambio que rompe algo llega solo en
una versión menor (de 0.1 a 0.2), nunca en un parche (de 0.1.0 a 0.1.1), y siempre queda escrito en el
[registro de cambios](../../CHANGELOG.md). Las imágenes se publican como `:<versión>`, `:<mayor>.<menor>` y
`:latest`.
