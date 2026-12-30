"""The client's unit checks.

A fake `gh` records every argument list and everything it is sent on standard input, and a
fake ssh-keygen writes a key pair, so the checks run on any OS with no GitHub access. git and
uv are real.
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from oda import project, remote, tools, vendor
from oda.validate import validate_file

ROOT = Path(__file__).resolve().parents[1]
FAKE_GH = r'''
import json, os, sys
cfg = json.load(open(os.environ["FAKE_CFG"]))
argv = sys.argv[1:]
stdin = "" if sys.stdin is None or sys.stdin.isatty() else sys.stdin.read()
entry = {"argv": argv, "stdin": stdin}
if argv[:3] == ["repo", "deploy-key", "add"]:
    entry["pub"] = open(argv[3]).read()
with open(os.environ["FAKE_LOG"], "a") as f:
    f.write(json.dumps(entry) + "\n")
state_p = os.environ["FAKE_LOG"] + ".state"
state = json.load(open(state_p)) if os.path.exists(state_p) else {"runs": []}
def out(x, code=0):
    sys.stdout.write(x if isinstance(x, str) else json.dumps(x)); sys.exit(code)
a = " ".join(argv)
if argv[:2] == ["api", "user"]:
    out({"login": "you", "id": 4242})
if argv[:2] == ["auth", "status"]:
    out("", 0 if cfg.get("logged_in", True) else 1)
if argv[:2] == ["repo", "view"]:
    name = argv[2] if len(argv) > 2 and not argv[2].startswith("-") else cfg.get("repo", "you/proj")
    if name in cfg.get("missing_repos", []):
        sys.stderr.write("GraphQL: Could not resolve to a Repository"); sys.exit(1)
    out({"nameWithOwner": name})
if argv[:2] == ["secret", "list"]:
    out([{"name": n} for n in cfg.get("secrets", [])])
if argv[:2] == ["secret", "set"]:
    out("")
if argv[:3] == ["repo", "deploy-key", "add"]:
    out("", 1 if cfg.get("deploy_key_fails") else 0)
if argv[:2] == ["workflow", "run"]:
    state["fails"] = state.get("fails", 0) + 1
    if state["fails"] <= cfg.get("workflow_run_fails", 0):
        json.dump(state, open(state_p, "w"))
        sys.stderr.write(cfg.get("workflow_run_error", "could not find any workflows named oda-run.yml")); sys.exit(1)
    state["runs"].append({"databaseId": 1000 + len(state["runs"]), "status": "queued", "conclusion": None,
                          "createdAt": "2026-11-26T01:00:00Z", "url": "https://github.com/you/proj/actions/runs/x",
                          "displayTitle": "ODA", "event": "workflow_dispatch", "headBranch": "main",
                          "workflowName": "ODA"})
    json.dump(state, open(state_p, "w")); out("")
if argv[:2] == ["run", "list"]:
    state["list_fails"] = state.get("list_fails", 0) + 1
    if state["list_fails"] <= cfg.get("run_list_fails", 0):
        json.dump(state, open(state_p, "w"))
        sys.stderr.write(cfg.get("run_list_error", "HTTP 404: workflow oda-run.yml not found on the default branch")); sys.exit(1)
    out(cfg.get("old_runs", []) + state["runs"])
if argv[:2] == ["run", "view"]:
    out({"status": "completed", "conclusion": cfg.get("conclusion", "success"), "url": "https://x/1",
         "headBranch": "main", "jobs": [{"name": "run / stage / stage", "conclusion": "success"}]})
if argv[0] == "api" and "/git/trees/" in argv[1]:
    out({"tree": [{"path": p} for p in cfg.get("tree", [])]})
if argv[0] == "api" and "/contents/" in argv[1]:
    out(cfg.get("record", {}))
if argv[:2] == ["release", "download"]:
    files = cfg.get("release_files")
    if files is None:
        sys.stderr.write("release not found"); sys.exit(1)
    import zipfile
    d = argv[argv.index("-D") + 1]; os.makedirs(d, exist_ok=True)
    with zipfile.ZipFile(os.path.join(d, "oda-archive-x.zip"), "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    out("")
if argv[:2] == ["run", "download"]:
    d = argv[argv.index("-D") + 1]; os.makedirs(d, exist_ok=True); open(os.path.join(d, "log.txt"), "w").write("x")
    out("")
sys.stderr.write("fake gh: unexpected " + a); sys.exit(2)
'''
FAKE_KEYGEN = r'''
import sys
f = sys.argv[sys.argv.index("-f") + 1]
open(f, "w").write("-----BEGIN OPENSSH PRIVATE KEY-----\nFAKEPRIVATEKEYBODYabcdefghijklmnop0123456789\n-----END OPENSSH PRIVATE KEY-----\n")
open(f + ".pub", "w").write("ssh-ed25519 AAAAFAKEPUBLIC oda\n")
'''
SA_KEY = {"type": "service_account", "project_id": "p", "private_key_id": "abc123def456",
          "private_key": "-----BEGIN PRIVATE KEY-----\nMIIEvQIBADANBgkqhkiG9w0BAQEFAASC\nSECRETBODYLINE2xyz\n-----END PRIVATE KEY-----\n",
          "client_email": "oda@p.iam.gserviceaccount.com"}
FOLDER = "1AbCdEfGhIjKlMnOpQrStUvWxYz_folder"


def launcher(d: Path, name: str, script: str) -> str:
    py = d / f"{name}.py"
    py.write_text(script)
    if os.name == "nt":
        exe = d / f"{name}.cmd"
        exe.write_text(f'@"{sys.executable}" "{py}" %*\n')
    else:
        exe = d / name
        exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{py}" "$@"\n')
        exe.chmod(0o755)
    return str(exe)


@pytest.fixture
def fake(tmp_path, monkeypatch):
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    cfg = {}
    cfg_p, log = tmp_path / "gh.json", tmp_path / "gh.log"

    class Fake:
        def set(self, **kw):
            cfg.update(kw)
            cfg_p.write_text(json.dumps(cfg))

        def calls(self):
            return [json.loads(l) for l in log.read_text().splitlines()] if log.exists() else []

    f = Fake()
    f.set()
    monkeypatch.setenv("ODA_GH", launcher(bin_, "gh", FAKE_GH))
    monkeypatch.setenv("ODA_SSH_KEYGEN", launcher(bin_, "ssh-keygen", FAKE_KEYGEN))
    monkeypatch.setenv("FAKE_CFG", str(cfg_p))
    monkeypatch.setenv("FAKE_LOG", str(log))
    for k, v in {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                 "GIT_COMMITTER_EMAIL": "t@t"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("ODA_FOLDER_ID", raising=False)
    return f


def blank_repo(tmp_path) -> Path:
    r = tmp_path / "proj"
    r.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(r)], check=True)
    return r


def key_file(tmp_path) -> Path:
    k = tmp_path / "downloads" / "my-key.json"
    k.parent.mkdir()
    k.write_text(json.dumps(SA_KEY, indent=2))
    return k


def leftovers(*dirs) -> str:
    text = []
    for d in dirs:
        for p in Path(d).rglob("*"):
            if p.is_file() and ".git" not in p.parts and p.name not in ("gh.log", "gh.json", "my-key.json"):
                try:
                    text.append(p.read_text(errors="ignore"))
                except OSError:
                    pass
    return "\n".join(text)


# ---- no secret on a command line ----

def test_init_secrets_only_on_stdin(tmp_path, fake, capsys):
    repo = blank_repo(tmp_path)
    done = project.init(key=key_file(tmp_path), folder=FOLDER, ask=False, push=False, cwd=repo)
    assert done["secrets"] == ["DATA_SA_KEY", "DATA_FOLDER_ID"]
    calls = fake.calls()
    secrets = [SA_KEY["private_key"], "SECRETBODYLINE2xyz", SA_KEY["private_key_id"], FOLDER]
    for c in calls:
        for s in secrets:
            assert all(s not in a for a in c["argv"]), (s, c["argv"])
    sets = {c["argv"][2]: c["stdin"] for c in calls if c["argv"][:2] == ["secret", "set"]}
    assert set(sets) == {"DATA_SA_KEY", "DATA_FOLDER_ID"}
    assert "\n" not in sets["DATA_SA_KEY"].strip() and json.loads(sets["DATA_SA_KEY"]) == SA_KEY
    assert sets["DATA_FOLDER_ID"] == FOLDER
    printed = capsys.readouterr()
    for s in secrets:
        assert s not in printed.out + printed.err
        assert s not in leftovers(repo)


def test_folder_from_a_link():
    assert project.folder_id(f"https://drive.google.com/drive/folders/{FOLDER}?usp=sharing") == FOLDER


def test_a_key_file_that_is_not_a_service_account_is_refused(tmp_path):
    p = tmp_path / "k.json"
    p.write_text('{"installed": {"client_id": "x"}}')
    with pytest.raises(tools.ToolError) as e:
        project.read_key(p)
    assert "service-account" in str(e.value) and "Example:" in str(e.value)


def test_library_add_key_only_on_stdin(tmp_path, fake, capsys):
    fake.set(secrets=["DATA_SA_KEY"])
    project.library_add("you/yourlib", cwd=blank_repo(tmp_path))
    for c in fake.calls():
        assert all("FAKEPRIVATEKEYBODY" not in a for a in c["argv"])
    sets = [c for c in fake.calls() if c["argv"][:2] == ["secret", "set"]]
    assert len(sets) == 1 and "FAKEPRIVATEKEYBODY" in sets[0]["stdin"]
    assert "FAKEPRIVATEKEYBODY" not in capsys.readouterr().out


# ---- init in a blank repo, and the copies ----

def test_init_writes_odas_files_and_a_starter(tmp_path, fake):
    repo = blank_repo(tmp_path)
    done = project.init(ask=False, push=False, cwd=repo)
    for wf in vendor.WORKFLOWS.values():
        text = (repo / ".github/workflows" / wf).read_text()
        assert text.startswith("# Generated by oda ") and "Do not edit" in text.splitlines()[1]
    for f in ["src/oda/record.py", "src/oda/schema/oda.v1.json", "src/oda/schema/run_record.v1.json",
              "requirements-oda.txt", "VERSION"]:
        assert (repo / ".oda" / f).is_file(), f
    assert validate_file(repo / "oda.yml").ok
    for f in ["pyproject.toml", "uv.lock", "run.py", "configs/quick.yml", ".github/dependabot.yml"]:
        assert (repo / f).is_file(), f
    assert 'package-ecosystem: "uv"' in (repo / ".github/dependabot.yml").read_text()
    r = subprocess.run([tools.find_uv(), "lock", "--check", "--project", str(repo)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert subprocess.run(["git", "-C", str(repo), "status", "--porcelain"], capture_output=True, text=True).stdout == ""
    assert not any(c["argv"][:2] == ["secret", "set"] for c in fake.calls())


def test_init_with_a_folder_makes_the_starter_read_drive(tmp_path, fake):
    repo = blank_repo(tmp_path)
    project.init(folder=FOLDER, ask=False, push=False, cwd=repo)
    r = validate_file(repo / "oda.yml")
    assert r.ok and r.config["data"]["source"] == "drive"


def test_second_init_keeps_the_users_files(tmp_path, fake):
    repo = blank_repo(tmp_path)
    project.init(ask=False, push=False, cwd=repo)
    mine = (repo / "oda.yml").read_text().replace("name: oda-toy", "name: my-analysis")
    (repo / "oda.yml").write_text(mine)
    (repo / "run.py").write_text("print('mine')\n")
    (repo / ".oda/src/oda/record.py").write_text("tampered\n")
    done = project.init(ask=False, push=False, cwd=repo)
    assert done["starter"] == []
    assert (repo / "oda.yml").read_text() == mine and (repo / "run.py").read_text() == "print('mine')\n"
    assert (repo / ".oda/src/oda/record.py").read_bytes() == (ROOT / "client/src/oda/record.py").read_bytes()


@pytest.mark.skipif(shutil.which("actionlint") is None and not (ROOT / ".venv/bin/actionlint").exists(),
                    reason="needs actionlint")
def test_generated_workflows_pass_actionlint(tmp_path, fake):
    repo = blank_repo(tmp_path)
    vendor.write(repo)
    lint = shutil.which("actionlint") or str(ROOT / ".venv/bin/actionlint")
    r = subprocess.run([lint, "-shellcheck="], cwd=repo, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_copies_equal_their_sources(tmp_path):
    repo = tmp_path / "r"
    vendor.write(repo)
    for src, dst in vendor.WORKFLOWS.items():
        got = (repo / ".github/workflows" / dst).read_text().splitlines(keepends=True)
        assert got[0].startswith("# Generated by oda") and got[1].startswith("# Do not edit")
        n = len(vendor.header("x").splitlines())
        want = (ROOT / ".github/workflows" / src).read_text()
        for s, d in vendor.WORKFLOWS.items():
            want = want.replace(f"./.github/workflows/{s}", f"./.github/workflows/{d}")
        assert "".join(got[n:]) == want
        assert "./.github/workflows/stage.yml" not in "".join(got)
    for p in (ROOT / "client/src/oda").glob("*.py"):
        assert (repo / ".oda/src/oda" / p.name).read_bytes() == p.read_bytes(), p.name
    for p in (ROOT / "schema").glob("*.v1.json"):
        assert (repo / ".oda/src/oda/schema" / p.name).read_bytes() == p.read_bytes()


def test_header_names_the_source_commit(tmp_path):
    repo = tmp_path / "r"
    vendor.write(repo)
    sha = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    assert sha in (repo / ".github/workflows/oda-run.yml").read_text().splitlines()[0]
    assert (repo / ".oda/VERSION").read_text().split()[1] == sha


# ---- library add ----

def test_library_add_read_only_first_free_slot_and_cleans_up(tmp_path, fake, monkeypatch):
    made = []
    real = project.tempfile.mkdtemp
    monkeypatch.setattr(project.tempfile, "mkdtemp", lambda **kw: made.append(real(**kw)) or made[-1])
    fake.set(secrets=["DATA_SA_KEY", "LIB_KEY_1"])
    r = project.library_add("you/yourlib", cwd=blank_repo(tmp_path))
    assert r["slot"] == "LIB_KEY_2"
    add = [c for c in fake.calls() if c["argv"][:3] == ["repo", "deploy-key", "add"]]
    assert len(add) == 1 and "--allow-write" not in add[0]["argv"] and "you/yourlib" in add[0]["argv"]
    assert add[0]["pub"].startswith("ssh-ed25519 ")
    assert [c["argv"][2] for c in fake.calls() if c["argv"][:2] == ["secret", "set"]] == ["LIB_KEY_2"]
    assert made and not any(Path(m).exists() for m in made)


def test_temp_folder_removed_when_a_step_fails(tmp_path, fake, monkeypatch):
    made = []
    real = project.tempfile.mkdtemp
    monkeypatch.setattr(project.tempfile, "mkdtemp", lambda **kw: made.append(real(**kw)) or made[-1])
    fake.set(deploy_key_fails=True)
    with pytest.raises(tools.ToolError):
        project.library_add("you/yourlib", cwd=blank_repo(tmp_path))
    assert made and not any(Path(m).exists() for m in made)
    assert not any(c["argv"][:2] == ["secret", "set"] for c in fake.calls())


def test_refuses_another_owner(tmp_path, fake):
    with pytest.raises(tools.ToolError) as e:
        project.library_add("someone/theirlib", cwd=blank_repo(tmp_path))
    assert "same account" in str(e.value) and "Example:" in str(e.value)
    assert not any(c["argv"][:3] == ["repo", "deploy-key", "add"] for c in fake.calls())


def test_refuses_a_fifth_library(tmp_path, fake):
    fake.set(secrets=project.SLOTS)
    with pytest.raises(tools.ToolError) as e:
        project.library_add("you/yourlib", cwd=blank_repo(tmp_path))
    assert "LIB_KEY_1" in str(e.value) and "LIB_KEY_4" in str(e.value) and "Example:" in str(e.value)


# ---- run, status, wait, fetch ----

def test_run_dispatches_and_finds_the_new_run(fake):
    fake.set(old_runs=[{"databaseId": 7, "status": "completed", "conclusion": "success", "createdAt": "x",
                        "url": "u", "displayTitle": "t", "event": "workflow_dispatch", "headBranch": "main"}])
    r = remote.dispatch("you/proj", profile="full", keep=True, dry_run=False, poll_s=0)
    assert r["id"] == 1000
    wr = [c["argv"] for c in fake.calls() if c["argv"][:2] == ["workflow", "run"]][0]
    assert wr[2] == "oda-run.yml"
    assert {"profile=full", "keep=true", "dev=false", "dry_run=false"} <= set(wr)


RECORD = {"status": "success", "exit_code": 0, "reproducibility": {"label": "locked", "reason": "every package...", "lockfile": "uv.lock"},
          "outputs": {"committed": [{"path": "a.csv"}], "archive": {"name": "oda-archive-5", "expires_at": "2027-02-24T00:00:00Z"}},
          "warnings": []}


@pytest.mark.parametrize("conclusion,code", [("success", 0), ("failure", 1), ("cancelled", 1)])
def test_wait_exit_code_and_record(fake, capsys, conclusion, code):
    fake.set(conclusion=conclusion, tree=["results/quick/2026-11-26_5/run_record.json"], record=RECORD)
    assert remote.wait("you/proj", 5, interval=0) == code
    out = capsys.readouterr().out
    assert "status: success" in out and "reproducibility: locked" in out


def test_fetch_into_a_short_folder(fake, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    out = remote.fetch("you/proj", 5)
    assert out == Path("oda-runs") / "5" and (tmp_path / "oda-runs/5/log.txt").is_file()
    dl = [c["argv"] for c in fake.calls() if c["argv"][:2] == ["run", "download"]][0]
    assert "oda-archive-5" in dl


# ---- gh missing or logged out ----

def test_logged_out_names_gh_auth_login(tmp_path, fake):
    fake.set(logged_in=False)
    for call in (lambda: project.init(ask=False, push=False, cwd=blank_repo(tmp_path)),
                 lambda: project.library_add("you/yourlib", cwd=tmp_path)):
        with pytest.raises(tools.ToolError) as e:
            call()
        assert "gh auth login" in str(e.value) and "never asks for a token" in str(e.value)


def test_gh_missing(monkeypatch, tmp_path):
    monkeypatch.delenv("ODA_GH", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(tools, "WINDOWS_GH", [])
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    with pytest.raises(tools.ToolError) as e:
        tools.find_gh()
    assert "cli.github.com" in str(e.value) and "gh auth login" in str(e.value) and r"GitHub CLI\gh.exe" in str(e.value)


def test_nothing_asks_for_a_token():
    src = "\n".join(p.read_text() for p in (ROOT / "client/src/oda").glob("*.py"))
    prompts = [l for l in src.splitlines() if "getpass(" in l or "input(" in l]
    assert prompts and all("token" not in l.lower() for l in prompts)


def test_run_waits_for_github_to_register_a_new_workflow(fake):
    """Found preparing a Windows dry run: on a repo whose first push brought the workflow, GitHub can take a
    few seconds before the workflow can be dispatched."""
    fake.set(workflow_run_fails=2)
    r = remote.dispatch("you/proj", dry_run=True, poll_s=0)
    assert r["id"] == 1000
    assert len([c for c in fake.calls() if c["argv"][:2] == ["workflow", "run"]]) == 3


def test_run_gives_up_with_a_clear_message(fake):
    fake.set(workflow_run_fails=99)
    with pytest.raises(tools.ToolError) as e:
        remote.dispatch("you/proj", dry_run=True, poll_s=0)
    assert "oda-run.yml" in str(e.value) and "Example:" in str(e.value)


# ---- found in a dry run on Windows (Git Bash), 2026-11-26 ----

def test_a_bad_key_path_writes_nothing(tmp_path, fake):
    """init stopped at the key after writing 27 files and the starter, uncommitted."""
    repo = blank_repo(tmp_path)
    with pytest.raises(tools.ToolError):
        project.init(key=tmp_path / "nope.json", folder=FOLDER, ask=False, push=False, cwd=repo)
    assert [p.name for p in repo.iterdir()] == [".git"]
    assert not any(c["argv"][:2] == ["secret", "set"] for c in fake.calls())


def test_git_bash_mangled_path_says_to_quote_it(tmp_path):
    with pytest.raises(tools.ToolError) as e:
        project.read_key(r"C:UsersyouDownloadsmy-project-123456-0123456789ab.json")
    msg = str(e.value)
    assert "quotes" in msg and "forward slashes" in msg and "C:/Users/" in msg


def test_rerun_after_a_partial_init_commits_the_starter(tmp_path, fake):
    """A starter left uncommitted by an earlier, failed init is still the starter."""
    repo = blank_repo(tmp_path)
    vendor.write(repo)
    vendor.write_starter(repo, drive=True)
    project.init(folder=FOLDER, ask=False, push=False, cwd=repo)
    tracked = subprocess.run(["git", "-C", str(repo), "ls-files"], capture_output=True, text=True).stdout.split()
    for f in vendor.STARTER + [".github/dependabot.yml"]:
        assert f in tracked, f
    assert subprocess.run(["git", "-C", str(repo), "status", "--porcelain"], capture_output=True, text=True).stdout == ""


def test_rerun_does_not_commit_the_users_own_edits(tmp_path, fake):
    repo = blank_repo(tmp_path)
    project.init(ask=False, push=False, cwd=repo)
    (repo / "run.py").write_text("print('work in progress')\n")
    project.init(ask=False, push=False, cwd=repo)
    st = subprocess.run(["git", "-C", str(repo), "status", "--porcelain"], capture_output=True, text=True).stdout
    assert "run.py" in st


@pytest.mark.parametrize("drive", [False, True])
def test_the_starter_raises_no_warnings(tmp_path, drive):
    vendor.write_starter(tmp_path, drive=drive)
    r = validate_file(tmp_path / "oda.yml")
    assert r.ok and not r.problems, [p.message for p in r.problems]


def test_listing_runs_before_github_has_the_workflow(fake):
    """Windows: right after init's push, listing runs gave HTTP 404 'workflow oda-run.yml
    not found on the default branch', before the dispatch was ever tried."""
    fake.set(run_list_fails=1, workflow_run_fails=2,
             workflow_run_error="HTTP 404: workflow oda-run.yml not found on the default branch")
    r = remote.dispatch("you/proj", dry_run=True, poll_s=0)
    assert r["id"] == 1000


