"""What record does with dependencies. Written before the
record changes. Uses test_run_modules' fixture project and prep()."""
import json
from pathlib import Path

from jsonschema import Draft202012Validator

from oda import plan, record
from oda.validate import load_schema
from test_run_modules import CTX, SHA, outputs, prep, project, write

RR = Draft202012Validator(load_schema("run_record"))
RES = "results/quick/2026-11-25_123"
LIB = "https://github.com/you/yourlib"
PYPI = '{ registry = "https://pypi.org/simple" }'


def lock(*pkgs):
    out = ["version = 1", "revision = 3", ""]
    for name, version in pkgs:
        out += ["[[package]]", f'name = "{name}"', f'version = "{version}"', f"source = {PYPI}", ""]
    return "\n".join(out)


def files_in(d: Path):
    return sorted(p.relative_to(d).as_posix() for p in d.rglob("*") if p.is_file())


def finish(r):
    rec = record.finish(r, archive=None, release=None, record_seconds=1.0)
    assert not [e.message for e in RR.iter_errors(rec)]
    return rec


def test_plan_carries_the_dependency_file(tmp_path):
    d = project(tmp_path)
    p, _ = plan.make_plan(d, "", dry_run=False, keep=False, dev=False, **CTX)
    assert p["install"] is None
    write(d / "uv.lock", lock())
    p, _ = plan.make_plan(d, "", dry_run=False, keep=False, dev=False, **CTX)
    assert p["install"] == "uv.lock"


def test_recorded_run_writes_oda_lock_beside_the_record(tmp_path):
    d, r = prep(tmp_path, out=outputs(tmp_path), files={"requirements.txt": "numpy\n"},
                plan_over={"install": "requirements.txt"})
    rec = finish(r)
    assert rec["reproducibility"]["label"] == "recorded" and "oda-lock.txt" in rec["reproducibility"]["reason"]
    text = (d / RES / "oda-lock.txt").read_text()
    assert [l for l in text.splitlines() if l and not l.startswith("#")] == ["numpy==2.3.5"]
    assert "oda-lock.txt" in files_in(tmp_path / "archive")
    assert "oda-lock.txt" not in [c["path"] for c in rec["outputs"]["committed"]]


def test_locked_run_writes_no_oda_lock(tmp_path):
    d, r = prep(tmp_path, out=outputs(tmp_path), files={"requirements.txt": "numpy==2.3.5\n"},
                plan_over={"install": "requirements.txt"})
    rec = finish(r)
    assert rec["reproducibility"] == {"label": "locked", "lockfile": "requirements.txt",
                                      "reason": rec["reproducibility"]["reason"]}
    assert not (d / RES / "oda-lock.txt").exists()


def history(tmp_path, packages, run_id=100, profile="quick"):
    h = tmp_path / "tip"
    write(h / f"results/{profile}/2026-11-20_{run_id}/run_record.json",
          json.dumps({"run": {"id": run_id}, "profile": {"name": profile}, "packages": packages}))
    return h


def test_version_change_warning_names_both_versions(tmp_path):
    h = history(tmp_path, [{"name": "numpy", "version": "1.26.0", "source": "index", "url": None, "commit": None}])
    _, r = prep(tmp_path, out=outputs(tmp_path), history=h)
    w = [x for x in finish(r)["warnings"] if x["code"] == "packages_changed"]
    assert len(w) == 1 and "numpy 1.26.0 -> 2.3.5" in w[0]["message"] and "100" in w[0]["message"]


def test_no_version_change_no_warning(tmp_path):
    h = history(tmp_path, [{"name": "numpy", "version": "2.3.5", "source": "index", "url": None, "commit": None}])
    _, r = prep(tmp_path, out=outputs(tmp_path), history=h)
    assert "packages_changed" not in [x["code"] for x in finish(r)["warnings"]]


def test_locked_runs_are_not_compared(tmp_path):
    h = history(tmp_path, [{"name": "numpy", "version": "1.0", "source": "index", "url": None, "commit": None}])
    _, r = prep(tmp_path, out=outputs(tmp_path), history=h, files={"requirements.txt": "numpy==2.3.5\n"},
                plan_over={"install": "requirements.txt"})
    assert "packages_changed" not in [x["code"] for x in finish(r)["warnings"]]


def test_a_command_cannot_write_odas_lock_file(tmp_path):
    o = outputs(tmp_path)
    write(o / "oda-lock.txt", "evil==1\n")
    d, r = prep(tmp_path, out=o)
    rec = finish(r)
    assert rec["reproducibility"]["label"] == "recorded"
    assert "evil" not in (d / RES / "oda-lock.txt").read_text()
    assert "evil" not in (tmp_path / "archive" / "oda-lock.txt").read_text()
    assert (tmp_path / "archive" / "from-command" / "oda-lock.txt").read_text() == "evil==1\n"
    assert any(w["code"] == "reserved_name" and "oda-lock.txt" in w["message"] for w in rec["warnings"])


