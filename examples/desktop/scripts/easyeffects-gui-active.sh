#!/usr/bin/env bash
set -uo pipefail

# "on" while the EasyEffects GUI window is open: the Qt Quick scene-graph
# render thread (QSGRenderThread) only exists in the service process while the
# window is shown. See easyeffects.sh.
pid="$(pgrep -x easyeffects | head -1)"
[ -n "$pid" ] && grep -q '^QSGRenderThread$' /proc/"$pid"/task/*/comm 2>/dev/null
