"""Include immutable source metadata in every wheel and source distribution."""
import json
import runpy
import tempfile
from pathlib import Path

from hatchling.builders.hooks.plugin.interface import BuildHookInterface



class CustomBuildHook(BuildHookInterface):
    def initialize(self, version, build_data):
        self.staged = tempfile.TemporaryDirectory(prefix="bis-build-")
        path = Path(self.staged.name) / "_build.json"
        metadata = runpy.run_path(str(Path(self.root) / "build_metadata.py"))["metadata"]
        path.write_text(json.dumps(metadata(Path(self.root))), encoding="utf-8")
        build_data["force_include"][str(path)] = "bis/_build.json"

    def finalize(self, version, build_data, artifact_path):
        self.staged.cleanup()