def test_stale_lock_is_a_failed_install_with_the_fix(tmp_path):
    _, r = prep(tmp_path, report={}, analyze="failure", install_info={"result": "stale_lock", "lock_updated": False,
                                                                       "install": "uv.lock"})
    rec = finish(r)
    assert rec["status"] == "failed" and rec["exit_code"] is None
    w = [x for x in rec["warnings"] if x["code"] == "install_failed"]
    assert len(w) == 1 and "uv.lock" in w[0]["message"] and "oda lock" in w[0]["message"]


def test_unknown_install_result_is_not_trusted(tmp_path):
    _, r = prep(tmp_path, report={}, analyze="failure", install_info={"result": "<script>", "lock_updated": 1})
    codes = [x["code"] for x in finish(r)["warnings"]]
    assert "analyze_report_invalid" in codes and "install_failed" not in codes


def test_failed_setup_warns(tmp_path):
    _, r = prep(tmp_path, report={}, analyze="failure",
                install_info={"result": "ok", "lock_updated": False, "install": None},
                setup_info={"exit_code": 3, "timed_out": False, "command_seconds": 1.0})
    w = [x for x in finish(r)["warnings"] if x["code"] == "setup_failed"]
    assert len(w) == 1 and "3" in w[0]["message"] and "run.setup" in w[0]["message"]


def autolock(tmp_path, new_text, **kw):
    new = write(tmp_path / "handoff" / "lock" / "uv.lock", new_text)
    files = {"uv.lock": lock(("numpy", "2.3.5")), "pyproject.toml": "[project]\nname='p'\nversion='0'\n"}
    base = plan.make_plan(project(tmp_path), "", dry_run=False, keep=False, dev=False, **CTX)[0]["config"]
    return prep(tmp_path, out=outputs(tmp_path), files=files,
                plan_over={"install": "uv.lock", "config": {**base, "lock": "auto"}},
                install_info={"result": "ok", "lock_updated": True, "install": "uv.lock"}, new_lock=new, **kw)


def test_lock_auto_writes_the_updated_lock_for_commit(tmp_path):
    new = lock(("numpy", "2.3.5"), ("packaging", "24.1"))
    d, r = autolock(tmp_path, new)
    rec = finish(r)
    assert r.lock_commit == "uv.lock" and (d / "uv.lock").read_text() == new
    assert rec["reproducibility"]["label"] == "recorded" and "next run is locked" in rec["reproducibility"]["reason"]
    w = [x for x in rec["warnings"] if x["code"] == "lock_updated"]
    assert len(w) == 1 and "packaging" in w[0]["message"] and "numpy" not in w[0]["message"]


def test_lock_auto_refuses_what_is_not_a_lockfile(tmp_path):
    d, r = autolock(tmp_path, "#!/bin/sh\nrm -rf ~\n")
    rec = finish(r)
    assert r.lock_commit is None and (d / "uv.lock").read_text() == lock(("numpy", "2.3.5"))
    assert "lock_not_committed" in [x["code"] for x in rec["warnings"]]


def test_lock_auto_leaves_a_lock_someone_changed_meanwhile(tmp_path):
    d, r = autolock(tmp_path, lock(("numpy", "2.3.5"), ("packaging", "24.1")), lock_moved=True)
    rec = finish(r)
    assert r.lock_commit is None and "lock_not_committed" in [x["code"] for x in rec["warnings"]]


def test_lock_manual_never_writes_a_lock(tmp_path):
    new = write(tmp_path / "handoff" / "lock" / "uv.lock", lock(("x", "1")))
    _, r = prep(tmp_path, out=outputs(tmp_path), files={"uv.lock": lock(("numpy", "2.3.5"))},
                plan_over={"install": "uv.lock"}, new_lock=new,
                install_info={"result": "ok", "lock_updated": True, "install": "uv.lock"})
    assert r.lock_commit is None


def test_private_libraries_come_from_stage(tmp_path):
    libs = [{"repo": "you/yourlib", "url": LIB, "commit": "a" * 40, "ssh_url": "git@github.com:you/yourlib.git"}]
    _, r = prep(tmp_path, out=outputs(tmp_path), libraries=libs)
    assert finish(r)["private_libraries"] == [{"repo": "you/yourlib", "commit": "a" * 40}]
