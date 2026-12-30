"""A fetch run copies named files from the data folder into a release, and runs no
analysis. Written before the runner checks."""
import pytest

from oda import folders, plan, record, remote
from oda.tools import ToolError
from test_client import fake  # noqa: F401  (fixture)
from test_folders import A, FakeRclone
from test_run_modules import CTX, RR, prep, project, write

DRIVE = (
    "oda: 1\nname: t\nrun:\n  command: python run.py --out {out}\n  setup: pip install thing\n"
    "  install: requirements.txt\n"
    "data:\n  source: drive\n  include: [\"**/*.csv\"]\n"
    "  exclude: [\"**stabilization**\", \"experiments_runs/**\"]\n  expect_files: [50, 5000]\n"
    "outputs:\n  commit: [\"summary/**\"]\n  publish: [data]\n")


def fetch_plan(tmp_path, text, body=DRIVE, **kw):
    d = project(tmp_path, body=body)
    return plan.make_plan(d, "", dry_run=False, keep=False, dev=False, fetch=text, **{**CTX, **kw})


# ---- the plan ----

def test_patterns_replace_the_selection_and_nothing_of_the_users_runs(tmp_path):
    p, probs = fetch_plan(tmp_path, "s1/a_stabilization.csv  s1/*.txt,s2/**")
    assert not [x for x in probs if x.severity == "error"]
    d = p["config"]["data"]
    assert p["fetch"] == ["s1/a_stabilization.csv", "s1/*.txt", "s2/**"]
    assert d["include"] == p["fetch"]
    assert d["exclude"] == ["experiments_runs/**"]          # only whole-folder prunes survive
    assert d["expect_files"] == [1, plan.FETCH_MAX_FILES]
    r = p["config"]["run"]
    assert r["command"] == "cp -a {data}/. {out}/"
    assert r["setup"] == "" and r["private_libraries"] == [] and r["code_repos"] == []
    assert p["install"] is None
    o = p["config"]["outputs"]
    assert o["commit"] == [] and o["publish"] == [] and o["archive_exclude"] == []
    assert p["keep"] is True and o["retention_days"] == 1
    assert p["profile"] == "fetch" and p["results_dir"] == "results/fetch/2026-11-25_123"
    assert p["dev"] is False


def test_no_fetch_leaves_the_plan_as_it_was(tmp_path):
    p, _ = fetch_plan(tmp_path, "")
    assert p["fetch"] is None and p["profile"] != "fetch"
    assert p["config"]["data"]["include"] == ["**/*.csv"]


@pytest.mark.parametrize("text,word", [
    ("   ", "names no file pattern"),
    ("../secret.csv", "not a file pattern"),
    ("/abs/a.csv", "not a file pattern"),
    ("C:/x.csv", "not a file pattern"),
    ("a\\b.csv", "not a file pattern"),
])
def test_bad_patterns_are_refused_with_an_example(tmp_path, text, word):
    p, probs = fetch_plan(tmp_path, text)
    if text.strip() == "":
        assert p["fetch"] is None          # blank means no fetch at all
        return
    assert p is None and probs[0].field == "fetch" and word in probs[0].message
    assert probs[0].example == plan.FETCH_EXAMPLE


def test_fetch_needs_a_data_folder(tmp_path):
    p, probs = fetch_plan(tmp_path, "a.csv", body=None)          # the default project: source none
    assert p is None and "data.source is none" in probs[0].message


def test_fetch_and_analysis_together_are_refused(tmp_path):
    d = project(tmp_path, body=DRIVE)
    write(d / "analyses/x/run.py", "print(1)\n")
    p, probs = plan.make_plan(d, "", dry_run=False, keep=False, dev=False, fetch="a.csv",
                              analysis="analyses/x", **CTX)
    assert p is None and "both" in probs[0].message


# ---- staging checks before anything is copied ----

def fplan(pats):
    return {"fetch": pats, "config": {"data": {"source": "drive", "include": pats, "exclude": []}}}


def test_copies_exactly_the_matching_files(tmp_path):
    r = FakeRclone({A: ["s1/a.csv", "s1/a_stabilization.csv", "s2/b.csv"]})
    out = folders.fetch(fplan(["s1/*stabilization*"]), tmp_path / "data", tmp_path / "work", [A], r)
    assert r.copies() == [(A, str(tmp_path / "data"), ["s1/a_stabilization.csv"])]
    assert out["chosen"] == 1


def test_nothing_matches_names_the_top_level_and_copies_nothing(tmp_path):
    r = FakeRclone({A: ["20260915_signal/a.csv", "20260917_signal/b.csv"]})
    with pytest.raises(folders.FolderError) as e:
        folders.fetch(fplan(["2026-09-15/*.csv"]), tmp_path / "data", tmp_path / "work", [A], r)
    assert "20260915_signal/" in str(e.value) and "Example:" in str(e.value)
    assert r.copies() == []


def test_over_the_caps_copies_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(plan, "FETCH_MAX_FILES", 2)
    r = FakeRclone({A: ["a.csv", "b.csv", "c.csv"]})
    with pytest.raises(folders.FolderError) as e:
        folders.fetch(fplan(["*.csv"]), tmp_path / "data", tmp_path / "work", [A], r)
    assert "at most 2 files" in str(e.value)
    assert r.copies() == []


