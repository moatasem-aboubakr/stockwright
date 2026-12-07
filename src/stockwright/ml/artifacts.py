"""Content-addressed artifact store for model directories (ARCHITECTURE §3.10, §7; ADR-0008).

``put_dir`` stores a directory as ``root/sha256/<digest>/content/...``, next to
``root/sha256/<digest>/manifest.json`` listing every file's relative path, size and SHA-256. The digest is the
SHA-256 of the canonical JSON of that file list, so it addresses the whole tree: any change to a name, a size
or a byte gives another digest. ``get_dir`` re-hashes everything against the manifest and the manifest against
the digest before returning the content directory, and raises :class:`ArtifactCorrupt` on any mismatch,
missing or extra file.

Only ``.json``, ``.txt`` (LightGBM model text) and ``.parquet`` files are accepted, and their content must
match the type (JSON that parses, UTF-8 text, parquet magic bytes), so a renamed binary such as a pickle is
refused too. Symbolic links and special files are refused. Writes go to a temporary directory under the root
and are moved into place with an atomic rename, so readers never see a partial artifact.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Final

ALLOWED_SUFFIXES: Final[frozenset[str]] = frozenset({".json", ".txt", ".parquet"})
MANIFEST_FORMAT: Final[int] = 1
_DIGEST = re.compile(r"[0-9a-f]{64}")
_PARQUET_MAGIC: Final[bytes] = b"PAR1"
_CHUNK: Final[int] = 1 << 20


class ArtifactError(Exception):
    """Base class for artifact store errors."""


class ArtifactRefused(ArtifactError):  # noqa: N818 - reads as a verdict, like ArtifactCorrupt
    """The directory contains a file the store does not accept."""


class ArtifactCorrupt(ArtifactError):  # noqa: N818 - name fixed by the architecture contract (§11)
    """A stored artifact does not match its manifest or digest."""


class ArtifactNotFound(ArtifactError, KeyError):  # noqa: N818 - mirrors KeyError semantics
    """No artifact with this digest."""


@dataclass(frozen=True)
class FileEntry:
    path: str  # relative POSIX path
    size: int
    sha256: str


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def _canonical(entries: list[FileEntry]) -> bytes:
    files = [
        {"path": e.path, "sha256": e.sha256, "size": e.size} for e in sorted(entries, key=lambda e: e.path)
    ]
    return json.dumps(
        {"format": MANIFEST_FORMAT, "files": files}, sort_keys=True, separators=(",", ":")
    ).encode()


def tree_digest(entries: list[FileEntry]) -> str:
    """SHA-256 of the canonical manifest of a file list (the artifact's address)."""
    return hashlib.sha256(_canonical(entries)).hexdigest()


def _check_content(path: Path, relative: str) -> None:
    suffix = path.suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise ArtifactRefused(f"{relative}: file type {suffix or '(none)'} is not allowed")
    if suffix == ".parquet":
        size = path.stat().st_size
        with path.open("rb") as handle:
            head = handle.read(4)
            handle.seek(max(size - 4, 0))
            tail = handle.read(4)
        if size < 8 or head != _PARQUET_MAGIC or tail != _PARQUET_MAGIC:
            raise ArtifactRefused(f"{relative}: not a parquet file")
        return
    try:
        text = path.read_bytes().decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ArtifactRefused(f"{relative}: not UTF-8 text") from exc
    if "\x00" in text:
        raise ArtifactRefused(f"{relative}: contains NUL bytes")
    if suffix == ".json":
        try:
            json.loads(text)
        except json.JSONDecodeError as exc:
            raise ArtifactRefused(f"{relative}: invalid JSON ({exc.msg})") from exc


def scan_dir(directory: Path) -> list[FileEntry]:
    """Validate every file under ``directory`` against the allow-list and return their manifest entries."""
    if not directory.is_dir() or directory.is_symlink():
        raise ArtifactRefused(f"{directory} is not a directory")
    entries: list[FileEntry] = []
    for current, dirnames, filenames in os.walk(directory, followlinks=False):
        base = Path(current)
        for name in dirnames:
            if (base / name).is_symlink():
                raise ArtifactRefused(
                    f"{(base / name).relative_to(directory)}: symbolic links are not allowed"
                )
        for name in filenames:
            path = base / name
            relative = path.relative_to(directory).as_posix()
            if path.is_symlink() or not path.is_file():
                raise ArtifactRefused(f"{relative}: only regular files are allowed")
            _check_content(path, relative)
            entries.append(FileEntry(relative, path.stat().st_size, _sha256(path)))
    if not entries:
        raise ArtifactRefused(f"{directory} contains no files")
    return sorted(entries, key=lambda e: e.path)


class ArtifactStore:
    """Model directories stored under their SHA-256 tree digest (see the module docstring)."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self._objects = self.root / "sha256"

    def _location(self, digest: str) -> Path:
        if not _DIGEST.fullmatch(digest):
            raise ValueError("a digest is 64 lowercase hexadecimal characters")
        return self._objects / digest

    def has(self, digest: str) -> bool:
        return self._location(digest).is_dir()

    def put_dir(self, path: Path) -> str:
        """Store a copy of ``path`` and return its digest; storing identical content again is a no-op."""
        entries = scan_dir(Path(path))
        digest = tree_digest(entries)
        target = self._location(digest)
        if target.is_dir():
            self.get_dir(digest)
            return digest
        self._objects.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=".incoming-", dir=self._objects))
        try:
            for entry in entries:
                destination = staging / "content" / entry.path
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(Path(path) / entry.path, destination)
            copied = scan_dir(staging / "content")
            if tree_digest(copied) != digest:
                raise ArtifactCorrupt(f"{path} changed while it was being stored")
            (staging / "manifest.json").write_bytes(_canonical(entries))
            try:
                staging.rename(target)
            except OSError:
                if not target.is_dir():
                    raise
                # Another writer stored the same content first; the copy is identical by construction.
                self.get_dir(digest)
        finally:
            if staging.exists():
                shutil.rmtree(staging)
        return digest

    def get_dir(self, digest: str) -> Path:
        """Verify the artifact and return its content directory; ``ArtifactCorrupt`` on any mismatch."""
        location = self._location(digest)
        if not location.is_dir():
            raise ArtifactNotFound(digest)
        manifest_path = location / "manifest.json"
        try:
            manifest = json.loads(manifest_path.read_bytes())
            recorded = [
                FileEntry(str(f["path"]), int(f["size"]), str(f["sha256"])) for f in manifest["files"]
            ]
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise ArtifactCorrupt(f"{digest}: unreadable manifest ({exc})") from exc
        if manifest.get("format") != MANIFEST_FORMAT or tree_digest(recorded) != digest:
            raise ArtifactCorrupt(f"{digest}: manifest does not match the digest")
        content = location / "content"
        try:
            actual = scan_dir(content)
        except ArtifactRefused as exc:
            raise ArtifactCorrupt(f"{digest}: {exc}") from exc
        if actual != sorted(recorded, key=lambda e: e.path):
            changed = sorted({e.path for e in actual} ^ {e.path for e in recorded}) or [
                a.path for a, r in zip(actual, sorted(recorded, key=lambda e: e.path), strict=True) if a != r
            ]
            raise ArtifactCorrupt(f"{digest}: content differs from the manifest ({changed[:5]})")
        return content
