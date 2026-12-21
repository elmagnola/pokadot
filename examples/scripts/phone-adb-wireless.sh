#!/usr/bin/env bash
set -uo pipefail

# "on" while the phone answers on a Wi-Fi transport, so the Settings key shows
# which transport the deck is currently using.
adb devices | awk '$2 == "device" && $1 ~ /:/ { found = 1 } END { exit !found }'
