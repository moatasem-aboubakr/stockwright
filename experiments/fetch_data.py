"""Download UCI Online Retail II (CC BY 4.0) and convert it to a single parquet file.

Source: Chen, D. (2012). Online Retail II [Dataset]. UCI Machine Learning Repository.
https://doi.org/10.24432/C5CG6D  (licence: CC BY 4.0)

The download is pinned by SHA-256 so every experiment starts from byte-identical input.

    uv run --group experiments python experiments/fetch_data.py
"""

from __future__ import annotations

import argparse
import hashlib
import sys
import urllib.request
import zipfile
from pathlib import Path

import pandas as pd

URL = "https://archive.ics.uci.edu/static/public/502/online+retail+ii.zip"
ZIP_SHA256 = "572e36277c2390fbfde10664750731e0a86f55e33470d91919085f0408e67bfb"
XLSX_SHA256 = "bcbe73b35f5b7babf197fb0cb983a11f5d9ff929078d4aa53d171b1f2df2e980"
XLSX_NAME = "online_retail_II.xlsx"

COLUMNS = {
    "Invoice": "invoice",
    "StockCode": "stock_code",
    "Description": "description",
    "Quantity": "quantity",
    "InvoiceDate": "invoice_date",
    "Price": "price",
    "Customer ID": "customer_id",
    "Country": "country",
}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fetch(raw_dir: Path) -> Path:
    raw_dir.mkdir(parents=True, exist_ok=True)
    zip_path = raw_dir / "online_retail_ii.zip"
    if not zip_path.exists():
        print(f"downloading {URL}")
        urllib.request.urlretrieve(URL, zip_path)  # noqa: S310 - fixed https URL, verified by hash below
    if sha256(zip_path) != ZIP_SHA256:
        sys.exit(f"checksum mismatch for {zip_path}; delete it and retry")
    xlsx_path = raw_dir / XLSX_NAME
    if not xlsx_path.exists():
        with zipfile.ZipFile(zip_path) as zf:
            zf.extract(XLSX_NAME, raw_dir)
    if sha256(xlsx_path) != XLSX_SHA256:
        sys.exit(f"checksum mismatch for {xlsx_path}")
    return xlsx_path


def convert(xlsx_path: Path, out_path: Path) -> pd.DataFrame:
    sheets = pd.read_excel(xlsx_path, sheet_name=None, dtype={"Invoice": str, "StockCode": str})
    frame = pd.concat(sheets.values(), ignore_index=True).rename(columns=COLUMNS)
    frame["customer_id"] = frame["customer_id"].astype("Int64")
    frame["description"] = frame["description"].astype("string")
    frame["country"] = frame["country"].astype("string")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    frame.to_parquet(out_path, index=False)
    return frame


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--raw-dir", type=Path, default=Path("data/raw"))
    parser.add_argument("--out", type=Path, default=Path("data/interim/online_retail_ii.parquet"))
    args = parser.parse_args()
    frame = convert(fetch(args.raw_dir), args.out)
    print(f"wrote {args.out}: {len(frame):,} rows, sha256={sha256(args.out)}")


if __name__ == "__main__":
    main()
