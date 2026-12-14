# TrumanBox installer for Windows (Windows PowerShell 5.1 and PowerShell 7).
#
#   irm https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/install.ps1 | iex
#
# It checks Docker (and offers to install Docker Desktop), starts the container `trumanbox` (panel and MCP
# on 127.0.0.1 only), does the first-run setup (an admin password and the boxes work and personal),
# registers the one MCP server `trumanbox` in Claude Code and Codex when their commands are on the PATH,
# and prints what to do next. Safe to run again: it updates the image and keeps the data.
#
# Options: -Yes (answer yes to installing Docker Desktop), -Port N (default 6900), -Uninstall (the data
# stays unless -Purge is added). `irm | iex` cannot pass parameters: set $env:TRUMANBOX_YES = 1 or
# $env:TRUMANBOX_PORT = 6900 first, or save the file and run   .\install.ps1 -Yes -Port 6900
#
# Remote access over a private network (install.sh --remote tailscale / --bind) is not an option here: on
# Windows follow docs/remote-access.md, "Publishing on a private address", by hand. The reboot race it handles is a Linux one.
#
# This file and install.sh are the one place the installation steps live: the instructions for AI agents
# (docs/install-with-your-agent.md) and the Claude Code plugin run them instead of repeating them.
# (-Name, -Volume, -Image, -NoAgent, -NoRdp and -NoOpen exist for the project's own tests.)
#
# This file is ASCII on purpose (Windows PowerShell 5.1 reads a script without a byte order mark in the
# system code page): the Spanish texts carry their accents as \uXXXX and are decoded when shown.
param(
    [switch]$Yes,
    [switch]$NoAgent,
    [int]$Port = 0,
    [string]$Image = '',
    [string]$Name = 'trumanbox',
    [string]$Volume = '',
    [switch]$NoRdp,
    [switch]$NoOpen,
    [switch]$Uninstall,
    [switch]$Purge
)

