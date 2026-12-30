"""A command per profile. Written before the code."""
from oda import plan
from oda.validate import validate_text
from test_run_modules import CTX, project, write

BASE = """oda: 1
name: t
run:
  command: python run.py --out {out} --config {config}
profiles:
  quick:
    config: configs/quick.yml
  sweep:
    command: python pipeline/sweep.py --data {data} --out {out} --config {config}
    config: configs/sweep.yml
data:
  source: none
"""


def test_schema():
    r = validate_text(BASE)
    assert r.ok, [p.render() for p in r.problems]
    bad = validate_text(BASE.replace("    command: python pipeline/sweep.py --data {data} --out {out} --config {config}\n",
                                     '    command: ""\n'))
    assert any(p.field == "profiles.sweep.command" and p.severity == "error" for p in bad.problems)


def test_plan_uses_the_profiles_command(tmp_path):
    d = project(tmp_path, BASE)
    write(d / "configs/quick.yml", "a: 1\n")
    write(d / "configs/sweep.yml", "a: 2\n")
    p, _ = plan.make_plan(d, "sweep", dry_run=False, keep=False, dev=False, **CTX)
    assert p["config"]["run"]["command"].startswith("python pipeline/sweep.py")
    q, _ = plan.make_plan(d, "quick", dry_run=False, keep=False, dev=False, **CTX)
    assert q["config"]["run"]["command"] == "python run.py --out {out} --config {config}"
    write(d / "analyses/2026-11-29_x/run.py", "print(1)\n")
    a, _ = plan.make_plan(d, "", dry_run=False, keep=False, dev=False, analysis="analyses/2026-11-29_x", **CTX)
    assert "cp run.py" in a["config"]["run"]["command"]


def test_placeholders_are_checked_per_profile():
    r = validate_text(BASE.replace("--data {data} --out {out} --config {config}\n    config: configs/sweep.yml",
                                   "--data {dta} --out {out} --config {config}\n    config: configs/sweep.yml"))
    assert any(p.field == "profiles.sweep.command" and "{data}" in p.message for p in r.problems)
    no_cfg = BASE.replace("--data {data} --out {out} --config {config}\n    config: configs/sweep.yml",
                          "--data {data} --out {out}\n    config: configs/sweep.yml")
    w = [p for p in validate_text(no_cfg).problems if "{config}" in p.message and p.severity == "warning"]
    assert len(w) == 1 and w[0].field == "profiles.sweep.command"
    assert not [p for p in validate_text(BASE).problems if "{config}" in p.message]
