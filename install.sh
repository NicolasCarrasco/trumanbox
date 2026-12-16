#!/bin/sh
# TrumanBox installer for macOS and Linux.
#
#   curl -fsSL https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/install.sh | sh
#   curl -fsSL https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/install.sh | sh -s -- --yes
#
# It checks Docker, starts the container `trumanbox` (panel and MCP on 127.0.0.1 only), does the first-run
# setup (an admin password and the boxes work and personal), registers the one MCP server `trumanbox` in
# Claude Code and Codex when their commands are on the PATH, and prints what to do next.
# Safe to run again: it updates the image and keeps the data. Nothing is exposed to the network unless
# --remote or --bind asks for it, and then only to a private network.
#
# Options:
#   --yes               answer yes to the questions (installing Docker, the reboot setting); also TRUMANBOX_YES=1
#   --port N            port of the panel and MCP on this machine (default 6900); also TRUMANBOX_PORT
#   --remote tailscale  reach TrumanBox from the devices on your tailnet, through `tailscale serve` (the panel
#                       over HTTPS with the tailnet's certificate when HTTPS is on in the tailnet)
#   --bind ADDRESS      also publish on this private address (WireGuard, a LAN); on Linux it offers the
#                       setting that keeps TrumanBox up after a reboot
#   --public-host NAME  the name other devices use (default: the MagicDNS name, or the --bind address)
#   --local             back to this machine only: undoes --remote and --bind
#   --no-gpu            don't pass the GPU (/dev/dri) to the boxes (on Linux it is passed when there is one);
#                       WebGL then runs in software; kept on later runs until --gpu
#   --uninstall         stop and remove the container; the data stays unless --purge is added
#   --help              show this text
#
# Why two mechanisms (docs/remote-access.md, "Publishing on a private address"): published on a private address, Docker can start
# at boot before that address exists, fail with "cannot assign requested address" and never try again.
# With --remote tailscale the ports stay on 127.0.0.1 and tailscaled forwards its own ports to them, so
# there is no race; --bind keeps the private address and asks for net.ipv4.ip_nonlocal_bind instead.
#
# This file and install.ps1 are the one place the installation steps live: the instructions for AI
# agents (docs/install-with-your-agent.md) and the Claude Code plugin run them instead of repeating them.
# (--name, --volume, --image, --no-agent, --no-rdp and --no-open exist for the project's own tests.)
set -eu

REPO_RAW="https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main"
IMAGE="${TRUMANBOX_IMAGE:-ghcr.io/nicolascarrasco/trumanbox:latest}"
IMAGE_SET=0
[ -n "${TRUMANBOX_IMAGE:-}" ] && IMAGE_SET=1
PORT="${TRUMANBOX_PORT:-6900}"
NAME="trumanbox"
VOLUME="trumanbox-data"
YES=0
NO_AGENT=0
NO_GPU=0
GPU_SET=0
NO_RDP=0
NO_OPEN=0
UNINSTALL=0
UPDATED=0
OLD_VERSION=""
PURGE=0
PORT_SET=0
VOLUME_SET=0
RDP_SET=0
SUDO=0
REMOTE=""       # tailscale, local, or empty: keep what the container has
BIND=""         # private address published next to 127.0.0.1
BIND_SET=0
PUBLIC_HOST=""  # TRUMANBOX_PUBLIC_HOST
PUBLIC_SCHEME=http # TRUMANBOX_PUBLIC_SCHEME: https when tailscale serve puts its certificate in front of the panel
HOST_SET=0
TS_SUDO=0
[ "${TRUMANBOX_YES:-}" = 1 ] && YES=1
[ "${TRUMANBOX_NO_AGENT:-}" = 1 ] && NO_AGENT=1
[ -n "${TRUMANBOX_PORT:-}" ] && PORT_SET=1

case "${LC_ALL:-${LC_MESSAGES:-${LANG:-}}}" in
  es*) L=es ;;
  *) L=en ;;
esac

# say "English" "Español": one line in the language of the person.
say() {
  if [ "$L" = es ]; then printf '%s\n' "$2"; else printf '%s\n' "$1"; fi
}

die() {
  say "$1" "$2" >&2
  exit 1
}

usage() {
  cat <<'USAGE'
TrumanBox installer for macOS and Linux.

  curl -fsSL https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/install.sh | sh
  curl -fsSL https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/install.sh | sh -s -- --yes

Options:
  --yes               answer yes to the questions (installing Docker, the reboot setting)
  --port N            port of the panel and MCP on this machine (default 6900)
  --remote tailscale  reach TrumanBox from the devices on your tailnet (survives reboots)
  --bind ADDRESS      also publish on this private address (WireGuard, a LAN)
  --public-host NAME  the name other devices use (default: the MagicDNS name, or the --bind address)
  --local             back to this machine only: undoes --remote and --bind
  --no-gpu            don't pass the GPU (/dev/dri) to the boxes; WebGL then runs in software
  --gpu               pass the GPU again after an earlier --no-gpu
  --uninstall         stop and remove the container; the data stays unless --purge is added
  --help              show this text
USAGE
}

need_value() {
  [ $# -ge 2 ] || die "Option $1 needs a value." "La opción $1 necesita un valor."
}

while [ $# -gt 0 ]; do
  case "$1" in
    --yes | -y) YES=1 ;;
    --no-agent) NO_AGENT=1 ;;
    --no-gpu) NO_GPU=1; GPU_SET=1 ;;
    --gpu) NO_GPU=0; GPU_SET=1 ;;
    --no-rdp) NO_RDP=1; RDP_SET=1 ;;
    --no-open) NO_OPEN=1 ;;
    --uninstall) UNINSTALL=1 ;;
    --purge) PURGE=1 ;;
    --port) need_value "$@"; PORT="$2"; PORT_SET=1; shift ;;
    --port=*) PORT="${1#*=}"; PORT_SET=1 ;;
    --remote) need_value "$@"; REMOTE="$2"; shift ;;
    --remote=*) REMOTE="${1#*=}" ;;
    --bind) need_value "$@"; BIND="$2"; BIND_SET=1; shift ;;
    --bind=*) BIND="${1#*=}"; BIND_SET=1 ;;
    --public-host) need_value "$@"; PUBLIC_HOST="$2"; HOST_SET=1; shift ;;
    --public-host=*) PUBLIC_HOST="${1#*=}"; HOST_SET=1 ;;
    --local) REMOTE=local ;;
    --image) need_value "$@"; IMAGE="$2"; IMAGE_SET=1; shift ;;
    --image=*) IMAGE="${1#*=}"; IMAGE_SET=1 ;;
    --name) need_value "$@"; NAME="$2"; shift ;;
    --name=*) NAME="${1#*=}" ;;
    --volume) need_value "$@"; VOLUME="$2"; VOLUME_SET=1; shift ;;
    --volume=*) VOLUME="${1#*=}"; VOLUME_SET=1 ;;
    --help | -h) usage; exit 0 ;;
    *) die "Unknown option: $1 (see --help)." "Opción desconocida: $1 (mira --help)." ;;
  esac
  shift
done

case "$PORT" in
  '' | *[!0-9]*) die "--port takes a number." "--port lleva un número." ;;