def test_status_before_any_run_is_not_an_error(fake, capsys):
    fake.set(run_list_fails=1)
    assert remote.status("you/proj") == 0
    assert "No ODA runs" in capsys.readouterr().out


# ---- found in a dry run on Linux (WSL), 2026-11-26 ----

def no_git_identity(monkeypatch, tmp_path):
    for k in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL", "EMAIL"):
        monkeypatch.delenv(k, raising=False)
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(home / "gitconfig"))


def test_no_git_identity_commits_as_the_github_account(tmp_path, fake, monkeypatch, capsys):
    """A fresh Linux machine has no git name or email; init stopped at the commit, after
    storing the secrets."""
    no_git_identity(monkeypatch, tmp_path)
    repo = blank_repo(tmp_path)
    project.init(key=key_file(tmp_path), folder=FOLDER, ask=False, push=False, cwd=repo)
    author = subprocess.run(["git", "-C", str(repo), "log", "-1", "--format=%an <%ae>"],
                            capture_output=True, text=True).stdout.strip()
    assert author == "you <4242+you@users.noreply.github.com>"
    assert "4242+you@users.noreply.github.com" in capsys.readouterr().out
    # Nothing was configured: the identity was for this one commit.
    assert subprocess.run(["git", "-C", str(repo), "config", "user.email"], capture_output=True).returncode != 0


