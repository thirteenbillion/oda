"""Dependency unit tests: labels, oda-lock.txt, version changes, lock updates,
private libraries in uv.lock. Written before oda.deps and oda.libraries."""
import json
from pathlib import Path

import pytest

from oda import deps, libraries

LIB = "https://github.com/you/yourlib"
SHA = "a13d6dbfef524cc2475fdec03d569973b914431e"


def pkg(name, version, source="index", url=None, commit=None):
    return {"name": name, "version": version, "source": source, "url": url, "commit": commit}


def lock(*pkgs, extra=""):
    out = ["version = 1", "revision = 3", 'requires-python = ">=3.11"', ""]
    for name, version, src in pkgs:
        out += ["[[package]]", f'name = "{name}"', f'version = "{version}"', f"source = {src}", ""]
    return "\n".join(out) + extra


PYPI = '{ registry = "https://pypi.org/simple" }'


def write(d: Path, files: dict):
    for k, v in files.items():
        (d / k).parent.mkdir(parents=True, exist_ok=True)
        (d / k).write_text(v)
    return d


# ---- which dependency file ----

def test_install_default_prefers_uv_lock(tmp_path):
    write(tmp_path, {"uv.lock": lock(), "requirements.txt": "numpy\n"})
    assert deps.resolve_install({"run": {}, "lock": "manual"}, tmp_path) == "uv.lock"


def test_install_default_falls_back_to_requirements(tmp_path):
    write(tmp_path, {"requirements.txt": "numpy\n"})
    assert deps.resolve_install({"run": {}, "lock": "manual"}, tmp_path) == "requirements.txt"


def test_install_lock_auto_with_only_pyproject_makes_a_lock(tmp_path):
    write(tmp_path, {"pyproject.toml": "[project]\nname='x'\nversion='0'\n"})
    assert deps.resolve_install({"run": {}, "lock": "auto"}, tmp_path) == "uv.lock"
    assert deps.resolve_install({"run": {}, "lock": "manual"}, tmp_path) is None


def test_install_explicit_wins(tmp_path):
    assert deps.resolve_install({"run": {"install": "env/reqs.txt"}, "lock": "manual"}, tmp_path) == "env/reqs.txt"


# ---- requirements parsing ----

def test_requirements_pins_and_gaps():
    pins, loose, moving = deps.parse_requirements(
        "# comment\nnumpy==2.1.0\nPackaging == 24.1 ; python_version > '3'\n"
        "scipy>=1\nmatplotlib\n"
        f"yourlib @ git+{LIB}@{SHA}\n"
        f"other @ git+{LIB}2@main\n"
        "third @ git+https://github.com/x/third\n"
        "--index-url https://example.org/simple\n"
        "six==1.16.0 --hash=sha256:" + "0" * 64 + "\n")
    assert pins == {"numpy": ("==", "2.1.0"), "packaging": ("==", "24.1"), "yourlib": ("git", SHA),
                    "six": ("==", "1.16.0")}
    assert loose == ["scipy", "matplotlib"]
    assert moving == ["other", "third"]


# ---- labels ----

def test_label_dev_flag_wins(tmp_path):
    write(tmp_path, {"uv.lock": lock(("numpy", "2.1.0", PYPI))})
    r = deps.label(dev=True, install="uv.lock", project_dir=tmp_path, packages=[pkg("numpy", "2.1.0")])
    assert r["label"] == "dev" and "marked dev" in r["reason"] and r["lockfile"] == "uv.lock"


def test_label_locked_from_uv_lock(tmp_path):
    write(tmp_path, {"uv.lock": lock(("numpy", "2.1.0", PYPI))})
    r = deps.label(dev=False, install="uv.lock", project_dir=tmp_path, packages=[pkg("numpy", "2.1.0")])
    assert r == {"label": "locked", "reason": r["reason"], "lockfile": "uv.lock"}
    assert "uv.lock" in r["reason"]


def test_label_uv_lock_with_an_extra_package_is_recorded(tmp_path):
    """Something installed beside the lock (run.setup, say) means a rerun may not match."""
    write(tmp_path, {"uv.lock": lock(("numpy", "2.1.0", PYPI))})
    r = deps.label(dev=False, install="uv.lock", project_dir=tmp_path,
                   packages=[pkg("numpy", "2.1.0"), pkg("rich", "13.0")])
    assert r["label"] == "recorded" and "rich" in r["reason"]


