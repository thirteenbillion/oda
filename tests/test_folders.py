"""Several Drive folders per project. Written before the code."""
import json

import pytest

from oda import folders

A = "1AAAAAAAAAAAAAAAAAAAAA"
B = "1BBBBBBBBBBBBBBBBBBBBB"
C = "1CCCCCCCCCCCCCCCCCCCCC"


def link(i):
    return f"https://drive.google.com/drive/folders/{i}?usp=sharing"


# ---- the folder secrets ----

def test_one_secret_id_or_link():
    assert folders.folder_ids({"DATA_FOLDER_ID": A}) == [A]
    assert folders.folder_ids({"DATA_FOLDER_ID": link(A)}) == [A]


def test_several_secrets_in_order_empty_skipped():
    env = {"DATA_FOLDER_ID": A, "DATA_FOLDER_ID_2": "", "DATA_FOLDER_ID_3": link(C), "DATA_FOLDER_ID_8": B}
    assert folders.folder_ids(env) == [A, C, B]
    assert folders.SLOTS[0] == "DATA_FOLDER_ID" and folders.SLOTS[-1] == "DATA_FOLDER_ID_8" and len(folders.SLOTS) == 8


def test_several_links_in_one_secret_and_duplicates():
    env = {"DATA_FOLDER_ID": f"{link(A)}\n{link(B)}, {C}", "DATA_FOLDER_ID_2": A}
    assert folders.folder_ids(env) == [A, B, C]


def test_none_set():
    assert folders.folder_ids({}) == []


def test_bad_value_names_the_secret_and_never_prints_it():
    with pytest.raises(folders.FolderError) as e:
        folders.folder_ids({"DATA_FOLDER_ID": A, "DATA_FOLDER_ID_2": "my secret folder"})
    msg = str(e.value)
    assert "DATA_FOLDER_ID_2" in msg and "my secret folder" not in msg
    assert "/folders/" in msg and "Example" in msg


# ---- layout ----

def shared(*pairs):
    return [{"Path": n, "Name": n, "IsDir": True, "ID": i} for i, n in pairs]


def test_names_from_the_shared_listing():
    names, warnings = folders.names([A, B], shared((A, "2026 FSCV"), (B, "EIS runs")))
    assert names == ["2026 FSCV", "EIS runs"] and warnings == []


def test_same_names_are_made_distinct_and_unsafe_characters_replaced():
    names, _ = folders.names([A, B, C], shared((A, "data"), (B, "data"), (C, "a/b:c")))
    assert len(set(names)) == 3 and names[0] == "data" and names[1].startswith("data")
    assert "/" not in names[2] and ":" not in names[2]


def test_unknown_name_falls_back_with_a_warning():
    names, warnings = folders.names([A, B], shared((A, "known")))
    assert names == ["known", "folder-2"]
    assert warnings and "folder-2" in warnings[0] and B not in warnings[0]


# ---- the fetch itself, with a fake rclone ----

class FakeRclone:
    def __init__(self, listings, shared_listing=()):
        self.listings, self.shared, self.calls = listings, list(shared_listing), []

    def __call__(self, args):
        self.calls.append(args)
        if args[0] == "lsjson" and "--drive-shared-with-me" in args:
            return json.dumps(self.shared)
        if args[0] == "lsjson":
            fid = args[args.index("--drive-root-folder-id") + 1]
            return json.dumps([{"Path": p, "Name": p.split("/")[-1], "IsDir": False, "Size": 1}
                               for p in self.listings[fid]])
        return ""

    def copies(self):
        out = []
        for a in self.calls:
            if a[0] == "copy":
                fid = a[a.index("--drive-root-folder-id") + 1]
                files = open(a[a.index("--files-from-raw") + 1]).read().split()
                out.append((fid, a[2], files))
        return out


def plan(include=("**",), exclude=()):
    return {"config": {"data": {"source": "drive", "include": list(include), "exclude": list(exclude)}}}


def test_one_folder_is_laid_out_as_before(tmp_path):
    r = FakeRclone({A: ["x.csv", "sub/y.csv"]})
    out = folders.fetch(plan(), tmp_path / "data", tmp_path / "work", [A], r)
    assert not any("--drive-shared-with-me" in c for c in r.calls)
    assert r.copies() == [(A, str(tmp_path / "data"), ["sub/y.csv", "x.csv"])]
    assert out["chosen"] == 2 and out["folders"] == [""]
    for c in r.calls:
        assert "--drive-root-folder-id" in c and c[1] == ":drive:"


def test_several_folders_each_under_its_name(tmp_path):
    r = FakeRclone({A: ["x.csv", "notes.txt"], B: ["y.csv"]}, shared((A, "FSCV"), (B, "EIS")))
    out = folders.fetch(plan(include=["**/*.csv"]), tmp_path / "data", tmp_path / "work", [A, B], r)
    assert r.copies() == [(A, str(tmp_path / "data" / "FSCV"), ["x.csv"]),
                          (B, str(tmp_path / "data" / "EIS"), ["y.csv"])]
    assert out["chosen"] == 2 and out["folders"] == ["FSCV", "EIS"]


def test_patterns_see_the_folder_name_first(tmp_path):
    r = FakeRclone({A: ["x.csv"], B: ["y.csv"]}, shared((A, "FSCV"), (B, "EIS")))
    folders.fetch(plan(include=["EIS/**"]), tmp_path / "data", tmp_path / "work", [A, B], r)
    assert r.copies() == [(B, str(tmp_path / "data" / "EIS"), ["y.csv"])]


def test_a_folder_exclude_prunes_only_that_folder(tmp_path):
    r = FakeRclone({A: ["big/z.csv", "x.csv"], B: ["big/w.csv"]}, shared((A, "FSCV"), (B, "EIS")))
    folders.fetch(plan(exclude=["FSCV/big/**"]), tmp_path / "data", tmp_path / "work", [A, B], r)
    lsjsons = {c[c.index("--drive-root-folder-id") + 1]: c for c in r.calls if c[0] == "lsjson" and "--drive-root-folder-id" in c}
    rules_a = open(lsjsons[A][lsjsons[A].index("--filter-from") + 1]).read()
    rules_b = open(lsjsons[B][lsjsons[B].index("--filter-from") + 1]).read()
    assert "- /big/**" in rules_a and "- /big/**" not in rules_b
    assert dict((f, files) for f, _, files in r.copies()) == {A: ["x.csv"], B: ["big/w.csv"]}


def test_single_folder_prune_rules_unchanged(tmp_path):
    r = FakeRclone({A: ["x.csv"]})
    folders.fetch(plan(exclude=["experiments_runs/**"]), tmp_path / "data", tmp_path / "work", [A], r)
    ls = next(c for c in r.calls if c[0] == "lsjson")
    rules = open(ls[ls.index("--filter-from") + 1]).read().splitlines()
    assert rules == ["- /experiments_runs/**", "+ **"]
