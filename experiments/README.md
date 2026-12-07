# experiments/

The offline pipeline for the pre-registered study ([PREREGISTRATION.md](../docs/experiments/PREREGISTRATION.md)).
For how to run it locally and on Kaggle, see [docs/experiments/RUNNING.md](../docs/experiments/RUNNING.md).

| Path | Purpose |
|---|---|
| `fetch_data.py` | Downloads UCI Online Retail II (CC BY 4.0), checks the SHA-256 of the zip and the xlsx, writes a parquet file |
| `fetch_weights.py` | Downloads the Chronos weights at the revisions pinned in the config (Kaggle GPU kernel only) |
| `run.py` | Command line: `python -m experiments.run <stage|all|manifest|estimate|publish> --run-id ID [...]` |
| `config/full.json` | The full protocol: 24 origins, all nine models plus the A/A arm, 10,000 bootstrap resamples, 500 gate replays |
| `config/smoke.json` | Extends `full.json` with a tiny synthetic panel, 6 origins, fast models and few resamples |
| `pipeline/config.py` | Config inheritance, `--set` overrides, validation, canonical hash |
| `pipeline/runctx.py` | Run directory, stage records (provenance, host, load, peak RSS), manifest, keyed random streams |
| `pipeline/deviations.py` | Machine-readable deviations from the pre-registration |
| `pipeline/synthetic.py` | Seeded synthetic order lines in the raw UCI schema (smoke runs and tests) |
| `pipeline/prepare.py` … `pipeline/ops.py` | The stages: prepare, forecasts, calibration, scoring, decisions, gate, ops |
| `pipeline/report.py` | Markdown report and matplotlib figures for a run |
| `pipeline/publish.py` | Copies a curated report of a complete, unmodified full run to `docs/experiments/results/` |
| `pipeline/estimate.py` | Kaggle runtime estimate scaled from a measured local run |
| `runs/` | Run outputs (gitignored) |

Models, metrics, statistics, calibration, decisions, simulation and the gate all come from `stockwright.ml`;
the pipeline only orchestrates them, records provenance and writes tables.