esac
case "$NAME" in
  '' | *[!A-Za-z0-9_.-]*) die "--name takes letters, digits, dots, dashes and underscores." \
    "--name lleva letras, dígitos, puntos, guiones y guiones bajos." ;;
esac
case "$VOLUME" in
  '' | *[!A-Za-z0-9_.-]*) die "--volume takes letters, digits, dots, dashes and underscores." \
    "--volume lleva letras, dígitos, puntos, guiones y guiones bajos." ;;
esac

case "$REMOTE" in
  '' | tailscale | local) : ;;
  *) die "--remote takes tailscale (for WireGuard or another private network, use --bind ADDRESS)." \
    "--remote lleva tailscale (para WireGuard u otra red privada, usa --bind DIRECCIÓN)." ;;
esac
if [ "$BIND_SET" = 1 ] && [ -n "$REMOTE" ]; then
  die "Choose one: --bind, --remote tailscale or --local." "Elige una: --bind, --remote tailscale o --local."
fi
if [ "$HOST_SET" = 1 ] && [ "$REMOTE" = local ]; then
  die "--public-host does not go with --local." "--public-host no va con --local."
fi
case "$PUBLIC_HOST" in
  *[!A-Za-z0-9.:-]*) die "--public-host takes a host name or an address." "--public-host lleva un nombre de host o una dirección." ;;
esac

# private_address ADDRESS: true for the ranges a private network uses. A public address, or 0.0.0.0,
# would put signed-in browsers on the internet: the installer refuses those.
private_address() {
  case "$1" in
    *:*)
      case "$1" in
        [fF][cCdD]*:*) return 0 ;; # IPv6 unique local (Tailscale's fd7a:115c:a1e0::/48 included)
        *) return 1 ;;
      esac
      ;;
  esac
  printf '%s\n' "$1" | grep -Eq '^[0-9]{1,3}(\.[0-9]{1,3}){3}$' || return 1
  a="${1%%.*}"
  rest="${1#*.}"
  b="${rest%%.*}"
  case "$a" in
    10 | 127) return 0 ;;
    192) [ "$b" = 168 ] ;;
    172) [ "$b" -ge 16 ] && [ "$b" -le 31 ] ;;
    100) [ "$b" -ge 64 ] && [ "$b" -le 127 ] ;; # carrier-grade NAT range, the one Tailscale uses
    *) return 1 ;;
  esac
}

if [ "$BIND_SET" = 1 ]; then
  BIND="${BIND#[}"
  BIND="${BIND%]}"
  if ! private_address "$BIND"; then
    die "--bind takes a private address (10.x, 172.16-31.x, 192.168.x, 100.64-127.x, fc00::/7). Never 0.0.0.0 or a public address: see docs/remote-access.md." \
      "--bind lleva una dirección privada (10.x, 172.16-31.x, 192.168.x, 100.64-127.x, fc00::/7). Nunca 0.0.0.0 ni una dirección pública: mira docs/es/remote-access.md."
  fi
fi

OS="$(uname -s 2>/dev/null || echo unknown)"

have() {
  command -v "$1" >/dev/null 2>&1
}

# docker, through sudo when this user may not use it yet.
dk() {
  if [ "$SUDO" = 1 ]; then sudo docker "$@"; else docker "$@"; fi
}

engine_up() {
  dk version --format '{{.Server.Version}}' >/dev/null 2>&1
}

wait_engine() {
  i=0
  while [ "$i" -lt 60 ]; do
    if engine_up; then return 0; fi
    i=$((i + 1))
    sleep 3
  done
  return 1
}

# One yes/no question. Read from the terminal, because with `curl | sh` standard input is the script.
confirm() {
  if [ "$YES" = 1 ]; then return 0; fi
  if ! (: </dev/tty) 2>/dev/null; then return 1; fi
  printf '%s [y/N] ' "$1" >/dev/tty
  answer=""
  read -r answer </dev/tty || answer=""
  case "$answer" in
    y | Y | yes | Yes | s | S | si | Si | sí | Sí) return 0 ;;
  esac
  return 1
}

fetch() {
  # fetch URL: the body on standard output; fails when nothing answers.
  if have curl; then
    curl -fsS -m 5 "$1"
  elif have wget; then
    wget -q -T 5 -O - "$1"
  else
    return 1
  fi
}

download() {
  # download URL FILE
  if have curl; then
    curl -fsSL -m 30 -o "$2" "$1"
  elif have wget; then
    wget -q -T 30 -O "$2" "$1"
  else
    return 1
  fi
}

# ---------------------------------------------------------------------------- private networks

# tailscale, through sudo once it turned out this user may not change Tailscale's settings.
tsx() {
  if [ "$TS_SUDO" = 1 ]; then sudo tailscale "$@"; else tailscale "$@"; fi
}

# ts_try ARGS...: run a tailscale command; on "access denied" switch to sudo once and try again.
ts_try() {
  ts_out="$(tsx "$@" 2>&1)" && return 0
  if [ "$TS_SUDO" = 0 ] && [ "$(id -u)" != 0 ] && have sudo; then
    case "$ts_out" in
      *[Aa]ccess\ denied* | *[Pp]ermission* | *operator* | *[Nn]ot\ permitted*)
        say "Tailscale needs sudo to change its settings here (or once: sudo tailscale set --operator=\$USER)." \
          "Tailscale pide sudo para cambiar sus ajustes aquí (o una vez: sudo tailscale set --operator=\$USER)."
        TS_SUDO=1
        ts_out="$(tsx "$@" 2>&1)" && return 0
        ;;
    esac
  fi
  return 1
}

# The tailnet name of this machine (MagicDNS), or its Tailscale IPv4 address when MagicDNS is off.
tailscale_name() {
  json="$(tailscale status --json 2>/dev/null || true)"
  dns="$(printf '%s\n' "$json" | awk '/"Self": *\{/ { self = 1 } self && /"DNSName":/ { print; exit }' |
    sed -n 's/.*"DNSName": *"\([^"]*\)".*/\1/p')"
  dns="${dns%.}"
  if [ -n "$dns" ] && ! printf '%s\n' "$json" | grep -q '"MagicDNSEnabled": *false'; then
    printf '%s\n' "$dns"
  else
    tailscale ip -4 2>/dev/null | sed -n 1p
  fi
}

# rdp_ports: the RDP ports this installation publishes (none with --no-rdp).
rdp_ports() {
  [ "$NO_RDP" = 1 ] && return 0
  p=3390
  while [ "$p" -le 3399 ]; do
    printf '%s\n' "$p"
    p=$((p + 1))
  done
}

# The ports whose `tailscale serve` forwards this install set up, one per line, so that taking them away later
# touches those and nothing else. One file per container name: a second install (another --name and port, a
# test) keeps its own list. Installs made before 0.3.1 have none, and then nothing is taken away.
ts_record() {
  printf '%s\n' "${XDG_CONFIG_HOME:-$HOME/.config}/trumanbox/tailscale-serve.$NAME"
}

