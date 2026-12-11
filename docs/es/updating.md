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

TrumanBox nunca se conecta hacia afuera, así que no lo revisa por su cuenta. `trumanbox status`, `/api/health`
y el `boxes_list` del agente dicen qué versión está corriendo. En el panel, **Buscar actualizaciones** (abajo)
le pregunta a GitHub por la última versión desde tu navegador, solo cuando haces clic.

## Fijar una versión

El instalador usa `:latest`. Para quedarte en una versión, nómbrala:

```bash
TRUMANBOX_IMAGE=ghcr.io/nicolascarrasco/trumanbox:0.2.0 sh install.sh
```

(PowerShell: `$env:TRUMANBOX_IMAGE = "ghcr.io/nicolascarrasco/trumanbox:0.2.0"` antes de la línea.)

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
