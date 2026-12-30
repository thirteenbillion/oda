"""examples/toy: the numpy + matplotlib project ODA's tests run, which must succeed on its
first run. Run here the way analyze will run it: headless, keyboard input
closed, from a read-only copy of the project, writing only into {out}."""
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from oda.globs import match_any
from oda.validate import validate_file

TOY = Path(__file__).resolve().parents[1] / "examples" / "toy"
pytest.importorskip("numpy")
pytest.importorskip("matplotlib")
pytest.importorskip("yaml")


def test_toy_oda_yml_is_valid_with_no_warnings():
    r = validate_file(TOY / "oda.yml")
    assert r.ok and not r.problems, [p.render() for p in r.problems]


def test_toy_has_a_lockfile():
    assert (TOY / "uv.lock").is_file()


def _read_only_copy(dst: Path) -> Path:
    shutil.copytree(TOY, dst, ignore=shutil.ignore_patterns(".venv", "__pycache__"))
    for p in [dst, *dst.rglob("*")]:
        p.chmod(p.stat().st_mode & ~(stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH))
    return dst


@pytest.mark.parametrize("profile", ["quick", "full"])
def test_toy_runs_headless_and_fills_every_tier(profile, tmp_path):
    cfg = validate_file(TOY / "oda.yml").config
    proj = _read_only_copy(tmp_path / "proj")
    out = tmp_path / "out"
    out.mkdir()
    cmd = (cfg["run"]["command"].replace("{out}", str(out))
           .replace("{config}", str(proj / cfg["profiles"][profile]["config"])))
    env = {**os.environ, "MPLBACKEND": "Agg", "OMP_NUM_THREADS": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    env.pop("DISPLAY", None)
    r = subprocess.run(cmd.replace("python ", f"{sys.executable} ", 1), shell=True, cwd=proj, env=env,
                       stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stdout + r.stderr

    files = sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file())
    o = cfg["outputs"]
    committed = [f for f in files if match_any(o["commit"], f)]
    excluded = [f for f in files if match_any(o["archive_exclude"], f)]
    archived = [f for f in files if f not in committed and f not in excluded]
    for pattern in o["commit"]:
        assert any(match_any([pattern], f) for f in committed), f"{pattern} matched nothing: {files}"
    assert excluded and archived, files
    sizes = {f: (out / f).stat().st_size for f in committed}
    assert sum(sizes.values()) <= o["commit_max_mb"] * 1e6
    assert max(sizes.values()) <= 5e6, "a committed toy file would trigger the 5 MB warning"
    summary = json.loads((out / "summary" / "summary.json").read_text())
    assert summary["profile"] == profile and summary["slope_na_per_decade"] > 0
