# CI

Every pull request, merge queue entry, and push to `main` or a `v*` tag runs
one GitHub Actions workflow, `CI` (`.github/workflows/ci.yml`). It checks and
tests everything, builds the Windows installers for every pull request, and
publishes them from `main` and from tags.

## Jobs

| Job | Runs on | What it does |
| --- | --- | --- |
| Linux (lint, tests) | Ubuntu 24.04 | Engine: `ruff check`, `ruff format --check`, `pytest`. UI: `pnpm typecheck`, `pnpm test`. Shell: `cargo fmt --check` |
| Windows (tests, installers) | Windows | The engine tests again (paths, file locks, and export transactions behave differently on Windows), the UI build and clippy with `-D warnings`, then the engine sidecar (`engine/scripts/build-sidecar.ps1`, which smoke-tests the `.exe`), the NSIS and MSI installers, and `build.json`, uploaded as one artifact. Tags also sign the installers and write the updater's `latest.json` |
| Publish | Ubuntu | `main`: replaces the files on the `nightly` pre-release. `v*` tags: publishes a GitHub Release (draft first, published once every file is on it). Runs only after both jobs above pass |
| CI passed | Ubuntu | Passes only when every other job passed or was skipped |

`CI passed` is the one check the `Protect main` ruleset requires, so jobs can
be added, split, or renamed without changing the ruleset.

Merge queue runs skip the sidecar and the installers: the pull request already
built them, and the push to `main` builds them again. A new push to a pull
request cancels that pull request's older run; runs on `main` and tags always
finish.

## Builds and releases

Every run except a merge queue run uploads an artifact,
`dieline-studio-<commit or tag>`, so a pull request's installer can be tried
before it merges:

- `dieline-studio-<build>-windows-x64-setup.exe` (NSIS, per machine)
- `dieline-studio-<build>-windows-x64.msi`
- `build.json` (`.github/scripts/write_manifest.py`): the build, the app
  version, the commit, and every installer's size and SHA-256

The installers are not code-signed, so Windows SmartScreen warns before the
first run.

On `main`, the publish job replaces the files on the `nightly` pre-release
(`.github/scripts/publish-nightly.sh`), uploading `build.json` last so a
reader never sees a half-published build. Nightly builds carry the last
release's version number (Tauri and MSI need a plain `x.y.z`), so installing
one over that release is a reinstall, not an upgrade.

The `nightly` release and its tag are made once by hand (see the top of
`publish-nightly.sh`); the workflow only replaces its files and notes.

## Signed releases and in-app updates

Installed copies of the app check `releases/latest/download/latest.json` on
launch and offer **Install and restart** when it names a newer version. Only
tag builds turn the updater on and are signed:

1. **Configure signed updates** checks that the tag is a stable `vX.Y.Z`
   matching the app version, that `TAURI_SIGNING_PUBLIC_KEY` is a Tauri
   updater public key, and that the private key secret is set. It then writes
   `tauri.updater.conf.json` (the public key, the endpoint, and
   `requireSignedVersion`).
2. The installers build with that config and the signing key, which reaches
   tag builds only. `collect-installers.sh` copies each `.sig` beside its
   installer and fails without them.
3. `write_updater_manifest.py` checks each signature's key ID against the
   public key and its signed version against the tag, then writes
   `latest.json` pointing at the release's installers.
4. The publish job refuses a tag whose release is already published, uploads
   every file to a draft, confirms they are all there, and only then publishes
   it as the latest release. Installed copies never see a `latest.json` whose
   installers are missing.

The `nightly` pre-release is never "latest", so installed copies never update
to it. The signing setup is in the [README](../README.md#publishing-app-updates).

To release, bump the version (see the README) in a pull request, merge it,
then tag `main`:

```sh
git switch main && git pull --ff-only
git tag v0.5.0 && git push origin v0.5.0
```

Tags build with the `release` Cargo profile (LTO, one codegen unit); pull
requests and `main` use the `ci` profile, which skips LTO.

## Running the checks locally

`just ci` runs everything CI checks except the installers (see the
[justfile](../justfile)): `just check-engine`, `just check-app`, and
`just check-rust`. On Linux, clippy needs Tauri's system libraries
(webkit2gtk 4.1); without them `just clippy` is skipped with a note and the
Windows job still runs it. `just fmt` fixes formatting and the lint findings
ruff can fix by itself. On Windows, `just installer` builds the sidecar and
the release installers.

## Why it is fast

- **Only `main` saves the big caches.** The repository has 10 GB of Actions
  cache. Pull requests restore `main`'s uv and Rust caches but never save
  their own, so they cannot push `main`'s out. The pnpm store is small and is
  saved only when `pnpm-lock.yaml` changes.
- **Pull request and `main` builds skip LTO.** The `ci` Cargo profile is the
  release profile without link-time optimization and with 16 codegen units.
- **The Linux and Windows jobs run side by side**, and the publish job, the
  only one that waits for both, takes seconds.
- **No double compression.** The installers are already compressed, so the
  artifact uploads them as they are.
