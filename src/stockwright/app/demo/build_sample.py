"""Cut the bundled demo sample from UCI Online Retail II. Run once by a maintainer; the app never imports it.

    python -m stockwright.app.demo.build_sample --source data/interim/online_retail_ii.parquet

Steps (deterministic; see README.md in this package):

1. Clean the full extract with the pre-registered rules (``ml.data.cleaning.clean_online_retail``), which
   resolve cancellations with the customer ids. Customer ids are then dropped; they never reach the sample.
2. Build the weekly panel and keep SKUs that pass the pre-registered filter at 2011-04-25 (at least 52 weeks
   of history and 12 weeks with sales) and have between ``MIN_LINES`` and ``MAX_LINES`` order lines, so the
   file stays small.
3. Order the candidates by SHA-256 of the stock code and take a fixed quota per demand class at the cutoff, so
   the sample mixes smooth, erratic, intermittent and lumpy SKUs.
4. Write the chosen SKUs' order lines (order_id, sku, ordered_at, quantity, unit_price) as gzip CSV and a
   product file (description from the source; simulated unit cost, case pack and lead time, labelled in the
   README).
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
from collections.abc import Sequence
from pathlib import Path
from typing import Final

import numpy as np
import pandas as pd

from stockwright.ml.data.classify import classify, sku_filter
from stockwright.ml.data.cleaning import clean_online_retail
from stockwright.ml.data.weekly import to_weekly

CUTOFF: Final = pd.Timestamp("2011-04-25")
MIN_LINES: Final[int] = 60
MAX_LINES: Final[int] = 240
QUOTAS: Final[dict[str, int]] = {"smooth": 10, "erratic": 15, "intermittent": 10, "lumpy": 15}
LEAD_TIME_MEAN_WEEKS: Final[float] = 2.5  # PREREGISTRATION §2.3 "mixed" supplier profile (simulated)
LEAD_TIME_CV: Final[float] = 0.4
SIMULATED_COST_SHARE: Final[float] = 0.6
CASE_PACKS: Final[tuple[int, ...]] = (6, 12, 24)
HERE: Final = Path(__file__).resolve().parent
LINES_FILE: Final = HERE / "data" / "online_retail_ii_sample.csv.gz"
PRODUCTS_FILE: Final = HERE / "data" / "online_retail_ii_products.csv"


def _digest(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


def choose_skus(lines: pd.DataFrame, weekly: pd.DataFrame) -> list[str]:
    eligible = set(sku_filter(weekly, CUTOFF))
    counts = lines.groupby("sku").size()
    sized = set(counts.index[(counts >= MIN_LINES) & (counts <= MAX_LINES)].astype(str))
    classes = classify(weekly, CUTOFF)
    candidates = sorted(eligible & sized, key=_digest)
    chosen: list[str] = []
    for cls, quota in QUOTAS.items():
        chosen.extend([s for s in candidates if classes.get(s) == cls][:quota])
    return sorted(chosen)


def products_frame(raw: pd.DataFrame, lines: pd.DataFrame, chosen: Sequence[str]) -> pd.DataFrame:
    skus = list(chosen)
    subset = lines.loc[lines["sku"].isin(skus)]
    before = subset.loc[subset["ordered_at"] < CUTOFF]
    price = before.groupby("sku")["unit_price"].median().reindex(skus)
    names = raw.loc[raw["stock_code"].isin(skus)].dropna(subset=["description"])
    description = names.groupby("stock_code")["description"].agg(lambda s: s.mode().iloc[0]).reindex(skus)
    mode_quantity = subset.groupby("sku")["quantity"].agg(lambda s: s.mode().iloc[0]).reindex(skus)
    case_pack = [int(q) if int(q) in CASE_PACKS else 1 for q in mode_quantity]
    return pd.DataFrame(
        {
            "sku": list(skus),
            "description": description.str.strip().to_numpy(),
            "unit_cost": np.round(SIMULATED_COST_SHARE * price.to_numpy(), 2),
            "unit_price": np.round(price.to_numpy(), 2),
            "moq": 1,
            "case_pack": case_pack,
            "lead_time_mean_weeks": LEAD_TIME_MEAN_WEEKS,
            "lead_time_cv": LEAD_TIME_CV,
        }
    )


def write_lines(lines: pd.DataFrame, skus: Sequence[str]) -> None:
    sample = lines.loc[lines["sku"].isin(skus)].sort_values(["ordered_at", "order_id", "sku"])
    frame = pd.DataFrame(
        {
            "order_id": sample["order_id"].astype(str),
            "sku": sample["sku"].astype(str),
            "ordered_at": sample["ordered_at"].dt.strftime("%Y-%m-%dT%H:%M:%S"),
            "quantity": sample["quantity"].astype(np.int64),
            "unit_price": sample["unit_price"].round(2),
        }
    )
    text = frame.to_csv(index=False, lineterminator="\n")
    buffer = io.BytesIO()
    # mtime=0 keeps the archive byte-identical across runs.
    with gzip.GzipFile(fileobj=buffer, mode="wb", compresslevel=9, mtime=0) as archive:
        archive.write(text.encode())
    LINES_FILE.parent.mkdir(parents=True, exist_ok=True)
    LINES_FILE.write_bytes(buffer.getvalue())


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--source", type=Path, required=True, help="data/interim/online_retail_ii.parquet")
    args = parser.parse_args(argv)
    raw = pd.read_parquet(args.source)
    lines, report = clean_online_retail(raw)
    lines = lines.drop(columns=["customer_id"])
    weekly = to_weekly(lines, panel_end=report.panel_end, closures=set(report.closed_weeks))
    skus = choose_skus(lines, weekly)
    write_lines(lines, skus)
    products_frame(raw, lines, skus).to_csv(PRODUCTS_FILE, index=False, lineterminator="\n")
    kept = lines.loc[lines["sku"].isin(skus)]
    sizes = f"{LINES_FILE.stat().st_size} + {PRODUCTS_FILE.stat().st_size} bytes"
    print(
        f"{len(skus)} SKUs, {len(kept)} order lines, {kept['ordered_at'].min():%Y-%m-%d} to "
        f"{kept['ordered_at'].max():%Y-%m-%d}; {sizes}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
