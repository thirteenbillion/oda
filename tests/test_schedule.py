"""An analysis scheduled from a chat. Written before the code."""
import re
from pathlib import Path

import pytest
import yaml

from oda import record, schedule, vendor

ROOT = Path(__file__).resolve().parents[1]


# ---- the cron ----

@pytest.mark.parametrize("cron,runs", [
    ("17 6 * * *", 31),          # daily
    ("17 6 * * 1", 4),           # Mondays in the reference month (December 2026)
    ("17 6 1 * *", 1),           # the 1st of each month
    ("17 6 * * 1-5", 23),        # weekdays
    ("0 */6 * * *", 124),        # every six hours
    ("5 6,18 * * *", 62),        # twice a day
    ("17 6 1,15 * 1", 6),        # dom and dow both set: either matches (cron's rule)
])
def test_runs_per_month(cron, runs):
    assert schedule.runs_per_month(cron) == runs


@pytest.mark.parametrize("cron,field", [
    ("17 6 * *", "five fields"),
    ("61 6 * * *", "minute"),
    ("17 24 * * *", "hour"),
    ("17 6 32 * *", "day of month"),
    ("17 6 * 13 *", "month"),
    ("17 6 * * 8", "day of week"),
    ("17 6 * * mon", "day of week"),
])
def test_bad_cron_names_the_field(cron, field):
    with pytest.raises(schedule.ScheduleError) as e:
        schedule.check_cron(cron)
    msg = str(e.value)
    assert field in msg and "Example" in msg


# ---- what is refused ----

def test_more_often_than_hourly_is_refused():
    with pytest.raises(schedule.ScheduleError) as e:
        schedule.check_cron("*/15 * * * *")
    assert "hour" in str(e.value) and "Example" in str(e.value)
    schedule.check_cron("0 * * * *")          # hourly is the limit, allowed


def test_names_and_targets():
    with pytest.raises(schedule.ScheduleError):
        schedule.workflow("bad name", "17 6 * * *", analysis="x")
    with pytest.raises(schedule.ScheduleError):
        schedule.workflow("ok", "17 6 * * *")                       # neither
    with pytest.raises(schedule.ScheduleError):
        schedule.workflow("ok", "17 6 * * *", analysis="a", profile="p")   # both
    with pytest.raises(schedule.ScheduleError):
        schedule.workflow("ok", "17 6 * * *", analysis="../x")


# ---- the workflow file ----

def declared_secrets():
    run = yaml.safe_load((ROOT / ".github/workflows/run.yml").read_text())
    return sorted(run[True]["workflow_call"]["secrets"])    # PyYAML reads `on:` as True


def test_the_file_calls_odas_run_with_its_secrets_by_name():
    text = schedule.workflow("monthly-summary", "17 6 1 * *", analysis="2026-11-28_summary")
    wf = yaml.safe_load(text)
    assert text.startswith("#") and "UTC" in text.split("\n\n")[0]
    assert wf[True]["schedule"] == [{"cron": "17 6 1 * *"}] and "workflow_dispatch" in wf[True]
    job = wf["jobs"]["run"]
    assert job["uses"] == "./.github/workflows/oda-run.yml"
    assert job["with"] == {"analysis": "2026-11-28_summary"}
    assert job["permissions"] == {"contents": "write", "actions": "write"}
    assert sorted(job["secrets"]) == declared_secrets()          # never `secrets: inherit`
    assert all(v == "${{ secrets.%s }}" % k for k, v in job["secrets"].items())
    assert wf["permissions"] == {}


def test_a_profile_can_be_scheduled_too():
    wf = yaml.safe_load(schedule.workflow("weekly-full", "17 6 * * 1", profile="full"))
    assert wf["jobs"]["run"]["with"] == {"profile": "full"}


def test_path():
    assert schedule.path("monthly-summary") == ".github/workflows/schedule-monthly-summary.yml"


# ---- the link ----

def test_link():
    url = schedule.link("you/proj", "main", "monthly-summary", schedule.workflow("monthly-summary", "17 6 1 * *", analysis="a"))
    assert url.startswith("https://github.com/you/proj/new/main?filename=.github%2Fworkflows%2Fschedule-monthly-summary.yml&value=")
    assert len(url) < 8000


def test_the_script_prints_a_summary(capsys):
    assert schedule.main(["--repo", "you/proj", "--name", "monthly-summary", "--cron", "17 6 1 * *",
                          "--analysis", "2026-11-28_summary"]) == 0
    out = capsys.readouterr().out
    assert "https://github.com/you/proj/new/main?" in out and "1 run" in out and "UTC" in out
    assert schedule.main(["--repo", "you/proj", "--name", "x", "--cron", "*/5 * * * *", "--profile", "quick"]) == 1


# ---- the skill's copy ----

def test_the_skill_carries_the_same_code():
    a = (ROOT / "client/src/oda/schedule.py").read_bytes()
    b = (ROOT / "skills/oda/scripts/make_schedule.py").read_bytes()
    assert a == b, "skills/oda/scripts/make_schedule.py is a copy of client/src/oda/schedule.py: copy it again"
    assert not re.search(rb"^\s*(from|import) (oda|\.)", a, re.M), "must run with the standard library alone"


# ---- a schedule is the user's file, not ODA's ----

def test_not_an_edit_of_odas_files(tmp_path):
    vendor.write(tmp_path)
    (tmp_path / schedule.path("monthly-summary")).write_text(schedule.workflow("monthly-summary", "17 6 1 * *", analysis="a"))
    assert record.oda_files_edited(tmp_path) == []


def test_oda_schedule_writes_the_file_in_a_repo(tmp_path, monkeypatch):
    import subprocess
    from oda import cli
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    monkeypatch.chdir(tmp_path)
    assert cli.main(["schedule", "--name", "weekly", "--cron", "17 6 * * 1", "--profile", "quick"]) == 0
    assert "profile: quick" in (tmp_path / ".github/workflows/schedule-weekly.yml").read_text()
