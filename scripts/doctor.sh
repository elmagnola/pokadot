#!/usr/bin/env bash
# pokadot environment checks. Read-only: prints findings and fixes, never changes anything.
set -uo pipefail

here="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
repo_root="$(cd -- "${here}/.." && pwd)"
export PYTHONPATH="${repo_root}/src${PYTHONPATH:+:${PYTHONPATH}}"

failures=0
warnings=0

ok()   { printf '  [ ok ] %s\n' "$*"; }
warn() { printf '  [warn] %s\n' "$*"; warnings=$((warnings + 1)); }
fail() { printf '  [FAIL] %s\n' "$*"; failures=$((failures + 1)); }
fix()  { printf '         fix: %s\n' "$*"; }

section() { printf '\n%s\n' "$*"; }

section "session"
session_type="${XDG_SESSION_TYPE:-unknown}"
if [[ "${session_type}" == "wayland" ]]; then
  ok "XDG_SESSION_TYPE=${session_type}"
else
  warn "XDG_SESSION_TYPE=${session_type} (expected wayland)"
fi

env_dump="$(systemctl --user show-environment 2>/dev/null || true)"
if [[ -z "${env_dump}" ]]; then
  warn "cannot read the systemd user manager environment here"
else
  for name in XDG_RUNTIME_DIR WAYLAND_DISPLAY DISPLAY; do
    if grep -q "^${name}=" <<<"${env_dump}"; then
      ok "${name} present in the user manager environment"
    else
      if [[ "${name}" == "DISPLAY" ]]; then
        warn "${name} missing (only needed by XWayland apps)"
      else
        fail "${name} missing; buttons that launch GUI apps will not work"
        fix "make sure the session runs under systemd (graphical-session.target) and re-login"
      fi
    fi
  done
  if grep -q "^DBUS_SESSION_BUS_ADDRESS=" <<<"${env_dump}"; then
    ok "DBUS_SESSION_BUS_ADDRESS present in the user manager environment"
  else
    warn "DBUS_SESSION_BUS_ADDRESS missing; the tray cannot reach the session bus"
    fix "make sure the session runs under systemd (graphical-session.target) and re-login"
  fi
fi

section "keyboard injection (ydotool)"
if ! command -v ydotool >/dev/null 2>&1; then
  warn "ydotool not installed (only needed for hotkey buttons)"
  fix "pacman -S ydotool"
else
  ok "ydotool installed at $(command -v ydotool)"
  if systemctl --user is-active --quiet ydotool.service 2>/dev/null; then
    ok "ydotool.service is running"
  else
    warn "ydotool.service is not running"
    fix "systemctl --user enable --now ydotool.service   (unit ships with the ydotool package)"
  fi
  if id -nG 2>/dev/null | tr ' ' '\n' | grep -qx input; then
    ok "user is in the input group (current session)"
  else
    fail "user is not in the input group in this session"
    fix "sudo usermod -aG input \$USER, then log out and back in (the group only applies to new sessions)"
  fi
  if [[ -e /dev/uinput ]]; then
    if [[ -r /dev/uinput && -w /dev/uinput ]]; then
      ok "/dev/uinput is readable and writable"
    else
      warn "/dev/uinput permissions: $(ls -l /dev/uinput | awk '{print $1, $3, $4}')"
      fix "the input group should own it; check the udev rule shipped with ydotool"
    fi
  else
    warn "/dev/uinput does not exist (kernel module uinput not loaded?)"
  fi
fi

section "audio"
if command -v pw-play >/dev/null 2>&1; then
  ok "pw-play available (PipeWire)"
elif command -v paplay >/dev/null 2>&1; then
  warn "pw-play missing, paplay available"
  fix "install pipewire-pulse or use paplay in your sound buttons"
else
  fail "neither pw-play nor paplay found; sound buttons will not work"
  fix "pacman -S pipewire pipewire-pulse"
fi

section "just"
if command -v just >/dev/null 2>&1; then
  ok "just $(just --version 2>/dev/null)"
else
  fail "just not found; recipe buttons (the default action type) will not run"
  fix "pacman -S just"
fi

section "adb and the phone"
if ! command -v adb >/dev/null 2>&1; then
  fail "adb not found"
  fix "pacman -S android-tools"
