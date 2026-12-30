"""Code repos that are not packages. Written before the code."""
import json
import subprocess

import pytest
from jsonschema import Draft202012Validator

from oda import install, libraries, project as proj, record, runner
from oda.validate import load_schema, validate_text
from test_client import blank_repo, fake  # noqa: F401  (fixture)
from test_run_modules import prep

SHA = "0123456789abcdef0123456789abcdef01234567"
BASE = "oda: 1\nname: t\nrun:\n  command: python {code}/scripts/fit.py --out {out}\nEXTRAdata:\n  source: none\n"


def v(extra):
    return validate_text(BASE.replace("EXTRA", extra))


# ---- the schema, and another owner's repo ----

def test_schema():
    assert v(f'  code_repos: ["you/scripts", "you/other@{SHA}"]\n').ok
    for bad in ["you/scripts@abc123", f"you/scripts@{SHA.upper()}", "https://github.com/you/scripts"]:
        r = v(f'  code_repos: ["{bad}"]\n')
        errs = [p for p in r.problems if p.severity == "error"]
        assert errs and errs[0].field.startswith("run.code_repos") and errs[0].example, bad
    many = v('  private_libraries: ["you/a", "you/b", "you/c"]\n  code_repos: ["you/d", "you/e"]\n')
    assert any(p.severity == "error" and "four" in p.message for p in many.problems)


def test_other_owner_fails_at_plan_time():
    with pytest.raises(libraries.LibraryError) as e:
        libraries.code_repos(["them/scripts"], owner="you")
    assert "you" in str(e.value) and "Example" in str(e.value)


# ---- the {code} placeholder ----

def test_code_placeholder():
    ok = v('  code_repos: ["you/scripts"]\n')
    assert not [p for p in ok.problems if "{code}" in p.message]
    w = [p for p in v("").problems if "{code}" in p.message]
    assert w and w[0].severity == "warning" and w[0].field == "run.command"


# ---- what stage fetches ----

def test_fetch_list():
    got = libraries.code_repos(["you/scripts", f"you/other@{SHA}"], owner="you")
    assert got == [
        {"repo": "you/scripts", "url": "https://github.com/you/scripts", "commit": "HEAD", "pinned": False,
         "kind": "code", "ssh_url": "git@github.com:you/scripts.git"},
        {"repo": "you/other", "url": "https://github.com/you/other", "commit": SHA, "pinned": True,
         "kind": "code", "ssh_url": "git@github.com:you/other.git"}]
    assert libraries.code_repos([], owner="you") == []


# ---- unpacked read-only and importable ----

def git(*a, cwd):
    return subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def fetched(tmp_path, name="scripts"):
    """A bare repo as stage leaves it: the commit under refs/oda/locked."""
    src = tmp_path / "src"
    src.mkdir()
    git("init", "-q", cwd=src)
    (src / "fitlib.py").write_text("ANSWER = 42\n")
    (src / "fit.py").write_text("import fitlib, os\nprint('answer', fitlib.ANSWER, os.environ['ODA_CODE'])\n")
    git("add", "-A", cwd=src)
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "x", cwd=src)
    commit = git("rev-parse", "HEAD", cwd=src)
    libs = tmp_path / "libs"
    libs.mkdir()
    bare = libs / f"you__{name}.git"
    git("init", "-q", "--bare", str(bare), cwd=tmp_path)
    git("fetch", "-q", str(src), "HEAD", cwd=bare)
    git("update-ref", "refs/oda/locked", commit, cwd=bare)
    (libs / "libraries.json").write_text(json.dumps([
        {"repo": "you/yourlib", "url": "https://github.com/you/yourlib", "commit": SHA, "ssh_url": "x"},
        {"repo": f"you/{name}", "url": f"https://github.com/you/{name}", "commit": commit, "pinned": False,
         "kind": "code", "ssh_url": "x"}]))
    return libs, commit


def test_unpacked_read_only_and_importable(tmp_path):
    libs, commit = fetched(tmp_path)
    code = tmp_path / "code"
    got = install.checkout_code(libs, code)
    assert got == ["you/scripts"]
    assert (code / "scripts" / "fit.py").is_file() and not (code / "scripts" / ".git").exists()
    assert not (code / "yourlib").exists()
    assert (code / "scripts" / "fit.py").stat().st_mode & 0o222 == 0     # read-only bits (root ignores them)
    out = tmp_path / "out"
    out.mkdir()
    r = runner.run_command("python {code}/scripts/fit.py > {out}/log.txt", cwd=tmp_path, data=tmp_path, out=out,
                           config=None, timeout_s=60, code=code)
    assert r["exit_code"] == 0
    assert (out / "log.txt").read_text().split() == ["answer", "42", str(code)]


# ---- the run record ----

def libs_list(pinned):
    return [{"repo": "you/scripts", "url": "u", "commit": SHA, "pinned": pinned, "kind": "code", "ssh_url": "x"}]


def test_record(tmp_path):
    files = {"requirements.txt": "numpy==2.3.5\n"}
    _, r = prep(tmp_path / "a", files=files, plan_over={"install": "requirements.txt"}, libraries=libs_list(False))
    rec = record.finish(r, archive=None, release=None, record_seconds=1.0)
    assert rec["code_repos"] == [{"repo": "you/scripts", "commit": SHA, "pinned": False}]
    assert rec["private_libraries"] == []
    assert rec["reproducibility"]["label"] == "recorded" and "you/scripts" in rec["reproducibility"]["reason"]
    assert not [e.message for e in Draft202012Validator(load_schema("run_record")).iter_errors(rec)]
    _, r2 = prep(tmp_path / "b", files=files, plan_over={"install": "requirements.txt"}, libraries=libs_list(True))
    rec2 = record.finish(r2, archive=None, release=None, record_seconds=1.0)
    assert rec2["reproducibility"]["label"] == "locked" and rec2["code_repos"][0]["pinned"] is True


# ---- oda code add ----

def test_code_add(tmp_path, fake, capsys):  # noqa: F811
    fake.set(secrets=["DATA_SA_KEY"])
    r = proj.library_add("you/scripts", cwd=blank_repo(tmp_path), code=True)
    assert r["slot"] == "LIB_KEY_1"
    add = [c for c in fake.calls() if c["argv"][:3] == ["repo", "deploy-key", "add"]]
    assert add and "--allow-write" not in add[0]["argv"]
    out = capsys.readouterr().out
    assert "code_repos" in out and "uv add" not in out


def test_a_repo_that_cannot_be_unpacked_is_named_in_the_record(tmp_path):
    _, r = prep(tmp_path, install_info={"result": "code_failed", "lock_updated": False})
    w = [x for x in r.record["warnings"] if x["code"] == "install_failed"]
    assert w and "run.code_repos" in w[0]["message"]


def test_the_cli_command(tmp_path, fake, monkeypatch):  # noqa: F811
    from oda import cli
    fake.set(secrets=[])
    monkeypatch.chdir(blank_repo(tmp_path))
    assert cli.main(["code", "add", "you/scripts"]) == 0
    assert any(c["argv"][:3] == ["repo", "deploy-key", "add"] for c in fake.calls())
