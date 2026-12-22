#!/usr/bin/env bash
set -uo pipefail

# Alternates the phone between ADB-over-USB and ADB-over-Wi-Fi. With a Wi-Fi
# transport connected it hands the phone back to the cable (`adb usb`); with
# only USB connected it asks the phone for its wlan0 address, restarts adbd in
# TCP mode on POKADOT_ADB_PORT (5555) and connects to it. One status line per
# step is printed; the Settings key that runs this sets `notice = true`, so the
# client shows those lines in a dialog and a failed negotiation says why
# instead of only flashing red.
#
# Both directions wait for the new transport to HOLD before success is
# reported: `adb tcpip` and `adb usb` both restart adbd, and a connection that
# lands while the old adbd is dying shows up in `adb devices` and drops a
# couple of seconds later (with the cable plugged, the phone can also retreat
# to USB in the same window). A sighting therefore only counts once it has
# survived a few consecutive checks; if it dies mid-count the script keeps
# reconnecting and reports why it failed instead of declaring a switch that
# immediately undoes itself.
#
# POKADOT_ADB_PORT    TCP port adbd listens on in Wi-Fi mode (default 5555).
# POKADOT_ADB_SERIAL  pins one phone when several are attached: its USB serial
#                     for the Wi-Fi branch, its `ip:port` form for the USB one.
# POKADOT_PORT        port the deck is served on, for the reverse mapping
#                     (default: the `port` in <config dir>/config.toml, else
#                     8765).
# None of these is a secret, and all of them default to a single phone.
#
# SECURITY: `adb tcpip` is the legacy, unencrypted ADB transport (Android 11+
# Wireless debugging pairing is a different, TLS protocol and is not used here).
# In Wi-Fi mode adbd listens on the phone's LAN address, and the tunnel's
# plain-HTTP deck and pairing cookie cross the network in the clear. Use USB on
# untrusted Wi-Fi; `adb usb` (or pressing again) returns to the cable.
#
# A switch changes the transport, not the URL, so the script re-applies
# `adb reverse` on the transport the phone now answers on. No unit is
# restarted: pokadot-tunnel.service already follows a device that goes away
# and comes back on another transport. Restarting it would be worse than no
# action, because the adb server runs in the tunnel unit's cgroup: a restart
# kills adb, drops the just-connected Wi-Fi transport and leaves only USB.
port="${POKADOT_ADB_PORT:-5555}"
pinned="${POKADOT_ADB_SERIAL:-}"
deck_port="${POKADOT_PORT:-}"
if [ -z "$deck_port" ]; then
  deck_port="$(sed -n 's/^[[:space:]]*port[[:space:]]*=[[:space:]]*\([0-9][0-9]*\).*/\1/p' \
    "${POKADOT_CONFIG:-$HOME/.config/pokadot/config.toml}" 2>/dev/null | head -n 1)"
fi
deck_port="${deck_port:-8765}"
devices() { adb devices | awk '$2 == "device" { print $1 }'; }
usb_serial() { devices | grep -v ':' | head -n 1; }
wifi_serial() { devices | grep ':' | head -n 1; }
say() { printf '%s\n' "$*"; }

# First serial whose id matches the awk regex, once it has been seen `hold`
# checks in a row, one per second; keeps counting if it drops. Prints the
# serial or fails: a transport that never holds is not a transport.
wait_transport() { # wait_transport <serial-regex> <checks> <hold>
  local match="$1" checks="$2" hold="$3" serial strikes=0
  for _ in $(seq "$checks"); do
    sleep 1
    serial="$(devices | awk -v re="$match" '$1 ~ re { print $1; exit }')"
    if [ -n "$serial" ]; then
      strikes=$((strikes + 1))
      [ "$strikes" -ge "$hold" ] && { printf '%s\n' "$serial"; return 0; }
    else
      strikes=0
    fi
  done
  return 1
}

# Keep the deck reachable across the switch: the reverse mapping belongs to a
# transport, so the new transport needs its own.
map_deck() {
  if out="$(adb -s "$1" reverse "tcp:$deck_port" "tcp:$deck_port" 2>&1)"; then
    say "deck mapping: tcp:$deck_port -> tcp:$deck_port on $1"
    return 0
  fi
  printf '  %s\n' "$out"
  say "deck mapping failed on $1"
  return 1
}

wireless="$(wifi_serial)"
if [ -n "$wireless" ]; then
  say "current mode: Wi-Fi ($wireless)"
  say "switching to USB mode"
  adb -s "$wireless" usb 2>&1 | sed 's/^/  /'
  plugged="$(wait_transport '^[^:]+$' 10 2)" || plugged=""
  if [ -z "$plugged" ]; then
    say "no USB device: reconnect the cable, then press again"
    exit 1
  fi
  say "USB mode: $plugged"
  transport="$plugged"
else
  usb="$(if [ -n "$pinned" ]; then printf '%s\n' "$pinned"; else usb_serial; fi)"
  if [ -z "$usb" ]; then
    say "no USB device: connect the cable and authorize USB debugging"
    exit 1
  fi
  say "current mode: USB ($usb)"
  address="$(
    adb -s "$usb" shell ip -f inet addr show wlan0 2>/dev/null |
      sed -n 's/.*inet \([0-9.]*\)\/.*/\1/p' | head -n 1
  )"
  [ -n "$address" ] ||
    address="$(adb -s "$usb" shell getprop dhcp.wlan0.ipaddress 2>/dev/null | tr -d '\r\n')"
  if [ -z "$address" ]; then
    say "phone has no Wi-Fi address (is Wi-Fi switched off?)"
    exit 1
  fi
  say "restarting adbd in TCP mode on port $port"
  adb -s "$usb" tcpip "$port" 2>&1 | sed 's/^/  /'

  # `adb tcpip` restarts adbd: a connect that lands before it finishes shows up
  # as a device and dies a few seconds later. So a sighting only counts once it
  # has held 3 checks (~3s); when it drops, reconnecting resumes from 0 and the
  # window below outlives the restart plus a couple of flaps.
  hold_checks=3
  connected=""
  strikes=0
  for _ in $(seq 15); do
    sleep 1
    adb connect "$address:$port" >/dev/null 2>&1
    if devices | awk -v addr="$address:$port" '$1 == addr { found = 1 } END { exit !found }'; then
      strikes=$((strikes + 1))
      connected="$address:$port"
      [ "$strikes" -ge "$hold_checks" ] && break
    else
      strikes=0
      connected=""
    fi
  done
  if [ -z "$connected" ] || [ "$strikes" -lt "$hold_checks" ]; then
    if [ -n "$(usb_serial)" ]; then
      say "$address:$port did not hold; the phone fell back to USB"
      say "unplug the cable, then press again to go wireless"
    else
      say "could not hold $address:$port; the phone may have dropped Wi-Fi"
      say "USB mode still works: press again to retry"
    fi
    exit 1
  fi
  say "wireless mode: $connected"
  say "note: legacy adb tcpip is unencrypted; the deck's HTTP traffic crosses Wi-Fi in the clear"
  [ -n "$(usb_serial)" ] && say "the USB cable can be unplugged now"
  transport="$connected"
fi

if map_deck "$transport"; then
  say "the tunnel will follow this transport when the cable state changes"
  exit 0
fi
say "the tunnel will retry the mapping on the next transport change"
exit 1
