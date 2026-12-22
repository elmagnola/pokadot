#!/usr/bin/env bash
# Build the C++ system tray binary. Shared by bin/pokadot-tray (checkout runs)
# and the PKGBUILD (packaged installs).
set -euo pipefail

repo_root="$(cd -- "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")/.." && pwd)"
source_file="${repo_root}/src/tray/pokadot_tray.cpp"
binary="${repo_root}/bin/pokadot-tray-bin"

cflags="$(pkg-config --cflags dbus-1)"
libs="$(pkg-config --libs dbus-1)"
# shellcheck disable=SC2086
/usr/bin/g++ -std=c++17 -O2 -Wall -Wextra $cflags "$source_file" -o "$binary" $libs
printf 'built %s\n' "$binary"