# ts_tcp_to_self STATUS PORT: true when, in STATUS (`tailscale serve status --json`), tailscaled forwards the
# raw TCP of PORT to 127.0.0.1:PORT, the target this installer sets. A forward that now points elsewhere is
# somebody else's. Whitespace goes first, so the pretty-printed and the compact JSON read the same.
ts_tcp_to_self() {
  printf '%s\n' "$1" | tr -d ' \t\r\n' | grep -q "\"$2\":{[^}]*\"TCPForward\":\"127\.0\.0\.1:$2\""
}

# ts_https_to_self STATUS PORT: true when tailscaled serves PORT over HTTPS (the tailnet's certificate) and
# hands every request to http://127.0.0.1:PORT, the way this installer sets up the panel.
ts_https_to_self() {
  printf '%s\n' "$1" | tr -d ' \t\r\n' |
    grep -q "\"[^\"]*:$2\":{\"Handlers\":{\"/\":{\"Proxy\":\"http://127\.0\.0\.1:$2\"}}"
}

# ts_forwards_to_self STATUS PORT: either of the two.
ts_forwards_to_self() {
  ts_tcp_to_self "$1" "$2" || ts_https_to_self "$1" "$2"
}

# ts_off STATUS PORT: take away this installer's forward on PORT, whichever kind it is.
ts_off() {
  if ts_tcp_to_self "$1" "$2"; then ts_try serve --tcp="$2" off; else ts_try serve --https="$2" off; fi
}

# ts_https_ok NAME: true when the tailnet gives this machine a certificate for NAME (HTTPS is on in the
# tailnet's DNS settings, and NAME is its MagicDNS name). Without one, `tailscale serve --https` would fail.
ts_https_ok() {
  case "$1" in '' | *[!A-Za-z0-9.-]*) return 1 ;; esac
  tailscale status --json 2>/dev/null | tr -d ' \t\r\n' | grep -o '"CertDomains":\[[^]]*\]' |
    grep -Fqi "\"$1\""
}

# tailscale_serve: tailscaled listens on PORT and 3390-3399 of the tailnet address and forwards each one to
# 127.0.0.1, where Docker publishes TrumanBox. The setting lives in tailscaled and comes back with it after a
# reboot; Docker only ever binds 127.0.0.1, which exists from the first instant, so there is no boot race.
# Each forward that tailscaled accepts is written down (ts_record) as it goes.
tailscale_serve() {
  TS_OK=1
  rec="$(ts_record)"
  want=" $PORT $(rdp_ports | tr '\n' ' ')"
  # A forward an earlier run set and this one does not (another --port, or --no-rdp now) goes first, if it
  # still points where that run left it.
  status="$(tailscale serve status --json 2>/dev/null || true)"
  if [ -f "$rec" ]; then
    recorded="$(cat "$rec" 2>/dev/null || true)"
    for p in $recorded; do
      case "$p" in '' | *[!0-9]*) continue ;; esac
      case "$want " in *" $p "*) continue ;; esac
      if ts_forwards_to_self "$status" "$p"; then ts_off "$status" "$p" || true; fi
    done
  fi
  mkdir -p "$(dirname "$rec")" 2>/dev/null && : >"$rec" 2>/dev/null || true
  for p in $want; do
    # The panel goes over HTTPS when the tailnet has a certificate for this machine; RDP stays raw TCP (it
    # has its own encryption). A forward of the other kind this installer left on the port goes first:
    # tailscaled keeps one per port.
    if [ "$p" = "$PORT" ] && [ "$PUBLIC_SCHEME" = https ]; then
      if ts_tcp_to_self "$status" "$p"; then ts_try serve --tcp="$p" off || true; fi
      set -- --https="$p" "http://127.0.0.1:$p"
    else
      if ts_https_to_self "$status" "$p"; then ts_try serve --https="$p" off || true; fi
      set -- --tcp "$p" "tcp://127.0.0.1:$p"
    fi
    if ts_try serve --bg --yes "$@"; then
      :
    elif case "$ts_out" in *"flag provided but not defined: -yes"*) true ;; *) false ;; esac &&
      ts_try serve --bg "$@"; then
      :
    else
      TS_OK=0
      printf '%s\n' "$ts_out" >&2
      break
    fi
    printf '%s\n' "$p" >>"$rec" 2>/dev/null || true
  done
}

# tailscale_unserve PORT...: remove the forwards tailscale_serve made for this install, and only those: the
# ports in its record (ts_record), each one only while it still forwards to 127.0.0.1 on that same port.
# PORT... are the ports this container publishes; they are used only when there is no record (an install
# made before 0.3.1, or forwards set by hand), and then nothing is removed: another install may be using
# them (a test install's uninstall once took away the forwards of the one in daily use). The person gets
# the exact commands instead.
tailscale_unserve() {
  have tailscale || return 0
  rec="$(ts_record)"
  status="$(tailscale serve status --json 2>/dev/null || true)"
  if [ -f "$rec" ]; then
    if [ -z "$status" ]; then
      say "Could not read Tailscale's forwards (tailscale serve status), so they stay. Their list is in $rec." \
        "No se pudieron leer los reenvíos de Tailscale (tailscale serve status), así que se quedan. Su lista está en $rec."
      return 0
    fi
    removed=""
    kept=""
    recorded="$(cat "$rec" 2>/dev/null || true)"
    for p in $recorded; do
      case "$p" in '' | *[!0-9]*) continue ;; esac
      if ts_forwards_to_self "$status" "$p"; then
        if ts_off "$status" "$p"; then removed="$removed $p"; else kept="$kept $p"; fi
      fi
    done
    if [ -n "$kept" ]; then
      # shellcheck disable=SC2086 # one line per port
      printf '%s\n' $kept >"$rec" 2>/dev/null || true
      printf '%s\n' "$ts_out" >&2
      say "Tailscale did not remove the forwards on$kept (see its message above). Run, for each port: tailscale serve --tcp=PORT off" \
        "Tailscale no quitó los reenvíos de$kept (mira su mensaje arriba). Ejecuta, por cada puerto: tailscale serve --tcp=PUERTO off"
    else
      rm -f "$rec"
    fi
    if [ -n "$removed" ]; then
      say "Removed the Tailscale forwards to TrumanBox (tailscale serve):$removed." \
        "Se quitaron los reenvíos de Tailscale hacia TrumanBox (tailscale serve):$removed."
    fi
    return 0
  fi
  left=""
  for p in "$@"; do
    if ts_forwards_to_self "$status" "$p"; then left="$left $p"; fi
  done
  [ -n "$left" ] || return 0
  say "Tailscale still forwards$left to 127.0.0.1. This installer has no record of setting them up (an install before 0.3.1, or made by hand), so they stay: another install may use them. If they were this one's, remove them with:" \
    "Tailscale todavía reenvía$left a 127.0.0.1. Este instalador no tiene registro de haberlos puesto (una instalación anterior a 0.3.1, o hechos a mano), así que se quedan: otra instalación puede usarlos. Si eran de esta, quítalos con:"
  for p in $left; do
    if ts_https_to_self "$status" "$p"; then echo "  tailscale serve --https=$p off"; else echo "  tailscale serve --tcp=$p off"; fi
  done
}

# Linux keeps TrumanBox up after a reboot on a private address only with this setting: see the header.
SYSCTL_FILE=/etc/sysctl.d/99-trumanbox.conf
nonlocal_key() {
  case "$BIND" in
    *:*) echo net.ipv6.ip_nonlocal_bind ;;
    *) echo net.ipv4.ip_nonlocal_bind ;;
  esac
}

