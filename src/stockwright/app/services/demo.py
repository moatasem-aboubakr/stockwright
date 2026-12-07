"""Demo organisations (``stockwright seed-demo``) and their replay clock.

A demo organisation is marked by ``organizations.demo_dataset``. Seeding loads the bundled sample (see
``stockwright/app/demo/README.md``) through the normal upload pipeline up to ``replay_weeks`` before its end;
each weekly cycle then ingests the next week of the sample, again through the pipeline, and rolls a synthetic
inventory snapshot forward (on-hand minus the week's demand plus approved demo orders that have arrived).
The clock is the organisation's own data: the next week is the first sample week after its latest order line.
A cycle job records the week it advanced to in its payload (``demo_week``) before ingesting anything, so a
retry of the same job finishes that week (re-uploading identical bytes is idempotent, and the rolled inventory
snapshot is written only if it is still missing) instead of moving the clock a second week.
"""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from importlib import resources
from typing import Any, Final

import pandas as pd
from sqlalchemy import Column, MetaData, Table, Text, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from stockwright.app.config import Settings
from stockwright.app.context import Platform
from stockwright.app.db import Database, bind_tenant, utcnow
from stockwright.app.errors import AppError
from stockwright.app.models import (
    InventorySnapshot,
    Job,
    OrderLine,
    OrderProposal,
    ProposalStatus,
    ProposedOrderLine,
    Role,
    SupplySettings,
    UploadKind,
    User,
)
from stockwright.app.security.passwords import check_policy
from stockwright.app.services import audit, backtests, forecasting, orders, registry, uploads
from stockwright.app.services.access import OrgAccess, Principal
from stockwright.app.services.audit import Actor
from stockwright.app.services.orgs import create_org
from stockwright.app.services.panel import json_safe
from stockwright.ml.constants import week_floor

DATASET: Final[str] = "online_retail_ii_sample"
LINES_RESOURCE: Final[str] = "online_retail_ii_sample.csv.gz"
PRODUCTS_RESOURCE: Final[str] = "online_retail_ii_products.csv"
INITIAL_COVER_WEEKS: Final[float] = 4.0

# organizations.demo_dataset (migration 0002) is set only here; a lightweight table keeps the ORM model as is.
_organizations = Table("organizations", MetaData(), Column("id"), Column("demo_dataset", Text))


class DemoError(AppError):
    status_code = 409


def _resource(name: str) -> bytes:
    return resources.files("stockwright.app.demo").joinpath("data", name).read_bytes()


def sample_lines() -> pd.DataFrame:
    import io  # noqa: PLC0415 - only needed here

    frame = pd.read_csv(io.BytesIO(_resource(LINES_RESOURCE)), compression="gzip", dtype=str)
    frame["week"] = week_floor(pd.to_datetime(frame["ordered_at"]))
    return frame


def demo_dataset(db: Session, org_id: uuid.UUID) -> str | None:
    value = db.execute(select(_organizations.c.demo_dataset).where(_organizations.c.id == org_id)).scalar()
    return str(value) if value is not None else None


def mark_demo(db: Session, org_id: uuid.UUID, dataset: str = DATASET) -> None:
    db.execute(update(_organizations).where(_organizations.c.id == org_id).values(demo_dataset=dataset))


def _ingest(
    database: Database,
    settings: Settings,
    org_id: uuid.UUID,
    *,
    kind: UploadKind,
    filename: str,
    data: bytes,
    created_by: uuid.UUID | None,
    now: datetime,
) -> dict[str, Any]:
    """Register and ingest an upload in-process, through the same code as the upload API and worker."""
    actor = Actor(user_id=created_by)
    with database.transaction() as db:
        upload, _ = uploads.register_upload(
            db,
            settings,
            org_id,
            kind=kind,
            filename=filename,
            data=data,
            created_by=created_by,
            actor=actor,
            via="demo",
            enqueue_ingest=False,
        )
        upload_id = upload.id
    result = uploads.ingest_upload(database, settings, org_id, upload_id, now=now)
    if kind is UploadKind.ORDERS:
        result["demand"] = uploads.rebuild_demand(database, org_id, now=now)
    return result


