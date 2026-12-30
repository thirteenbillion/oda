"""A warning when ODA's own files were edited. Written before the code."""

from oda import record, vendor
from test_run_modules import RR, prep


def test_untouched_copies_say_nothing(tmp_path):
    vendor.write(tmp_path)
    assert (tmp_path / ".oda/MANIFEST.json").is_file()
    assert record.oda_files_edited(tmp_path) == []


def test_an_edit_is_named(tmp_path):
    vendor.write(tmp_path)
    (tmp_path / ".oda/src/oda/record.py").write_text("# changed\n")
    wf = tmp_path / ".github/workflows/oda-stage.yml"
    wf.write_text(wf.read_text() + "# a hand edit\n")
    (tmp_path / ".oda/src/oda/plan.py").unlink()
    (tmp_path / ".oda/src/oda/extra.py").write_text("x = 1\n")
    edited = record.oda_files_edited(tmp_path)
    assert edited == [".github/workflows/oda-stage.yml (changed)", ".oda/src/oda/extra.py (added)",
                      ".oda/src/oda/plan.py (missing)", ".oda/src/oda/record.py (changed)"]
    w = record.oda_files_warning(edited)
    assert w["code"] == "oda_files_edited" and "record.py" in w["message"] and "oda init" in w["message"]


def test_no_manifest_no_claim(tmp_path):
    vendor.write(tmp_path)
    (tmp_path / ".oda/MANIFEST.json").unlink()
    (tmp_path / ".oda/src/oda/record.py").write_text("# changed\n")
    assert record.oda_files_edited(tmp_path) == []
    assert record.oda_files_edited(tmp_path / "nothing-here") == []


def test_the_warning_reaches_the_record(tmp_path):
    d, r = prep(tmp_path, oda_edits=[".oda/src/oda/record.py (changed)"])
    assert any(w["code"] == "oda_files_edited" for w in r.record["warnings"])
    rec = record.finish(r, archive=None, release=None, record_seconds=1.0)
    errs = [f"{list(e.path)}: {e.message}" for e in RR.iter_errors(rec)]
    assert not errs, errs
    _, clean = prep(tmp_path / "again", oda_edits=[])
    assert not any(w["code"] == "oda_files_edited" for w in clean.record["warnings"])