nonlocal_ok() {
  [ "$(cat "/proc/sys/$(nonlocal_key | tr . /)" 2>/dev/null || echo 0)" = 1 ]
}

# reboot_setting: offer to write the setting; print it when the answer is no.
REBOOT_OK=1
reboot_setting() {
  [ "$OS" = Linux ] || return 0
  nonlocal_ok && return 0
  key="$(nonlocal_key)"
  question="To keep TrumanBox up after a reboot, Linux must let Docker reserve $BIND before the private network brings it up. Write $SYSCTL_FILE ($key = 1, needs sudo)?"
  [ "$L" = es ] && question="Para que TrumanBox siga arriba tras un reinicio, Linux debe dejar que Docker reserve $BIND antes de que la red privada la levante. ¿Escribo $SYSCTL_FILE ($key = 1, pide sudo)?"
  if confirm "$question"; then
    as_root=""
    [ "$(id -u)" != 0 ] && as_root=sudo
    # Both families, so a later --bind with the other kind of address is covered too.
    if printf '# Written by the TrumanBox installer (--bind): Docker may publish on a private address\n# before the network brings it up, so TrumanBox starts after a reboot.\nnet.ipv4.ip_nonlocal_bind = 1\nnet.ipv6.ip_nonlocal_bind = 1\n' |
      $as_root tee "$SYSCTL_FILE" >/dev/null && $as_root sysctl -q -p "$SYSCTL_FILE" >/dev/null; then
      say "Written $SYSCTL_FILE: TrumanBox will start after a reboot even if the private network comes up later." \
        "Escrito $SYSCTL_FILE: TrumanBox partirá tras un reinicio aunque la red privada llegue después."
      return 0
    fi
  fi
  REBOOT_OK=0
}

# ---------------------------------------------------------------------------- Docker

ensure_docker() {
  if ! have docker; then
    if [ "$OS" = Darwin ]; then
      die "Docker is not installed. Install Docker Desktop (https://www.docker.com/products/docker-desktop/), open it, and run this again." \
        "Docker no está instalado. Instala Docker Desktop (https://www.docker.com/products/docker-desktop/), ábrelo y vuelve a ejecutar esto."
    fi
    if [ "$OS" != Linux ]; then
      die "Docker is not installed and this system ($OS) is not one this script can install it on. Install Docker and run this again." \
        "Docker no está instalado y este script no sabe instalarlo en este sistema ($OS). Instala Docker y vuelve a ejecutar esto."
    fi
    question="TrumanBox needs Docker, and it is not installed. Install it now with Docker's official script (needs sudo)?"
    [ "$L" = es ] && question="TrumanBox necesita Docker y no está instalado. ¿Lo instalo ahora con el script oficial de Docker (pide sudo)?"
    if ! confirm "$question"; then
      die "Docker was not installed. Install it (https://docs.docker.com/engine/install/) and run this again, or add --yes." \
        "No se instaló Docker. Instálalo (https://docs.docker.com/engine/install/) y vuelve a ejecutar esto, o agrega --yes."
    fi
    say "Installing Docker..." "Instalando Docker..."
    script="$(mktemp)"
    download https://get.docker.com "$script" || die "Could not download https://get.docker.com." \
      "No se pudo descargar https://get.docker.com."
    sh "$script"
    rm -f "$script"
    if [ "$(id -u)" != 0 ] && have sudo; then
      sudo usermod -aG docker "$(id -un)" 2>/dev/null || true
    fi
  fi

  if engine_up; then return 0; fi
  if [ "$OS" = Darwin ]; then
    say "Docker is installed but not running. Starting Docker Desktop..." \
      "Docker está instalado pero no está corriendo. Abriendo Docker Desktop..."
    open -a Docker >/dev/null 2>&1 || true
    wait_engine || die "Docker did not start. Open Docker Desktop, wait until it says it is running, and run this again." \
      "Docker no partió. Abre Docker Desktop, espera a que diga que está corriendo y vuelve a ejecutar esto."
    return 0
  fi
  # Linux: the engine may be stopped, or this user may not be in the docker group (yet).
  if have sudo && [ "$(id -u)" != 0 ]; then
    if sudo docker version --format '{{.Server.Version}}' >/dev/null 2>&1; then
      SUDO=1
      say "Using sudo for Docker (this user is not in the docker group, or has not logged in again since joining it)." \
        "Se usará sudo para Docker (este usuario no está en el grupo docker, o no ha vuelto a iniciar sesión desde que entró)."
      return 0
    fi
    sudo systemctl start docker >/dev/null 2>&1 || true
    SUDO=1
    if wait_engine; then return 0; fi
    SUDO=0
  else
    systemctl start docker >/dev/null 2>&1 || true
    if wait_engine; then return 0; fi
  fi
  die "Docker is installed but its engine does not answer. Start it (sudo systemctl start docker) and run this again." \
    "Docker está instalado pero su motor no responde. Inícialo (sudo systemctl start docker) y vuelve a ejecutar esto."
}

# ---------------------------------------------------------------------------- uninstall

if [ "$UNINSTALL" = 1 ]; then
  if ! have docker; then
    die "Docker is not installed: there is nothing to remove." "Docker no está instalado: no hay nada que quitar."
  fi
  if ! engine_up; then
    if have sudo && sudo docker version >/dev/null 2>&1; then
      SUDO=1
    else
      die "Docker does not answer. Start it and run this again." "Docker no responde. Inícialo y vuelve a ejecutar esto."
    fi
  fi
  if dk inspect "$NAME" >/dev/null 2>&1; then
    # Its ports, read from its configuration (`docker port` is empty while it is stopped): with no record of
    # Tailscale forwards, they are the ones the person is told about.
    # shellcheck disable=SC2016 # Go template, not shell
    bindings="$(dk inspect --format '{{range $p, $b := .HostConfig.PortBindings}}{{range $b}}{{$p}}={{println .HostPort}}{{end}}{{end}}' "$NAME" 2>/dev/null || true)"
    old_port="$(printf '%s\n' "$bindings" | sed -n 's|^6900/tcp=\([0-9][0-9]*\)$|\1|p' | sed -n 1p)"
    old_rdp="$(printf '%s\n' "$bindings" | sed -n 's|^339[0-9]/tcp=\([0-9][0-9]*\)$|\1|p' | sort -un | tr '\n' ' ')"
    dk rm -f "$NAME" >/dev/null
    say "Container $NAME stopped and removed." "Contenedor $NAME detenido y eliminado."
    # shellcheck disable=SC2086 # one word per port
    tailscale_unserve ${old_port:-} $old_rdp
  else
    say "There is no container named $NAME." "No hay un contenedor llamado $NAME."
  fi
  if [ "$PURGE" = 1 ]; then
    if dk volume rm "$VOLUME" >/dev/null 2>&1; then
      say "Volume $VOLUME deleted: the boxes and their logins are gone." \
        "Volumen $VOLUME borrado: las boxes y sus sesiones ya no existen."
    else
      say "There was no volume named $VOLUME (or it is in use)." "No había un volumen llamado $VOLUME (o está en uso)."
    fi
    if [ -f "$SYSCTL_FILE" ]; then
      say "$SYSCTL_FILE stays (other services may rely on it): delete it by hand if nothing else needs it." \
        "$SYSCTL_FILE se queda (otros servicios pueden depender de él): bórralo a mano si nada más lo necesita."
    fi
  else
    say "The data stays in the Docker volume $VOLUME (boxes, logins, settings). Add --purge to delete it too." \
      "Los datos quedan en el volumen de Docker $VOLUME (boxes, sesiones, ajustes). Agrega --purge para borrarlos también."
  fi
  # Only the connection that points at this install: a second install (another --name and port, a test)
  # must not take away the agent's connection to the first one.
  mcp_port="${old_port:-$PORT}"
  if [ "$NO_AGENT" = 0 ] && have claude &&
    claude mcp get trumanbox 2>/dev/null | grep -q "localhost:$mcp_port/mcp"; then
    if claude mcp remove trumanbox -s user >/dev/null 2>&1; then
      say "Removed the trumanbox MCP server from Claude Code." "Se quitó el servidor MCP trumanbox de Claude Code."
    fi
  fi
  if [ "$NO_AGENT" = 0 ] && [ -f "${CODEX_HOME:-$HOME/.codex}/config.toml" ] &&
    grep -q '^\[mcp_servers\.trumanbox\]' "${CODEX_HOME:-$HOME/.codex}/config.toml"; then
    say "Codex still has a [mcp_servers.trumanbox] table in its config.toml: remove it by hand if you want." \
      "Codex todavía tiene una tabla [mcp_servers.trumanbox] en su config.toml: quítala a mano si quieres."
  fi
  exit 0
