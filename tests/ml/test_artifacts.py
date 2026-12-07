"""Artifact store: content addressing, verification on read, tamper detection and the file-type allow-list."""

from __future__ import annotations

import json
import os
import pickle
from pathlib import Path

import pandas as pd
import pytest

from stockwright.ml.artifacts import (
    ArtifactCorrupt,
    ArtifactNotFound,
    ArtifactRefused,
    ArtifactStore,
    scan_dir,
    tree_digest,
)
from stockwright.ml.constants import LEVELS
from stockwright.ml.models import MovingAverageForecaster, load_model


def _model_dir(root: Path) -> Path:
    directory = root / "model"
    (directory / "nested").mkdir(parents=True)
    (directory / "model.json").write_text(json.dumps({"model": "x", "params": {"a": 1}}))
    (directory / "booster_q0.5.txt").write_text("tree\nversion=v4\n")
    pd.DataFrame({"sku": ["A", "B"], "value": [1.0, 2.0]}).to_parquet(directory / "nested" / "table.parquet")
    return directory


def _files(directory: Path) -> dict[str, bytes]:
    return {p.relative_to(directory).as_posix(): p.read_bytes() for p in directory.rglob("*") if p.is_file()}


@pytest.fixture
def store(tmp_path: Path) -> ArtifactStore:
    return ArtifactStore(tmp_path / "store")


def test_round_trip_returns_identical_files(store: ArtifactStore, tmp_path: Path) -> None:
    source = _model_dir(tmp_path)
    digest = store.put_dir(source)
    content = store.get_dir(digest)
    assert _files(content) == _files(source)
    assert content == store.root / "sha256" / digest / "content"
    assert store.has(digest)


def test_digest_is_a_deterministic_content_address(store: ArtifactStore, tmp_path: Path) -> None:
    source = _model_dir(tmp_path)
    digest = store.put_dir(source)
    assert store.put_dir(source) == digest  # idempotent
    assert digest == tree_digest(scan_dir(source))
    (source / "booster_q0.5.txt").write_text("tree\nversion=v5\n")
    changed = store.put_dir(source)
    assert changed != digest
    (source / "booster_q0.5.txt").rename(source / "booster_q0.6.txt")
    (source / "booster_q0.6.txt").write_text("tree\nversion=v4\n")
    assert store.put_dir(source) not in {digest, changed}  # a rename alone changes the address
    assert sorted(p.name for p in (store.root / "sha256").iterdir()) == sorted(
        {digest, changed, store.put_dir(source)}
    )


def test_saved_forecaster_loads_from_the_store(
    store: ArtifactStore, tmp_path: Path, demand: pd.DataFrame
) -> None:
    origin = pd.Timestamp("2011-04-25")
    model = MovingAverageForecaster(window=6).fit(demand, origin)
    model.save(tmp_path / "ma")
    restored = load_model(store.get_dir(store.put_dir(tmp_path / "ma")))
    pd.testing.assert_frame_equal(
        restored.predict(demand, origin, 3, LEVELS), model.predict(demand, origin, 3, LEVELS)
    )


@pytest.mark.parametrize(
    ("name", "payload", "message"),
    [
        ("model.pkl", pickle.dumps({"a": 1}), "not allowed"),
        ("weights.safetensors", b"\x00\x01", "not allowed"),
        ("model.joblib", b"x", "not allowed"),
        ("README", b"plain", "not allowed"),
        ("model.json", pickle.dumps({"a": 1}), "not UTF-8|invalid JSON|NUL"),
        ("model.json", b"{not json", "invalid JSON"),
        ("booster.txt", b"\x80\x81\x82", "not UTF-8"),
        ("booster.txt", b"tree\x00", "NUL"),
        ("table.parquet", b"PAR1 but not really", "not a parquet"),
    ],
)
def test_disallowed_or_disguised_files_are_refused(
    store: ArtifactStore, tmp_path: Path, name: str, payload: bytes, message: str
) -> None:
    source = _model_dir(tmp_path)
    (source / name).write_bytes(payload)
    with pytest.raises(ArtifactRefused, match=message):
        store.put_dir(source)
    assert not (store.root / "sha256").exists() or not any((store.root / "sha256").iterdir())


