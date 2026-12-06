"""Verify the actual ZIP, installed wheel and package-local runtime identity."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from zipfile import ZipFile


def main():
    archive = Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory(prefix="bis-identity-check-") as directory:
        root = Path(directory)
        with ZipFile(archive) as bundle:
            assert bundle.testzip() is None, "ZIP integrity"
            assert "Install-BIS.cmd" in bundle.namelist(), "Root launcher"
            for name in bundle.namelist():
                path = Path(name)
                assert not path.is_absolute() and ".." not in path.parts, "Unsafe packaged path"
            bundle.extractall(root)
        source = root / "bis-install"
        release = json.loads((source / "RELEASE.json").read_text())
        with ZipFile(archive) as bundle:
            if release.get("install_mode") == "fresh":
                assert "Update-BIS.cmd" not in bundle.namelist(), "Fresh ZIP must not update an existing installation"
                assert b"-Fresh" in bundle.read("Install-BIS.cmd"), "Root fresh launcher"
                assert b"-Fresh" in (source / "INSTALL.cmd").read_bytes(), "Fresh launcher"
            else:
                assert "Update-BIS.cmd" in bundle.namelist(), "Root update launcher"
        identity = release["backend"]
        frontend = json.loads((source / "deploy/web/build-info.json").read_text())
        assert frontend == identity == release["frontend"], "Different frontend/backend identities"
        assert identity["sha"] == release["source_commit"] and identity["dirty"] is False
        for line in (source / "SHA256SUMS.txt").read_text().splitlines():
            digest, name = line.split("  ", 1)
            assert hashlib.sha256((source / name).read_bytes()).hexdigest() == digest, name
        import re

        # A multi-entry Vite build may move provenance into a shared preloaded
        # chunk. Verify the actual linked files for each entry, not an arbitrary
        # file in the assets directory that might belong to an older build.
        web = source / "deploy/web"
        for entry in ("index.html", "new-block.html"):
            html = (web / entry).read_text()
            scripts = re.findall(r'src="(/assets/[^"\s]+\.js)"', html)
            preloads = re.findall(r'<link\s+rel="modulepreload"[^>]*href="(/assets/[^"\s]+\.js)"', html)
            assert scripts, f"Missing frontend entrypoint: {entry}"
            linked = []
            for script in scripts + preloads:
                path = web / script.lstrip("/")
                assert path.is_file() and path.resolve().is_relative_to(web.resolve()), script
                linked.append(path.read_text())
            assert any(identity["sha"] in script for script in linked), f"Missing build identity: {entry}"
        wheels = root / "wheel"
        subprocess.run([sys.executable, "-m", "pip", "wheel", "--no-deps", "--wheel-dir", str(wheels),
                        str(source / "backend")], check=True)
        wheel, = wheels.glob("bis-*.whl")
        with ZipFile(wheel) as package:
            assert json.loads(package.read("bis/_build.json")) == identity
        target = root / "installed"
        subprocess.run([sys.executable, "-m", "pip", "install", "--no-deps", "--target", str(target),
                        str(wheel)], check=True)
        # Run from a different directory, with isolation, so the repository cannot supply the answer.
        script = "import sys,json; sys.path.insert(0,sys.argv[1]); from bis.build_info import read_build; print(json.dumps(read_build()))"
        answer = subprocess.check_output([sys.executable, "-I", "-c", script, str(target)],
                                         cwd=root, text=True)
        assert json.loads(answer) == identity, answer
        print("ZIP → frontend entrypoint → built wheel → installed runtime: " + identity["sha"])


if __name__ == "__main__":
    main()
