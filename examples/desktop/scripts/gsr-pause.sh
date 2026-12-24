#!/usr/bin/env bash
set -uo pipefail

# Toggle pause/resume through gsr-ui. gsr-ui owns the pause state; its CLI
# toggle also covers presses made through gsr-ui's own pause hotkey or UI.
source "$(dirname -- "$0")/gsr-common.sh"
gsr_require_cli
exec gsr-ui-cli toggle-pause