fi

# ---------------------------------------------------------------------------- install

# macOS is supported by this script but not tested yet: say so before a long download. A person at a terminal
# can stop here; --yes, or no terminal (an agent running it), goes on with the note printed.
if [ "$OS" = Darwin ]; then
  say "Note: TrumanBox on macOS is not tested yet. The image runs on Apple Silicon and Intel, and the first run downloads about 500 MB. Please report how it goes: https://github.com/NicolasCarrasco/trumanbox/issues" \
    "Ojo: TrumanBox en macOS todavía no está probado. La imagen corre en Apple Silicon e Intel, y la primera vez baja unos 500 MB. Cuéntanos cómo te fue: https://github.com/NicolasCarrasco/trumanbox/issues"
  if [ "$YES" != 1 ] && (: </dev/tty) 2>/dev/null; then
    question="Continue?"
    [ "$L" = es ] && question="¿Sigo?"
    confirm "$question" || exit 0
  fi
fi

ensure_docker

# An install made under the project's first name carries on: same boxes, same port. Only the container is replaced.
LEGACY=kittybox
if [ "$NAME" = trumanbox ] && ! dk inspect "$NAME" >/dev/null 2>&1 && dk inspect "$LEGACY" >/dev/null 2>&1; then
  if [ "$PORT_SET" = 0 ]; then
    old_port="$(dk port "$LEGACY" 6900/tcp 2>/dev/null | sed -n '1s/.*:\([0-9][0-9]*\)$/\1/p')"
    [ -n "$old_port" ] && PORT="$old_port" && PORT_SET=1
  fi
  if [ "$VOLUME_SET" = 0 ]; then
    old_volume="$(dk inspect --format '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Name}}{{end}}{{end}}' "$LEGACY" 2>/dev/null || true)"
    [ -n "$old_volume" ] && VOLUME="$old_volume" && VOLUME_SET=1
  fi
  dk rm -f "$LEGACY" >/dev/null 2>&1 || true
  if command -v claude >/dev/null 2>&1; then claude mcp remove "$LEGACY" -s user >/dev/null 2>&1 || true; fi
fi

EXISTS=0
if dk inspect "$NAME" >/dev/null 2>&1; then
  EXISTS=1
  # A second run keeps what the first one chose, unless a flag says otherwise.
  if [ "$PORT_SET" = 0 ]; then
    old_port="$(dk port "$NAME" 6900/tcp 2>/dev/null | sed -n '1s/.*:\([0-9][0-9]*\)$/\1/p')"
    [ -n "$old_port" ] && PORT="$old_port"
  fi
  if [ "$VOLUME_SET" = 0 ]; then
    old_volume="$(dk inspect --format '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Name}}{{end}}{{end}}' "$NAME" 2>/dev/null || true)"
    [ -n "$old_volume" ] && VOLUME="$old_volume"
  fi
  # An image built on this machine (a variant with another browser, say) is kept: pulling the published one
  # would replace it without a word.
  if [ "$IMAGE_SET" = 0 ]; then
    cur_image="$(dk inspect --format '{{.Config.Image}}' "$NAME" 2>/dev/null || true)"
    case "$cur_image" in
      '' | ghcr.io/nicolascarrasco/trumanbox | ghcr.io/nicolascarrasco/trumanbox:*) : ;;
      *)
        IMAGE="$cur_image"
        say "Keeping the image this container runs, $IMAGE (built here, not published): --image chooses another." \
          "Se mantiene la imagen que usa este contenedor, $IMAGE (construida aquí, no publicada): --image elige otra."
        ;;
    esac
  fi
  # The private address and the public name it was given, so an update keeps them.
  # Read from the container's configuration, not `docker port`, which is empty while it is stopped (as after
  # a reboot that left it unable to bind its address: the very case a re-run is meant to repair).
  # shellcheck disable=SC2016 # Go template, not shell
  CUR_BIND="$(dk inspect --format '{{range $p, $b := .HostConfig.PortBindings}}{{if eq $p "6900/tcp"}}{{range $b}}{{println .HostIp}}{{end}}{{end}}{{end}}' "$NAME" 2>/dev/null |
    sed 's/^\[//; s/\]$//' | grep -v -x -e '' -e 127.0.0.1 -e ::1 -e 0.0.0.0 -e :: | sed -n 1p || true)"
  CUR_HOST="$(dk inspect --format '{{range .Config.Env}}{{println .}}{{end}}' "$NAME" 2>/dev/null |
    sed -n 's/^TRUMANBOX_PUBLIC_HOST=//p' | sed -n 1p || true)"
  CUR_SCHEME="$(dk inspect --format '{{range .Config.Env}}{{println .}}{{end}}' "$NAME" 2>/dev/null |
    sed -n 's/^TRUMANBOX_PUBLIC_SCHEME=//p' | sed -n 1p || true)"
  if [ "$RDP_SET" = 0 ] && [ -z "$(dk port "$NAME" 3390/tcp 2>/dev/null || true)" ] &&
    [ "$(dk inspect --format '{{.State.Running}}' "$NAME" 2>/dev/null || true)" = true ]; then
    NO_RDP=1
  fi
  # --no-gpu is remembered by a label set when the container was made with it. The missing device alone
  # cannot tell: a container made before the installer passed the GPU (0.2.0 and older) has none either, and
  # that update must add it. So: label `trumanbox.gpu=off` -> keep it off; no label -> the default (on).
  if [ "$GPU_SET" = 0 ] && [ "$(dk inspect --format '{{index .Config.Labels "trumanbox.gpu"}}' "$NAME" 2>/dev/null || true)" = off ]; then
    NO_GPU=1
  fi
