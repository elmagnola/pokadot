#!/usr/bin/env bash
# Keep `adb reverse tcp:PORT tcp:PORT` applied while a device is connected.
#
# Loop: wait for a device -> apply the mapping (idempotently) -> wait for it to go away -> repeat.
# Survives unplug, phone reboot and `adb kill-server`. Honors ANDROID_SERIAL if set.
# The phone must already have "USB debugging" authorized; this script never changes phone settings.
set -uo pipefail

here="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
repo_root="$(cd -- "${here}/.." && pwd)"
export PYTHONPATH="${repo_root}/src${PYTHONPATH:+:${PYTHONPATH}}"

log() { printf '%s tunnel: %s\n' "$(date -Is)" "$*"; }

if ! command -v adb >/dev/null 2>&1; then
  log "adb not found in PATH; install android-tools and restart this service"
  exit 1
fi

read_port() {
  /usr/bin/python3 - <<'PY'
import argparse

from pokadot.cli import _config_dir, _port

print(_port(_config_dir(argparse.Namespace(config_dir=None))))
PY
}

PORT="$(read_port)" || exit 1
if ! [[ "${PORT}" =~ ^[0-9]+$ ]]; then
  log "could not read a valid port from the config; got '${PORT}'"
  exit 1
fi
log "using port ${PORT}"

adb_args=()
if [[ -n "${ANDROID_SERIAL:-}" ]]; then
  adb_args=(-s "${ANDROID_SERIAL}")
  log "pinned to ANDROID_SERIAL=${ANDROID_SERIAL}"
fi

# Which transport the deck is tunnelling over. With the cable in and the phone
# on Wi-Fi, `adb` sees two transports and every command without `-s` fails with
# "more than one device"; the loop then reads that as "device gone", re-applies
# the mapping and re-opens the page every few seconds. So the transport is
# picked once per pass: Wi-Fi when it is there (the phone is off the cable),
# otherwise USB. A mode switch changes the answer, and the next pass follows it.
first_serial() {
  adb devices 2>/dev/null | awk -v field="$1" '$2 == "device" && $1 ~ field { print $1; exit }'
}

pick_device() {
  if [[ -n "${ANDROID_SERIAL:-}" ]]; then
    printf '%s\n' "${ANDROID_SERIAL}"
    return 0
  fi
  local serial
  serial="$(first_serial ':')"
  if [[ -z "${serial}" ]]; then
    serial="$(first_serial '[0-9]')"
  fi
  printf '%s\n' "${serial}"
}

wait_for_device() {
  # Blocks until a device is present and authorized. `adb wait-for-device` returns
  # as soon as the transport exists, which can still be "unauthorized", so poll get-state.
  local serial
  while :; do
    serial="$(pick_device)"
    if [[ -n "${serial}" ]]; then
      adb_args=(-s "${serial}")
      state="$(adb "${adb_args[@]}" get-state 2>/dev/null | tr -d '\r')"
      if [[ "${state}" == "device" ]]; then
        DEVICE_SERIAL="${serial}"
        return 0
      fi
      if adb "${adb_args[@]}" devices 2>/dev/null | grep -q "unauthorized"; then
        log "device present but USB debugging is not authorized yet"
      fi
    fi
    sleep 2
  done
}

apply_reverse() {
  if adb "${adb_args[@]}" reverse --list 2>/dev/null | grep -q "tcp:${PORT} tcp:${PORT}"; then
    return 0
  fi
  log "applying reverse mapping for port ${PORT}"
  adb "${adb_args[@]}" reverse "tcp:${PORT}" "tcp:${PORT}" >/dev/null
}

autolaunch_enabled() {
  /usr/bin/python3 - <<'PY'
import argparse
from pokadot.cli import _config_dir
from pokadot.config import load_config

result = load_config(_config_dir(argparse.Namespace(config_dir=None)))
print("yes" if result.ok and result.config is not None and result.config.tunnel_autolaunch else "no")
PY
}

launch_pwa() {
  if [[ "$(autolaunch_enabled 2>/dev/null)" != "yes" ]]; then
    return 0
  fi
  log "autolaunch enabled: opening the deck page on the phone"
  adb "${adb_args[@]}" shell am start -a android.intent.action.VIEW -d "http://localhost:${PORT}" >/dev/null 2>&1 || \
    log "autolaunch failed (not fatal)"
}

while :; do
  wait_for_device
  if apply_reverse; then
    log "mapping active on ${DEVICE_SERIAL}: tcp:${PORT} -> tcp:${PORT}"
    launch_pwa
  else
    log "failed to apply the mapping; retrying"
    sleep 2
    continue
  fi
  # Wait for the device to disappear (unplug, reboot), then loop again.
  while adb "${adb_args[@]}" get-state >/dev/null 2>&1; do
    sleep 3
  done
  log "device ${DEVICE_SERIAL} disconnected; waiting for it to come back"
done
