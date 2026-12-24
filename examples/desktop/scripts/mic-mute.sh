#!/usr/bin/env bash
set -uo pipefail

# Toggle the default microphone's mute through KDE Plasma's global shortcut.
# `qdbus6` ships with qt6-tools (Plasma 6); the fallback covers Plasma 5's
# `qdbus`. Override the component/shortcut if your Plasma binding differs:
#
#   POKADOT_MIC_COMPONENT  default: kmix
#   POKADOT_MIC_SHORTCUT   default: mic_mute
#
# On a non-KDE desktop, replace this script's body with e.g.
#   pactl set-source-mute @DEFAULT_SOURCE@ toggle
component="${POKADOT_MIC_COMPONENT:-kmix}"
shortcut="${POKADOT_MIC_SHORTCUT:-mic_mute}"

if command -v qdbus6 >/dev/null 2>&1; then
  exec qdbus6 org.kde.kglobalaccel "/component/$component" invokeShortcut "$shortcut"
fi
if command -v qdbus >/dev/null 2>&1; then
  exec qdbus org.kde.kglobalaccel "/component/$component" invokeShortcut "$shortcut"
fi
printf 'neither qdbus6 nor qdbus found (install qt6-tools for KDE Plasma)\n' >&2
exit 1
