"""Unit tests for analyze's install step and run.setup.

install.py runs real uv against local path dependencies. Building them fetches their build
backend (hatchling) from PyPI once; nothing else needs the index.
Written before install.py and runner.py's --setup.
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "client" / "src" / "oda"
UV = shutil.which("uv")
pytestmark = pytest.mark.skipif(UV is None, reason="needs uv on PATH")

LIBA = {"pyproject.toml": '[project]\nname = "liba"\nversion = "0.1.0"\n'
                          '[build-system]\nrequires = ["hatchling"]\nbuild-backend = "hatchling.build"\n',
        "src/liba/__init__.py": "X = 1\n"}


def write(d: Path, files: dict):
    for k, v in files.items():
        (d / k).parent.mkdir(parents=True, exist_ok=True)
        (d / k).write_text(v)


def proj(tmp_path, deps, lock="manual", install="uv.lock"):
    write(tmp_path / "liba", LIBA)
    write(tmp_path / "libb", {**LIBA, "pyproject.toml": LIBA["pyproject.toml"].replace("liba", "libb"),
                              "src/libb/__init__.py": "X = 2\n"})
    p = tmp_path / "proj"
    srcs = "".join(f'{d} = {{ path = "../{d}" }}\n' for d in deps)
    write(p, {"pyproject.toml": f'[project]\nname = "proj"\nversion = "0"\nrequires-python = ">=3.11"\n'
                                f'dependencies = {json.dumps(deps)}\n[tool.uv]\npackage = false\n'
                                f'[tool.uv.sources]\n{srcs}'})
    plan = {"install": install, "config": {"lock": lock, "run": {"install": None, "setup": ""}}}
    (tmp_path / "plan.json").write_text(json.dumps(plan))
    return p


def relock(p: Path):
    subprocess.run([UV, "lock", "-q", "--project", str(p)], check=True)


def install(tmp_path, p, env_extra=None):
    out = tmp_path / "handoff"
    env = {**os.environ, **(env_extra or {})}
    env.pop("GITHUB_OUTPUT", None)
    r = subprocess.run([sys.executable, "-I", str(SRC / "install.py"), "--plan", str(tmp_path / "plan.json"),
                        "--project", str(p), "--venv", str(tmp_path / "venv"), "--python", sys.executable,
                        "--handoff", str(out)], capture_output=True, text=True, env=env)
    info = json.loads((out / "install.json").read_text())
    return r, info, out


def test_current_lock_installs(tmp_path):
    p = proj(tmp_path, ["liba"])
    relock(p)
    r, info, out = install(tmp_path, p)
    assert r.returncode == 0, r.stdout + r.stderr
    assert info == {"result": "ok", "lock_updated": False, "install": "uv.lock"}
    assert not (out / "lock").exists()
    assert list((tmp_path / "venv").glob("lib/python*/site-packages/liba"))


def test_stale_lock_manual_is_refused_with_a_friendly_error(tmp_path):
    p = proj(tmp_path, ["liba"])
    relock(p)
    proj(tmp_path, ["liba", "libb"])                 # pyproject gains libb; the lock does not
    before = (p / "uv.lock").read_text()
    r, info, _ = install(tmp_path, p)
    assert r.returncode == 1
    assert info["result"] == "stale_lock" and info["lock_updated"] is False
    msg = r.stdout
    assert "::error" in msg and "uv.lock" in msg and "pyproject.toml" in msg and "oda lock" in msg and "Example:" in msg
    assert (p / "uv.lock").read_text() == before
    assert not list((tmp_path / "venv").glob("lib/python*/site-packages/libb"))


def test_stale_lock_auto_relocks_keeps_and_hands_over(tmp_path):
    p = proj(tmp_path, ["liba"], lock="auto")
    relock(p)
    old = (p / "uv.lock").read_text()
    proj(tmp_path, ["liba", "libb"], lock="auto")
    r, info, out = install(tmp_path, p)
    assert r.returncode == 0, r.stdout + r.stderr
    assert info == {"result": "ok", "lock_updated": True, "install": "uv.lock"}
    new = (out / "lock" / "uv.lock").read_text()
    assert 'name = "libb"' in new and 'name = "libb"' not in old
    assert list((tmp_path / "venv").glob("lib/python*/site-packages/libb"))


def test_missing_lock_auto_makes_one(tmp_path):
    p = proj(tmp_path, ["liba"], lock="auto")
    r, info, out = install(tmp_path, p)
    assert r.returncode == 0, r.stdout + r.stderr
    assert info["lock_updated"] is True and (out / "lock" / "uv.lock").is_file()


def test_missing_lock_manual_is_refused(tmp_path):
    p = proj(tmp_path, ["liba"])
    r, info, _ = install(tmp_path, p)
    assert r.returncode == 1 and info["result"] == "lock_missing"
    assert "uv.lock" in r.stdout and "oda lock" in r.stdout


def test_no_dependency_file_installs_nothing(tmp_path):
    p = proj(tmp_path, [], install=None)
    r, info, _ = install(tmp_path, p)
    assert r.returncode == 0 and info["result"] == "ok"
    assert (tmp_path / "venv" / "bin" / "python").exists()


def test_a_failing_install_is_reported(tmp_path):
    p = proj(tmp_path, [], install="requirements.txt")
    (p / "requirements.txt").write_text("no-such-package-anywhere==1.0\n")
    r, info, _ = install(tmp_path, p)
    assert r.returncode == 1 and info["result"] == "install_failed"
    assert "::error" in r.stdout and "requirements.txt" in r.stdout


def test_private_library_redirect(tmp_path):
    """uv fetches the locked git URL from the staged bare repo (stage's half is tested on a runner)."""
    lib = tmp_path / "lib"
    write(lib, LIBA)
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(lib)]
    subprocess.run(["git", "init", "-q", str(lib)], check=True)
    subprocess.run(git + ["add", "-A"], check=True)
    subprocess.run(git + ["commit", "-qm", "x"], check=True)
    sha = subprocess.run(git + ["rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    staged = tmp_path / "libs" / "you__liba.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(lib), str(staged)], check=True)
    url = "https://github.com/you/liba"
    p = tmp_path / "proj"
    write(p, {"pyproject.toml": f'[project]\nname = "proj"\nversion = "0"\nrequires-python = ">=3.11"\n'
                                f'dependencies = ["liba"]\n[tool.uv]\npackage = false\n'
                                f'[tool.uv.sources]\nliba = {{ git = "{url}", rev = "{sha}" }}\n'})
    gc = tmp_path / "gc"
    gc.write_text(f'[url "file://{staged}"]\n\tinsteadOf = {url}\n')
    subprocess.run([UV, "lock", "-q", "--project", str(p)], check=True,
                   env={**os.environ, "GIT_CONFIG_GLOBAL": str(gc)})
    (tmp_path / "plan.json").write_text(json.dumps({"install": "uv.lock", "config": {"lock": "manual", "run": {}}}))
    (tmp_path / "libs" / "libraries.json").write_text(json.dumps([{"repo": "you/liba", "url": url, "commit": sha}]))
    r = subprocess.run([sys.executable, "-I", str(SRC / "install.py"), "--plan", str(tmp_path / "plan.json"),
                        "--project", str(p), "--venv", str(tmp_path / "venv"), "--python", sys.executable,
                        "--handoff", str(tmp_path / "handoff"), "--libs", str(tmp_path / "libs")],
                       capture_output=True, text=True, env=dict(os.environ))
    assert r.returncode == 0, r.stdout + r.stderr
    assert list((tmp_path / "venv").glob("lib/python*/site-packages/liba"))


