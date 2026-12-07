"""Queue transactional e-mails. Messages are composed (and any link token minted) by the worker, so raw
tokens never sit in the jobs table."""

from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from stockwright.app.services.jobs import enqueue


def queue_email(db: Session, template: str, **payload: str) -> None:
    enqueue(db, "send_email", org_id=None, payload={"template": template, **payload})


def security_notice(db: Session, user_id: uuid.UUID, event: str) -> None:
    queue_email(db, "security_notice", user_id=str(user_id), event=event)
