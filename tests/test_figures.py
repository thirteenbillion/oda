"""Every figure a run makes is saved and versioned in the repo,
whether or not outputs.commit names it. Written before the code."""
from oda import record
from test_run_modules import RR, outputs, prep, write

RES = "results/quick/2026-11-25_123"


def committed(d):
    res = d / RES
    return sorted(p.relative_to(res).as_posix() for p in res.rglob("*") if p.is_file())


def archived(tmp_path):
    a = tmp_path / "archive"
    return sorted(p.relative_to(a).as_posix() for p in a.rglob("*") if p.is_file())


def test_figures_are_committed_unnamed(tmp_path):
    o = outputs(tmp_path)
    for rel in ("fit.png", "plots/fit.pdf", "deep/er/x.SVG", "img/a.jpg", "img/b.tif", "img/c.tiff", "img/d.eps"):
        write(o / rel, "fig")
    d, r = prep(tmp_path, out=o)
    got = committed(d)
    for rel in ("fit.png", "plots/fit.pdf", "deep/er/x.SVG", "img/a.jpg", "img/b.tif", "img/c.tiff", "img/d.eps"):
        assert rel in got, rel
    assert "log.txt" not in got and "log.txt" in archived(tmp_path)   # other files: as before
    assert "fit.png" in {c["path"] for c in r.record["outputs"]["committed"]}
    assert not r.cap_exceeded


def test_figures_never_push_named_files_over_a_cap(tmp_path):
    o = outputs(tmp_path)                      # caps in this fixture: 1 MB in all, 0.5 MB a file
    write(o / "a.png", size=400_000)
    write(o / "b.png", size=400_000)
    write(o / "c.png", size=400_000)           # a + b fit beside the named files; c does not
    write(o / "huge.pdf", size=600_000)        # over the per-file cap
    d, r = prep(tmp_path, out=o)
    got = committed(d)
    assert {"summary/fit.csv", "report.md", "a.png", "b.png"} <= set(got)
    assert "c.png" not in got and "huge.pdf" not in got
    assert {"c.png", "huge.pdf"} <= set(archived(tmp_path))
    assert not r.cap_exceeded
    w = [w for w in r.record["warnings"] if w["code"] == "figures_not_committed"]
    assert len(w) == 1 and "c.png" in w[0]["message"] and "huge.pdf" in w[0]["message"]
    assert "commit_max" in w[0]["message"]


def test_named_figures_publish_folders_and_reserved_names_are_unchanged(tmp_path):
    o = outputs(tmp_path)
    write(o / "summary/plot.png", "fig")       # named by summary/**: committed once
    write(o / "arrays/heat.png", "fig")        # beside an archive_exclude'd file: still committed
    d, r = prep(tmp_path, out=o)
    paths = [c["path"] for c in r.record["outputs"]["committed"]]
    assert paths.count("summary/plot.png") == 1 and "arrays/heat.png" in paths
    assert "arrays/big.npz" not in committed(d)


def test_the_record_still_validates(tmp_path):
    o = outputs(tmp_path)
    write(o / "a.png", size=400_000)
    write(o / "b.png", size=400_000)
    write(o / "c.png", size=400_000)
    _, r = prep(tmp_path, out=o)
    rec = record.finish(r, archive=None, release=None, record_seconds=1.0)
    errs = [f"{list(e.path)}: {e.message}" for e in RR.iter_errors(rec)]
    assert not errs, errs


def test_over_a_named_cap_figures_go_to_the_archive(tmp_path):
    o = outputs(tmp_path)
    write(o / "summary/big.csv", size=600_000)   # a named file over the per-file cap
    write(o / "fig.png", "fig")
    d, r = prep(tmp_path, out=o)
    assert r.cap_exceeded and "fig.png" not in committed(d) and "fig.png" in archived(tmp_path)
