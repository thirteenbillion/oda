"""ODA ships its own copy of a free font, so every figure
uses the same font on every run. It is now TeX Gyre Heros (Helvetica's design, GUST Font
License), replacing Liberation Sans. Written before the code, both times."""
import re
from pathlib import Path

from oda import runner, vendor

ROOT = Path(__file__).resolve().parents[1]
FONTS = ["texgyreheros-bold.otf", "texgyreheros-bolditalic.otf", "texgyreheros-italic.otf",
         "texgyreheros-regular.otf", "GUST-FONT-LICENSE.txt"]


def test_odas_copies_carry_the_fonts_and_licence(tmp_path):
    written = vendor.write(tmp_path)
    for f in FONTS:
        assert f".oda/src/oda/fonts/{f}" in written
    assert "GUST Font License" in (tmp_path / ".oda/src/oda/fonts/GUST-FONT-LICENSE.txt").read_text()
    reg = (tmp_path / ".oda/src/oda/fonts/texgyreheros-regular.otf").read_bytes()
    assert reg[:4] == b"OTTO" and len(reg) > 100_000      # an OpenType font file, not a stub
    assert not list((tmp_path / ".oda/src/oda/fonts").glob("Liberation*"))   # TeX Gyre Heros replaced it


def test_analyze_points_odas_fonts(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    r = runner.run_command('printf "%s" "$ODA_FONTS" > {out}/f', cwd=tmp_path, data=tmp_path, out=out,
                           config=None, timeout_s=30)
    assert r["exit_code"] == 0
    d = Path((out / "f").read_text())
    assert (d / "texgyreheros-regular.otf").is_file()


def nature_style_code():
    md = (ROOT / "skills/oda/references/figures.md").read_text()
    return re.search(r"```python\n(.*?)```", md, re.S).group(1)


def test_the_figure_code_uses_odas_font_and_embeds_it(tmp_path, monkeypatch):
    monkeypatch.setenv("ODA_FONTS", str(ROOT / "client/src/oda/fonts"))
    ns = {}
    exec(nature_style_code(), ns)
    assert ns["nature_style"]() == "TeX Gyre Heros"
    from matplotlib import font_manager
    ours = {str(ROOT / "client/src/oda/fonts" / f) for f in FONTS[:4]}
    assert ours <= {f.fname for f in font_manager.fontManager.ttflist}
    plt = ns["plt"]
    fig, ax = plt.subplots(figsize=(ns["SINGLE"], ns["SINGLE"] * 0.7), layout="constrained")
    ax.plot([0, 1], [0, 1])
    ax.set_xlabel("Current (nA)")
    ax.set_ylabel("$c$ (nM)", style="italic")
    ax.text(0.5, 0.5, "n = 3", style="italic")
    ax.text(0.2, 0.8, "a", style="italic", fontweight="bold")
    ns["save"](fig, tmp_path, "t")
    pdf = (tmp_path / "t.pdf").read_bytes()
    assert b"TeXGyreHeros-Regular" in pdf and b"TeXGyreHeros-Italic" in pdf   # italic text uses the italic face
    assert b"TeXGyreHeros-BoldItalic" in pdf
    assert b"Liberation" not in pdf and b"DejaVu" not in pdf


def test_the_skill_carries_the_same_files():
    for f in FONTS:
        a = (ROOT / "client/src/oda/fonts" / f).read_bytes()
        b = (ROOT / "skills/oda/fonts" / f).read_bytes()
        assert a == b, f"skills/oda/fonts/{f} is a copy of client/src/oda/fonts/{f}: copy it again"