def test_a_users_own_git_identity_is_used(tmp_path, fake):
    repo = blank_repo(tmp_path)
    project.init(ask=False, push=False, cwd=repo)
    author = subprocess.run(["git", "-C", str(repo), "log", "-1", "--format=%ae"], capture_output=True, text=True).stdout
    assert author.strip() == "t@t"


def test_wait_before_anything_was_pushed(fake, capsys):
    fake.set(run_list_fails=9, run_list_error="HTTP 404: Not Found (https://api.github.com/repos/you/proj/actions/workflows/oda-run.yml)")
    assert remote.status("you/proj") == 0
    assert "No ODA runs" in capsys.readouterr().out


def test_rerun_after_a_failed_commit_reports_the_starter(tmp_path, fake):
    """A first init staged everything, then failed to commit; the rerun committed the
    starter (it was still staged) but did not recognise it as the starter."""
    repo = blank_repo(tmp_path)
    vendor.write(repo)
    vendor.write_starter(repo, drive=True)
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    done = project.init(folder=FOLDER, ask=False, push=False, cwd=repo)
    assert "oda.yml" in done["starter"] and "run.py" in done["starter"]
    msg = subprocess.run(["git", "-C", str(repo), "log", "-1", "--format=%s"], capture_output=True, text=True).stdout
    assert "starter project" in msg


