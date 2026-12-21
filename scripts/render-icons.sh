#!/usr/bin/env bash
# Regenerate the PWA and tray PNGs from the canonical icon.svg.
set -euo pipefail

repo_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
source_svg="${repo_root}/frontend/icons/icon.svg"
out_dir="${repo_root}/frontend/icons"
# The icon's viewBox is 24 units; rasterize at 96 dpi times size/24 so each
# PNG comes out exactly its target size before the resize pass.
viewbox_units=24
sizes=(32 48 192 512)

if [ ! -f "$source_svg" ]; then
  printf 'error: missing %s\n' "$source_svg" >&2
  exit 1
fi

if command -v magick >/dev/null 2>&1; then
  render() {
    magick -background none -density "$((96 * $1 / viewbox_units))" "$source_svg" \
      -resize "${1}x${1}" -gravity center -extent "${1}x${1}" \
      -define png:color-type=6 "$out_dir/icon-$1.png"
  }
elif command -v convert >/dev/null 2>&1; then
  render() {
    convert -background none -density "$((96 * $1 / viewbox_units))" "$source_svg" \
      -resize "${1}x${1}" -gravity center -extent "${1}x${1}" \
      -define png:color-type=6 "$out_dir/icon-$1.png"
  }
else
  printf 'error: install imagemagick (magick or convert)\n' >&2
  exit 1
fi

for size in "${sizes[@]}"; do
  render "$size"
  printf 'wrote %s\n' "$out_dir/icon-$size.png"
done
