"""Landing a chat-saved analysis on the default branch (oda.land).

A Claude Code on the web session pushes to its own branch, so its analysis runs and records there.
ODA copies that analysis's files and this run's results onto the default branch, so later chats,
schedules and collaborators find them with no merge by the person.
"""
import subprocess
from pathlib import Path

import yaml

from oda import land

ROOT = Path(__file__).resolve().parent.parent
BOT = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]


def git(cwd, *args, check=True):
    return subprocess.run(["git", *BOT, *args], cwd=cwd, capture_output=True, text=True, check=check)


def put(repo, rel, text):
    p = Path(repo) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


def setup(tmp_path):
    """A bare remote with main (an earlier run of analyses/a) and a session branch that changed
    run.py, added a config, and holds this run's results (run 77) and another run's (run 66)."""
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    work = tmp_path / "work"
    git(tmp_path, "clone", "-q", str(remote), str(work))
    put(work, "oda.yml", "oda: 1\n")
    put(work, "analyses/a/run.py", "old\n")
    put(work, "analyses/a/results/2026-12-01_11/run_record.json", "{}\n")
    git(work, "add", "-A"); git(work, "commit", "-qm", "main"); git(work, "push", "-q", "origin", "HEAD:main")
    git(work, "checkout", "-qb", "claude/s")
    put(work, "analyses/a/run.py", "new\n")
    put(work, "analyses/a/config.json", "{}\n")
    put(work, "analyses/a/results/2026-12-31_77/run_record.json", '{"run": 77}\n')
    put(work, "analyses/a/results/2026-12-31_77/fig.data.csv", "x\n1\n")
    put(work, "analyses/a/results/2026-12-30_66/run_record.json", '{"run": 66}\n')
    put(work, "analyses/b/run.py", "other analysis\n")
    git(work, "add", "-A"); git(work, "commit", "-qm", "session"); git(work, "push", "-q", "origin", "claude/s")
    # the record job's own checkout, at the commit that was pushed
    job = tmp_path / "job"
    git(tmp_path, "clone", "-q", "-b", "claude/s", str(remote), str(job))
    return remote, job


def main_files(tmp_path, remote):
    look = tmp_path / "look"
    if look.exists():
        subprocess.run(["rm", "-rf", str(look)], check=True)
    git(tmp_path, "clone", "-q", "-b", "main", str(remote), str(look))
    return {str(p.relative_to(look)): p.read_text() for p in look.rglob("*") if p.is_file() and ".git" not in p.parts}


ARGS = ["--branch", "claude/s", "--default", "main", "--analysis", "analyses/a", "--run-id", "77", "--project", "."]


def test_lands_the_analysis_and_this_runs_results_only(tmp_path, monkeypatch):
    remote, job = setup(tmp_path)
    monkeypatch.chdir(job)
    assert land.main(ARGS) == 0
    m = main_files(tmp_path, remote)
    assert m["analyses/a/run.py"] == "new\n"                                 # the version that ran
    assert m["analyses/a/config.json"] == "{}\n"                             # files beside it come too
    assert m["analyses/a/results/2026-12-31_77/run_record.json"] == '{"run": 77}\n'
    assert m["analyses/a/results/2026-12-31_77/fig.data.csv"] == "x\n1\n"
    assert m["analyses/a/results/2026-12-01_11/run_record.json"] == "{}\n"   # earlier results kept
    assert "analyses/a/results/2026-12-30_66/run_record.json" not in m       # another run lands itself
    assert "analyses/b/run.py" not in m                                      # only this analysis
    assert m["oda.yml"] == "oda: 1\n"


def test_a_rerun_attempt_lands_its_own_folder(tmp_path, monkeypatch):
    remote, job = setup(tmp_path)
    work = tmp_path / "work"
    put(work, "analyses/a/results/2026-12-31_77_2/run_record.json", '{"attempt": 2}\n')
    git(work, "add", "-A"); git(work, "commit", "-qm", "attempt 2"); git(work, "push", "-q", "origin", "claude/s")
    monkeypatch.chdir(job)
    assert land.main(ARGS) == 0
    assert main_files(tmp_path, remote)["analyses/a/results/2026-12-31_77_2/run_record.json"] == '{"attempt": 2}\n'