def test_init_schedule(tmp_path, fake):
    """oda init writes oda.yml's schedule into the generated oda-run.yml."""
    repo = blank_repo(tmp_path)
    project.init(ask=False, push=False, cwd=repo)
    text = (repo / "oda.yml").read_text().replace("data:\n", "schedule: weekly\n\ndata:\n", 1)
    (repo / "oda.yml").write_text(text)
    project.init(ask=False, push=False, cwd=repo)
    assert '    - cron: "17 6 * * 1"' in (repo / ".github/workflows/oda-run.yml").read_text()


# ---- stage accepts DATA_FOLDER_ID as a link or an ID ----

@pytest.mark.parametrize("value", [FOLDER, f"https://drive.google.com/drive/folders/{FOLDER}?usp=sharing",
                                   f"  https://drive.google.com/drive/u/0/folders/{FOLDER}\n"])
def test_stage_folder_id_from_link_or_id(value, monkeypatch, tmp_path, capsys):
    from oda import cli
    monkeypatch.setenv("ODA_FOLDER_RAW", value)
    assert cli.main(["folder-id", "--write", str(tmp_path / "id")]) == 0
    assert (tmp_path / "id").read_text() == FOLDER
    assert FOLDER not in capsys.readouterr().out          # never printed


def test_stage_folder_id_refuses_junk_naming_the_secret(monkeypatch, tmp_path, capsys):
    from oda import cli
    monkeypatch.setenv("ODA_FOLDER_RAW", "my data folder")
    assert cli.main(["folder-id", "--write", str(tmp_path / "id")]) == 1
    out = capsys.readouterr().out
    assert out.startswith("::error") and "DATA_FOLDER_ID" in out and "Example:" in out and "my data folder" not in out
    assert not (tmp_path / "id").exists()


