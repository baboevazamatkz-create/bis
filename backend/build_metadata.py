"""Build-time provenance. Runtime imports never execute Git or consult the environment."""
from __future__ import annotations

import datetime as dt
import json
import subprocess
from pathlib import Path


def metadata(backend: Path) -> dict:
    root = backend.resolve().parent
    unknown = {"sha": None, "built_at": None, "release": None, "dirty": None}
    try:
        top = subprocess.check_output(["git", "rev-parse", "--show-toplevel"], cwd=root, text=True,
                                      stderr=subprocess.DEVNULL).strip()
        if Path(top).resolve() != root:
            raise ValueError("Not this source repository")
        sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
        dirty = bool(subprocess.check_output(["git", "status", "--porcelain", "--untracked-files=normal"],
                                            cwd=root, text=True).strip())
        return {"sha": sha, "built_at": dt.datetime.now(dt.UTC).isoformat(),
                "release": "pto_" + sha[:12], "dirty": dirty}
    except (OSError, ValueError, subprocess.CalledProcessError):
        try:
            return json.loads((backend / "bis" / "_build.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return unknown


if __name__ == "__main__":
    print(json.dumps(metadata(Path(__file__).resolve().parent)))
