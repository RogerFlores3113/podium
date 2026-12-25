"""Hatch runs this when it makes a package, so that every package of Podium carries its built interface."""

import shutil
import subprocess
from pathlib import Path

from hatchling.builders.hooks.plugin.interface import BuildHookInterface

NO_NPM = "Podium builds its interface with npm. Install Node 24 from https://nodejs.org, then try again."


class InterfaceHook(BuildHookInterface):
    def initialize(self, version: str, build_data: dict) -> None:
        if version != "editable":  # who works on Podium builds it when they need it
            build(Path(self.root) / "frontend")


def build(frontend: Path) -> None:
    """Into app/web. Without the sources, as in a source package, that folder is there already."""
    if not frontend.is_dir():
        return
    npm = shutil.which("npm")
    if npm is None:
        raise RuntimeError(NO_NPM)
    subprocess.run([npm, "ci", "--no-audit", "--no-fund"], cwd=frontend, check=True)
    subprocess.run([npm, "run", "build"], cwd=frontend, check=True)
