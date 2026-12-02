# Common tasks. Install `just` 1.38 or newer (https://github.com/casey/just),
# then run `just` to list these. They work on Windows (PowerShell) and Linux.

set windows-shell := ["powershell.exe", "-NoLogo", "-NoProfile", "-Command"]

# List the recipes.
default:
    @just --list

# Install the engine's and the app's dependencies.
setup:
    cd engine; uv sync
    cd app; pnpm install

# Run the desktop app; it starts the engine with `uv run` from engine/.
[working-directory: 'app']
dev:
    pnpm tauri dev

# Run the UI alone in a browser at http://localhost:1420, with the engine behind Vite.
[working-directory: 'app']
ui:
    pnpm dev

# Format and auto-fix everything the checks would flag.
fmt:
    cd engine; uv run ruff format src tests
    cd engine; uv run ruff check --fix src tests
    cd app/src-tauri; cargo fmt --all

# Run the engine tests, for example `just test -k partitions`.
[working-directory: 'engine']
test *args:
    uv run --locked pytest -q {{args}}

# Lint, format-check, and test the engine, as CI does.
[working-directory: 'engine']
check-engine:
    uv run --locked ruff check src tests
    uv run --locked ruff format --check src tests
    uv run --locked pytest -q

# Type-check and test the UI, as CI does.
[working-directory: 'app']
check-app:
    pnpm typecheck
    pnpm test

# Format-check and lint the Tauri shell, as CI does.
check-rust: clippy
    cd app/src-tauri; cargo fmt --all --check

# Lint the shell with clippy (builds the UI first: the shell embeds it).
[windows]
clippy:
    cd app; pnpm build
    cd app/src-tauri; cargo clippy --all-targets --locked -- -D warnings

# On Linux clippy also needs Tauri's system libraries (webkit2gtk 4.1); without
# them it is skipped with a note, and CI's Windows job still runs it.
# Lint the shell with clippy where webkit2gtk 4.1 is installed.
[unix]
clippy:
    #!/usr/bin/env bash
    set -euo pipefail
    if pkg-config --exists webkit2gtk-4.1 2>/dev/null; then
        (cd app && pnpm build)
        cd app/src-tauri && cargo clippy --all-targets --locked -- -D warnings
    else
        echo "clippy skipped: webkit2gtk-4.1 is not installed (CI runs it on Windows)"
    fi

# Everything CI checks, except the installers.
ci: check-engine check-app check-rust

# Build the engine as a single .exe sidecar and smoke-test it (Windows).
[windows]
sidecar:
    powershell -ExecutionPolicy Bypass -File engine/scripts/build-sidecar.ps1

# Build the NSIS and MSI installers with the release profile (Windows).
[windows]
[working-directory: 'app']
installer: sidecar
    pnpm tauri build --config src-tauri/tauri.release.conf.json
