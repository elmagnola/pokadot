#!/usr/bin/env bash
set -uo pipefail

# Toggle the EasyEffects GUI window. The audio service
# (`easyeffects --hide-window --service-mode`) owns a unix socket at
# $XDG_RUNTIME_DIR/EasyEffectsServer that accepts "show_window" and
# "hide_window"; the GUI lives inside the service process, so opening it never
# spawns a new PID.
#
# The GUI is "open" while the Qt Quick scene-graph render thread
# (QSGRenderThread) exists in the service process; that thread is created with
# the window and destroyed when it closes. If a future EasyEffects version
# renames the thread, update the pattern here and in
# easyeffects-gui-active.sh.
runtime_dir="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
socket="$runtime_dir/EasyEffectsServer"
pid="$(pgrep -x easyeffects | head -1)"

gui_open() {
  [ -n "$pid" ] && grep -q '^QSGRenderThread$' /proc/"$pid"/task/*/comm 2>/dev/null
}

send_command() {
  # python3 is already a pokadot dependency, so no socat/nc is needed.
  python3 -c '
import socket, sys
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
s.connect(sys.argv[1])
s.sendall(sys.argv[2].encode() + b"\n")
s.close()
' "$socket" "$1"
}

if [ ! -S "$socket" ]; then
  # Service not running (e.g. before first login autostart): start it the
  # same way the autostart unit does, wait for the socket, then show the GUI.
  if ! command -v easyeffects >/dev/null 2>&1; then
    printf 'easyeffects not found; install easyeffects\n' >&2
    exit 1
  fi
  setsid easyeffects --hide-window --service-mode >/dev/null 2>&1 &
  for _ in $(seq 50); do
    [ -S "$socket" ] && break
    sleep 0.1
  done
  if [ ! -S "$socket" ]; then
    printf 'EasyEffects: socket never appeared\n' >&2
    exit 1
  fi
  pid="$(pgrep -x easyeffects | head -1)"
fi

if gui_open; then
  send_command hide_window
else
  send_command show_window
fi