# ---- ODA sets up only in a new repo. Written before the fix. ----

def commit_files(repo, files: dict):
    for rel, text in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "theirs"], check=True)


def test_init_refuses_a_repo_that_already_has_code(tmp_path, fake):
    repo = blank_repo(tmp_path)
    commit_files(repo, {"README.md": "# mine\n", "pyproject.toml": "[project]\nname = 'mine'\n",
                        "run.py": "print('mine')\n", "src/mine/__init__.py": ""})
    before = subprocess.run(["git", "-C", str(repo), "ls-files"], capture_output=True, text=True).stdout
    with pytest.raises(tools.ToolError) as e:
        project.init(key=key_file(tmp_path), folder=FOLDER, ask=False, push=False, cwd=repo)
    msg = str(e.value)
    assert "pyproject.toml" in msg and "run.py" in msg
    assert "new" in msg and "empty" in msg
    assert "oda library add" in msg
    assert subprocess.run(["git", "-C", str(repo), "ls-files"], capture_output=True, text=True).stdout == before
    assert subprocess.run(["git", "-C", str(repo), "status", "--porcelain"], capture_output=True, text=True).stdout == ""
    assert not (repo / ".oda").exists() and not (repo / ".github").exists() and not (repo / "oda.yml").exists()
    assert not any(c["argv"][:2] == ["secret", "set"] for c in fake.calls())


