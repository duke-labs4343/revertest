#!/bin/sh
# Run one shell command without network access and without a way to become root.
# The benchmark runs other people's code and tests written by a model, next to an API key.
# usage: offline.sh "command"
exec sudo -n unshare --net -- sh -c '
  ip link set lo up 2>/dev/null
  exec setpriv --reuid="$1" --regid="$2" --clear-groups --no-new-privs -- \
    env PATH="$3" HOME="$4" PYTHONDONTWRITEBYTECODE=1 GOFLAGS=-mod=mod GOPROXY=off \
    CARGO_NET_OFFLINE=true sh -c "$5"
' offline "$(id -u)" "$(id -g)" "$PATH" "$HOME" "$1"
