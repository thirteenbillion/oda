"""Storage beyond Google Drive, through rclone. Written before the code."""
import json

import pytest

from oda import folders, project, tools
from oda.validate import load_schema, validate_text
from jsonschema import Draft202012Validator
from test_client import blank_repo, fake, leftovers  # noqa: F401  (fixture)

CONF = """[labonedrive]
# made by rclone config
type = onedrive
token = {"access_token":"SECRETACCESS","refresh_token":"SECRETREFRESH","expiry":"2026-11-28T00:00:00Z"}
drive_id = b!abc123
drive-type = personal
"""


# ---- the config becomes rclone's environment ----

def test_config_becomes_environment():
    env = folders.remote_env(CONF)
    assert env["RCLONE_CONFIG_ODA_TYPE"] == "onedrive"
    assert env["RCLONE_CONFIG_ODA_DRIVE_ID"] == "b!abc123"
    assert env["RCLONE_CONFIG_ODA_DRIVE_TYPE"] == "personal"
    assert json.loads(env["RCLONE_CONFIG_ODA_TOKEN"])["refresh_token"] == "SECRETREFRESH"


def test_without_type_fails_without_echo():
    with pytest.raises(folders.FolderError) as e:
        folders.remote_env("token = SECRETTOKEN\n")
    msg = str(e.value)
    assert "DATA_RCLONE_CONF" in msg and "Example" in msg and "SECRETTOKEN" not in msg
    with pytest.raises(folders.FolderError):
        folders.remote_env("")


# ---- folder paths ----

def test_paths():
    env = {"DATA_FOLDER_ID": "Lab data/FSCV", "DATA_FOLDER_ID_2": "Other/EIS\n/Third/", "DATA_FOLDER_ID_3": "/"}
    assert folders.folder_paths(env) == ["Lab data/FSCV", "Other/EIS", "Third", ""]


def test_dotdot_fails_naming_the_secret():
    with pytest.raises(folders.FolderError) as e:
        folders.folder_paths({"DATA_FOLDER_ID": "ok", "DATA_FOLDER_ID_2": "a/../../etc"})
    assert "DATA_FOLDER_ID_2" in str(e.value) and "../../etc" not in str(e.value)


# ---- where fetched folders land ----

class FakeRemote:
    def __init__(self, listings):
        self.listings, self.calls = listings, []

    def __call__(self, args):
        self.calls.append(args)
        if args[0] == "lsjson":
            path = args[1].split(":", 1)[1]
            return json.dumps([{"Path": p, "Name": p.split("/")[-1], "IsDir": False} for p in self.listings[path]])
        return ""


def plan(include=("**",)):
    return {"config": {"data": {"source": "rclone", "include": list(include), "exclude": []}}}


def test_one_folder_at_the_top(tmp_path):
    r = FakeRemote({"Lab data/FSCV": ["a.csv"]})
    out = folders.fetch(plan(), tmp_path / "data", tmp_path / "w", ["Lab data/FSCV"], r, source="rclone")
    assert out["folders"] == [""]
    copy = [c for c in r.calls if c[0] == "copy"][0]
    assert copy[1] == "oda:Lab data/FSCV" and copy[2] == str(tmp_path / "data")
    assert not any(a.startswith("--drive") for c in r.calls for a in c)


def test_several_folders_named_by_their_last_part(tmp_path):
    r = FakeRemote({"Lab data/FSCV": ["a.csv"], "Old/FSCV": ["b.csv"], "": ["c.csv"]})
    out = folders.fetch(plan(), tmp_path / "data", tmp_path / "w", ["Lab data/FSCV", "Old/FSCV", ""], r, source="rclone")
    assert out["folders"][0] == "FSCV" and out["folders"][1] != "FSCV" and out["folders"][1].startswith("FSCV")
    assert out["folders"][2] == "root"
    targets = [c[2] for c in r.calls if c[0] == "copy"]
    assert targets == [str(tmp_path / "data" / n) for n in out["folders"]]


# ---- the contracts accept rclone ----

