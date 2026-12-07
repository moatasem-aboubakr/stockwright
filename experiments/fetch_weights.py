"""Download the pinned foundation-model weights into a Hugging Face cache directory (Kaggle GPU kernel only).

The forecasters load weights with ``local_files_only=True`` and ``HF_HUB_OFFLINE=1``, so the download is a
separate step that runs before the pipeline. Repos and commit revisions come from the experiment config
(``models[].weights``); only safetensors weights and configs are fetched.

    python -m experiments.fetch_weights --config experiments/config/full.json --dest /tmp/hf
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

from experiments.pipeline.config import FULL_CONFIG, load_config
from experiments.pipeline.forecasts import snapshot_directory

ALLOW_PATTERNS = ["*.json", "*.safetensors", "*.txt", "*.model"]


def fetch_weights(config_path: Path, dest: Path, labels: list[str] | None = None) -> list[Path]:
    from huggingface_hub import snapshot_download  # noqa: PLC0415 - optional tsfm extra

    config = load_config(config_path).config
    os.environ.pop("HF_HUB_OFFLINE", None)
    fetched = []
    for model in config.models:
        if not model.tsfm or model.weights is None or (labels and model.label not in labels):
            continue
        path = Path(
            snapshot_download(
                model.weights.repo,
                revision=model.weights.revision,
                cache_dir=str(dest),
                allow_patterns=ALLOW_PATTERNS,
            )
        )
        expected = snapshot_directory(dest, model.weights.repo, model.weights.revision)
        if path.resolve() != expected.resolve():
            raise RuntimeError(f"{model.label}: weights landed in {path}, expected {expected}")
        print(f"{model.label}: {model.weights.repo}@{model.weights.revision} -> {path}")
        fetched.append(path)
    return fetched


def main() -> None:
    parser = argparse.ArgumentParser(description="Download pinned foundation-model weights.")
    parser.add_argument("--config", type=Path, default=FULL_CONFIG)
    parser.add_argument("--dest", type=Path, required=True)
    parser.add_argument(
        "--models", default="", help="comma-separated labels (default: every foundation model)"
    )
    args = parser.parse_args()
    labels = [m for m in args.models.split(",") if m] or None
    fetch_weights(args.config, args.dest, labels)


if __name__ == "__main__":
    main()
