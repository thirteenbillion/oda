"""run_record v1: what every run writes, and which job vouches for each field.

Fields reported by analyze are only as trustworthy as the user's dependencies;
fields from stage and record are ODA's own. The schema marks every field with x-source.
"""
import copy
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from oda.validate import load_schema

EXAMPLE = json.loads((Path(__file__).parent / "fixtures" / "run_record_example.json").read_text())
SCHEMA = load_schema("run_record")
V = Draft202012Validator(SCHEMA)


def test_schema_is_valid_json_schema():
    Draft202012Validator.check_schema(SCHEMA)


def test_example_record_validates():
    errs = [f"{list(e.path)}: {e.message}" for e in V.iter_errors(EXAMPLE)]
    assert not errs, errs


def test_every_field_names_the_job_that_writes_it():
    def walk(node, path):
        for name, sub in node.get("properties", {}).items():
            here = f"{path}.{name}" if path else name
            assert sub.get("x-source") in ("stage", "analyze", "record"), f"{here}: x-source missing or wrong"
            walk(sub, here)
            items = sub.get("items")
            if isinstance(items, dict):
                walk(items, here + "[]")
    walk(SCHEMA, "")


def test_analyze_reported_fields_are_the_untrusted_ones():
    """Only what the user's environment reports comes from analyze."""
    from_analyze = sorted(k for k, v in SCHEMA["properties"].items() if v["x-source"] == "analyze")
    assert from_analyze == ["exit_code", "packages", "runner"]


@pytest.mark.parametrize("field", sorted(SCHEMA["required"]))
def test_required_fields_are_required(field):
    bad = copy.deepcopy(EXAMPLE)
    del bad[field]
    assert not V.is_valid(bad)


@pytest.mark.parametrize("label", ["locked", "recorded", "dev"])
def test_the_three_reproducibility_labels(label):
    rec = copy.deepcopy(EXAMPLE)
    rec["reproducibility"]["label"] = label
    assert V.is_valid(rec)


def test_unknown_label_rejected():
    rec = copy.deepcopy(EXAMPLE)
    rec["reproducibility"]["label"] = "maybe"
    assert not V.is_valid(rec)


@pytest.mark.parametrize("status", ["success", "failed", "timeout", "cancelled"])
def test_statuses(status):
    rec = copy.deepcopy(EXAMPLE)
    rec["status"] = status
    assert V.is_valid(rec)


def test_a_failed_run_with_no_analyze_output_still_validates():
    """Record always runs, so a record for a run whose analyze never started
    must still be writable."""
    rec = copy.deepcopy(EXAMPLE)
    rec.update(status="failed", exit_code=None, runner=None, packages=[])
    rec["timings"].update(analyze_seconds=None, command_seconds=None)
    rec["outputs"].update(files_written=None, committed=[], committed_bytes=0, archive=None)
    assert V.is_valid(rec), [e.message for e in V.iter_errors(rec)]


def test_short_commit_rejected():
    rec = copy.deepcopy(EXAMPLE)
    rec["repo"]["commit"] = "8e0265c"
    assert not V.is_valid(rec)


def test_record_paths_cannot_escape_the_results_dir():
    rec = copy.deepcopy(EXAMPLE)
    rec["outputs"]["committed"][0]["path"] = "../../.github/workflows/x.yml"
    assert not V.is_valid(rec)


def test_archive_lists_what_it_holds():
    """A reader of the record alone can say what went to the archive."""
    rec = copy.deepcopy(EXAMPLE)
    del rec["outputs"]["archive"]["files"]
    assert not V.is_valid(rec)