def _csv(frame: pd.DataFrame) -> bytes:
    return frame.to_csv(index=False, lineterminator="\n").encode()


def _latest_week(db: Session, org_id: uuid.UUID) -> pd.Timestamp | None:
    bind_tenant(db, org_id)
    latest = db.scalar(select(func.max(OrderLine.ordered_at)).where(OrderLine.org_id == org_id))
    if latest is None:
        return None
    return pd.Timestamp(week_floor(pd.DatetimeIndex([pd.Timestamp(latest).tz_convert(None)]))[0])


def _inventory_csv(rows: list[dict[str, Any]]) -> bytes:
    return _csv(pd.DataFrame(rows, columns=["sku", "as_of", "on_hand", "on_order"]))


def _initial_inventory(lines: pd.DataFrame, end_week: pd.Timestamp) -> bytes:
    """Synthetic opening stock: four weeks of each SKU's mean demand over the last eight loaded weeks."""
    window = lines.loc[(lines["week"] > end_week - pd.Timedelta(weeks=8)) & (lines["week"] <= end_week)]
    weekly = window.assign(q=window["quantity"].astype(float)).groupby("sku")["q"].sum() / 8.0
    as_of = (end_week + pd.Timedelta(days=6)).date().isoformat()
    rows = [
        {
            "sku": sku,
            "as_of": as_of,
            "on_hand": math.ceil(INITIAL_COVER_WEEKS * weekly.get(sku, 0.0)),
            "on_order": 0,
        }
        for sku in sorted(lines["sku"].unique())
    ]
    return _inventory_csv(rows)


def _rolled_inventory(db: Session, org_id: uuid.UUID, week_lines: pd.DataFrame, week: pd.Timestamp) -> bytes:
    """Next synthetic snapshot: previous on-hand minus the week's demand (lost sales) plus arrivals."""
    from stockwright.app.services.orders import _latest_snapshots  # noqa: PLC0415 - shared helper

    snapshots = _latest_snapshots(db, org_id)
    demand = week_lines.assign(q=week_lines["quantity"].astype(float)).groupby("sku")["q"].sum()
    approved = db.execute(
        select(
            ProposedOrderLine.sku,
            ProposedOrderLine.quantity,
            ProposedOrderLine.order_week,
            ProposedOrderLine.details,
        )
        .join(
            OrderProposal,
            (OrderProposal.org_id == ProposedOrderLine.org_id)
            & (OrderProposal.id == ProposedOrderLine.proposal_id),
        )
        .where(
            ProposedOrderLine.org_id == org_id,
            ProposedOrderLine.quantity > 0,
            OrderProposal.status.in_([ProposalStatus.APPROVED.value, ProposalStatus.EXPORTED.value]),
        )
    ).all()
    arriving: dict[str, float] = {}
    in_transit: dict[str, float] = {}
    for sku, quantity, order_week, details in approved:
        lead = float(((details or {}).get("lead_time") or {}).get("mean_weeks") or 1.0)
        arrival = pd.Timestamp(order_week) + pd.Timedelta(weeks=math.ceil(lead))
        snapshot = snapshots.get(sku)
        # Everything that arrived after the snapshot being rolled forward, up to and including this week.
        previous_week = (
            pd.Timestamp(snapshot.as_of) - pd.Timedelta(days=6)
            if snapshot is not None
            else week - pd.Timedelta(weeks=1)
        )
        if previous_week < arrival <= week:
            arriving[sku] = arriving.get(sku, 0.0) + float(quantity)
        elif arrival > week:
            in_transit[sku] = in_transit.get(sku, 0.0) + float(quantity)
    as_of = (week + pd.Timedelta(days=6)).date().isoformat()
    rows = []
    for sku, snapshot in sorted(snapshots.items()):
        on_hand = max(0.0, float(snapshot.on_hand) + arriving.get(sku, 0.0) - float(demand.get(sku, 0.0)))
        rows.append({"sku": sku, "as_of": as_of, "on_hand": on_hand, "on_order": in_transit.get(sku, 0.0)})
    return _inventory_csv(rows)


