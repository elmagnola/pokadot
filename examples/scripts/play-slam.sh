#!/usr/bin/env bash
set -uo pipefail

# Plays the clip shipped in <config dir>/sounds/ through PipeWire. `just` runs
# recipes with <config dir> as the working directory, so the relative path
# resolves next to the justfile. Drop your own clip in and point this at it.
pw-play sounds/slam.ogg
