# O.D.A.: online data analysis

Run your own analysis code on GitHub's computers, unattended, with data fetched from where it
already lives (Google Drive, other storage through rclone, or the repository itself). Results
come back into your repository with a run record that says exactly what ran: the code's commit,
every input file's fingerprint, every installed package, and what each output is. You start runs,
read results and get figures from a Claude chat, a browser or your phone, and close the laptop
meanwhile.

New to ODA? Read the [introduction](https://thirteenbillion.github.io/oda/) (also as a
[PDF](docs/oda-introduction.pdf)): what it does, setting it up, how it works, security, limits
and a full reference.

## Quick start

With Claude Code on your computer, say "Set up ODA for a new project". It installs the client and
does the rest. By hand:

```bash
gh auth login
uv tool install odaflow
gh repo create myproject --private --clone
cd myproject
oda init --key <your service account key file>
```

`oda init` puts O.D.A. into the new, empty repository, stores the data key as a GitHub secret
(sent on standard input, never on a command line), and starts a dry run. From a browser only,
start from the [template repository](https://github.com/thirteenbillion/oda-template) instead:
its README walks you through it.

## How a run works

Every run is three jobs:

| Job | Does | Holds |
|---|---|---|
| **stage** | Checks `oda.yml`, fetches the data, fingerprints it. Runs only O.D.A.'s own code | The data key, and nothing of yours runs here |
| **analyze** | Installs your packages and runs your command | No secrets, and a read-only copy of your repository |
| **record** | Writes `run_record.json`, commits the small results, archives the rest, keeps a release when asked | Write access, and runs nothing it received |

A run's settings are in `oda.yml` ([its schema](schema/oda.v1.json)); what it records is in
[`run_record.v1.json`](schema/run_record.v1.json). Errors name the field, say what was
expected, and give an example.

## What is here

| Path | What |
|---|---|
| `client/` | The `oda` command (on PyPI as `odaflow`) and the code the workflows run |
| `.github/workflows/` | `run.yml`, `stage.yml`, `analyze.yml`, `record.yml`, `analyses.yml`: O.D.A. itself, copied into each project by `oda init`; `ci.yml` and `ci-os.yml` test this repository |
| `schema/` | The two contracts, as JSON Schema |
| `skills/oda/` | The Claude skill, copied into each project's `.claude/skills/oda/` |
| `examples/toy/` | The starter project `oda init` copies |
| `tests/` | The unit tests: `uv venv .venv && uv pip install --python .venv/bin/python -e "client[test]" numpy matplotlib && .venv/bin/python -m pytest -q tests` |

## License

[PolyForm Noncommercial 1.0.0](LICENSE.md): free for any noncommercial purpose, including
personal research and use by universities, charities, public research organizations and
government; commercial use needs permission. Copyright (c) 2026 thirteenbillion.
The figure font, TeX Gyre Heros, is under the GUST Font License
(`client/src/oda/fonts/GUST-FONT-LICENSE.txt`).
