# ODA toy project

A synthetic calibration curve, fitted and plotted with numpy and matplotlib. ODA's own tests
run it, and it is what the template ships so that a first run works with nothing set up: it
needs no data folder (`data.source: none`).

What it writes into `{out}`, and where `oda.yml` sends each file:

| File | Tier |
|---|---|
| `summary/summary.json`, `summary/points.csv`, `figures/calibration.png`, `report.md` | committed |
| `log.txt` | archived |
| `arrays/bootstrap.npz` | regenerated (left out of the archive) |

Try it on your computer first:

```
uv sync --locked
uv run python run.py --out out --config configs/quick.yml
```