def test_contracts_accept_rclone():
    r = validate_text("oda: 1\nname: t\nrun:\n  command: python run.py --data {data} --out {out}\n"
                      "data:\n  source: rclone\n  include: [\"**\"]\n")
    assert r.ok, [p.render() for p in r.problems]
    assert any(p.field == "data.expect_files" and p.severity == "warning" for p in r.problems)
    src = load_schema("run_record")["properties"]["inputs"]["properties"]["source"]
    assert Draft202012Validator(src).is_valid("rclone")


# ---- oda init with a remote ----

def test_init_with_a_remote(tmp_path, fake, capsys, monkeypatch):  # noqa: F811
    monkeypatch.setattr(project, "rclone_config_show", lambda name: CONF if name == "labonedrive" else None)
    repo = blank_repo(tmp_path)
    done = project.init(remote="labonedrive", folder=["Lab data/FSCV"], ask=False, push=False, cwd=repo)
    assert done["secrets"] == ["DATA_RCLONE_CONF", "DATA_FOLDER_ID"]
    sets = {c["argv"][2]: c["stdin"] for c in fake.calls() if c["argv"][:2] == ["secret", "set"]}
    assert "SECRETREFRESH" in sets["DATA_RCLONE_CONF"] and sets["DATA_FOLDER_ID"] == "Lab data/FSCV"
    for c in fake.calls():
        assert all("SECRETREFRESH" not in a for a in c["argv"])
    printed = capsys.readouterr()
    assert "SECRETREFRESH" not in printed.out + printed.err and "SECRETREFRESH" not in leftovers(repo)
    assert "source: rclone" in (repo / "oda.yml").read_text()


def test_unknown_remote(tmp_path, fake, monkeypatch):  # noqa: F811
    monkeypatch.setattr(project, "rclone_config_show", lambda name: None)
    with pytest.raises(tools.ToolError) as e:
        project.init(remote="nope", folder=["x"], ask=False, push=False, cwd=blank_repo(tmp_path))
    assert "rclone config" in str(e.value) and "nope" in str(e.value)


# ---- warnings for logins that will not last ----

def test_box_and_icloud_are_warned_about_onedrive_is_noted():
    box = folders.remote_warnings("[b]\ntype = box\ntoken = {\"access_token\":\"A\",\"refresh_token\":\"R\"}\n")
    assert len(box) == 1 and "Box" in box[0] and "once" in box[0]
    ccg = folders.remote_warnings("[b]\ntype = box\nclient_credentials = true\nbox_sub_type = enterprise\n")
    assert ccg == []
    jwt = folders.remote_warnings("[b]\ntype = box\nbox_config_file = C:/Users/me/box.json\n")
    assert len(jwt) == 1 and "file" in jwt[0]
    icloud = folders.remote_warnings("[i]\ntype = iclouddrive\napple_id = a@b.c\npassword = X\n")
    assert len(icloud) == 1 and "30 days" in icloud[0] and "Apple ID password" in icloud[0]
    od = folders.remote_warnings("[o]\ntype = onedrive\ntoken = {}\n")
    assert len(od) == 1 and "90 days after" in od[0]
    assert folders.remote_warnings("[s]\ntype = s3\naccess_key_id = K\n") == []
    for w in box + icloud + od:
        assert "SECRET" not in w and "a@b.c" not in w


def test_init_prints_the_warning(tmp_path, fake, capsys, monkeypatch):  # noqa: F811
    monkeypatch.setattr(project, "rclone_config_show",
                        lambda name: "[i]\ntype = iclouddrive\napple_id = a@b.c\npassword = SECRETPW\n")
    project.init(remote="i", folder=["Data"], ask=False, push=False, cwd=blank_repo(tmp_path))
    out = capsys.readouterr().out
    assert "30 days" in out and "SECRETPW" not in out and "a@b.c" not in out


def test_no_keyboard_means_no_paths_not_a_crash(monkeypatch):
    # Claude Code runs oda init in a shell nobody types into: input() sees end-of-input.
    import io
    monkeypatch.delenv("ODA_FOLDER_ID", raising=False)
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    assert project.ask_paths() == []
    monkeypatch.setenv("ODA_FOLDER_ID", "Lab data/FSCV\nOther/EIS")
    assert project.ask_paths() == ["Lab data/FSCV", "Other/EIS"]


def test_the_drive_prompt_too(monkeypatch):
    import io
    monkeypatch.delenv("ODA_FOLDER_ID", raising=False)
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    assert project.ask_folders() == []