fi

# What the container should look like: where it is published and the name it shows.
CUR_BIND="${CUR_BIND:-}"
CUR_HOST="${CUR_HOST:-}"
CUR_SCHEME="${CUR_SCHEME:-http}"
case "$REMOTE" in
  local)
    BIND=""
    PUBLIC_HOST=""
    ;;
  tailscale)
    have tailscale || die "The tailscale command is not on the PATH. Install Tailscale (https://tailscale.com/download), sign in, and run this again." \
      "El comando tailscale no está en el PATH. Instala Tailscale (https://tailscale.com/download), inicia sesión y vuelve a ejecutar esto."
    if [ -z "$(tailscale ip -4 2>/dev/null | sed -n 1p)" ]; then
      die "Tailscale is not connected on this machine (tailscale ip -4 gives nothing). Run tailscale up, then this again." \
        "Tailscale no está conectado en este computador (tailscale ip -4 no da nada). Ejecuta tailscale up y luego esto de nuevo."
    fi
    BIND=""
    [ "$HOST_SET" = 1 ] || PUBLIC_HOST="$(tailscale_name)"
    if ts_https_ok "$PUBLIC_HOST"; then PUBLIC_SCHEME=https; fi
    ;;
  *)
    if [ "$BIND_SET" = 1 ]; then
      [ "$HOST_SET" = 1 ] || { if [ "$BIND" = "$CUR_BIND" ] && [ -n "$CUR_HOST" ]; then PUBLIC_HOST="$CUR_HOST"; else PUBLIC_HOST="$BIND"; fi; }
    else
      BIND="$CUR_BIND"
      [ "$HOST_SET" = 1 ] || PUBLIC_HOST="$CUR_HOST"
    fi
    ;;
esac
RECREATE=0
# --remote tailscale picks the scheme and --local or --bind go back to http; a plain re-run keeps the one the
# container has.
if [ -z "$REMOTE" ] && [ "$BIND_SET" = 0 ]; then PUBLIC_SCHEME="$CUR_SCHEME"; fi
if [ "$EXISTS" = 1 ] && { [ "$BIND" != "$CUR_BIND" ] || [ "$PUBLIC_HOST" != "$CUR_HOST" ] ||
  [ "$PUBLIC_SCHEME" != "$CUR_SCHEME" ]; }; then
  RECREATE=1
fi

# A new private address must exist now (or the reboot setting must be on), or docker run fails.
if [ -n "$BIND" ] && [ "$BIND" != "$CUR_BIND" ] && [ "$OS" = Linux ] && have ip &&
  ! ip -o addr show 2>/dev/null | grep -Fq " $BIND/" && ! nonlocal_ok; then
  die "This machine has no address $BIND right now. Bring the private network up (or check the address) and run this again." \
    "Este computador no tiene la dirección $BIND ahora. Levanta la red privada (o revisa la dirección) y vuelve a ejecutar esto."
fi

listening() {
  # listening PORT: true when something on this machine listens on it.
  (ss -Hltn 2>/dev/null || netstat -an 2>/dev/null || true) | grep -i listen | grep -Eq "[:.]$1[[:space:]]"
}

if [ "$EXISTS" = 0 ]; then
  taken=""
  if listening "$PORT"; then taken=" $PORT"; fi
  if [ "$NO_RDP" = 0 ]; then
    p=3390
    while [ "$p" -le 3399 ]; do
      if listening "$p"; then taken="$taken $p"; fi
      p=$((p + 1))
    done
  fi
  if [ -n "$taken" ]; then
    die "These ports are already in use on this machine:$taken. Free them, or choose another with --port (and --no-rdp to leave remote desktop out)." \
      "Estos puertos ya están en uso en este computador:$taken. Libéralos, o elige otro con --port (y --no-rdp para dejar fuera el escritorio remoto)."
  fi
fi

# The profile that lets Chromium's own sandbox work inside Docker.
SECCOMP=""
here="$(dirname "$0" 2>/dev/null || echo .)"
if [ -f "$here/docker/seccomp.json" ]; then
  SECCOMP="$(cd "$here/docker" && pwd)/seccomp.json"
else
  cfg_dir="${XDG_CONFIG_HOME:-$HOME/.config}/trumanbox"
  if mkdir -p "$cfg_dir" 2>/dev/null && download "$REPO_RAW/docker/seccomp.json" "$cfg_dir/seccomp.json.tmp" 2>/dev/null &&
    [ -s "$cfg_dir/seccomp.json.tmp" ]; then
    mv "$cfg_dir/seccomp.json.tmp" "$cfg_dir/seccomp.json"
    SECCOMP="$cfg_dir/seccomp.json"
  elif [ -s "$cfg_dir/seccomp.json" ]; then
    rm -f "$cfg_dir/seccomp.json.tmp"
    SECCOMP="$cfg_dir/seccomp.json"
  else
    rm -f "$cfg_dir/seccomp.json.tmp" 2>/dev/null || true
    say "Note: the sandbox profile could not be downloaded, so Chromium will run without its own sandbox." \
      "Nota: no se pudo descargar el perfil del sandbox, así que Chromium correrá sin su propio sandbox."
  fi
fi

# The GPU, on Linux when there is one: WebGL on it instead of in software (some sites check for WebGL).
GPU=0
if [ "$NO_GPU" = 0 ] && [ "$OS" = Linux ] && ls /dev/dri/renderD* >/dev/null 2>&1; then GPU=1; fi

# The machine's time zone, so the boxes' clocks and sites see the local time instead of UTC.
HOST_TZ="${TZ:-}"
if [ -z "$HOST_TZ" ] && [ -L /etc/localtime ]; then
  HOST_TZ="$(readlink /etc/localtime 2>/dev/null | sed -n 's|.*/zoneinfo/||p')"
fi
case "$HOST_TZ" in *[!A-Za-z0-9_+/-]*) HOST_TZ="" ;; esac

start_container() {
  # start_container SECCOMP_FILE_OR_EMPTY
  profile="$1"
  set -- run -d --name "$NAME" --restart unless-stopped --shm-size=1g --stop-timeout 30
  if [ -n "$profile" ]; then set -- "$@" --security-opt "seccomp=$profile"; fi
  if [ "$GPU" = 1 ]; then set -- "$@" --device /dev/dri; fi
  if [ "$NO_GPU" = 1 ]; then set -- "$@" --label trumanbox.gpu=off; fi
  set -- "$@" -p "127.0.0.1:$PORT:6900"
  if [ "$NO_RDP" = 0 ]; then set -- "$@" -p 127.0.0.1:3390-3399:3390-3399; fi
  if [ -n "$BIND" ]; then
    host="$BIND"
    case "$BIND" in *:*) host="[$BIND]" ;; esac
    set -- "$@" -p "$host:$PORT:6900"
    if [ "$NO_RDP" = 0 ]; then set -- "$@" -p "$host:3390-3399:3390-3399"; fi
  fi
  if [ "$PORT" != 6900 ]; then set -- "$@" -e "TRUMANBOX_PUBLIC_PORT=$PORT"; fi
  if [ -n "$PUBLIC_HOST" ]; then set -- "$@" -e "TRUMANBOX_PUBLIC_HOST=$PUBLIC_HOST"; fi
  if [ "$PUBLIC_SCHEME" = https ]; then set -- "$@" -e "TRUMANBOX_PUBLIC_SCHEME=https"; fi
  if [ -n "$HOST_TZ" ]; then set -- "$@" -e "TZ=$HOST_TZ"; fi
  set -- "$@" -v "$VOLUME:/data" "$IMAGE"
  dk "$@"
}

