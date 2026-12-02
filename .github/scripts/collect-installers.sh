#!/usr/bin/env bash
# Copies the NSIS and MSI installers Tauri built into <dist dir>, named after
# the build: dieline-studio-<build>-windows-x64-setup.exe and
# dieline-studio-<build>-windows-x64.msi. Fails unless there is exactly one of
# each, so a stale installer from a cached target directory never ships.
# A signed build's .sig files (tags, see ci.yml) are copied beside them, and
# SIGNED=true requires them.
#
# Usage: collect-installers.sh <dist dir> <build, e.g. v0.5.0 or 1a2b3c4>
# CARGO_PROFILE names the Cargo profile the installers were built with.
set -euo pipefail

dist=$1
build=$2
bundle=app/src-tauri/target/${CARGO_PROFILE:-release}/bundle
mkdir -p "$dist"

one() {
  local pattern=$1 out=$2
  local found=()
  shopt -s nullglob
  found=($pattern)
  shopt -u nullglob
  if [[ ${#found[@]} -ne 1 ]]; then
    echo "::error::Expected one $pattern, found ${#found[@]}: ${found[*]:-none}" >&2
    exit 1
  fi
  cp "${found[0]}" "$dist/$out"
  if [[ -f "${found[0]}.sig" ]]; then
    cp "${found[0]}.sig" "$dist/$out.sig"
  elif [[ "${SIGNED:-}" == true ]]; then
    echo "::error::${found[0]} has no .sig; the updater signing key was not used" >&2
    exit 1
  fi
}

one "$bundle/nsis/*-setup.exe" "dieline-studio-$build-windows-x64-setup.exe"
one "$bundle/msi/*.msi" "dieline-studio-$build-windows-x64.msi"
ls -l "$dist"