def test_untracked_code_counts_too(tmp_path, fake):
    repo = blank_repo(tmp_path)
    (repo / "analysis.py").write_text("print('mine')\n")
    with pytest.raises(tools.ToolError) as e:
        project.init(ask=False, push=False, cwd=repo)
    assert "analysis.py" in str(e.value)
    assert not (repo / "oda.yml").exists()


def test_a_new_repo_with_githubs_starter_files_is_fine(tmp_path, fake):
    repo = blank_repo(tmp_path)
    commit_files(repo, {"README.md": "# new\n", "LICENSE": "Some licence\n", ".gitignore": "*.pyc\n"})
    done = project.init(ask=False, push=False, cwd=repo)
    assert "oda.yml" in done["starter"] and validate_file(repo / "oda.yml").ok


def test_a_repo_made_from_the_template_is_fine(tmp_path, fake):
    repo = blank_repo(tmp_path)
    vendor.write_template(repo)
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "from the template"], check=True)
    done = project.init(ask=False, push=False, cwd=repo)
    assert done["starter"] == []


# ---- setup takes several folders. Written before the code. ----

FOLDER2 = "1ZyXwVuTsRqPoNmLkJiHgFeDcBa_second"


def test_init_stores_several_folders_on_stdin(tmp_path, fake, capsys):
    repo = blank_repo(tmp_path)
    done = project.init(key=key_file(tmp_path), folder=[FOLDER, f"https://drive.google.com/drive/folders/{FOLDER2}"],
                        ask=False, push=False, cwd=repo)
    assert done["secrets"] == ["DATA_SA_KEY", "DATA_FOLDER_ID", "DATA_FOLDER_ID_2"]
    calls = fake.calls()
    for c in calls:
        assert all(FOLDER not in a and FOLDER2 not in a for a in c["argv"]), c["argv"]
    sets = {c["argv"][2]: c["stdin"] for c in calls if c["argv"][:2] == ["secret", "set"]}
    assert sets["DATA_FOLDER_ID"] == FOLDER and sets["DATA_FOLDER_ID_2"] == FOLDER2
    printed = capsys.readouterr()
    assert FOLDER not in printed.out + printed.err and FOLDER2 not in printed.out + printed.err
    assert validate_file(repo / "oda.yml").config["data"]["source"] == "drive"