# ---- run.setup ----

def setup_run(tmp_path, setup):
    plan = {"config": {"run": {"command": "true", "setup": setup}}, "config_path": None, "timeout_minutes": 1}
    (tmp_path / "plan.json").write_text(json.dumps(plan))
    (tmp_path / "out").mkdir(exist_ok=True)
    r = subprocess.run([sys.executable, "-I", str(SRC / "runner.py"), "--setup", "--plan", str(tmp_path / "plan.json"),
                        "--cwd", str(tmp_path), "--data", str(tmp_path), "--out", str(tmp_path / "out"),
                        "--write", str(tmp_path / "setup.json")], capture_output=True, text=True)
    return r, json.loads((tmp_path / "setup.json").read_text())


def test_setup_runs_with_the_oda_environment(tmp_path):
    r, res = setup_run(tmp_path, 'echo "$ODA_OUT|$MPLBACKEND" > "$ODA_OUT/setup.txt"')
    assert r.returncode == 0 and res["exit_code"] == 0 and not res["timed_out"]
    assert (tmp_path / "out" / "setup.txt").read_text().strip() == f"{tmp_path / 'out'}|Agg"


def test_failing_setup_is_reported(tmp_path):
    r, res = setup_run(tmp_path, "echo installing; exit 3")
    assert r.returncode == 1 and res["exit_code"] == 3
    assert "::error" in r.stdout and "run.setup" in r.stdout


def test_no_setup_is_a_no_op(tmp_path):
    r, res = setup_run(tmp_path, "")
    assert r.returncode == 0 and res == {"exit_code": 0, "timed_out": False, "command_seconds": 0.0, "skipped": True}
