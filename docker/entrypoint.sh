#!/bin/sh
# KittyBox container entry point. tini is PID 1 and reaps orphans; kittyboxd supervises the boxes.
set -eu

DATA="${KITTYBOX_DATA:-/data}"
mkdir -p "$DATA"
chmod 755 "$DATA"

# X sockets of all boxes live here; each box's Xvnc runs as its own user.
mkdir -p /tmp/.X11-unix
chmod 1777 /tmp/.X11-unix

if [ "$#" -gt 0 ]; then
    exec "$@"
fi
exec kittyboxd