# UTF-8 first: without it accented text comes out garbled in a Windows console.
try { chcp 65001 | Out-Null } catch { }
try { [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false } catch { }
$OutputEncoding = New-Object System.Text.UTF8Encoding $false
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
try { [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12 } catch { }

$RepoRaw = 'https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main'
$PortSet = $Port -gt 0
$VolumeSet = $Volume -ne ''
$RdpSet = [bool]$NoRdp
if (-not $PortSet -and $env:TRUMANBOX_PORT) { $Port = [int]$env:TRUMANBOX_PORT; $PortSet = $true }
if ($Port -le 0) { $Port = 6900 }
if (-not $Image) { if ($env:TRUMANBOX_IMAGE) { $Image = $env:TRUMANBOX_IMAGE } else { $Image = 'ghcr.io/nicolascarrasco/trumanbox:latest' } }
if (-not $Volume) { $Volume = 'trumanbox-data' }
if ($env:TRUMANBOX_YES -eq '1') { $Yes = $true }
if ($env:TRUMANBOX_NO_AGENT -eq '1') { $NoAgent = $true }
if ($Name -notmatch '^[A-Za-z0-9_.-]+$' -or $Volume -notmatch '^[A-Za-z0-9_.-]+$') {
    Write-Host '-Name and -Volume take letters, digits, dots, dashes and underscores.'
    return
}

$Lang = 'en'
try { if ((Get-UICulture).TwoLetterISOLanguageName -eq 'es') { $Lang = 'es' } } catch { }

# T 'English' 'Espa\u00f1ol': the text in the language of the person.
function T([string]$En, [string]$Es) {
    if ($Lang -eq 'es') { return [regex]::Unescape($Es) }
    return $En
}
function Say([string]$En, [string]$Es) { Write-Host (T $En $Es) }
function Have([string]$Command) { return [bool](Get-Command $Command -ErrorAction SilentlyContinue) }

# Run a native command quietly. Returns its output as one string; $script:LastCode holds the exit code.
# (Windows PowerShell 5.1 turns a native command's stderr into errors when $ErrorActionPreference is Stop.)
function Run {
    $old = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $exe = $args[0]
        $rest = @()
        if ($args.Count -gt 1) { $rest = $args[1..($args.Count - 1)] }
        $out = & $exe @rest 2>&1 | ForEach-Object { "$_" }
        $script:LastCode = $LASTEXITCODE
    } catch {
        $out = "$_"
        $script:LastCode = 127
    } finally {
        $ErrorActionPreference = $old
    }
    return ($out -join "`n")
}

function EngineUp {
    if (-not (Have 'docker')) { return $false }
    Run docker version --format '{{.Server.Version}}' | Out-Null
    return $script:LastCode -eq 0
}

function WaitEngine {
    for ($i = 0; $i -lt 60; $i++) {
        if (EngineUp) { return $true }
        Start-Sleep -Seconds 3
    }
    return $false
}

function Confirm-Install([string]$Question) {
    if ($Yes) { return $true }
    try { $answer = Read-Host ($Question + ' [y/N]') } catch { return $false }
    return $answer -match '^(y|yes|s|si|s\u00ed)$'
}

function RefreshPath {
    $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
    $bin = Join-Path $env:ProgramFiles 'Docker\Docker\resources\bin'
    if ((Test-Path $bin) -and ($env:Path -notlike "*$bin*")) { $env:Path = $env:Path + ';' + $bin }
}

function StartDockerDesktop {
    $exe = Join-Path $env:ProgramFiles 'Docker\Docker\Docker Desktop.exe'
    if (Test-Path $exe) {
        try { Start-Process -FilePath $exe | Out-Null } catch { }
        return $true
    }
    return $false
}

function EnsureDocker {
    RefreshPath
    if (-not (Have 'docker')) {
        # Docker Desktop runs on WSL 2. If WSL is not there, its installer needs a reboot in the middle.
        $wslOk = $false
        if (Have 'wsl') {
            Run wsl --status | Out-Null
            $wslOk = $script:LastCode -eq 0
        }
        if (-not $wslOk) {
            Say 'Note: WSL 2 does not seem to be installed. Docker Desktop will install it, and Windows may ask for a restart before Docker can start.' `
                'Nota: WSL 2 no parece estar instalado. Docker Desktop lo instalar\u00e1, y Windows puede pedir un reinicio antes de que Docker pueda partir.'
        }
        $question = T 'TrumanBox needs Docker, and it is not installed. Install Docker Desktop now?' `
            'TrumanBox necesita Docker y no est\u00e1 instalado. \u00bfInstalo Docker Desktop ahora?'
        if (-not (Confirm-Install $question)) {
            Say 'Docker was not installed. Get Docker Desktop at https://www.docker.com/products/docker-desktop/ and run this again.' `
                'No se instal\u00f3 Docker. Baja Docker Desktop en https://www.docker.com/products/docker-desktop/ y vuelve a ejecutar esto.'
            return $false
        }
        Say 'Installing Docker Desktop (a few minutes; Windows may ask for permission)...' `
            'Instalando Docker Desktop (unos minutos; Windows puede pedir permiso)...'
        $installed = $false
        if (Have 'winget') {
            Run winget install -e --id Docker.DockerDesktop --accept-package-agreements --accept-source-agreements | Out-Null
            $installed = $script:LastCode -eq 0
        }
        if (-not $installed) {
            $setup = Join-Path $env:TEMP 'DockerDesktopInstaller.exe'
            try {
                Invoke-WebRequest -UseBasicParsing -Uri 'https://desktop.docker.com/win/main/amd64/Docker%20Desktop%20Installer.exe' -OutFile $setup
                $p = Start-Process -FilePath $setup -ArgumentList 'install', '--quiet', '--accept-license', '--backend=wsl-2' -Wait -PassThru
                $installed = $p.ExitCode -eq 0
            } catch {
                $installed = $false
            }
        }
        RefreshPath
        $script:DockerInstalled = $true
        if (-not $installed -and -not (Have 'docker')) {
            Say 'Docker Desktop could not be installed from here. Install it from https://www.docker.com/products/docker-desktop/ and run this again.' `
                'No se pudo instalar Docker Desktop desde aqu\u00ed. Inst\u00e1lalo desde https://www.docker.com/products/docker-desktop/ y vuelve a ejecutar esto.'
            return $false
        }
    }
    if (EngineUp) { return $true }
    Say 'Starting Docker Desktop and waiting for its engine (up to three minutes)...' `
        'Abriendo Docker Desktop y esperando su motor (hasta tres minutos)...'
    StartDockerDesktop | Out-Null
    RefreshPath
    if (WaitEngine) { return $true }
    $wslOk = $false
    if (Have 'wsl') {
        Run wsl --status | Out-Null
        $wslOk = $script:LastCode -eq 0
    }
    if (-not $wslOk) {
        Say 'Docker did not start because WSL 2 is not ready. Restart Windows (or run "wsl --install" as administrator and restart), open Docker Desktop, and run this again.' `
            'Docker no parti\u00f3 porque WSL 2 no est\u00e1 listo. Reinicia Windows (o ejecuta "wsl --install" como administrador y reinicia), abre Docker Desktop y vuelve a ejecutar esto.'
    } else {
        Say 'Docker did not start. Open Docker Desktop, accept its terms if it asks, wait until it says it is running, and run this again. If it asks for a restart, restart first.' `
            'Docker no parti\u00f3. Abre Docker Desktop, acepta sus condiciones si las pide, espera a que diga que est\u00e1 corriendo y vuelve a ejecutar esto. Si pide reiniciar, reinicia primero.'
    }
    return $false
}

function Main {
    # ------------------------------------------------------------------ uninstall
    if ($Uninstall) {
        RefreshPath
        if (-not (EngineUp)) {
            Say 'Docker does not answer: start Docker Desktop and run this again.' `
                'Docker no responde: abre Docker Desktop y vuelve a ejecutar esto.'
            return
        }
        Run docker inspect $Name | Out-Null
        if ($script:LastCode -eq 0) {
            Run docker rm -f $Name | Out-Null
            Say "Container $Name stopped and removed." "Contenedor $Name detenido y eliminado."
        } else {
            Say "There is no container named $Name." "No hay un contenedor llamado $Name."
        }
        if ($Purge) {
            Run docker volume rm $Volume | Out-Null
            if ($script:LastCode -eq 0) {
                Say "Volume $Volume deleted: the boxes and their logins are gone." "Volumen $Volume borrado: las boxes y sus sesiones ya no existen."
            } else {
                Say "There was no volume named $Volume (or it is in use)." "No hab\u00eda un volumen llamado $Volume (o est\u00e1 en uso)."
            }
        } else {
            Say "The data stays in the Docker volume $Volume (boxes, logins, settings). Add -Purge to delete it too." `
                "Los datos quedan en el volumen de Docker $Volume (boxes, sesiones, ajustes). Agrega -Purge para borrarlos tambi\u00e9n."
        }
        if (-not $NoAgent -and (Have 'claude')) {
            Run claude mcp remove trumanbox -s user | Out-Null
            if ($script:LastCode -eq 0) {
                Say 'Removed the trumanbox MCP server from Claude Code.' 'Se quit\u00f3 el servidor MCP trumanbox de Claude Code.'
            }
        }
        return
    }

    # ------------------------------------------------------------------ install
    if (-not (EnsureDocker)) { return }

    # An install made under the project's first name carries on: same boxes, same port. Only the container is replaced.
    $legacy = 'kittybox'
    Run docker inspect $Name | Out-Null
    $newThere = $script:LastCode -eq 0
    Run docker inspect $legacy | Out-Null
    if ($Name -eq 'trumanbox' -and -not $newThere -and $script:LastCode -eq 0) {
        if (-not $PortSet) {
            $old = Run docker port $legacy 6900/tcp
            if ($old -match ':(\d+)\s*$') { $script:Port = [int]$Matches[1]; $Port = $script:Port; $PortSet = $true }
        }
        if (-not $VolumeSet) {
            $old = Run docker inspect --format '{{range .Mounts}}{{.Destination}}={{.Name}};{{end}}' $legacy
            if ($script:LastCode -eq 0 -and $old -match '(?:^|;)/data=([^;]+);') { $Volume = $Matches[1]; $VolumeSet = $true }
        }
        Run docker rm -f $legacy | Out-Null
        if (Get-Command claude -ErrorAction SilentlyContinue) { Run claude mcp remove $legacy -s user | Out-Null }
    }

    $exists = $false
    Run docker inspect $Name | Out-Null
    if ($script:LastCode -eq 0) {
        $exists = $true
        # A second run keeps what the first one chose, unless a parameter says otherwise.
        if (-not $PortSet) {
            $old = Run docker port $Name 6900/tcp
            if ($old -match ':(\d+)\s*$') { $script:Port = [int]$Matches[1]; $Port = $script:Port }
        }
        if (-not $VolumeSet) {
            # No double quotes in the template: Windows PowerShell 5.1 drops them when it calls a program.
            $old = Run docker inspect --format '{{range .Mounts}}{{.Destination}}={{.Name}};{{end}}' $Name
            if ($script:LastCode -eq 0 -and $old -match '(?:^|;)/data=([^;]+);') { $Volume = $Matches[1] }
        }
        if (-not $RdpSet) {
            $running = (Run docker inspect --format '{{.State.Running}}' $Name).Trim()
            $rdp = (Run docker port $Name 3390/tcp).Trim()
            if ($running -eq 'true' -and -not $rdp) { $NoRdp = $true }
        }
    }

    if (-not $exists) {
        $wanted = @($Port)
        if (-not $NoRdp) { $wanted += 3390..3399 }
        $taken = @()
        try {
            $listening = [System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners() | ForEach-Object { $_.Port }
            $taken = @($wanted | Where-Object { $listening -contains $_ })
        } catch { }
        if ($taken.Count -gt 0) {
            $list = $taken -join ', '
            Say "These ports are already in use on this machine: $list. Free them, or choose another with -Port (and -NoRdp to leave remote desktop out)." `
                "Estos puertos ya est\u00e1n en uso en este computador: $list. Lib\u00e9ralos, o elige otro con -Port (y -NoRdp para dejar fuera el escritorio remoto)."
            return
        }
    }

    # The profile that lets Chromium's own sandbox work inside Docker.
    $seccomp = ''
    $local = ''
    if ($PSScriptRoot) { $local = Join-Path $PSScriptRoot 'docker\seccomp.json' }
    if ($local -and (Test-Path $local)) {
        $seccomp = $local
    } else {
        $dir = Join-Path $env:LOCALAPPDATA 'trumanbox'
        $file = Join-Path $dir 'seccomp.json'
        try {
            New-Item -ItemType Directory -Force -Path $dir | Out-Null
            Invoke-WebRequest -UseBasicParsing -Uri "$RepoRaw/docker/seccomp.json" -OutFile "$file.tmp"
            Move-Item -Force "$file.tmp" $file
            $seccomp = $file
        } catch {
            if (Test-Path $file) {
                $seccomp = $file
            } else {
                Say 'Note: the sandbox profile could not be downloaded, so Chromium will run without its own sandbox.' `
                    'Nota: no se pudo descargar el perfil del sandbox, as\u00ed que Chromium correr\u00e1 sin su propio sandbox.'
            }
        }
    }

    # The machine's time zone as an IANA name (PowerShell 7 / .NET 6 and later), so the boxes don't say UTC.
    $HostTz = $null
    try {
        $iana = $null
        if ([System.TimeZoneInfo]::TryConvertWindowsIdToIanaId([System.TimeZoneInfo]::Local.Id, [ref]$iana)) { $HostTz = $iana }
    } catch { }

    function StartContainer([string]$Profile) {
        $a = @('run', '-d', '--name', $Name, '--restart', 'unless-stopped', '--shm-size=1g', '--stop-timeout', '30')
        if ($Profile) { $a += @('--security-opt', "seccomp=$Profile") }
        $a += @('-p', "127.0.0.1:${Port}:6900")
        if (-not $NoRdp) { $a += @('-p', '127.0.0.1:3390-3399:3390-3399') }
        if ($Port -ne 6900) { $a += @('-e', "TRUMANBOX_PUBLIC_PORT=$Port") }
        if ($HostTz) { $a += @('-e', "TZ=$HostTz") }
        $a += @('-v', "${Volume}:/data", $Image)
        $out = Run docker @a
        return @{ Ok = ($script:LastCode -eq 0); Out = $out }
    }

    function Create {
        Say 'Starting TrumanBox (the first run downloads the image, about 500 MB)...' `
            'Levantando TrumanBox (la primera vez descarga la imagen, unos 500 MB)...'
        if ($seccomp) {
            $r = StartContainer $seccomp
            if ($r.Ok) { return $true }
            Run docker rm -f $Name | Out-Null
            Say "Note: Docker did not start it with the sandbox profile; trying without it (Chromium's own sandbox will be off)." `
                'Nota: Docker no lo levant\u00f3 con el perfil del sandbox; se intenta sin \u00e9l (el sandbox propio de Chromium queda apagado).'
        }
        $r = StartContainer ''
        if ($r.Ok) { return $true }
        Run docker rm $Name | Out-Null
        Write-Host $r.Out
        Say 'docker run failed (see the message above).' 'docker run fall\u00f3 (mira el mensaje de arriba).'
        return $false
    }

    $updated = $false
    if ($exists) {
        Say 'TrumanBox is already installed: checking for a newer image...' `
            'TrumanBox ya est\u00e1 instalado: buscando una imagen m\u00e1s nueva...'
        Run docker pull $Image | Out-Null   # an image built on this machine has no registry to pull from
        $runningImage = (Run docker inspect --format '{{.Image}}' $Name).Trim()
        $latestImage = (Run docker image inspect --format '{{.Id}}' $Image).Trim()
        $haveLatest = $script:LastCode -eq 0
        if ($haveLatest -and $latestImage -and ($runningImage -ne $latestImage)) {
            Say "Updating: the container is made again with the new image; the data stays in the volume $Volume." `
                "Actualizando: el contenedor se vuelve a crear con la imagen nueva; los datos quedan en el volumen $Volume."
            $oldVersion = ''
            if ((Run docker exec $Name trumanbox status) -match '(?m)^trumanbox (\S+)') { $oldVersion = $Matches[1] }
            Run docker stop $Name | Out-Null   # a clean stop: every Chromium writes its cookies and session to disk
            Run docker rm -f $Name | Out-Null
            if (-not (Create)) { return }
            $updated = $true
        } elseif ((Run docker inspect --format '{{.State.Running}}' $Name).Trim() -ne 'true') {
            Run docker start $Name | Out-Null
        }
    } else {
        if (-not (Create)) { return }
    }

    Say 'Waiting for TrumanBox to answer...' 'Esperando a que TrumanBox responda...'
    $healthy = $false
    for ($i = 0; $i -lt 60; $i++) {
        try {
            $h = Invoke-RestMethod -Uri "http://localhost:$Port/api/health" -TimeoutSec 3
            if ($h.ok) { $healthy = $true; break }
        } catch { }
        Start-Sleep -Seconds 2
    }
    if (-not $healthy) {
        Write-Host (Run docker logs --tail 30 $Name)
        Say "TrumanBox did not answer on port $Port within two minutes. Its last log lines are above." `
            "TrumanBox no respondi\u00f3 en el puerto $Port en dos minutos. Sus \u00faltimas l\u00edneas de log est\u00e1n arriba."
        return
    }

    # First-run setup: the admin password and the first two boxes. It works once.
    $password = ''
    $out = Run docker exec $Name trumanbox setup --generate --boxes 'work,personal' --lang $Lang --json
    if ($script:LastCode -ne 0 -and $out -match 'unrecognized arguments') {   # an older image, without --lang
        $out = Run docker exec $Name trumanbox setup --generate --boxes 'work,personal' --json
    }
    if ($script:LastCode -eq 0) {
        if ($out -match '"admin_password":\s*"([^"]*)"') { $password = $Matches[1] }
    } elseif ($out -notmatch 'already done') {
        Write-Host $out
        Say 'The first-run setup failed (see above).' 'La configuraci\u00f3n inicial fall\u00f3 (mira arriba).'
        return
    }

    $panel = "http://trumanbox.localhost:$Port"
    $viewers = @()
    $info = Run docker exec $Name trumanbox connect-info --json
    if ($script:LastCode -eq 0) {
        $viewers = @([regex]::Matches($info, '"viewer_url":\s*"([^"]*)"') | ForEach-Object { $_.Groups[1].Value })
    }

    # Connect the agents that are installed here. The token is never printed.
    $claudeOk = $false
    $codexOk = $false
    if (-not $NoAgent) {
        $token = ((Run docker exec $Name trumanbox token) -split "`n" | Where-Object { $_.Trim() } | Select-Object -Last 1)
        if ($script:LastCode -ne 0) { $token = '' }
        if ($token) { $token = $token.Trim() }
        if ($token -and (Have 'claude')) {
            Run claude mcp remove trumanbox -s user | Out-Null
            Run claude mcp add --transport http -s user trumanbox "http://localhost:$Port/mcp" --header "Authorization: Bearer $token" | Out-Null
            $claudeOk = $script:LastCode -eq 0
        }
        if ($token -and (Have 'codex')) {
            $codexDir = $env:CODEX_HOME
            if (-not $codexDir) { $codexDir = Join-Path $env:USERPROFILE '.codex' }
            New-Item -ItemType Directory -Force -Path $codexDir | Out-Null
            $config = Join-Path $codexDir 'config.toml'
            $text = ''
            if (Test-Path $config) { $text = [IO.File]::ReadAllText($config) }
            if ($text -notmatch '(?m)^\[mcp_servers\.trumanbox\]') {
                $table = "`n[mcp_servers.trumanbox]`nurl = `"http://localhost:$Port/mcp`"`nbearer_token_env_var = `"TRUMANBOX_TOKEN`"`n"
                [IO.File]::AppendAllText($config, $table, (New-Object System.Text.UTF8Encoding $false))
            }
            [Environment]::SetEnvironmentVariable('TRUMANBOX_TOKEN', $token, 'User')
            $codexOk = $true
        }
        $token = ''
    }

    # ------------------------------------------------------------------ what to do next
    Write-Host ''
    Say 'TrumanBox is running.' 'TrumanBox est\u00e1 corriendo.'
    if ($updated) {
        $newVersion = '?'
        if ((Run docker exec $Name trumanbox status) -match '(?m)^trumanbox (\S+)') { $newVersion = $Matches[1] }
        if (-not $oldVersion) { $oldVersion = '?' }
        Say "  Updated:   $oldVersion -> $newVersion (boxes, logins and settings kept)" `
            "  Actualizado: $oldVersion -> $newVersion (boxes, sesiones y ajustes conservados)"
    }
    Write-Host ''
    Say "  Panel:     $panel" "  Panel:       $panel"
    if ($password) {
        Say "  Password:  $password" "  Contrase\u00f1a:  $password"
        Say '             Shown this one time: save it in your password manager now. The panel offers to' `
            '               Se muestra solo esta vez: gu\u00e1rdala ahora en tu gestor de contrase\u00f1as. El panel te'
        Say '             replace it with one of your own the first time you sign in.' `
            '               ofrece cambiarla por una tuya la primera vez que entras.'
    } else {
        Say '  Password:  the one chosen when TrumanBox was first set up.' `
            '  Contrase\u00f1a:  la que se eligi\u00f3 cuando TrumanBox se configur\u00f3 por primera vez.'
    }
    if ($claudeOk) { Say '  Claude Code: connected (MCP server "trumanbox").' '  Claude Code: conectado (servidor MCP "trumanbox").' }
    if ($codexOk) {
        Say '  Codex: connected (config.toml, and the TRUMANBOX_TOKEN user variable: open a new terminal).' `
            '  Codex: conectado (config.toml, y la variable de usuario TRUMANBOX_TOKEN: abre una terminal nueva).'
    }
    if (-not $claudeOk -and -not $codexOk) {
        Say '  Agent: not connected from here. The panel shows the command under "Connect your agent".' `
            '  Agente: no se conect\u00f3 desde aqu\u00ed. El panel muestra el comando en "Conecta tu agente".'
    }
    Write-Host ''
    Say 'Next:' 'Ahora:'
    Say '  1. Open a box and sign in to the sites you want your agent to use there:' `
        '  1. Abre una box e inicia sesi\u00f3n en los sitios que quieres que tu agente use ah\u00ed:'
    if ($viewers.Count -gt 0) { $viewers | ForEach-Object { Write-Host "       $_" } } else { Write-Host "       $panel" }
    Say '  2. Start a NEW session of your agent (its TrumanBox tools load when a session starts).' `
        '  2. Abre una sesi\u00f3n NUEVA de tu agente (las herramientas de TrumanBox cargan al iniciar la sesi\u00f3n).'
    Say '  3. Ask it: "List my boxes", or "In the work box, open example.com and tell me the page title".' `
        '  3. P\u00eddele: "Lista mis boxes", o "En la box work, abre example.com y dime el t\u00edtulo de la p\u00e1gina".'
    Write-Host ''
    Say 'Need another box? Just ask your agent ("create a box called shopping for my store accounts").' `
        '\u00bfNecesitas otra box? P\u00eddesela a tu agente ("crea una box llamada compras para las cuentas de mi tienda").'

    if ($script:DockerInstalled) {
        Write-Host ''
        Say 'Docker was installed just now: open a NEW terminal before using docker commands (windows already open do not see it).' `
            'Docker se instal\u00f3 reci\u00e9n: abre una terminal NUEVA antes de usar comandos docker (las ventanas ya abiertas no lo ven).'
    }

    if (-not $NoOpen) {
        try { Start-Process $panel | Out-Null } catch { }
    }
}

Main