def test_label_uv_lock_never_dev_even_with_a_branch_source(tmp_path):
    write(tmp_path, {"uv.lock": lock(("yourlib", "0.1.0", f'{{ git = "{LIB}?rev=main#{SHA}" }}')),
                     "pyproject.toml": f'[project]\nname="p"\nversion="0"\ndependencies=["yourlib"]\n'
                                       f'[tool.uv.sources]\nyourlib = {{ git = "{LIB}", branch = "main" }}\n'})
    r = deps.label(dev=False, install="uv.lock", project_dir=tmp_path,
                   packages=[pkg("yourlib", "0.1.0", "git", LIB, SHA)])
    assert r["label"] == "locked"


def test_label_lock_updated_is_recorded(tmp_path):
    write(tmp_path, {"uv.lock": lock(("numpy", "2.1.0", PYPI))})
    r = deps.label(dev=False, install="uv.lock", project_dir=tmp_path, packages=[pkg("numpy", "2.1.0")],
                   lock_updated=True)
    assert r["label"] == "recorded" and "updated uv.lock" in r["reason"] and "next run" in r["reason"]


def test_label_exact_pins_locked(tmp_path):
    write(tmp_path, {"requirements.txt": "numpy==2.1.0\npackaging==24.1\n"})
    r = deps.label(dev=False, install="requirements.txt", project_dir=tmp_path,
                   packages=[pkg("numpy", "2.1.0"), pkg("packaging", "24.1")])
    assert r["label"] == "locked" and r["lockfile"] == "requirements.txt" and "pinned exactly" in r["reason"]


def test_label_pins_missing_a_transitive_package_is_recorded(tmp_path):
    write(tmp_path, {"requirements.txt": "matplotlib==3.9.0\n"})
    r = deps.label(dev=False, install="requirements.txt", project_dir=tmp_path,
                   packages=[pkg("matplotlib", "3.9.0"), pkg("numpy", "2.1.0")])
    assert r["label"] == "recorded" and "numpy" in r["reason"] and r["lockfile"] is None


def test_label_pin_at_a_different_version_is_recorded(tmp_path):
    write(tmp_path, {"requirements.txt": "numpy==2.0.0\n"})
    r = deps.label(dev=False, install="requirements.txt", project_dir=tmp_path, packages=[pkg("numpy", "2.1.0")])
    assert r["label"] == "recorded"


def test_label_unpinned_requirements_recorded(tmp_path):
    write(tmp_path, {"requirements.txt": "numpy\n"})
    r = deps.label(dev=False, install="requirements.txt", project_dir=tmp_path, packages=[pkg("numpy", "2.1.0")])
    assert r["label"] == "recorded" and "oda-lock.txt" in r["reason"]


def test_label_moving_git_ref_in_requirements_is_dev(tmp_path):
    write(tmp_path, {"requirements.txt": "sampleproject @ git+https://github.com/pypa/sampleproject@main\n"})
    r = deps.label(dev=False, install="requirements.txt", project_dir=tmp_path,
                   packages=[pkg("sampleproject", "4.0.0", "git", "https://github.com/pypa/sampleproject", SHA)])
    assert r["label"] == "dev" and "sampleproject" in r["reason"] and "branch" in r["reason"]


def test_label_moving_source_in_pyproject_is_dev(tmp_path):
    write(tmp_path, {"pyproject.toml": f'[project]\nname="p"\nversion="0"\ndependencies=["yourlib", "numpy"]\n'
                                       f'[tool.uv.sources]\nyourlib = {{ git = "{LIB}", branch = "main" }}\n'})
    r = deps.label(dev=False, install="pyproject.toml", project_dir=tmp_path,
                   packages=[pkg("yourlib", "0.1", "git", LIB, SHA), pkg("numpy", "2.1.0")])
    assert r["label"] == "dev" and "yourlib" in r["reason"]


def test_label_pinned_git_in_pyproject_is_not_dev(tmp_path):
    write(tmp_path, {"pyproject.toml": f'[project]\nname="p"\nversion="0"\ndependencies=["yourlib @ git+{LIB}@{SHA}"]\n'})
    r = deps.label(dev=False, install="pyproject.toml", project_dir=tmp_path,
                   packages=[pkg("yourlib", "0.1", "git", LIB, SHA), pkg("p", "0", "path")])
    assert r["label"] != "dev"


