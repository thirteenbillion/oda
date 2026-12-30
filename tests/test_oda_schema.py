"""oda.yml v1: the schema and the validator users meet first.

Written before the validator. Every case comes from oda.yml's fields and their traps, or
from a mistake a non-programmer is likely to make. Each error must name the
field, say what was expected, and give an example.
"""
from pathlib import Path

import pytest

from oda.validate import validate_text, load_schema

HERE = Path(__file__).parent
GUIDE = (HERE / "fixtures" / "guide_example.yml").read_text(encoding="utf-8")
MINIMAL = """\
oda: 1
name: toy
run:
  command: python run.py --out {out}
data:
  source: none
"""


def errors(text):
    return [p for p in validate_text(text).problems if p.severity == "error"]


def warnings(text):
    return [p for p in validate_text(text).problems if p.severity == "warning"]


def only_error(text):
    errs = errors(text)
    assert len(errs) == 1, [e.render() for e in errs]
    return errs[0]


# ---- what must pass ------------------------------------------------------------------

def test_guide_example_is_valid():
    r = validate_text(GUIDE)
    assert r.ok, [p.render() for p in r.problems]


def test_minimal_file_is_valid_and_defaults_are_filled():
    r = validate_text(MINIMAL)
    assert r.ok, [p.render() for p in r.problems]
    c = r.config
    assert c["run"]["python"] == "3.11"
    assert c["run"]["timeout_minutes"] == 350          # the most ODA allows
    assert c["lock"] == "manual"
    assert c["outputs"]["commit_max_mb"] == 25
    assert c["outputs"]["commit_max_file_mb"] == 50
    assert c["outputs"]["retention_days"] == 90
    assert c["outputs"]["keep"] is False
    assert c["data"]["include"] == ["**"]
    assert c["dev"] is False
    assert list(c["profiles"]) == ["default"]


def test_profile_order_is_kept_so_the_first_is_the_default():
    r = validate_text(GUIDE)
    assert list(r.config["profiles"]) == ["quick", "full"]
    assert r.default_profile == "quick"


# ---- the YAML traps the guide warns about --------------------------------------------

def test_unquoted_python_version_is_caught_with_the_reason():
    e = only_error(MINIMAL.replace("  command:", '  python: 3.10\n  command:'))
    assert e.field == "run.python"
    assert e.line == 4
    assert "3.1" in e.message and "quote" in (e.message + e.expected).lower()
    assert e.example == 'python: "3.11"'


def test_tabs_are_caught_with_a_line_number():
    e = only_error(MINIMAL.replace("  source: none", "\tsource: none"))
    assert e.line == 6
    assert "tab" in e.message.lower()
    assert "spaces" in e.expected.lower()


def test_duplicate_keys_are_an_error_not_silently_the_last_one():
    e = only_error(MINIMAL + "data:\n  source: drive\n")
    assert e.field == "data"
    assert e.line == 7
    assert "twice" in e.message or "more than once" in e.message


def test_yes_no_on_off_are_explained():
    e = only_error(MINIMAL + "lock: off\n")
    assert e.field == "lock"
    assert "true/false" in e.message or "false" in e.message.lower()
    assert "quote" in (e.message + e.expected).lower()


# ---- ordinary mistakes ---------------------------------------------------------------

def test_typo_in_a_field_name_suggests_the_right_one():
    e = only_error(MINIMAL.replace("  command:", "  comand:"))
    assert e.field == "run.comand"
    assert "run.command" in e.message or "command" in e.message
    assert "did you mean" in e.message.lower()


def test_missing_required_field():
    e = only_error(MINIMAL.replace("data:\n  source: none\n", ""))
    assert e.field == "data"
    assert "missing" in e.message.lower()


def test_unknown_data_source():
    e = only_error(MINIMAL.replace("source: none", "source: dropbox"))
    assert e.field == "data.source"
    for word in ("drive", "repo", "none"):
        assert word in e.expected


def test_unsupported_format_version():
    e = only_error(MINIMAL.replace("oda: 1", "oda: 2"))
    assert e.field == "oda"
    assert "1" in e.expected


def test_timeout_over_six_hours():
    e = only_error(MINIMAL.replace("  command:", "  timeout_minutes: 400\n  command:"))
    assert e.field == "run.timeout_minutes"
    assert "360" in e.expected


def test_retention_over_ninety_days():
    e = only_error(MINIMAL + "outputs:\n  retention_days: 120\n")
    assert e.field == "outputs.retention_days"
    assert "90" in e.expected


def test_expect_files_backwards():
    e = only_error(MINIMAL.replace("source: none", "source: drive\n  expect_files: [5000, 50]"))
    assert e.field == "data.expect_files"
    assert "smaller" in e.message.lower() or "first" in e.message.lower()


