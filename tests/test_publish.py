"""Publish folders. Written before the code."""
import json

import pytest

from oda import plan, record
from oda.validate import validate_text
from test_run_modules import CTX, RR, prep, project, write

BASE = """\
oda: 1
name: t
run:
  command: python run.py --out {{out}}
data:
  source: none
outputs:
  commit: ["summary.md"]
  publish: {publish}
"""


def problems(publish):
    return [p for p in validate_text(BASE.format(publish=publish)).problems if p.severity == "error"]


# ---- which folders are valid ----

def test_valid_folders():
    r = validate_text(BASE.format(publish='[data, "explorer/decisions"]'))
    assert r.ok, [p.render() for p in r.problems]
    assert r.config["outputs"]["publish"] == ["data", "explorer/decisions"]


def test_default_is_none():
    r = validate_text(BASE.replace('  publish: {publish}\n', ""))
    assert r.ok and r.config["outputs"]["publish"] == []


@pytest.mark.parametrize("bad", ['["."]', '[""]', '["/data"]', '["../data"]', '["C:/data"]', r'["a\\b"]',
                                 '[".github"]', '[".github/x"]', '[".oda"]', '["results"]', '["results/x"]',
                                 '["analyses"]', '["analyses/x"]', '[data, data]', '[data, data/x]', '["data/"]'])
def test_refuses(bad):
    errs = problems(bad)
    assert errs, bad
    e = errs[0]
    assert e.field.startswith("outputs.publish"), (bad, e.field)
    assert e.expected and e.example, (bad, e.render())


# ---- what a run publishes ----



def publishing(tmp_path):
    d = project(tmp_path)
    p, _ = plan.make_plan(d, "", dry_run=False, keep=False, dev=False, **CTX)
    c = p["config"]
    c["outputs"]["publish"] = ["data"]
    c["outputs"]["commit"] = ["summary/**", "report.md"]
    return {"config": c}


def out_with_data(tmp_path):
    o = tmp_path / "out"
    write(o / "summary" / "fit.csv", "a,b\n")
    write(o / "data" / "table.csv", "new\n")
    write(o / "data" / "sub" / "deep.csv", "deep\n")
    return o


def test_success_publishes(tmp_path):
    over = publishing(tmp_path)
    d, r = prep(tmp_path, out=out_with_data(tmp_path), plan_over=over,
                files={"data/table.csv": "old\n", "data/keep.txt": "kept\n"})
    assert (d / "data/table.csv").read_text() == "new\n"
    assert (d / "data/sub/deep.csv").read_text() == "deep\n"
    assert (d / "data/keep.txt").read_text() == "kept\n"
    pub = r.record["outputs"]["published"]
    assert [f["path"] for f in pub] == ["data/sub/deep.csv", "data/table.csv"]
    assert all(f["size"] > 0 and len(f["sha256"]) == 64 for f in pub)
    res = d / "results/quick/2026-11-25_123"
    assert not (res / "data").exists()
    assert (res / "summary/fit.csv").is_file()
    arch = tmp_path / "archive"
    assert (arch / "data/table.csv").read_text() == "new\n"
    assert r.published == ["data"]
    rec = record.finish(r, archive=None, release=None, record_seconds=1.0)
    errs = [f"{list(e.path)}: {e.message}" for e in RR.iter_errors(rec)]
    assert not errs, errs


@pytest.mark.parametrize("stage,analyze,report_over,status", [
    ("success", "failure", {"exit_code": 1}, "failed"),
    ("success", "failure", {"exit_code": None, "timed_out": True}, "timeout"),
    ("success", "cancelled", {"exit_code": None}, "cancelled"),
])
def test_anything_but_success_publishes_nothing(tmp_path, stage, analyze, report_over, status):
    over = publishing(tmp_path)
    rep = {"exit_code": 0, "timed_out": False, "command_seconds": 1.0, "analyze_seconds": 2.0, "files_written": 3,
           "packages": []}
    rep.update(report_over)
    d, r = prep(tmp_path, out=out_with_data(tmp_path), plan_over=over, report=rep, stage=stage, analyze=analyze,
                files={"data/table.csv": "old\n"})
    assert r.record["status"] == status
    assert (d / "data/table.csv").read_text() == "old\n"
    assert not (d / "data/sub").exists()
    assert r.record["outputs"]["published"] == [] and r.published == []
    w = [x for x in r.record["warnings"] if x["code"] == "publish_skipped"]
    assert w and "data" in w[0]["message"] and status in w[0]["message"]
    assert (tmp_path / "archive/data/table.csv").is_file()


def test_caps_count_published_files(tmp_path):
    over = publishing(tmp_path)
    o = out_with_data(tmp_path)
    write(o / "data" / "huge.bin", size=600_000)          # over commit_max_file_mb 0.5
    d, r = prep(tmp_path, out=o, plan_over=over)
    assert r.cap_exceeded
    assert not (d / "data").exists()
    assert r.record["outputs"]["published"] == []
    assert any(w["code"] == "commit_cap_exceeded" for w in r.record["warnings"])


def test_refuses_a_linked_folder(tmp_path):
    over = publishing(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    d = project(tmp_path)
    (d / "data").symlink_to(elsewhere)
    _, r = prep(tmp_path, out=out_with_data(tmp_path), plan_over=over)
    assert list(elsewhere.iterdir()) == []
    assert r.record["outputs"]["published"] == []
    assert any(w["code"] == "publish_refused" for w in r.record["warnings"])


# ---- chat-saved analyses never publish ----

def test_chat_saved_analyses_never_publish(tmp_path):
    d = project(tmp_path, body=(
        "oda: 1\nname: t\nrun:\n  command: python run.py --out {out}\ndata:\n  source: none\n"
        "outputs:\n  commit: [\"summary.md\"]\n  publish: [data]\n"))
    write(d / "analyses/2026-11-26_x/run.py", "print(1)\n")
    p, probs = plan.make_plan(d, "", dry_run=False, keep=False, dev=False, analysis="analyses/2026-11-26_x", **CTX)
    assert not [x for x in probs if x.severity == "error"]
    assert p["config"]["outputs"]["publish"] == []
    p2, _ = plan.make_plan(d, "", dry_run=False, keep=False, dev=False, **CTX)
    assert p2["config"]["outputs"]["publish"] == ["data"]
