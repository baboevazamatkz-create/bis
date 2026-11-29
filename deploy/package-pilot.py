"""Build the Windows pilot ZIP from a committed source revision and a matching rebuilt UI."""

from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import zipfile
from argparse import ArgumentParser
from pathlib import Path

from check_repository_files import check_files


def main() -> None:
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--fresh", action="store_true", help="Build an isolated clean installation")
    args = parser.parse_args()
    repo = Path(__file__).resolve().parent.parent
    output = args.output.resolve()
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    source = subprocess.check_output(["git", "archive", "--format=zip", commit], cwd=repo)
    with zipfile.ZipFile(io.BytesIO(source)) as archive:
        names = [name for name in archive.namelist() if not name.endswith("/")]
        check_files(names, archive.read)
        files = {name: archive.read(name) for name in names}
    # Build from the exported commit, never from an unrelated prebuilt deploy/web.
    built_at = dt.datetime.now(dt.UTC).isoformat()
    identity = {"sha": commit, "built_at": built_at, "release": f"pto_{commit[:12]}", "dirty": False}
    files["backend/bis/_build.json"] = (json.dumps(identity) + "\n").encode()
    with tempfile.TemporaryDirectory(prefix="bis-frontend-build-") as directory:
        root = Path(directory)
        for name, data in files.items():
            if name.startswith("frontend/"):
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
        metadata_file = root / "build-metadata.json"
        metadata_file.write_text(json.dumps(identity), encoding="utf-8")
        env = {**os.environ, "BIS_BUILD_METADATA_FILE": str(metadata_file)}
        npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
        if not npm:
            raise SystemExit("Node.js and npm are required to package the matching frontend.")
        frontend = root / "frontend"
        subprocess.run([npm, "ci", "--no-audit", "--no-fund"], cwd=frontend, env=env, check=True)
        subprocess.run([npm, "run", "build"], cwd=frontend, env=env, check=True)
        files = {name: data for name, data in files.items() if not name.startswith("deploy/web/")}
        for path in (frontend / "dist").rglob("*"):
            if path.is_file():
                files["deploy/web/" + path.relative_to(frontend / "dist").as_posix()] = path.read_bytes()
    if json.loads(files["deploy/web/build-info.json"]) != identity:
        raise SystemExit("Frontend provenance does not match the packaged source.")
    files["INSTALL-WINDOWS.ps1"] = files["deploy/pilot/INSTALL-WINDOWS.ps1"]
    files["FIRST-START.md"] = files["docs/PILOT_WINDOWS_FRESH.md" if args.fresh else "docs/PILOT_WINDOWS.md"]
    install_args = b" -Fresh" if args.fresh else b""
    files["INSTALL.cmd"] = (
        b'@echo off\r\npowershell.exe -NoProfile -ExecutionPolicy Bypass '
        b'-File "%~dp0INSTALL-WINDOWS.ps1"' + install_args + b'\r\npause\r\n'
    )
    manifest = {
        "release_id": f"pto_{commit[:12]}",
        "source_commit": commit,
        "built_at": built_at,
        "dirty": False,
        "backend": identity,
        "frontend": identity,
        "latest_migration": "0008_project_readings",
        "frontend_prebuilt": True,
        "python_auto_install": True,
        "windows_installer_runtime_tested": False,
    }
    if args.fresh:
        manifest["install_mode"] = "fresh"
    files["RELEASE.json"] = (json.dumps(manifest, indent=2) + "\n").encode()
    files["SHA256SUMS.txt"] = "".join(
        f"{hashlib.sha256(content).hexdigest()}  {name}\n" for name, content in sorted(files.items())
    ).encode()
    output.mkdir(parents=True, exist_ok=True)
    target = output / ("BIS-Pilot-Windows-Fresh.zip" if args.fresh else "BIS-Pilot-Windows.zip")
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("Install-BIS.cmd",
            b'@echo off\r\npowershell.exe -NoProfile -ExecutionPolicy Bypass '
            b'-File "%~dp0bis-install\\INSTALL-WINDOWS.ps1"' + install_args + b'\r\npause\r\n')
        if not args.fresh:
            archive.writestr("Update-BIS.cmd",
                b'@echo off\r\npowershell.exe -NoProfile -ExecutionPolicy Bypass '
                b'-File "%~dp0bis-install\\deploy\\update-pilot-windows.ps1" '
                b'-PackageDirectory "%~dp0bis-install"\r\npause\r\n')
        for name, content in sorted(files.items()):
            archive.writestr(f"bis-install/{name}", content)
    with zipfile.ZipFile(target) as archive:
        if archive.testzip() is not None:
            raise SystemExit("Archive verification failed.")
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    target.with_suffix(".zip.sha256").write_text(f"{digest}  {target.name}\n", encoding="ascii")
    print(f"Packaged {len(files)} files from {commit}: {target}")


if __name__ == "__main__":
    main()