def test_byte_cap(tmp_path, monkeypatch):
    monkeypatch.setattr(plan, "FETCH_MAX_MB", 0)          # every file has Size 1 in the fake
    r = FakeRclone({A: ["a.csv"]})
    with pytest.raises(folders.FolderError):
        folders.fetch(fplan(["*.csv"]), tmp_path / "data", tmp_path / "work", [A], r)


# ---- record commits only the run record, says what happened ----

def test_record_commits_nothing_but_the_record_and_archives_every_file(tmp_path):
    o = tmp_path / "out"
    write(o / "s1/plot.png", "png")          # an image fetched as data is not a figure to commit
    write(o / "s1/a.csv", "1,2\n")
    d0 = project(tmp_path / "p0", body=DRIVE)
    fp, _ = plan.make_plan(d0, "", dry_run=False, keep=False, dev=False, fetch="s1/*", **CTX)
    d, r = prep(tmp_path, out=o, plan_over={k: fp[k] for k in ("config", "fetch", "results_dir", "profile", "keep")})
    assert r.record["outputs"]["committed"] == []
    assert sorted(p.relative_to(tmp_path / "archive").as_posix()
                  for p in (tmp_path / "archive").rglob("*") if p.is_file() and "s1" in p.parts) == ["s1/a.csv", "s1/plot.png"]
    codes = [w["code"] for w in r.record["warnings"]]
    assert "fetch_only" in codes
    msg = next(w["message"] for w in r.record["warnings"] if w["code"] == "fetch_only")
    assert "s1/*" in msg and "run-123" in msg
    rec = record.finish(r, archive=None, release={"tag": "run-123", "url": "https://x"}, record_seconds=1.0)
    errs = [f"{list(e.path)}: {e.message}" for e in RR.iter_errors(rec)]
    assert not errs, errs


# ---- the client fetches in one command and unpacks the release ----

def test_fetch_files_dispatches_waits_and_unpacks(fake, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(remote.time, "sleep", lambda s: None)
    fake.set(release_files={"s1/a.csv": "1,2\n", "s1/b.csv": "3\n"})
    out = remote.fetch_files("you/proj", "s1/*.csv")
    wr = [c["argv"] for c in fake.calls() if c["argv"][:2] == ["workflow", "run"]][0]
    assert "fetch=s1/*.csv" in wr
    assert (out / "s1/a.csv").read_text() == "1,2\n" and (out / "s1/b.csv").is_file()
    assert out == tmp_path.joinpath("oda-runs", "1000").relative_to(tmp_path)
    assert not list(tmp_path.joinpath("oda-runs").glob(".*"))          # the download folder is gone


def test_a_plain_run_never_sends_fetch(fake, monkeypatch):  # noqa: F811
    monkeypatch.setattr(remote.time, "sleep", lambda s: None)
    remote.dispatch("you/proj", poll_s=0)
    wr = [c["argv"] for c in fake.calls() if c["argv"][:2] == ["workflow", "run"]][0]
    assert not any(x.startswith("fetch=") for x in wr)


def test_a_failed_fetch_downloads_nothing(fake, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(remote.time, "sleep", lambda s: None)
    fake.set(conclusion="failure", release_files={"a.csv": "x"})
    with pytest.raises(ToolError) as e:
        remote.fetch_files("you/proj", "nothing/*.csv")
    assert "did not succeed" in str(e.value)
    assert not (tmp_path / "oda-runs/1000/a.csv").exists()


def test_a_zip_pointing_outside_is_refused(fake, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.chdir(tmp_path)
    fake.set(release_files={"../escape.txt": "x"})
    with pytest.raises(ToolError):
        remote.download_release("you/proj", 7, tmp_path / "oda-runs" / "7")
    assert not (tmp_path / "oda-runs/escape.txt").exists()


def test_fetch_of_a_kept_run_prefers_its_release(fake, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.chdir(tmp_path)
    fake.set(release_files={"report.md": "r"})
    out = remote.fetch("you/proj", 5)
    assert (out / "report.md").read_text() == "r"
    assert not [c for c in fake.calls() if c["argv"][:2] == ["run", "download"]]


def test_a_failed_fetch_says_nothing_was_kept(tmp_path):
    """Found on a runner: a fetch that failed in stage still said its files were in a release."""
    d0 = project(tmp_path / "p0", body=DRIVE)
    fp, _ = plan.make_plan(d0, "", dry_run=False, keep=False, dev=False, fetch="nothing/*.csv", **CTX)
    d, r = prep(tmp_path, out=None, report={}, stage="failure", analyze="skipped",
                plan_over={k: fp[k] for k in ("config", "fetch", "results_dir", "profile", "keep")})
    assert r.record["status"] != "success"
    msg = next(w["message"] for w in r.record["warnings"] if w["code"] == "fetch_only")
    assert "nothing/*.csv" in msg and "no files were kept" in msg and "attached" not in msg
