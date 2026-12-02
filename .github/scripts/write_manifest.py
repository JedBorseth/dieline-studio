"""Writes <dist>/build.json: the build's name, app version, commit and time,
and the name, size and SHA-256 of every installer in <dist>. The nightly
release publishes it last, so whoever reads it never finds a file missing.
(latest.json is the updater's manifest; see write_updater_manifest.py.)

Usage: python write_manifest.py <dist dir> <build, e.g. v0.5.0 or 1a2b3c4>
Run from the repository root.
"""

import hashlib
import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path


def main() -> None:
    dist, build = Path(sys.argv[1]), sys.argv[2]
    version = json.loads(Path("app/src-tauri/tauri.conf.json").read_text(encoding="utf-8"))["version"]
    commit = os.environ.get("GITHUB_SHA") or subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    files = []
    for path in sorted(dist.iterdir()):
        if path.suffix not in (".exe", ".msi"):
            continue
        files.append(
            {
                "file": path.name,
                "size": path.stat().st_size,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            }
        )
    if not any(f["file"].endswith("-setup.exe") for f in files) or not any(f["file"].endswith(".msi") for f in files):
        sys.exit(f"{dist} needs one -setup.exe and one .msi, found {[f['file'] for f in files]}")
    manifest = {
        "schema": 1,
        "build": build,
        "version": version,
        "commit": commit,
        "published": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "files": files,
    }
    text = json.dumps(manifest, indent=2) + "\n"
    (dist / "build.json").write_text(text, encoding="utf-8")
    print(text, end="")


if __name__ == "__main__":
    main()