def _job_week(database: Database, job_id: uuid.UUID | None) -> pd.Timestamp | None:
    """The replay week an earlier attempt of this job advanced to, if any."""
    if job_id is None:
        return None
    with database.transaction() as db:
        payload = db.scalar(select(Job.payload).where(Job.id == job_id))
    recorded = (payload or {}).get("demo_week")
    return pd.Timestamp(date.fromisoformat(str(recorded))) if recorded else None


def _record_job_week(database: Database, job_id: uuid.UUID | None, week: pd.Timestamp) -> None:
    if job_id is None:
        return
    with database.transaction() as db:
        db.execute(
            update(Job)
            .where(Job.id == job_id)
            .values(
                payload=Job.payload.op("||")(func.jsonb_build_object("demo_week", week.date().isoformat()))
            )
        )


def advance_week(
    database: Database,
    settings: Settings,
    org_id: uuid.UUID,
    *,
    now: datetime,
    job_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Ingest the next week of the bundled sample and a rolled inventory snapshot (demo organisations).

    With a ``job_id`` the week is recorded on the job first; a retry of that job completes the same week."""
    lines = sample_lines()
    week = _job_week(database, job_id)
    if week is None:
        with database.tenant_tx(org_id) as db:
            cursor = _latest_week(db, org_id)
        remaining = lines.loc[lines["week"] > cursor] if cursor is not None else lines
        if remaining.empty:
            return {"advanced": False, "exhausted": True}
        week = pd.Timestamp(remaining["week"].min())
        _record_job_week(database, job_id, week)
    week_lines = lines.loc[lines["week"] == week]
    result = _ingest(
        database,
        settings,
        org_id,
        kind=UploadKind.ORDERS,
        filename=f"demo-replay-{week.date().isoformat()}.csv",
        data=_csv(week_lines.drop(columns=["week"])),
        created_by=None,
        now=now,
    )
    as_of = (week + pd.Timedelta(days=6)).date()
    with database.tenant_tx(org_id) as db:
        rolled = db.scalars(
            select(InventorySnapshot.sku).where(
                InventorySnapshot.org_id == org_id, InventorySnapshot.as_of == as_of
            )
        ).first()
        inventory = None if rolled is not None else _rolled_inventory(db, org_id, week_lines, week)
    if inventory is not None:  # a retried job whose earlier attempt already rolled this week skips it
        _ingest(
            database,
            settings,
            org_id,
            kind=UploadKind.INVENTORY,
            filename=f"demo-inventory-{week.date().isoformat()}.csv",
            data=inventory,
            created_by=None,
            now=now,
        )
    return {"advanced": True, "week": week.date().isoformat(), "lines": len(week_lines), "upload": result}


@dataclass(frozen=True)
class SeedOptions:
    email: str
    password: str
    display_name: str
    org_name: str
    replay_weeks: int
    run_pipeline: bool


def seed_demo(platform: Platform, options: SeedOptions) -> dict[str, Any]:
    """Create the demo user and organisation, load the sample through the pipeline and optionally run the
    backtest, promotion, forecast and a draft proposal. Returns a summary for the CLI."""
    settings, database = platform.settings, platform.database
    password = check_policy(options.password, email=options.email)
    now = utcnow()
    with database.transaction() as db:
        if db.scalars(select(User.id).where(User.email == options.email)).first() is not None:
            raise DemoError("user_exists", "A user with this e-mail already exists; choose another address.")
        user = User(
            email=options.email,
            password_hash=platform.passwords.hash(password),
            display_name=options.display_name,
            email_verified_at=now,
        )
        db.add(user)
        db.flush()
        actor = Actor(user_id=user.id)
        audit.record(
            db,
            "user.registered",
            actor=actor,
            target_type="user",
            target_id=user.id,
            details={"via": "seed-demo"},
        )
        org = create_org(db, user, options.org_name, actor=actor)
        mark_demo(db, org.id)
        bind_tenant(db, org.id)
        db.execute(
            insert(SupplySettings)
            .values(
                org_id=org.id,
                review_period_weeks=1,
                service_level=0.95,
                holding_cost_rate=0.25,
                default_lead_time_mean_weeks=2.5,
                default_lead_time_cv=0.4,
                currency="GBP",
                rule_cover_weeks=4,
                rule_lookback_weeks=8,
                updated_by=user.id,
            )
            .on_conflict_do_nothing(index_elements=["org_id"])
        )
        user_id, org_id = user.id, org.id

    lines = sample_lines()
    weeks = sorted(lines["week"].unique())
    if options.replay_weeks >= len(weeks):
        raise DemoError("replay_too_long", f"The sample has {len(weeks)} weeks; choose fewer replay weeks.")
    end_week = pd.Timestamp(weeks[len(weeks) - 1 - options.replay_weeks])
    loaded = lines.loc[lines["week"] <= end_week]
    summary: dict[str, Any] = {"user_id": str(user_id), "org_id": str(org_id), "dataset": DATASET}
    summary["products"] = _ingest(
        database,
        settings,
        org_id,
        kind=UploadKind.PRODUCTS,
        filename="demo-products.csv",
        data=_resource(PRODUCTS_RESOURCE),
        created_by=user_id,
        now=now,
    )
    summary["orders"] = _ingest(
        database,
        settings,
        org_id,
        kind=UploadKind.ORDERS,
        filename="demo-orders.csv",
        data=_csv(loaded.drop(columns=["week"])),
        created_by=user_id,
        now=now,
    )
    summary["inventory"] = _ingest(
        database,
        settings,
        org_id,
        kind=UploadKind.INVENTORY,
        filename="demo-inventory.csv",
        data=_initial_inventory(loaded, end_week),
        created_by=user_id,
        now=now,
    )
    summary["loaded_through"] = end_week.date().isoformat()
    summary["replay_weeks_available"] = options.replay_weeks
    if options.run_pipeline:
        summary["pipeline"] = _run_pipeline(platform, org_id, user_id)
    rendered: dict[str, Any] = json_safe(summary)
    return rendered


def _run_pipeline(platform: Platform, org_id: uuid.UUID, user_id: uuid.UUID) -> dict[str, Any]:
    settings, database = platform.settings, platform.database
    now = utcnow()
    with database.transaction() as db:
        user = db.get_one(User, user_id)
        access = OrgAccess(
            org_id=org_id,
            role=Role.OWNER,
            principal=Principal(user=user, session=None, api_key=None, ip=None),
        )
        protocol = backtests.protocol_for(settings, None)
        backtest = backtests.create_backtest_record(db, access, protocol, now=now, job_id=None)
        backtest_id = backtest.id
    result: dict[str, Any] = {"backtest": backtests.run_backtest_job(database, settings, org_id, backtest_id)}
    candidate_id = uuid.UUID(result["backtest"]["candidate_model_version_id"])
    with database.transaction() as db:
        user = db.get_one(User, user_id)
        access = OrgAccess(
            org_id=org_id,
            role=Role.OWNER,
            principal=Principal(user=user, session=None, api_key=None, ip=None),
        )
        decision, _ = registry.promote(db, settings, access, candidate_id, now=now)
        result["gate"] = {
            "outcome": decision.outcome,
            "p_value": decision.p_value,
            "alpha_k": decision.alpha_k,
        }
    with database.transaction() as db:
        has_champion = backtests.current_champion(db, org_id) is not None
    if not has_champion:
        result["note"] = "the gate did not promote the candidate, so no forecast or proposal was created"
        return result
    run = forecasting.run_forecast(database, settings, org_id, job_id=None)
    result["forecast"] = run
    with database.transaction() as db:
        proposal = orders.build_proposal(
            db,
            settings,
            org_id,
            run_id=uuid.UUID(run["forecast_run_id"]),
            created_by=None,
            actor=audit.SYSTEM,
            now=now,
        )
        result["proposal_id"] = str(proposal.id)
    return result
