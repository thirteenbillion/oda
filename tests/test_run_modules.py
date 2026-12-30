"""ODA's own run code: planning a run, fingerprinting inputs, choosing files, running the
command under the guards, and assembling the run record. Written before the code.
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from oda import manifest, plan, record, runner, select
from oda.validate import load_schema

RR = Draft202012Validator(load_schema("run_record"))
SHA = "8e0265c578de83f124b436ab7ab75ab31b5597c8"


def write(p: Path, text="x", size=None):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(os.urandom(size) if size else text.encode())
    return p


def project(tmp_path, body=None):
    d = tmp_path / "proj"
    write(d / "oda.yml", body or (
        "oda: 1\nname: t\nrun:\n  command: python run.py --out {out} --config {config}\n"
        "profiles:\n  quick:\n    config: configs/quick.yml\n  full:\n    config: configs/full.yml\n"
        "data:\n  source: none\noutputs:\n  commit: [\"summary/**\", \"report.md\"]\n"
        "  archive_exclude: [\"**/*.npz\"]\n  commit_max_mb: 1\n  commit_max_file_mb: 0.5\n"))
    write(d / "configs" / "quick.yml", "seed: 0\n")
    write(d / "configs" / "full.yml", "seed: 1\n")
    return d


CTX = dict(run_id=123, attempt=1, today="2026-11-25")


# ---- plan --------------------------------------------------------------------------

def test_plan_uses_the_first_profile_by_default(tmp_path):
    p, probs = plan.make_plan(project(tmp_path), "", dry_run=False, keep=False, dev=False, **CTX)
    assert not probs
    assert p["profile"] == "quick" and p["config_path"] == "configs/quick.yml"
    assert p["results_dir"] == "results/quick/2026-11-25_123"
    assert p["analyze_timeout_job"] == 360          # 350 + 10, GitHub's 6-hour job limit


def test_plan_named_profile_and_attempt_suffix(tmp_path):
    p, _ = plan.make_plan(project(tmp_path), "full", dry_run=False, keep=False, dev=False,
                          run_id=123, attempt=2, today="2026-11-25")
    assert p["results_dir"] == "results/full/2026-11-25_123_2"


def test_plan_unknown_profile_lists_the_real_ones(tmp_path):
    _, probs = plan.make_plan(project(tmp_path), "fulll", dry_run=False, keep=False, dev=False, **CTX)
    e = probs[0]
    assert e.severity == "error" and e.field == "profile"
    assert "quick" in e.expected and "full" in e.expected and "did you mean" in e.message.lower()


def test_plan_missing_config_file(tmp_path):
    d = project(tmp_path)
    (d / "configs" / "full.yml").unlink()
    _, probs = plan.make_plan(d, "full", dry_run=False, keep=False, dev=False, **CTX)
    assert probs[0].field == "profiles.full.config" and "configs/full.yml" in probs[0].message


def test_plan_dev_and_keep_combine_input_and_file(tmp_path):
    d = project(tmp_path)
    p, _ = plan.make_plan(d, "", dry_run=False, keep=True, dev=True, **CTX)
    assert p["results_dir"] == "results/dev/2026-11-25_123" and p["keep"] and p["dev"]


def test_plan_reports_an_invalid_oda_yml(tmp_path):
    d = project(tmp_path, "oda: 1\nname: t\nrun:\n  python: 3.10\n  command: x\ndata:\n  source: none\n")
    _, probs = plan.make_plan(d, "", dry_run=False, keep=False, dev=False, **CTX)
    assert probs and probs[0].field == "run.python"


# ---- select ------------------------------------------------------------------------

def test_select_uses_odas_pattern_rules():
    paths = ["a.csv", "s1/b.csv", "s1/c.txt", "experiments_runs/r/x.csv", "s2/stabilization_1.csv"]
    got = select.select(paths, ["**/*.csv"], ["experiments_runs/**", "**/*stabilization*"])
    assert got == ["a.csv", "s1/b.csv"]


def test_prune_rules_only_from_whole_folder_excludes():
    assert select.rclone_prune_rules(["experiments_runs/**", "**/*.npz", "a/b/**"]) == [
        "- /experiments_runs/**", "- /a/b/**"]


def test_repo_staging_never_takes_git_or_results(tmp_path):
    d = tmp_path / "r"
    for f in ["data/a.csv", ".git/config", "results/quick/x/run_record.json", "data/b.csv"]:
        write(d / f)
    got = select.repo_files(d, ["**"], [])
    assert got == ["data/a.csv", "data/b.csv"]


# ---- manifest ----------------------------------------------------------------------

def test_manifest_fingerprints_every_file(tmp_path):
    write(tmp_path / "d" / "a.csv", "1,2\n")
    write(tmp_path / "d" / "s" / "b.csv", "3,4\n")
    m, probs = manifest.build(tmp_path / "d", [1, 10])
    assert not probs and m["count"] == 2 and m["total_bytes"] == 8
    assert [f["path"] for f in m["files"]] == ["a.csv", "s/b.csv"]
    assert len(m["manifest_sha256"]) == 64


def test_manifest_count_outside_expect_files_is_the_guides_message(tmp_path):
    (tmp_path / "d").mkdir()
    _, probs = manifest.build(tmp_path / "d", [50, 5000])
    assert probs[0].field == "data.expect_files"
    assert probs[0].message.startswith("Staged 0 files; expected 50 to 5000.")
    assert "data.include" in probs[0].message


def test_manifest_refuses_symlinks(tmp_path):
    write(tmp_path / "d" / "a.csv")
    (tmp_path / "d" / "link.csv").symlink_to(tmp_path / "d" / "a.csv")
    m, probs = manifest.build(tmp_path / "d", None)
    assert m["count"] == 1 and any("link.csv" in p.message for p in probs)


# ---- runner ------------------------------------------------------------------------

def run(tmp_path, cmd, timeout_s=30, config=None):
    out = tmp_path / "out"
    out.mkdir(exist_ok=True)
    return runner.run_command(cmd, cwd=tmp_path, data=tmp_path / "data", out=out,
                              config=config, timeout_s=timeout_s), out


def test_runner_fills_placeholders_and_reports_exit(tmp_path):
    r, out = run(tmp_path, 'echo "{out}" > {out}/where.txt; exit 3')
    assert r["exit_code"] == 3 and not r["timed_out"]
    assert (out / "where.txt").read_text().strip() == str(out)


def test_runner_closes_keyboard_input(tmp_path):
    t0 = time.time()
    r, _ = run(tmp_path, f'{sys.executable} -c "input()"')
    assert r["exit_code"] != 0 and time.time() - t0 < 10


def test_runner_timeout_kills_the_whole_process_group(tmp_path):
    r, out = run(tmp_path, "echo started > {out}/a.txt; (sleep 60 &) ; sleep 60", timeout_s=2)
    assert r["timed_out"] and (out / "a.txt").exists() and r["command_seconds"] < 30


def test_runner_sets_the_headless_guards(tmp_path):
    r, out = run(tmp_path, 'env > {out}/env.txt')
    env = dict(l.split("=", 1) for l in (out / "env.txt").read_text().splitlines() if "=" in l)
    assert env["MPLBACKEND"] == "Agg"
    for k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
        assert env[k] == "1"
    assert int(env["ODA_CORES"]) >= 1 and env["ODA_OUT"] == str(out)


# ---- analyze report ----------------------------------------------------------------

def test_analyze_report_lists_packages_in_the_schemas_shape(tmp_path):
    rep = tmp_path / "rep.json"
    src = Path(record.__file__).with_name("report.py")
    subprocess.run([sys.executable, "-I", str(src), "--exit-code", "0", "--command-seconds", "1.5",
                    "--out-dir", str(tmp_path), "--write", str(rep)], check=True)
    r = json.loads(rep.read_text())
    sub = load_schema("run_record")["properties"]
    assert Draft202012Validator(sub["packages"]).is_valid(r["packages"])
    assert any(p["name"].lower() == "pytest" for p in r["packages"])
    assert r["exit_code"] == 0


# ---- record ------------------------------------------------------------------------

def outputs(tmp_path):
    o = tmp_path / "out"
    write(o / "summary" / "fit.csv", "a,b\n")
    write(o / "report.md", "# r\n")
    write(o / "log.txt", "log\n")
    write(o / "arrays" / "big.npz", size=2000)
    write(o / "summary" / "with space.csv", "ok\n")
    return o


def prep(tmp_path, out=None, report=None, stage="success", analyze="success", plan_over=None, files=None, **kw):
    d = project(tmp_path)
    for rel, text in (files or {}).items():
        write(d / rel, text)
    p, _ = plan.make_plan(d, "", dry_run=False, keep=False, dev=False, **CTX)
    p.update(plan_over or {})
    m, _ = manifest.build(tmp_path, None) if stage == "success" else (None, [])
    rep = report if report is not None else {
        "exit_code": 0, "timed_out": False, "command_seconds": 1.0, "analyze_seconds": 9.0,
        "files_written": 5, "runner": {"image": "ubuntu-26.04", "image_version": "1", "os": "Linux",
                                       "arch": "X64", "python": "3.11.9"},
        "packages": [{"name": "numpy", "version": "2.3.5", "source": "index", "url": None, "commit": None}]}
    ctx = dict(repo="you/proj", sha=SHA, ref="refs/heads/main", run_id=123, attempt=1,
               event="workflow_dispatch", actor="you", workflow_ref="you/proj/.github/workflows/run.yml@refs/heads/main",
               server_url="https://github.com", oda_version="beta", oda_commit=SHA,
               stage_result=stage, analyze_result=analyze, stage_seconds=12.0)
    return d, record.prepare(p, m, rep, out, d, tmp_path / "archive", ctx, **kw)


def test_record_commits_exactly_the_commit_patterns_and_archives_the_rest(tmp_path):
    d, r = prep(tmp_path, out=outputs(tmp_path))
    res = d / "results/quick/2026-11-25_123"
    assert sorted(p.relative_to(res).as_posix() for p in res.rglob("*") if p.is_file()) == [
        "oda-lock.txt", "report.md", "run_record.json", "summary/fit.csv", "summary/with space.csv"]
    # oda-lock.txt: this fixture installs numpy with no dependency file, so the run is recorded.
    arch = tmp_path / "archive"
    assert sorted(p.relative_to(arch).as_posix() for p in arch.rglob("*") if p.is_file()) == [
        "log.txt", "oda-lock.txt", "run_record.json"]
    assert not r.cap_exceeded


def test_record_validates_against_the_schema(tmp_path):
    d, r = prep(tmp_path, out=outputs(tmp_path))
    rec = record.finish(r, archive=None, release=None, record_seconds=3.0)
    errs = [f"{list(e.path)}: {e.message}" for e in RR.iter_errors(rec)]
    assert not errs, errs
    assert rec["status"] == "success" and rec["reproducibility"]["label"] == "recorded"
    assert rec["profile"]["config_text"] == "seed: 0\n"
    written = json.loads((d / "results/quick/2026-11-25_123/run_record.json").read_text())
    assert written == rec


def test_record_refuses_symlinks_in_outputs(tmp_path):
    o = outputs(tmp_path)
    (o / "summary" / "evil.csv").symlink_to("/etc/passwd")
    d, r = prep(tmp_path, out=o)
    assert not (d / "results/quick/2026-11-25_123/summary/evil.csv").exists()
    assert any(w["code"] == "symlink_skipped" for w in r.record["warnings"])


def test_record_file_cap_commits_only_the_record(tmp_path):
    o = outputs(tmp_path)
    write(o / "summary" / "huge.bin", size=600_000)       # over commit_max_file_mb 0.5
    d, r = prep(tmp_path, out=o)
    assert r.cap_exceeded
    res = d / "results/quick/2026-11-25_123"
    assert sorted(p.name for p in res.iterdir()) == ["oda-lock.txt", "run_record.json"]   # ODA's own files only
    assert any(w["code"] == "commit_cap_exceeded" for w in r.record["warnings"])


def test_record_does_not_let_outputs_overwrite_the_run_record(tmp_path):
    o = outputs(tmp_path)
    write(o / "summary" / "x.csv")
    write(o / "run_record.json", '{"status": "success"}')
    d, r = prep(tmp_path, out=o, plan_over={"config": {**plan.make_plan(project(tmp_path), "", dry_run=False, keep=False, dev=False, **CTX)[0]["config"],
                                                       "outputs": {"commit": ["**"], "commit_max_mb": 25, "commit_max_file_mb": 50,
                                                                   "archive_exclude": [], "retention_days": 90, "keep": False}}})
    assert any(w["code"] == "reserved_name" and "run_record.json" in w["message"] for w in r.record["warnings"])
    record.finish(r, archive=None, release=None, record_seconds=1.0)
    # The command's own file is kept, under another name; ODA's record has the top-level name.
    arch = tmp_path / "archive"
    assert (arch / "from-command" / "run_record.json").read_text() == '{"status": "success"}'
    assert json.loads((arch / "run_record.json").read_text())["run_record"] == 1
    assert "run_record.json" not in [c["path"] for c in r.committed]


@pytest.mark.parametrize("stage,analyze,report,expected", [
    ("success", "success", {"exit_code": 0, "timed_out": False}, "success"),
    ("success", "failure", {"exit_code": 1, "timed_out": False}, "failed"),
    ("success", "failure", {"exit_code": None, "timed_out": True}, "timeout"),
    ("failure", "skipped", None, "failed"),
    ("success", "cancelled", None, "cancelled"),
    ("cancelled", "skipped", None, "cancelled"),
])
def test_status(stage, analyze, report, expected):
    assert record.status_for(stage, analyze, report) == expected


def test_a_run_whose_analyze_never_ran_still_records(tmp_path):
    d, r = prep(tmp_path, out=None, report={}, stage="failure", analyze="skipped")
    rec = record.finish(r, archive=None, release=None, record_seconds=1.0)
    assert RR.is_valid(rec), [e.message for e in RR.iter_errors(rec)]
    assert rec["status"] == "failed" and rec["exit_code"] is None and rec["runner"] is None


def test_an_invalid_analyze_report_is_dropped_not_trusted(tmp_path):
    bad = {"exit_code": "zero", "timed_out": False, "runner": {"image": 5}, "packages": "lots",
           "files_written": -1, "command_seconds": 1.0, "analyze_seconds": 2.0}
    d, r = prep(tmp_path, out=outputs(tmp_path), report=bad)
    rec = record.finish(r, archive=None, release=None, record_seconds=1.0)
    assert RR.is_valid(rec)
    assert rec["runner"] is None and rec["packages"] == [] and rec["exit_code"] is None
    assert any(w["code"] == "analyze_report_invalid" for w in rec["warnings"])


def test_no_output_files_warns(tmp_path):
    o = tmp_path / "out"
    o.mkdir()
    rep = {"exit_code": 0, "timed_out": False, "command_seconds": 1.0, "analyze_seconds": 2.0,
           "files_written": 0, "runner": None, "packages": []}
    d, r = prep(tmp_path, out=o, report=rep)
    assert any(w["code"] == "no_output_files" for w in r.record["warnings"])


def test_record_lists_the_archive_contents(tmp_path):
    d, r = prep(tmp_path, out=outputs(tmp_path))
    arch = {"name": "oda-archive-123", "size_bytes": 10, "expires_at": "2027-01-01T00:00:00Z", "excluded": ["**/*.npz"]}
    rec = record.finish(r, archive=arch, release=None, record_seconds=1.0)
    assert [f["path"] for f in rec["outputs"]["archive"]["files"]] == ["log.txt", "oda-lock.txt"]
    assert RR.is_valid(rec), [e.message for e in RR.iter_errors(rec)]


# ---- found in review: GitHub's 360-minute job limit ----

def test_plan_keeps_odas_timeout_inside_githubs_job_limit(tmp_path):
    """timeout_minutes may be 360 (schema), but GitHub stops a job at 360 minutes, and ODA gives
    the analyze job timeout + 10. So the command is capped at 350 and the job at 360, and the
    plan warns, so ODA's own timeout fires and the outputs are still saved."""
    d = project(tmp_path)
    text = (d / "oda.yml").read_text().replace("  command:", "  timeout_minutes: 360\n  command:", 1)
    (d / "oda.yml").write_text(text)
    p, probs = plan.make_plan(d, "", dry_run=False, keep=False, dev=False, **CTX)
    assert p["timeout_minutes"] == 350 and p["analyze_timeout_job"] == 360
    w = [x for x in probs if x.field == "run.timeout_minutes"]
    assert w and w[0].severity == "warning" and "350" in w[0].message and "Example:" not in w[0].message
    assert w[0].example


def test_plan_the_default_timeout_is_the_most_allowed_and_warns_nothing(tmp_path):
    p, probs = plan.make_plan(project(tmp_path), "", dry_run=False, keep=False, dev=False, **CTX)
    assert p["timeout_minutes"] == 350 and p["analyze_timeout_job"] == 360
    assert not [x for x in probs if x.field == "run.timeout_minutes"]