def test_prompt_asks_again_until_enter(monkeypatch):
    answers = iter([FOLDER, f"https://drive.google.com/drive/folders/{FOLDER2}", ""])
    monkeypatch.setattr(project.getpass, "getpass", lambda prompt="": next(answers))
    monkeypatch.setattr(project, "cannot_hide_input", lambda: False)
    assert project.ask_folders() == [FOLDER, FOLDER2]


def test_env_may_hold_several(monkeypatch):
    monkeypatch.setenv("ODA_FOLDER_ID", f"{FOLDER} https://drive.google.com/drive/folders/{FOLDER2}")
    assert project.ask_folders() == [FOLDER, FOLDER2]


def test_more_than_eight_is_refused(tmp_path, fake):
    many = [f"1{c * 20}" for c in "abcdefghi"]
    with pytest.raises(tools.ToolError) as e:
        project.init(folder=many, ask=False, push=False, cwd=blank_repo(tmp_path))
    assert "eight" in str(e.value) or "8" in str(e.value)


# ---- paste the key at a hidden prompt. Written before the code. ----

def test_pasted_key_is_stored_on_stdin(tmp_path, fake, capsys, monkeypatch):
    lines = iter(json.dumps(SA_KEY, indent=2).splitlines())
    monkeypatch.setattr(project.getpass, "getpass", lambda prompt="": next(lines))
    monkeypatch.setattr(project, "cannot_hide_input", lambda: False)
    repo = blank_repo(tmp_path)
    done = project.init(paste_key=True, folder=FOLDER, ask=False, push=False, cwd=repo)
    assert done["secrets"][0] == "DATA_SA_KEY"
    sets = {c["argv"][2]: c["stdin"] for c in fake.calls() if c["argv"][:2] == ["secret", "set"]}
    assert json.loads(sets["DATA_SA_KEY"]) == SA_KEY
    for c in fake.calls():
        assert all(SA_KEY["private_key"] not in a for a in c["argv"])
    printed = capsys.readouterr()
    assert SA_KEY["private_key"] not in printed.out + printed.err and SA_KEY["private_key_id"] not in printed.out
    assert SA_KEY["private_key"] not in leftovers(repo)