create() {
  say "Starting TrumanBox (the first run downloads the image, about 500 MB)..." \
    "Levantando TrumanBox (la primera vez descarga la imagen, unos 500 MB)..."
  if [ -n "$SECCOMP" ]; then
    if start_container "$SECCOMP" >/dev/null; then return 0; fi
    dk rm -f "$NAME" >/dev/null 2>&1 || true
    say "Note: Docker did not start it with the sandbox profile; trying without it (Chromium's own sandbox will be off)." \
      "Nota: Docker no lo levantó con el perfil del sandbox; se intenta sin él (el sandbox propio de Chromium queda apagado)."
  fi
  if start_container "" >/dev/null; then return 0; fi
  dk rm "$NAME" >/dev/null 2>&1 || true
  if [ "$GPU" = 1 ]; then # some setups cannot pass a device: go on without it (WebGL then runs in software)
    GPU=0
    say "Note: Docker could not pass the GPU; trying without it (WebGL will run in software, slower)." \
      "Nota: Docker no pudo pasar la GPU; se intenta sin ella (WebGL irá por software, más lento)."
    create
    return
  fi
  die "docker run failed (see the message above)." "docker run falló (mira el mensaje de arriba)."
}

if [ "$EXISTS" = 1 ]; then
  has_gpu=0
  case "$(dk inspect --format '{{json .HostConfig.Devices}}' "$NAME" 2>/dev/null || true)" in *"/dev/dri"*) has_gpu=1 ;; esac
  if [ "$has_gpu" != "$GPU" ]; then RECREATE=1; fi
  if [ -n "$HOST_TZ" ] && ! dk inspect --format '{{range .Config.Env}}{{println .}}{{end}}' "$NAME" 2>/dev/null |
    grep -qx "TZ=$HOST_TZ"; then RECREATE=1; fi
  say "TrumanBox is already installed: checking for a newer image..." \
    "TrumanBox ya está instalado: buscando una imagen más nueva..."
  dk pull "$IMAGE" >/dev/null 2>&1 || true # an image built on this machine has no registry to pull from
  running_image="$(dk inspect --format '{{.Image}}' "$NAME" 2>/dev/null || true)"
  latest_image="$(dk image inspect --format '{{.Id}}' "$IMAGE" 2>/dev/null || true)"
  if [ -n "$latest_image" ] && [ "$running_image" != "$latest_image" ]; then
    say "Updating: the container is made again with the new image; the data stays in the volume $VOLUME." \
      "Actualizando: el contenedor se vuelve a crear con la imagen nueva; los datos quedan en el volumen $VOLUME."
    OLD_VERSION="$(dk exec "$NAME" trumanbox status 2>/dev/null | sed -n '1s/^trumanbox \([^ ]*\).*/\1/p' || true)"
    dk stop "$NAME" >/dev/null 2>&1 || true # a clean stop: every Chromium writes its cookies and session to disk
    dk rm -f "$NAME" >/dev/null
    create
    UPDATED=1
  elif [ "$RECREATE" = 1 ]; then
    say "Applying the new settings: the container is made again; the data stays in the volume $VOLUME." \
      "Aplicando los ajustes nuevos: el contenedor se vuelve a crear; los datos quedan en el volumen $VOLUME."
    dk stop "$NAME" >/dev/null 2>&1 || true
    dk rm -f "$NAME" >/dev/null
    create
  elif [ "$(dk inspect --format '{{.State.Running}}' "$NAME" 2>/dev/null || true)" != true ]; then
    dk start "$NAME" >/dev/null
  fi
else
  create
fi

say "Waiting for TrumanBox to answer..." "Esperando a que TrumanBox responda..."
i=0
healthy=0
while [ "$i" -lt 60 ]; do
  if fetch "http://localhost:$PORT/api/health" 2>/dev/null | grep -q '"ok"'; then
    healthy=1
    break
  fi
  # Without curl or wget, ask from inside the container.
  if ! have curl && ! have wget && dk exec "$NAME" trumanbox status >/dev/null 2>&1; then
    healthy=1
    break
  fi
  i=$((i + 1))
  sleep 2
done
if [ "$healthy" = 0 ]; then
  dk logs --tail 30 "$NAME" >&2 || true
  die "TrumanBox did not answer on port $PORT within two minutes. Its last log lines are above." \
    "TrumanBox no respondió en el puerto $PORT en dos minutos. Sus últimas líneas de log están arriba."
fi

# Remote access: forwards in Tailscale, or the setting that keeps a private address working after a reboot.
TS_OK=1
if [ "$REMOTE" = tailscale ]; then
  say "Asking Tailscale to forward port $PORT$( [ "$NO_RDP" = 0 ] && echo ' and 3390-3399') to TrumanBox (tailscale serve)..." \
    "Pidiéndole a Tailscale que reenvíe el puerto $PORT$( [ "$NO_RDP" = 0 ] && echo ' y 3390-3399') a TrumanBox (tailscale serve)..."
  tailscale_serve
elif [ "$REMOTE" = local ]; then
  # shellcheck disable=SC2046 # one word per port
  tailscale_unserve "$PORT" $(rdp_ports)
fi
if [ -n "$BIND" ]; then reboot_setting; fi

# First-run setup: the admin password and the first two boxes. It works once.
PASSWORD=""
SETUP_NEW=0
setup_out="$(dk exec "$NAME" trumanbox setup --generate --boxes work,personal --lang "$L" --json 2>&1)" && SETUP_NEW=1
if [ "$SETUP_NEW" = 0 ]; then
  case "$setup_out" in
    *"unrecognized arguments"*) # an older image, without --lang
      setup_out="$(dk exec "$NAME" trumanbox setup --generate --boxes work,personal --json 2>&1)" && SETUP_NEW=1 ;;
  esac
fi
if [ "$SETUP_NEW" = 1 ]; then
  PASSWORD="$(printf '%s\n' "$setup_out" | sed -n 's/.*"admin_password": *"\([^"]*\)".*/\1/p' | sed -n 1p)"
else
  case "$setup_out" in
    *"already done"*) : ;;
    *)
      printf '%s\n' "$setup_out" >&2
      die "The first-run setup failed (see above)." "La configuración inicial falló (mira arriba)."
      ;;
  esac
fi