else
  ok "adb $(adb version 2>/dev/null | head -1 | sed 's/Android Debug Bridge version //')"
  if adb get-state 2>/dev/null | grep -q '^device'; then
    ok "device connected and authorized"
  elif adb devices 2>/dev/null | grep -q unauthorized; then
    fail "device connected but USB debugging is not authorized"
    fix "unlock the phone and accept the 'Allow USB debugging' prompt"
  else
    warn "no device connected (connect the phone by USB)"
    fix "on the phone: Settings -> About phone -> tap 'Build number' 7 times, then"
    fix "Developer options -> turn on 'USB debugging' and accept the prompt on connect"
  fi
fi

section "python"
if command -v /usr/bin/python3 >/dev/null 2>&1; then
  py_version="$(/usr/bin/python3 -c 'import sys; print("%d.%d.%d" % sys.version_info[:3])')"
  if /usr/bin/python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'; then
    ok "python ${py_version} (>= 3.11)"
  else
    fail "python ${py_version} is too old"
    fix "install python 3.11 or newer"
  fi
  if /usr/bin/python3 -c 'import aiohttp' 2>/dev/null; then
    ok "aiohttp $(/usr/bin/python3 -c 'import aiohttp; print(aiohttp.__version__)')"
  else
    fail "aiohttp not importable"
    fix "pacman -S python-aiohttp"
  fi
else
  fail "/usr/bin/python3 not found"
fi

section "system tray"
tray_enabled="$(/usr/bin/python3 - <<'PY' 2>/dev/null
import argparse
from pokadot.cli import _config_dir
from pokadot.config import load_config

result = load_config(_config_dir(argparse.Namespace(config_dir=None)))
if not result.ok:
    print("unknown")
else:
    print("true" if result.config.tray_enabled else "false")
PY
)"
if [[ "${tray_enabled}" == "true" ]]; then
  ok "tray enabled in config.toml"
  if [[ -x "${repo_root}/bin/pokadot-tray-bin" || -f "${repo_root}/src/tray/pokadot_tray.cpp" ]]; then
    ok "tray binary present (or buildable from source)"
  else
    fail "tray binary and source are both missing; the tray cannot start"
    fix "reinstall pokadot"
  fi
  if systemctl --user is-enabled --quiet pokadot-tray.service 2>/dev/null; then
    ok "pokadot-tray.service is enabled"
  else
    warn "pokadot-tray.service is not enabled"
    fix "systemctl --user enable --now pokadot-tray.service"
  fi
  if systemctl --user is-active --quiet pokadot-tray.service 2>/dev/null; then
    ok "pokadot-tray.service is running"
  else
    warn "pokadot-tray.service is not running"
    fix "systemctl --user start pokadot-tray.service; check: journalctl --user -u pokadot-tray"
  fi
elif [[ "${tray_enabled}" == "false" ]]; then
  ok "tray disabled in config.toml ([tray] enabled = false)"
else
  warn "tray setting unknown (config could not be validated)"
  fix "run: ./bin/pokadot validate"
fi

section "pokadot itself"
if /usr/bin/python3 - <<'PY' >/dev/null 2>&1
import argparse
from pokadot.cli import _config_dir
from pokadot.config import load_config

result = load_config(_config_dir(argparse.Namespace(config_dir=None)))
raise SystemExit(0 if result.ok else 1)
PY
then
  ok "config loads and validates"
else
  warn "config could not be validated"
  fix "run: ./bin/pokadot validate"
fi

port="$(/usr/bin/python3 - <<'PY' 2>/dev/null
import argparse
from pokadot.cli import _config_dir, _port

print(_port(_config_dir(argparse.Namespace(config_dir=None))))
PY
)"
port="${port:-8765}"
if /usr/bin/python3 - "$port" <<'PY' >/dev/null 2>&1
import socket, sys
sock = socket.socket()
sock.settimeout(1.0)
raise SystemExit(0 if sock.connect_ex(("127.0.0.1", int(sys.argv[1]))) == 0 else 1)
PY
then
  ok "server listening on 127.0.0.1:${port}"
else
  warn "nothing listening on 127.0.0.1:${port}"
  fix "systemctl --user enable --now pokadot.service"
fi

if command -v adb >/dev/null 2>&1; then
  if adb reverse --list 2>/dev/null | grep -q "tcp:${port}"; then
    ok "tunnel mapping tcp:${port} present"
  else
    warn "no adb reverse mapping for tcp:${port}"
    fix "systemctl --user enable --now pokadot-tunnel.service"
  fi
fi

section "summary"
printf '  %d failure(s), %d warning(s)\n' "${failures}" "${warnings}"
if [[ "${failures}" -gt 0 ]]; then
  exit 1
fi
exit 0
