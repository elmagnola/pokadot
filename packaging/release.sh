#!/usr/bin/env bash
# Refresh the Arch package for distribution from the checkout next door.
#
#   release.sh                 rebuild the source tarball, checksums and .SRCINFO
#   release.sh --bump patch    bump the version in src/pokadot/__init__.py first
#   release.sh --rel 2         set pkgrel (packaging-only change)
#   release.sh --build         also run makepkg and leave the .pkg.tar.zst here
#
# The version lives in exactly one place: src/pokadot/__init__.py (__version__).
# This script copies it into PKGBUILD's pkgver, packs the checkout into
# packaging/pokadot-<pkgver>.tar.gz (the PKGBUILD's `source`), refreshes
# sha256sums with updpkgsums, writes .SRCINFO and leaves the distributable
# bundle pokadot-<pkgver>-<pkgrel>.src.tar.gz (PKGBUILD + .SRCINFO + .install +
# the source tarball) next to it.
set -euo pipefail

here="$(cd -- "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")" && pwd)"
repo_root="$(cd -- "${here}/.." && pwd)"
init_py="${repo_root}/src/pokadot/__init__.py"
pkgbuild="${here}/PKGBUILD"

bump=""
pkgrel=""
build=0

while [ "$#" -gt 0 ]; do
  case "$1" in
    --bump)
      [ "$#" -ge 2 ] || { printf 'error: --bump needs major, minor or patch\n' >&2; exit 1; }
      bump="$2"
      shift 2
      ;;
    --rel)
      [ "$#" -ge 2 ] || { printf 'error: --rel needs a number\n' >&2; exit 1; }
      pkgrel="$2"
      shift 2
      ;;
    --build)
      build=1
      shift
      ;;
    -h | --help)
      sed -n '2,14p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *)
      printf 'error: unknown argument: %s (see --help)\n' "$1" >&2
      exit 1
      ;;
  esac
done

current_version() {
  sed -n 's/^__version__ = "\(.*\)"$/\1/p' "${init_py}"
}

version="$(current_version)"
[ -n "${version}" ] || { printf 'error: no __version__ in %s\n' "${init_py}" >&2; exit 1; }

if [ -n "${bump}" ]; then
  IFS=. read -r major minor patch <<<"${version}"
  case "${bump}" in
    major) version="$((major + 1)).0.0" ;;
    minor) version="${major}.$((minor + 1)).0" ;;
    patch) version="${major}.${minor}.$((patch + 1))" ;;
    *)
      printf 'error: --bump takes major, minor or patch\n' >&2
      exit 1
      ;;
  esac
  sed -i "s/^__version__ = \".*\"$/__version__ = \"${version}\"/" "${init_py}"
  pkgrel="${pkgrel:-1}"
  printf '==> version %s\n' "${version}"
fi

if [ -z "${pkgrel}" ]; then
  pkgrel="$(sed -n 's/^pkgrel=//p' "${pkgbuild}")"
  pkgrel="${pkgrel:-1}"
fi

sed -i "s/^pkgver=.*/pkgver=${version}/; s/^pkgrel=.*/pkgrel=${pkgrel}/" "${pkgbuild}"
printf '==> pokadot %s-%s\n' "${version}" "${pkgrel}"

tarball="${here}/pokadot-${version}.tar.gz"
printf '==> packing %s\n' "${tarball}"
# Regenerable outputs of earlier versions; built .pkg.tar.zst files are kept.
rm -f "${here}"/pokadot-*.tar.gz "${here}"/pokadot-*.src.tar.gz
tar -C "${repo_root}" \
  --exclude='./packaging' \
  --exclude='./backups' \
  --exclude='./.git' \
  --exclude='__pycache__' \
  --exclude='*.pyc' \
  --exclude='./bin/pokadot-tray-bin' \
  --exclude='*.pkg.tar.zst' \
  --sort=name --owner=0 --group=0 --numeric-owner \
  --transform "s,^\.,pokadot-${version}," \
  -I 'gzip -n' -cf "${tarball}" .

printf '==> updating sha256sums\n'
# updpkgsums refuses an empty array; let it fill a placeholder in.
sed -i "s/^sha256sums=.*/sha256sums=('SKIP')/" "${pkgbuild}"
(cd "${here}" && updpkgsums)

printf '==> writing .SRCINFO\n'
(cd "${here}" && makepkg --printsrcinfo >.SRCINFO)

printf '==> writing source package\n'
(cd "${here}" && makepkg --source >/dev/null)

if [ "${build}" -eq 1 ]; then
  printf '==> building the package\n'
  (cd "${here}" && makepkg -f)
  rm -rf "${here}/src" "${here}/pkg"
fi

printf '\n==> ready to distribute in %s\n' "${here}"
printf '    %s\n' \
  "pokadot-${version}.tar.gz           source tarball (PKGBUILD source)" \
  "PKGBUILD                            pkgver/pkgrel/sha256sums are current" \
  ".SRCINFO                            for AUR or a repo" \
  "pokadot.install                     pacman post-install/remove messages" \
  "pokadot-${version}-${pkgrel}.src.tar.gz   all of the above in one file"
if [ "${build}" -eq 1 ]; then
  printf '    pokadot-%s-%s-x86_64.pkg.tar.zst   install with: sudo pacman -U <file>\n' "${version}" "${pkgrel}"
else
  printf '\n    build it with: cd %s && makepkg -si\n' "${here}"
fi
printf '    lint it with:  namcap PKGBUILD && namcap pokadot-%s-%s-x86_64.pkg.tar.zst\n' "${version}" "${pkgrel}"