def test_a_bad_paste_is_refused_without_echo(monkeypatch, capsys):
    lines = iter(['{"installed": {"client_id": "SECRETISH123"}}'])
    monkeypatch.setattr(project.getpass, "getpass", lambda prompt="": next(lines))
    monkeypatch.setattr(project, "cannot_hide_input", lambda: False)
    with pytest.raises(tools.ToolError) as e:
        project.ask_key()
    assert "service-account" in str(e.value) and "Example" in str(e.value)
    assert "SECRETISH123" not in str(e.value) + capsys.readouterr().out


def test_refuses_where_input_would_show(monkeypatch):
    monkeypatch.setattr(project, "cannot_hide_input", lambda: True)
    with pytest.raises(tools.ToolError) as e:
        project.ask_key()
    assert "PowerShell" in str(e.value) and "--key" in str(e.value)


# ---- 1.0.1 ----

def test_status_lists_every_oda_run_not_only_the_run_button(fake, capsys):
    """Runs of saved analyses and schedules are ODA runs too; other workflows are not."""
    runs = [{"databaseId": i, "status": "completed", "conclusion": "success", "createdAt": "2026-12-30T01:00:00Z",
             "url": "u", "displayTitle": t, "event": "push", "headBranch": "main", "workflowName": w}
            for i, (w, t) in enumerate([("ODA analyses", "add analysis"), ("Schedule: monthly", "monthly"),
                                        ("ci", "tests"), ("ODA", "button")], 1)]
    fake.set(old_runs=runs)
    assert remote.status("you/proj") == 0
    out = capsys.readouterr().out
    assert "add analysis" in out and "monthly" in out and "button" in out
    assert "tests" not in out


def test_schedule_write_alone_writes_into_the_repo(tmp_path, monkeypatch):
    repo = blank_repo(tmp_path)
    monkeypatch.chdir(repo / "sub" if (repo / "sub").is_dir() else repo)
    from oda import cli
    assert cli.main(["schedule", "--name", "monthly", "--cron", "17 6 1 * *", "--profile", "quick", "--write"]) == 0
    assert (repo / ".github/workflows/schedule-monthly.yml").is_file()


def test_install_hint_names_the_pypi_package():
    from oda import tools
    src = Path(tools.__file__).read_text(encoding="utf-8")
    assert "pip install --upgrade oda," not in src and "odaflow" in src
