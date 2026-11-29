"""Public build identity loaded only from the running Python package."""
import json
import re
from datetime import UTC, datetime
from importlib.resources import files


def normalize(value):
    value = value if isinstance(value, dict) else {}
    sha = value.get("sha")
    built = value.get("built_at")
    try:
        date = datetime.fromisoformat(built.replace("Z", "+00:00"))
        built = date.astimezone(UTC).isoformat() if date.tzinfo is not None else None
    except (ValueError, TypeError, AttributeError):
        built = None
    release = value.get("release")
    return {
        "sha": sha.lower() if isinstance(sha, str) and re.fullmatch(r"[0-9a-fA-F]{40}", sha) else None,
        "built_at": built,
        "release": release if isinstance(release, str) and len(release) <= 120 and not re.search(r"[\x00-\x1f\\/]", release) else None,
        "dirty": value.get("dirty") if isinstance(value.get("dirty"), bool) else None,
    }


def read_build():
    try:
        return normalize(json.loads(files("bis").joinpath("_build.json").read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return normalize(None)