def test_symlinks_and_empty_directories_are_refused(store: ArtifactStore, tmp_path: Path) -> None:
    source = _model_dir(tmp_path)
    outside = tmp_path / "secret.json"
    outside.write_text("{}")
    os.symlink(outside, source / "link.json")
    with pytest.raises(ArtifactRefused, match="regular files"):
        store.put_dir(source)
    (source / "link.json").unlink()
    os.symlink(tmp_path, source / "linkdir")
    with pytest.raises(ArtifactRefused, match="symbolic links"):
        store.put_dir(source)
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(ArtifactRefused, match="no files"):
        store.put_dir(empty)


def _stored(store: ArtifactStore, tmp_path: Path) -> tuple[str, Path]:
    digest = store.put_dir(_model_dir(tmp_path))
    return digest, store.root / "sha256" / digest


def test_flipped_byte_is_detected(store: ArtifactStore, tmp_path: Path) -> None:
    digest, location = _stored(store, tmp_path)
    target = location / "content" / "booster_q0.5.txt"
    target.write_text(target.read_text().replace("v4", "v5"))  # same size, different bytes
    with pytest.raises(ArtifactCorrupt, match="differs"):
        store.get_dir(digest)


def test_added_and_removed_files_are_detected(store: ArtifactStore, tmp_path: Path) -> None:
    digest, location = _stored(store, tmp_path)
    extra = location / "content" / "extra.json"
    extra.write_text("{}")
    with pytest.raises(ArtifactCorrupt, match=r"extra\.json"):
        store.get_dir(digest)
    extra.unlink()
    (location / "content" / "nested" / "table.parquet").unlink()
    with pytest.raises(ArtifactCorrupt, match=r"table\.parquet"):
        store.get_dir(digest)


def test_consistently_rewritten_manifest_is_detected_by_the_digest(
    store: ArtifactStore, tmp_path: Path
) -> None:
    digest, location = _stored(store, tmp_path)
    booster = location / "content" / "booster_q0.5.txt"
    booster.write_text("tree\nmalicious\n")
    # Rewrite the manifest so it matches the new content: the address no longer matches the manifest.
    (location / "manifest.json").write_bytes(
        json.dumps({"format": 1, "files": [e.__dict__ for e in scan_dir(location / "content")]}).encode()
    )
    with pytest.raises(ArtifactCorrupt, match="does not match the digest"):
        store.get_dir(digest)
    (location / "manifest.json").write_text("not json")
    with pytest.raises(ArtifactCorrupt, match="unreadable manifest"):
        store.get_dir(digest)


def test_a_disallowed_file_planted_in_the_store_is_corruption(store: ArtifactStore, tmp_path: Path) -> None:
    digest, location = _stored(store, tmp_path)
    (location / "content" / "evil.pkl").write_bytes(pickle.dumps(1))
    with pytest.raises(ArtifactCorrupt, match="not allowed"):
        store.get_dir(digest)


def test_put_refuses_to_paper_over_a_corrupt_copy(store: ArtifactStore, tmp_path: Path) -> None:
    _, location = _stored(store, tmp_path)
    (location / "content" / "model.json").write_text('{"model": "y", "params": {"a": 1}}')
    with pytest.raises(ArtifactCorrupt):
        store.put_dir(tmp_path / "model")


def test_unknown_and_malformed_digests(store: ArtifactStore) -> None:
    with pytest.raises(ArtifactNotFound):
        store.get_dir("0" * 64)
    for bad in ("../../etc", "A" * 64, "0" * 63, ""):
        with pytest.raises(ValueError, match="64 lowercase"):
            store.get_dir(bad)
