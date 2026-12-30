# ODA's contracts

| File | What it describes |
|---|---|
| `oda.v1.json` | `oda.yml`, format 1: how ODA runs a project |
| `run_record.v1.json` | `run_record.json`, version 1: what every run records |

Both are JSON Schema (draft 2020-12). They are the source of truth. The client package ships
them (`client/pyproject.toml` includes them at build time), and its validator
(`client/src/oda/validate.py`) checks `oda.yml` against `oda.v1.json` and then adds what a
schema cannot express.

A change that could break an existing `oda.yml` or run record needs a new version number, not
an edit. Optional fields that default to nothing can be added within a version.

## How the help text works

Every property in `oda.v1.json` carries two annotations, and a test fails if one is missing:

- `x-expected`: what a right value looks like, in plain words.
- `x-example`: a line of YAML that would be correct.

The validator quotes both, so every error names the field and line, says what was expected
and gives an example. In `run_record.v1.json`, every property carries `x-source` instead:
`stage`, `analyze` or `record`, the job that supplies it. Only `runner`, `packages` and
`exit_code` come from analyze, and a test pins that list.

## What the validator checks beyond the schema

- Common YAML traps: an unquoted `3.10` (read as 3.1), tab indentation, unquoted
  `yes`/`no`/`on`/`off` (read as true/false), and a key written twice (YAML keeps the last
  one silently).
- A typo in a field name gets a "did you mean", and the missing field it was meant to be is
  not reported a second time.
- `{output}` and other near-misses of `{data}`, `{out}` and `{config}` are errors. Any other
  `{word}` in the command passes through, with a warning.
- `expect_files` must be `[min, max]` in that order; `schedule` must be `daily`, `weekly` or
  a five-field cron expression.
- Paths must be relative, use forward slashes, and not climb out with `..`.
- Warnings, which don't stop a run: a profile names a config but the command has no
  `{config}`; the command uses `{data}` with `data.source: none`; Drive data without
  `expect_files`.

## Design notes

| Choice | Built as | Why |
|---|---|---|
| Where the command runs | From a **read-only copy of the checkout** | Relative paths in the command work, and the code can't be changed mid-run by accident |
| `data.source: repo` | `include` and `exclude` apply from the repo root, and `include` is **required** | So a repo is never staged whole |
| A project with no `profiles` | One profile, named `default`, with no config | |
| `commit_max_file_mb` | At most 100 | GitHub refuses files over 100 MB, so a higher cap could never work |
| Unknown fields | Errors | Catches typos; new fields arrive with a new `oda:` version |
| `run.install` | Any relative path | `uv.lock`, `requirements.txt`, `pyproject.toml` and the `oda-lock.txt` a recorded run writes all work |
| `inputs.files` in the run record | Every input file, with its size and SHA-256 | A fingerprint of each input. About 160 bytes a file: 100 KB for 600 files, 800 KB for 5,000 |
| `oda.version` in the run record | A release (`v1`), or `beta` for copies made from a development build | So a record says which kind of ODA ran it, as well as the commit |

## Additions within version 1

- `outputs.publish` in `oda.yml` and `outputs.published` in `run_record.json`. Both are
  optional and default to empty, so every earlier `oda.yml` and run record stays valid; a
  reader of an older record treats a missing `outputs.published` as nothing published. The
  validator adds what the schema cannot say: a publish folder may not be or lie within
  `.github`, `.oda`, `results` or `analyses`, and two may not nest.
