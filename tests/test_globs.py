"""File patterns, as oda.yml defines them: `*` matches within a folder, `**` any
number of folders deep. Used for data.include/exclude, outputs.commit and archive_exclude."""
import pytest

from oda.globs import match

CASES = [
    ("**/*.csv", "a.csv", True),
    ("**/*.csv", "s1/a.csv", True),
    ("**/*.csv", "s1/deep/a.csv", True),
    ("**/*.csv", "a.txt", False),
    ("*.csv", "a.csv", True),
    ("*.csv", "s1/a.csv", False),
    ("figures/*.png", "figures/a.png", True),
    ("figures/*.png", "figures/sub/a.png", False),
    ("summary/**", "summary/a.csv", True),
    ("summary/**", "summary/x/y.json", True),
    ("summary/**", "summary", False),
    ("summary/**", "other/summary/a.csv", False),
    ("experiments_runs/**", "experiments_runs/r1/x.npz", True),
    ("**", "anything/at/all.bin", True),
    ("report.md", "report.md", True),
    ("report.md", "sub/report.md", False),
    ("**/*.npz", "arrays/raw.npz", True),
    ("data_?.csv", "data_1.csv", True),
    ("data_?.csv", "data_10.csv", False),
    ("a.b", "aXb", False),
]


@pytest.mark.parametrize("pattern,path,expected", CASES)
def test_match(pattern, path, expected):
    assert match(pattern, path) is expected