PANEL="http://trumanbox.localhost:$PORT"
VIEWERS="$(dk exec "$NAME" trumanbox connect-info --json 2>/dev/null | sed -n 's/.*"viewer_url": *"\([^"]*\)".*/\1/p' || true)"

# Connect the agents that are installed here. The token is never printed.
CLAUDE_OK=0
CODEX_OK=0
if [ "$NO_AGENT" = 0 ]; then
  TOKEN="$(dk exec "$NAME" trumanbox token 2>/dev/null | sed -n '$p' || true)"
  if [ -n "$TOKEN" ] && have claude; then
    claude mcp remove trumanbox -s user >/dev/null 2>&1 || true
    if claude mcp add --transport http -s user trumanbox "http://localhost:$PORT/mcp" \
      --header "Authorization: Bearer $TOKEN" >/dev/null 2>&1; then
      CLAUDE_OK=1
    fi
  fi
  if [ -n "$TOKEN" ] && have codex; then
    codex_dir="${CODEX_HOME:-$HOME/.codex}"
    mkdir -p "$codex_dir"
    if ! grep -q '^\[mcp_servers\.trumanbox\]' "$codex_dir/config.toml" 2>/dev/null; then
      printf '\n[mcp_servers.trumanbox]\nurl = "http://localhost:%s/mcp"\nbearer_token_env_var = "TRUMANBOX_TOKEN"\n' \
        "$PORT" >>"$codex_dir/config.toml"
    fi
    case "${SHELL:-}" in
      */zsh) profile="$HOME/.zshrc" ;;
      */bash) if [ "$OS" = Darwin ]; then profile="$HOME/.bash_profile"; else profile="$HOME/.bashrc"; fi ;;
      *) profile="$HOME/.profile" ;;
    esac
    tmp="$(mktemp)"
    if [ -f "$profile" ]; then grep -v '^export TRUMANBOX_TOKEN=' "$profile" >"$tmp" || true; fi
    printf 'export TRUMANBOX_TOKEN=%s\n' "$TOKEN" >>"$tmp"
    cat "$tmp" >"$profile"
    rm -f "$tmp"
    CODEX_OK=1
  fi
  TOKEN=""
fi

# ---------------------------------------------------------------------------- what to do next

echo
say "TrumanBox is running." "TrumanBox está corriendo."
if [ "$UPDATED" = 1 ]; then
  NEW_VERSION="$(dk exec "$NAME" trumanbox status 2>/dev/null | sed -n '1s/^trumanbox \([^ ]*\).*/\1/p' || true)"
  say "  Updated:   ${OLD_VERSION:-?} -> ${NEW_VERSION:-?} (boxes, logins and settings kept)" \
    "  Actualizado: ${OLD_VERSION:-?} -> ${NEW_VERSION:-?} (boxes, sesiones y ajustes conservados)"
fi
echo
say "  Panel:     $PANEL" "  Panel:       $PANEL"
if [ -n "$PASSWORD" ]; then
  say "  Password:  $PASSWORD" "  Contraseña:  $PASSWORD"
  say "             Shown this one time: save it in your password manager now. The panel offers to" \
    "               Se muestra solo esta vez: guárdala ahora en tu gestor de contraseñas. El panel te"
  say "             replace it with one of your own the first time you sign in." \
    "               ofrece cambiarla por una tuya la primera vez que entras."
else
  say "  Password:  the one chosen when TrumanBox was first set up." \
    "  Contraseña:  la que se eligió cuando TrumanBox se configuró por primera vez."
fi
if [ -n "$PUBLIC_HOST" ]; then
  REMOTE_URL="$PUBLIC_SCHEME://$PUBLIC_HOST:$PORT"
  case "$PUBLIC_HOST" in *:*) REMOTE_URL="$PUBLIC_SCHEME://[$PUBLIC_HOST]:$PORT" ;; esac
  say "  From your other devices: $REMOTE_URL (agents: $REMOTE_URL/mcp)" \
    "  Desde tus otros dispositivos: $REMOTE_URL (agentes: $REMOTE_URL/mcp)"
  if [ "$TS_OK" = 0 ]; then
    say "             Tailscale did not accept the forwards (see its message above). Run, for each port:" \
      "               Tailscale no aceptó los reenvíos (mira su mensaje arriba). Ejecuta, por cada puerto:"
    if [ "$PUBLIC_SCHEME" = https ]; then
      echo "               tailscale serve --bg --https=$PORT http://127.0.0.1:$PORT"
    else
      echo "               tailscale serve --bg --tcp $PORT tcp://127.0.0.1:$PORT"
    fi
  fi
  if [ "$REBOOT_OK" = 0 ]; then
    say "             After a reboot Docker may start before $BIND exists and leave TrumanBox stopped. To prevent it:" \
      "               Tras un reinicio Docker puede partir antes de que exista $BIND y dejar TrumanBox detenido. Para evitarlo:"
    echo "               echo '$(nonlocal_key) = 1' | sudo tee $SYSCTL_FILE && sudo sysctl --system"
  fi
fi
if [ "$CLAUDE_OK" = 1 ]; then
  say "  Claude Code: connected (MCP server \"trumanbox\")." "  Claude Code: conectado (servidor MCP \"trumanbox\")."
fi
if [ "$CODEX_OK" = 1 ]; then
  say "  Codex: connected (config.toml, and TRUMANBOX_TOKEN in your shell profile: open a new terminal)." \
    "  Codex: conectado (config.toml, y TRUMANBOX_TOKEN en el perfil de tu shell: abre una terminal nueva)."
fi
if [ "$CLAUDE_OK" = 0 ] && [ "$CODEX_OK" = 0 ]; then
  say "  Agent: not connected from here. The panel shows the command under \"Connect your agent\"." \
    "  Agente: no se conectó desde aquí. El panel muestra el comando en \"Conecta tu agente\"."
fi
echo
say "Next:" "Ahora:"
say "  1. Open a box and sign in to the sites you want your agent to use there:" \
  "  1. Abre una box e inicia sesión en los sitios que quieres que tu agente use ahí:"
if [ -n "$VIEWERS" ]; then
  printf '%s\n' "$VIEWERS" | sed 's/^/       /'
else
  echo "       $PANEL"
fi
say "  2. Start a NEW session of your agent (its TrumanBox tools load when a session starts)." \
  "  2. Abre una sesión NUEVA de tu agente (las herramientas de TrumanBox cargan al iniciar la sesión)."
say "  3. Ask it: \"List my boxes\", or \"In the work box, open example.com and tell me the page title\"." \
  "  3. Pídele: \"Lista mis boxes\", o \"En la box work, abre example.com y dime el título de la página\"."
echo
say "Need another box? Just ask your agent (\"create a box called shopping for my store accounts\")." \
  "¿Necesitas otra box? Pídesela a tu agente (\"crea una box llamada compras para las cuentas de mi tienda\")."
if [ "$SUDO" = 1 ]; then
  say "Docker ran through sudo here; after you log in again, plain \"docker\" will work for this user." \
    "Docker se usó con sudo; cuando vuelvas a iniciar sesión, \"docker\" a secas funcionará para este usuario."
fi

if [ "$NO_OPEN" = 0 ] && [ -z "${SSH_CONNECTION:-}" ] && [ -z "${SSH_TTY:-}" ]; then
  if [ "$OS" = Darwin ]; then
    open "$PANEL" >/dev/null 2>&1 || true
  elif [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ] && have xdg-open; then
    # In the background and detached: xdg-open can wait for the browser it starts (seen on a desktop reached
    # over remote desktop), and the installer would never finish.
    (xdg-open "$PANEL" >/dev/null 2>&1 </dev/null &) || true
  fi
fi