def test_nothing_to_land_when_the_run_committed_nothing(tmp_path, monkeypatch, capsys):
    remote, job = setup(tmp_path)
    before = main_files(tmp_path, remote)
    monkeypatch.chdir(job)
    assert land.main(ARGS[:-4] + ["--run-id", "99", "--project", "."]) == 0
    assert main_files(tmp_path, remote) == before
    assert "nothing to land" in capsys.readouterr().out


def test_never_on_the_default_branch_itself(tmp_path, monkeypatch, capsys):
    remote, job = setup(tmp_path)
    before = main_files(tmp_path, remote)
    monkeypatch.chdir(job)
    assert land.main(["--branch", "main"] + ARGS[2:]) == 0
    assert main_files(tmp_path, remote) == before


def test_a_refused_push_leaves_the_results_on_the_branch_and_does_not_fail(tmp_path, monkeypatch, capsys):
    remote, job = setup(tmp_path)
    hook = remote / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\necho protected >&2\nexit 1\n")
    hook.chmod(0o755)
    before = main_files(tmp_path, remote)
    monkeypatch.chdir(job)
    assert land.main(ARGS) == 0
    assert main_files(tmp_path, remote) == before
    out = capsys.readouterr().out
    assert "::warning" in out and "claude/s" in out


def test_landing_twice_changes_nothing_the_second_time(tmp_path, monkeypatch):
    remote, job = setup(tmp_path)
    monkeypatch.chdir(job)
    assert land.main(ARGS) == 0
    n = git(tmp_path / "work", "ls-remote", str(remote), "refs/heads/main").stdout
    assert land.main(ARGS) == 0
    assert git(tmp_path / "work", "ls-remote", str(remote), "refs/heads/main").stdout == n


def test_a_project_in_a_subfolder(tmp_path, monkeypatch):
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    work = tmp_path / "work"
    git(tmp_path, "clone", "-q", str(remote), str(work))
    put(work, "proj/oda.yml", "oda: 1\n"); git(work, "add", "-A"); git(work, "commit", "-qm", "m")
    git(work, "push", "-q", "origin", "HEAD:main"); git(work, "checkout", "-qb", "claude/s")
    put(work, "proj/analyses/a/run.py", "new\n")
    put(work, "proj/analyses/a/results/2026-12-31_77/run_record.json", "{}\n")
    git(work, "add", "-A"); git(work, "commit", "-qm", "s"); git(work, "push", "-q", "origin", "claude/s")
    job = tmp_path / "job"
    git(tmp_path, "clone", "-q", "-b", "claude/s", str(remote), str(job))
    monkeypatch.chdir(job)
    assert land.main(ARGS[:-1] + ["proj"]) == 0
    m = main_files(tmp_path, remote)
    assert m["proj/analyses/a/run.py"] == "new\n" and "proj/analyses/a/results/2026-12-31_77/run_record.json" in m


def test_refuses_a_name_outside_analyses(tmp_path, monkeypatch):
    remote, job = setup(tmp_path)
    before = main_files(tmp_path, remote)
    monkeypatch.chdir(job)
    for bad in ("analyses/../oda.yml", ".github/workflows", "analyses/a/b"):
        assert land.main(["--branch", "claude/s", "--default", "main", "--analysis", bad,
                          "--run-id", "77", "--project", "."]) == 2
    assert main_files(tmp_path, remote) == before


def test_the_analyses_workflow_lands_after_the_run():
    wf = yaml.safe_load((ROOT / ".github/workflows/analyses.yml").read_text())
    job = wf["jobs"]["land"]
    assert set(job["needs"]) == {"find", "run"}
    cond = job["if"]
    assert "always()" in cond and "default_branch" in cond and "needs.run.result" in cond
    assert job["permissions"] == {"contents": "write"}
    text = yaml.safe_dump(job)
    assert "land.py" in text and "python3 -I" in text
    # it runs nothing from the pushed tree: ODA's copy comes from the default branch's checkout
    assert "secrets" not in text
