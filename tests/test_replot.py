"""Figures as attachments in a chat, redrawn from their table.
Written before the code."""
import csv
import re
import subprocess
import sys
from pathlib import Path

from test_run_modules import outputs, prep, write

ROOT = Path(__file__).resolve().parents[1]
CODE = re.search(r"```python\n(.*?)```", (ROOT / "skills/oda/references/figures.md").read_text(), re.S).group(1)
TEMPLATE = ROOT / "skills/oda/scripts/analysis_template.py"


def figure_code():
    ns = {}
    exec(CODE, ns)
    ns["nature_style"](font_dir=str(ROOT / "client/src/oda/fonts"))
    return ns


def test_save_writes_the_table(tmp_path):
    ns = figure_code()
    rows = [{"dose_nM": 100, "current_nA": 1.5}, {"dose_nM": 500, "current_nA": 7.25}]
    fig, ax = ns["plt"].subplots(figsize=(ns["SINGLE"], ns["SINGLE"] * 0.7), layout="constrained")
    ax.plot([r["dose_nM"] for r in rows], [r["current_nA"] for r in rows])
    ns["save"](fig, tmp_path, "cal", data=rows)
    assert {p.name for p in tmp_path.iterdir()} == {"cal.png", "cal.pdf", "cal.data.csv"}
    got = list(csv.DictReader(open(tmp_path / "cal.data.csv")))
    assert got == [{"dose_nM": "100", "current_nA": "1.5"}, {"dose_nM": "500", "current_nA": "7.25"}]
    plain = tmp_path / "plain"
    plain.mkdir()
    fig2, _ = ns["plt"].subplots()
    ns["save"](fig2, plain, "p")
    assert {p.name for p in plain.iterdir()} == {"p.png", "p.pdf"}


def test_the_table_is_committed_beside_its_figure(tmp_path):
    o = outputs(tmp_path)
    write(o / "figs/cal.png", "fig")
    write(o / "figs/cal.data.csv", "a,b\n1,2\n")
    write(o / "lonely.data.csv", "a\n1\n")
    d, r = prep(tmp_path, out=o)
    got = {c["path"] for c in r.record["outputs"]["committed"]}
    assert {"figs/cal.png", "figs/cal.data.csv"} <= got
    assert "lonely.data.csv" not in got


def test_template_runs_and_replots_from_tables_alone(tmp_path):
    text = TEMPLATE.read_text()
    assert CODE in text, "analysis_template.py must carry figures.md's code verbatim"
    data = tmp_path / "data"
    data.mkdir()
    (data / "points.csv").write_text("dose_nM,current_nA\n100,1.0\n250,2.6\n500,5.1\n1000,9.8\n")
    out = tmp_path / "out"
    out.mkdir()
    env = {"ODA_FONTS": str(ROOT / "client/src/oda/fonts"), "MPLBACKEND": "Agg", "PATH": "/usr/bin:/bin"}
    r = subprocess.run([sys.executable, str(TEMPLATE), "--data", str(data), "--out", str(out)],
                       capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr
    made = {p.name for p in out.rglob("*") if p.is_file()}
    tables = {n for n in made if n.endswith(".data.csv")}
    assert tables and all(n.replace(".data.csv", ".png") in made and n.replace(".data.csv", ".pdf") in made
                          for n in tables)
    again = tmp_path / "again"
    again.mkdir()
    r = subprocess.run([sys.executable, str(TEMPLATE), "--replot", str(out), "--out", str(again)],
                       capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr
    remade = {p.name for p in again.rglob("*") if p.is_file()}
    for t in tables:
        stem = t[: -len(".data.csv")]
        assert {f"{stem}.png", f"{stem}.pdf"} <= remade
