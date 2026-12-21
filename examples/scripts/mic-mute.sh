#!/usr/bin/env bash
set -uo pipefail

# Toggles the default microphone's mute through KDE's global shortcut
# (component "kmix"). qdbus6 ships with qt6-tools (Plasma 6); the fallback
# covers Plasma 5's qdbus.
qdbus6 org.kde.kglobalaccel /component/kmix invokeShortcut "mic_mute" ||
  qdbus org.kde.kglobalaccel /component/kmix invokeShortcut "mic_mute"
