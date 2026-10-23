"""The Docker image installs a hand-written list, not pyproject.toml. Keep them in step.

Found 2026-10-23: numpy was added to pyproject for the factor model but not to the
Dockerfile, and snapshot.py imports it -- the Render image would have crashed at
startup while every local and CI run passed.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _name(req: str) -> str:
    return re.split(r"[\[<>=~! ]", req.strip(), maxsplit=1)[0].lower()


def test_every_runtime_dependency_is_installed_in_the_image():
    deps = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    wanted = {_name(d) for d in deps["project"]["dependencies"]}
    docker = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    installed = {_name(m) for m in re.findall(r'"([A-Za-z0-9_.\-]+(?:\[[^\]]*\])?[<>=~!][^"]*)"', docker)}
    missing = sorted(wanted - installed)
    assert not missing, f"in pyproject but not installed by the Dockerfile: {missing}"
