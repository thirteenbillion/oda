"""The oda skill inside each project repo. Written before the code."""
import subprocess
import sys
import zipfile
from pathlib import Path

from oda import record, vendor

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills/oda"


def expected():
    files = ["SKILL.md"] + [p.relative_to(SKILL).as_posix() for p in sorted((SKILL / "references").glob("*.md"))]
    files += [p.relative_to(SKILL).as_posix() for p in sorted((SKILL / "scripts").glob("*.py"))]
    return files


def check(repo, written=None):
    for rel in expected():
        dst = repo / ".claude/skills/oda" / rel
        assert dst.read_bytes() == (SKILL / rel).read_bytes(), rel
        if written is not None:
            assert f".claude/skills/oda/{rel}" in written
    copied = [p.relative_to(repo / ".claude/skills/oda").as_posix()
              for p in (repo / ".claude/skills/oda").rglob("*") if p.is_file()]
    assert not [c for c in copied if c.startswith(("evals/", "fonts/")) or "__pycache__" in c], copied


def test_init_copies(tmp_path):
    written = vendor.write(tmp_path)
    check(tmp_path, written)
    import json
    manifest = json.loads((tmp_path / ".oda/MANIFEST.json").read_text())["files"]
    assert ".claude/skills/oda/SKILL.md" in manifest


def test_template(tmp_path):
    vendor.write_template(tmp_path)
    check(tmp_path)


def test_the_wheel_carries_the_skill(tmp_path):
    r = subprocess.run(["uv", "build", "-q", "--wheel", "--out-dir", str(tmp_path), str(ROOT / "client")],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    names = zipfile.ZipFile(next(tmp_path.glob("*.whl"))).namelist()
    for rel in expected():
        assert f"oda/_vendor/skill/{rel}" in names, rel
    assert not [n for n in names if n.startswith("oda/_vendor/skill/") and ("evals/" in n or "fonts/" in n)]


def test_an_edit_is_reported(tmp_path):
    vendor.write(tmp_path)
    p = tmp_path / ".claude/skills/oda/SKILL.md"
    p.write_text(p.read_text() + "\nmy note\n")
    assert ".claude/skills/oda/SKILL.md (changed)" in record.oda_files_edited(tmp_path)


def test_a_skill_odas_did_not_write_is_left_alone(tmp_path):
    # Found refreshing an existing project: its own .claude/skills/oda/SKILL.md (an older skill, kept
    # byte-identical to the author's account and shipped publicly) must not be replaced.
    own = tmp_path / ".claude/skills/oda/SKILL.md"
    own.parent.mkdir(parents=True)
    own.write_text("my own skill\n")
    notes = []
    written = vendor.write(tmp_path, note=notes.append)
    assert own.read_text() == "my own skill\n"
    assert not [w for w in written if w.startswith(".claude/")]
    assert notes and ".claude/skills/oda" in notes[0]
    assert record.oda_files_edited(tmp_path) == []
    # A skill ODA wrote earlier is refreshed as usual.
    fresh = tmp_path / "fresh"
    vendor.write(fresh)
    (fresh / ".claude/skills/oda/SKILL.md").write_text("stale\n")
    vendor.write(fresh)
    assert (fresh / ".claude/skills/oda/SKILL.md").read_bytes() == (SKILL / "SKILL.md").read_bytes()


def test_a_skill_identical_to_odas_is_odas(tmp_path):
    # An existing project may get the new skill copied in by hand before its ODA copies are refreshed;
    # the refresh must then take it over (and track it), not leave it untracked.
    for rel in expected():
        dst = tmp_path / ".claude/skills/oda" / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes((SKILL / rel).read_bytes())
    written = vendor.write(tmp_path, note=lambda m: None)
    assert ".claude/skills/oda/SKILL.md" in written
