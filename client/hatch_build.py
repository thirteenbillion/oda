"""Build hook: record the oda commit a wheel was built from, as oda/_vendor/SOURCE, so the
copies oda init writes can name their source commit."""
import subprocess
import tempfile
from pathlib import Path

from hatchling.builders.hooks.plugin.interface import BuildHookInterface


class CustomBuildHook(BuildHookInterface):
    def initialize(self, version, build_data):
        r = subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.root, capture_output=True, text=True)
        commit = r.stdout.strip() if r.returncode == 0 else "unknown"
        dirty = subprocess.run(["git", "status", "--porcelain", "--", "../.github/workflows", "src",
                                "requirements-oda.txt", "../schema", "../examples/toy", "../skills/oda"],
                               cwd=self.root, capture_output=True, text=True).stdout.strip()
        if dirty and commit != "unknown":
            commit += " plus uncommitted changes"
        out = Path(tempfile.mkdtemp()) / "SOURCE"
        out.write_text(commit + "\n", encoding="utf-8")
        build_data["force_include"][str(out)] = "oda/_vendor/SOURCE"