def test_label_nothing_installed_is_locked(tmp_path):
    r = deps.label(dev=False, install=None, project_dir=tmp_path, packages=[])
    assert r["label"] == "locked" and "nothing" in r["reason"].lower()


def test_label_setup_installs_with_no_dependency_file_is_recorded(tmp_path):
    r = deps.label(dev=False, install=None, project_dir=tmp_path, packages=[pkg("packaging", "24.1")])
    assert r["label"] == "recorded" and "packaging" in r["reason"]


# ---- oda-lock.txt ----

def test_lock_txt_lines():
    text = deps.lock_txt([pkg("numpy", "2.1.0"), pkg("yourlib", "0.1", "git", LIB, SHA),
                          pkg("wheelie", "1.0", "url", "https://example.org/wheelie-1.0-py3-none-any.whl"),
                          pkg("myproj", "0.0.0", "path", "file:///home/runner/x")],
                         header=["run 1 of you/proj", "Python 3.11.9 on Linux X64"])
    lines = [l for l in text.splitlines() if l and not l.startswith("#")]
    assert lines == ["numpy==2.1.0", "wheelie @ https://example.org/wheelie-1.0-py3-none-any.whl",
                     f"yourlib @ git+{LIB}@{SHA}"]  # sorted by name
    assert "# myproj 0.0.0 was installed from a local path" in text
    assert text.startswith("# ") and "run 1 of you/proj" in text


def test_lock_txt_round_trips_to_locked(tmp_path):
    packages = [pkg("numpy", "2.1.0"), pkg("packaging", "24.1"), pkg("yourlib", "0.1", "git", LIB, SHA)]
    write(tmp_path, {"requirements.txt": deps.lock_txt(packages, header=["x"])})
    assert deps.label(dev=False, install="requirements.txt", project_dir=tmp_path, packages=packages)["label"] == "locked"


# ---- version changes ----

def test_packages_diff():
    old = [pkg("numpy", "1.26.0"), pkg("gone", "1.0"), pkg("Same", "2.0")]
    new = [pkg("numpy", "2.1.0"), pkg("new", "0.1"), pkg("same", "2.0")]
    assert deps.packages_diff(old, new) == [
        {"name": "gone", "old": "1.0", "new": None},
        {"name": "new", "old": None, "new": "0.1"},
        {"name": "numpy", "old": "1.26.0", "new": "2.1.0"}]


def test_packages_diff_git_commit_counts():
    assert deps.packages_diff([pkg("lib", "0.1", "git", LIB, "a" * 40)],
                              [pkg("lib", "0.1", "git", LIB, "b" * 40)]) == [
        {"name": "lib", "old": "0.1 (aaaaaaa)", "new": "0.1 (bbbbbbb)"}]


def test_change_message_names_both_versions():
    msg = deps.change_message([{"name": "numpy", "old": "1.26.0", "new": "2.1.0"},
                               {"name": "new", "old": None, "new": "0.1"}], since_run=42)
    assert "numpy 1.26.0 -> 2.1.0" in msg and "new (added, 0.1)" in msg and "42" in msg


def rec(run_id, profile, packages):
    return {"run": {"id": run_id}, "profile": {"name": profile}, "packages": packages}


def test_previous_record_is_the_newest_earlier_one_of_the_profile(tmp_path):
    for rel, r in {"results/quick/2026-11-01_10/run_record.json": rec(10, "quick", []),
                   "results/quick/2026-11-02_30/run_record.json": rec(30, "quick", [pkg("a", "1")]),
                   "results/full/2026-11-03_40/run_record.json": rec(40, "full", []),
                   "results/dev/2026-11-03_35/run_record.json": rec(35, "quick", [pkg("a", "2")]),
                   "results/quick/2026-11-04_99/run_record.json": rec(99, "quick", [])}.items():
        write(tmp_path, {rel: json.dumps(r)})
    write(tmp_path, {"results/quick/broken_5/run_record.json": "{not json"})
    assert deps.previous_record(tmp_path, "quick", 50)["run"]["id"] == 35
    assert deps.previous_record(tmp_path, "full", 40) is None


