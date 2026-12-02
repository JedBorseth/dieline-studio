"""Writes <dist>/latest.json, the manifest installed copies of the app read
from the latest GitHub Release to find an update (Tauri's updater format), and
checks every signature in it before anything is uploaded.

Each installer in <dist> must have its .sig beside it, signed with the key in
app/src-tauri/tauri.updater.conf.json (written by CI's "Configure signed
updates" step) and carrying the app version, which the updater's
requireSignedVersion insists on.

Usage: python write_updater_manifest.py <dist dir> <tag, e.g. v0.5.0>
Run from the repository root; GITHUB_SERVER_URL and GITHUB_REPOSITORY name the
release the URLs point at.
"""

import base64
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

INSTALLERS = {"nsis": "-windows-x64-setup.exe", "msi": "-windows-x64.msi"}


def key_id(minisign_text: str) -> bytes:
    """Minisign puts the eight-byte key ID after the two-byte algorithm code."""
    return base64.b64decode(minisign_text.splitlines()[1])[2:10]


def main() -> None:
    dist, tag = Path(sys.argv[1]), sys.argv[2]
    version = json.loads(Path("app/src-tauri/tauri.conf.json").read_text(encoding="utf-8"))["version"]
    if tag != f"v{version}":
        sys.exit(f"The tag {tag} does not match the app version v{version}.")
    updater = json.loads(Path("app/src-tauri/tauri.updater.conf.json").read_text(encoding="utf-8-sig"))
    public_key = base64.b64decode(updater["plugins"]["updater"]["pubkey"]).decode()
    expected = key_id(public_key)
    base = f"{os.environ['GITHUB_SERVER_URL']}/{os.environ['GITHUB_REPOSITORY']}/releases/download/{tag}"

    platforms = {}
    for kind, suffix in INSTALLERS.items():
        name = f"dieline-studio-{tag}{suffix}"
        installer, sig = dist / name, dist / f"{name}.sig"
        if not installer.is_file() or not sig.is_file():
            sys.exit(f"The signed {kind} installer is missing: {installer} and {sig} are both needed.")
        signature = sig.read_text(encoding="utf-8").strip()
        text = base64.b64decode(signature).decode()
        if key_id(text) != expected:
            sys.exit(f"The {kind} installer was signed with a different updater key.")
        trusted = text.splitlines()[2]
        if f"version:{version}" not in trusted.split("\t"):
            sys.exit(f"The {kind} signature does not carry the release version {version}.")
        platforms[f"windows-x86_64-{kind}"] = {"signature": signature, "url": f"{base}/{name}"}
    # Older updaters without an installer-specific entry fall back to this one.
    platforms["windows-x86_64"] = platforms["windows-x86_64-nsis"]

    manifest = {
        "version": version,
        "notes": f"Dieline Studio {tag}",
        "pub_date": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "platforms": platforms,
    }
    text = json.dumps(manifest, indent=2) + "\n"
    (dist / "latest.json").write_text(text, encoding="utf-8")
    print(text, end="")


if __name__ == "__main__":
    main()