def test_single_file_cap_above_githubs_hard_limit():
    e = only_error(MINIMAL + "outputs:\n  commit_max_file_mb: 150\n")
    assert e.field == "outputs.commit_max_file_mb"
    assert "100" in e.expected


def test_unknown_placeholder_in_command():
    e = only_error(MINIMAL.replace("{out}", "{output}"))
    assert e.field == "run.command"
    assert "{output}" in e.message and "{out}" in e.message


def test_windows_backslash_path():
    e = only_error(MINIMAL + "profiles:\n  quick:\n    config: configs\\quick.yml\n")
    assert e.field == "profiles.quick.config"
    assert "/" in e.expected


def test_path_escaping_the_repo():
    e = only_error(MINIMAL + "profiles:\n  quick:\n    config: ../secrets.yml\n")
    assert e.field == "profiles.quick.config"


def test_commit_pattern_into_github_folder_is_refused():
    e = only_error(MINIMAL + 'outputs:\n  commit: ["../.github/workflows/x.yml"]\n')
    assert e.field.startswith("outputs.commit")


def test_bad_schedule():
    e = only_error(MINIMAL + "schedule: every tuesday\n")
    assert e.field == "schedule"
    assert "weekly" in e.expected and "cron" in e.expected.lower()


def test_valid_cron_schedule():
    assert validate_text(MINIMAL + 'schedule: "17 6 * * 1"\n').ok


def test_private_library_must_be_owner_slash_repo():
    e = only_error(MINIMAL.replace("  command:", '  private_libraries: ["https://github.com/you/lib"]\n  command:'))
    assert e.field.startswith("run.private_libraries")
    assert "owner/repo" in e.expected or "you/yourlib" in e.example


def test_profile_name_with_spaces():
    e = only_error(MINIMAL + "profiles:\n  my profile:\n    config: c.yml\n")
    assert e.field.startswith("profiles")


def test_empty_file():
    e = only_error("")
    assert "empty" in e.message.lower()


def test_not_a_mapping():
    e = only_error("- just\n- a list\n")
    assert "oda: 1" in e.example


# ---- warnings, which do not stop a run -------------------------------------------------

def test_config_profiles_but_command_ignores_config_warns():
    w = warnings(MINIMAL + "profiles:\n  quick:\n    config: configs/quick.yml\n")
    assert any(p.field == "run.command" and "{config}" in p.message for p in w)


def test_data_placeholder_with_no_data_warns():
    w = warnings(MINIMAL.replace("{out}", "{out} --data {data}"))
    assert any("{data}" in p.message for p in w)


def test_drive_without_expect_files_warns():
    w = warnings(MINIMAL.replace("source: none", "source: drive"))
    assert any(p.field == "data.expect_files" for p in w)


# ---- the contract on every message ---------------------------------------------------

BAD = [
    MINIMAL.replace("  command:", "  python: 3.10\n  command:"),
    MINIMAL.replace("  source: none", "\tsource: none"),
    MINIMAL + "data:\n  source: drive\n",
    MINIMAL.replace("  command:", "  comand:"),
    MINIMAL.replace("data:\n  source: none\n", ""),
    MINIMAL.replace("source: none", "source: dropbox"),
    MINIMAL + "outputs:\n  retention_days: 120\n",
    MINIMAL + "schedule: every tuesday\n",
    MINIMAL + "lock: off\n",
    "",
    "- a list\n",
    "oda: 1\nname: x\nrun: hello\ndata:\n  source: none\n",
]


@pytest.mark.parametrize("text", BAD)
def test_every_error_names_field_expected_and_example(text):
    errs = errors(text)
    assert errs
    for e in errs:
        assert e.field, e.render()
        assert e.expected, e.render()
        assert e.example, e.render()
        out = e.render()
        assert "Expected:" in out and "Example:" in out


def test_every_schema_property_carries_help_text():
    """So the validator can always say what was expected and give an example."""
    def walk(node, path):
        for name, sub in node.get("properties", {}).items():
            here = f"{path}.{name}" if path else name
            assert sub.get("x-expected"), f"{here} has no x-expected"
            assert sub.get("x-example"), f"{here} has no x-example"
            walk(sub, here)
        extra = node.get("additionalProperties")
        if isinstance(extra, dict):
            walk(extra, path + ".<name>")
    walk(load_schema("oda"), "")


# ---- repo data must say which files -----------------------

def test_repo_source_requires_include():
    e = only_error(MINIMAL.replace("source: none", "source: repo"))
    assert e.field == "data.include"
    assert "repo" in e.message and "whole" in e.message
    assert e.example.startswith("include:")


def test_repo_source_with_include_is_valid():
    assert validate_text(MINIMAL.replace("source: none", 'source: repo\n  include: ["data/**"]')).ok


def test_drive_source_still_defaults_include_to_everything():
    r = validate_text(MINIMAL.replace("source: none", "source: drive\n  expect_files: [1, 10]"))
    assert r.ok and r.config["data"]["include"] == ["**"]
