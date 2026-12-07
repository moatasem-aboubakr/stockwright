"""Filesystem layout under ``ARTIFACT_DIR``.

Everything an organisation owns on disk (model artifact stores, exports) lives below
``<ARTIFACT_DIR>/orgs/<org_id>/`` so deleting an organisation removes all of it with one directory removal.
Product code should construct ``ml.artifacts.ArtifactStore(org_root(settings, org_id) / "models")``.
"""

from __future__ import annotations

import shutil
import uuid
from pathlib import Path

from stockwright.app.config import Settings


def org_root(settings: Settings, org_id: uuid.UUID) -> Path:
    return settings.artifact_dir / "orgs" / str(org_id)


def export_path(settings: Settings, org_id: uuid.UUID, job_id: uuid.UUID) -> Path:
    return org_root(settings, org_id) / "exports" / f"{job_id}.zip"


def remove_org_files(settings: Settings, org_id: uuid.UUID) -> bool:
    """Delete the organisation's directory; returns whether anything was removed."""
    root = org_root(settings, org_id)
    if not root.exists():
        return False
    shutil.rmtree(root)
    return True
