# Dieline Studio

An app that lets AI agents (and people) design packaging, such as corrugated boxes and folding cartons. It creates the flat dieline as **CF2** or **DXF** for use in ArtiosCAD and on a sample table.

The Windows desktop app supports glued slotted boxes, extended glue lugs, half-slotted containers and sleeves. It checks geometry and manufacturing constraints. ArtiosCAD import, fold and sample-table acceptance checks are tracked in [docs/ACCEPTANCE.md](docs/ACCEPTANCE.md).

The geometry engine generates dielines from a style, dimensions and board. The chat assistant can inspect previews, measure the resulting geometry, and search read-only reference folders, including the work OneDrive synced to the PC. Public web research uses Exa or Tavily independently of the chat model.

## Layout

| Path | What |
|---|---|
| `app/` | Desktop app: React UI (`src/`), Tauri 2 shell (`src-tauri/`) |
| `engine/` | Python engine: styles, geometry, CF2, checks, model tool loop (OpenRouter or the Claude Code CLI), stdio JSON-RPC server |
| `docs/` | Context, plan, architecture |

## Developing on Windows 11

Prerequisites: [Rust](https://rustup.rs) (MSVC toolchain), Node 24 with pnpm, [uv](https://docs.astral.sh/uv/), and the Visual Studio C++ build tools. WebView2 ships with Windows 11.

```powershell
cd app
pnpm install
pnpm tauri dev        # desktop app; starts the engine with `uv run` from ../engine
```

Other commands:

```powershell
pnpm dev              # UI only, in a browser at http://localhost:1420 (the engine runs behind Vite)
pnpm typecheck; pnpm test
cd ..\engine; uv run pytest; uv run ruff check src tests
```

Chat needs either an OpenRouter API key, entered in **Settings** and stored in Windows Credential Manager, or the Claude Code CLI installed and signed in on the PC (choose **Claude Code** as the chat provider in Settings). The **Parameters** form in the preview pane drives the same engine without a key.

Environment overrides: `DIELINE_ENGINE_CMD` (JSON array, the command that starts the engine) and `DIELINE_OUTPUT_DIR` (export folder).

## Checks, builds and releases

`just ci` runs everything CI checks ([justfile](justfile); install [just](https://github.com/casey/just) 1.38+). Every pull request runs the `CI` workflow, which tests on Linux and Windows and builds the Windows installers as a downloadable artifact. Every push to `main` updates the [`nightly`](../../releases/tag/nightly) pre-release, and a `v*` tag publishes a release. See [docs/ci.md](docs/ci.md).

To build the installers by hand on Windows:

```powershell
just installer        # engine → single .exe sidecar, then the NSIS + MSI installers
```

## Publishing app updates

Windows builds from public GitHub Releases check for newer versions on launch. When an update is available, choose **Install and restart** in the sidebar. The first updater-enabled release needs to be installed manually. Local, pull request and nightly builds have updates disabled; only tagged releases are signed.

Set up [Tauri updater signing](https://v2.tauri.app/plugin/updater/#signing-updates) once. From `app/`, run `pnpm tauri signer generate -w <secure-path>`. Back up the private key and its password securely. Installed copies trust the matching public key, so keep using the same signing key for subsequent releases.

In the GitHub repository's **Settings → Secrets and variables → Actions**, set:

- The variable `TAURI_SIGNING_PUBLIC_KEY` to the contents of the generated `.pub` file.
- The secret `TAURI_SIGNING_PRIVATE_KEY` to the contents of the private key.
- The secret `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` to the signing key password, if set.

Bump the app version in `app/package.json`, `app/src-tauri/Cargo.toml`, `app/src-tauri/Cargo.lock` and `app/src-tauri/tauri.conf.json`, and update the bundled engine version in `engine/pyproject.toml` and `engine/uv.lock`, in a pull request. Once it merges, push the matching stable `vX.Y.Z` tag. CI builds both Windows installer formats, signs them, and publishes them with the signed update manifest ([docs/ci.md](docs/ci.md)). Use a new version when replacing a published build so installed copies can discover it.

## Docs

- [docs/CONTEXT.md](docs/CONTEXT.md): research findings and the decisions behind them (ArtiosCAD licensing, CAD-X, file formats, constraints)
- [docs/PLAN.md](docs/PLAN.md): architecture and first milestones
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): how the app, shell and engine fit together
- [docs/ci.md](docs/ci.md): CI, builds and releases
- [AGENTS.md](AGENTS.md): working rules for coding agents in this repo
