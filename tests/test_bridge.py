"""The chat-to-repo bridge. Written before the code."""
import importlib.util
import urllib.parse
from pathlib import Path

import pytest

from oda import analyses, plan
from test_run_modules import CTX, project, write

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("make_link", ROOT / "skills/oda/scripts/make_link.py")
make_link = importlib.util.module_from_spec(spec)
spec.loader.exec_module(make_link)


# ---- the plan for an analysis ----

def test_analysis_plan(tmp_path):
    d = project(tmp_path)
    write(d / "analyses/2026-11-26_means/run.py", "print(1)\n")
    p, probs = plan.make_plan(d, "", dry_run=False, keep=False, dev=False, analysis="analyses/2026-11-26_means", **CTX)
    assert not [x for x in probs if x.severity == "error"]
    assert p["analysis"] == "analyses/2026-11-26_means"
    # The run keeps the exact script it ran, beside its results.
    assert p["config"]["run"]["command"] == ("cd analyses/2026-11-26_means && cp run.py {out}/run.py && "
                                             "python run.py --data {data} --out {out}")
    assert p["results_dir"] == "analyses/2026-11-26_means/results/2026-11-25_123"
    assert p["profile"] == "analysis" and p["config_path"] is None
    assert p["config"]["outputs"]["commit"] == ["**"]
    assert p["config"]["data"] == plan.make_plan(d, "", dry_run=False, keep=False, dev=False, **CTX)[0]["config"]["data"]


def test_analysis_plan_from_the_command_line(tmp_path, monkeypatch):
    """Stage calls `oda plan ... --analysis <folder>`; a first run on a runner failed there."""
    from oda import cli
    d = project(tmp_path)
    write(d / "analyses/2026-11-26_means/run.py", "print(1)\n")
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
    out = tmp_path / "plan.json"
    assert cli.main(["plan", "--project", str(d), "--profile", "", "--dry-run", "false", "--keep", "false",
                     "--dev", "false", "--run-id", "123", "--attempt", "1", "--write", str(out),
                     "--analysis", "analyses/2026-11-26_means"]) == 0
    import json
    p = json.loads(out.read_text(encoding="utf-8"))
    assert p["analysis"] == "analyses/2026-11-26_means" and p["profile"] == "analysis"
    assert p["results_dir"].startswith("analyses/2026-11-26_means/results/")


@pytest.mark.parametrize("bad,needle", [
    ("scripts/x", "analyses/"), ("analyses/../oda.yml", "analyses/"), ("analyses/a/b", "analyses/"),
    ("analyses/has space", "letters"), ("analyses/missing", "run.py")])
def test_refuses_what_is_not_an_analysis(tmp_path, bad, needle):
    d = project(tmp_path)
    p, probs = plan.make_plan(d, "", dry_run=False, keep=False, dev=False, analysis=bad, **CTX)
    assert p is None
    e = probs[0]
    assert e.severity == "error" and e.field == "analysis" and needle in (e.message + e.expected) and e.example


# ---- which folders a push runs ----

def test_changed_analyses():
    changed = [("A", "analyses/2026-11-26_a/run.py"), ("M", "analyses/2026-11-20_b/run.py"),
               ("D", "analyses/old/run.py"), ("A", "analyses/2026-11-26_a/results/2026-11-26_9/run_record.json"),
               ("A", "analyses/c/helper.py"), ("M", "run.py"), ("A", "notes/analyses/x/run.py")]
    run, skipped = analyses.select(changed, project_dir=".")
    assert run == ["analyses/2026-11-26_a"] and skipped == ["analyses/2026-11-20_b"]


def test_project_prefix_and_cap():
    changed = [("A", f"proj/analyses/a{i}/run.py") for i in range(5)]
    run, skipped = analyses.select(changed, project_dir="proj")
    assert run == ["analyses/a0"] and skipped == ["analyses/a1", "analyses/a2", "analyses/a3", "analyses/a4"]


# ---- the link ----

SCRIPT = 'import argparse\n\n# mean per device\nap = argparse.ArgumentParser()\nprint("a b  c")\n'


def test_link_round_trips():
    url = make_link.build("you/proj", "main", "2026-11-26_means", SCRIPT)
    assert url.startswith("https://github.com/you/proj/new/main?filename=analyses%2F2026-11-26_means%2Frun.py&value=")
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
    assert q["value"] == [SCRIPT] and q["filename"] == ["analyses/2026-11-26_means/run.py"]
    assert "+" in url and "%20" not in url


def test_refuses_a_long_link():
    with pytest.raises(make_link.LinkError) as e:
        make_link.build("you/proj", "main", "big", "x = 1  # padding\n" * 600)
    assert "8,000" in str(e.value) and "Claude Code" in str(e.value)


@pytest.mark.parametrize("name", ["../x", "a/b", "has space", ""])
def test_refuses_a_bad_name(name):
    with pytest.raises(make_link.LinkError):
        make_link.build("you/proj", "main", name, SCRIPT)


def test_analyses_workflow_skips_where_oda_is_not_installed(tmp_path):
    """In ODA's own repository (no .oda/), a push the paths filter lets through, such as a
    force push, must not fail: the find step lists nothing and the run is skipped."""
    import os
    import subprocess
    import yaml
    wf = yaml.safe_load((ROOT / ".github/workflows/analyses.yml").read_text())
    step = next(s for s in wf["jobs"]["find"]["steps"] if s.get("id") == "find")
    out = tmp_path / "out"
    env = dict(os.environ, BEFORE="a", AFTER="b", PROJECT=".", ODA=".oda", GITHUB_OUTPUT=str(out))
    r = subprocess.run(["bash", "-e", "-c", step["run"]], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert out.read_text().strip() == "list=[]"