# ---- lock updates (lock: auto) ----

def test_lock_diff_added_and_kept():
    old = lock(("numpy", "2.1.0", PYPI), ("proj", "0", '{ virtual = "." }'))
    new = lock(("numpy", "2.1.0", PYPI), ("packaging", "24.1", PYPI), ("proj", "0", '{ virtual = "." }'))
    assert deps.lock_diff(old, new) == [{"name": "packaging", "old": None, "new": "24.1"}]


def test_lock_diff_from_nothing():
    assert deps.lock_diff(None, lock(("numpy", "2.1.0", PYPI))) == [{"name": "numpy", "old": None, "new": "2.1.0"}]


@pytest.mark.parametrize("text", ["not = [toml", "x = 1\n", "version = 1\n", "a" * (deps.MAX_LOCK_BYTES + 1)])
def test_check_lockfile_refuses_what_is_not_a_uv_lock(text):
    assert deps.check_lockfile(text.encode()) is not None


def test_check_lockfile_accepts_a_uv_lock():
    assert deps.check_lockfile(lock(("numpy", "2.1.0", PYPI)).encode()) is None


# ---- private libraries (stage) ----

LOCKED = lock(("yourlib", "0.1.0", f'{{ git = "{LIB}?rev=main#{SHA}" }}'), ("numpy", "2.1.0", PYPI))


def test_locked_library_found():
    assert libraries.locked_libraries(LOCKED, ["you/yourlib"], owner="you") == [
        {"repo": "you/yourlib", "url": LIB, "commit": SHA, "ssh_url": "git@github.com:you/yourlib.git"}]


def test_locked_library_case_and_dot_git():
    text = lock(("yourlib", "0.1.0", f'{{ git = "https://github.com/You/YourLib.git?rev=v1#{SHA}" }}'))
    got = libraries.locked_libraries(text, ["you/yourlib"], owner="YOU")
    assert got[0]["commit"] == SHA and got[0]["url"] == "https://github.com/You/YourLib.git"


def test_no_libraries_needs_no_lock():
    assert libraries.locked_libraries(None, [], owner="you") == []


@pytest.mark.parametrize("repos,owner,text,needle", [
    (["you/yourlib"], "you", None, "uv.lock"),
    (["you/other"], "you", LOCKED, "no git dependency on https://github.com/you/other"),
    (["someone/yourlib"], "you", LOCKED, "your own"),
    (["you/yourlib"], "you", lock(("yourlib", "0.1.0", '{ path = "../yourlib" }')), "no git dependency"),
    (["you/yourlib"], "you", "not [toml", "could not be read"),
])
def test_locked_library_problems(repos, owner, text, needle):
    with pytest.raises(libraries.LibraryError) as e:
        libraries.locked_libraries(text, repos, owner=owner)
    assert needle in str(e.value)
    assert "Example:" in str(e.value)


def test_locked_library_refuses_a_malformed_commit():
    text = lock(("yourlib", "0.1.0", f'{{ git = "{LIB}?rev=main#$(rm -rf /)" }}'))
    with pytest.raises(libraries.LibraryError):
        libraries.locked_libraries(text, ["you/yourlib"], owner="you")


# ---- a universal lock holds several versions of a package, one per Python range ----

MULTI = lock(("numpy", "2.4.6", PYPI), ("numpy", "2.5.5", PYPI))


def test_label_any_locked_version_counts(tmp_path):
    """Found on the runner: Python 3.11 installs the first of two locked numpys."""
    write(tmp_path, {"uv.lock": MULTI})
    for v in ("2.4.6", "2.5.5"):
        r = deps.label(dev=False, install="uv.lock", project_dir=tmp_path, packages=[pkg("numpy", v)])
        assert r["label"] == "locked", (v, r)
    r = deps.label(dev=False, install="uv.lock", project_dir=tmp_path, packages=[pkg("numpy", "2.3.0")])
    assert r["label"] == "recorded"


def test_lock_diff_with_several_versions():
    assert deps.lock_diff(MULTI, MULTI) == []
    assert deps.lock_diff(lock(("numpy", "2.4.6", PYPI)), MULTI) == [
        {"name": "numpy", "old": "2.4.6", "new": "2.4.6, 2.5.5"}]
