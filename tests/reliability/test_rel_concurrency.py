"""Duplicate and concurrent submissions (ARCHITECTURE §11 "Duplicate webhook / upload / job submit", and the
champion invariant of §4.2).

Races are made deterministic by holding the first request's transaction open in this thread while the second
runs in another: the second must either block on the first's lock and then see its result, or be absorbed by a
unique constraint. Each test fails if the two requests can both pass a check-then-insert.
"""

from __future__ import annotations

import contextlib
import json
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from typing import TYPE_CHECKING, Any

import httpx
import psycopg
import pytest
from platform_support import Account
from product_support import load_panel, order_lines, promote, run_backtest, to_csv, trend_panel, upload
from pydantic import SecretStr
from sqlalchemy.orm import Session

from stockwright.app.config import Settings
from stockwright.app.context import Platform
from stockwright.app.db import utcnow
from stockwright.app.errors import ConflictError
from stockwright.app.models import Role, UploadKind, User
from stockwright.app.services import backtests, billing, cycles, forecasting, registry, uploads
from stockwright.app.services.access import OrgAccess, Principal
from stockwright.app.services.audit import SYSTEM
from stockwright.app.services.jobs import enqueue
from stockwright.app.services.stripe import sign_payload

if TYPE_CHECKING:
    from db_support import TestDatabase

pytestmark = pytest.mark.db

BLOCK_SECONDS = 1.0  # how long the second request must stay blocked behind the first one's lock


@pytest.fixture
def admin_conn(database: TestDatabase) -> Iterator[psycopg.Connection]:
    """Superuser connection for inspection: tenant tables force row-level security even for their owner."""
    with psycopg.connect(database.admin_url, autocommit=True) as conn:
        yield conn


def _count(conn: psycopg.Connection, query: str, *params: object) -> int:
    row = conn.execute(query, params).fetchone()
    assert row is not None
    return int(row[0])


def _access(platform: Platform, org_id: uuid.UUID, user_id: uuid.UUID) -> OrgAccess:
    with platform.database.transaction() as db:
        user = db.get_one(User, user_id)
    principal = Principal(user=user, session=None, api_key=None, ip=None)
    return OrgAccess(org_id=org_id, role=Role.OWNER, principal=principal)


def _race[T, U](
    platform: Platform, first_request: Callable[[Session], T], second_request: Callable[[Session], U]
) -> tuple[T, U, bool]:
    """Run ``first_request`` in a transaction held open here and ``second_request`` in another thread; commit
    the first after ``BLOCK_SECONDS``. Returns both results and whether the second was still blocked then."""
    first_session = platform.database.sessions()
    first_session.begin()
    outcome: dict[str, Any] = {}

    def second() -> None:
        try:
            with platform.database.transaction() as db:
                outcome["result"] = second_request(db)
        except Exception as exc:
            outcome["error"] = exc

    thread = threading.Thread(target=second)
    try:
        first = first_request(first_session)
        thread.start()
        thread.join(BLOCK_SECONDS)
        blocked = thread.is_alive()
        first_session.commit()
    finally:
        first_session.close()
    if thread.ident is not None:
        thread.join(30)
    assert not thread.is_alive()
    if "error" in outcome:
        raise outcome["error"]
    return first, outcome["result"], blocked


def _twice[T](platform: Platform, request: Callable[[Session], T]) -> tuple[T, T, bool]:
    return _race(platform, request, request)


# --- jobs: backtest result written once ---------------------------------------------------------------------


def test_two_copies_of_a_backtest_job_write_one_candidate(
    platform: Platform,
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    admin_conn: psycopg.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A reaped job re-runs while its first copy is still computing (worker partitioned from the database, or
    an orphaned child). Whichever copy finishes second must not add a second candidate (regression)."""
    owner = make_account("owner")
    org_id = make_org(owner)
    load_panel(platform, owner, org_id, trend_panel(n_skus=4))
    response = owner.browser.post(f"/api/v1/orgs/{org_id}/backtests", {"families": ["naive"]})
    assert response.status_code == 202, response.text
    backtest_id = uuid.UUID(response.json()["id"])
    admin_conn.execute("UPDATE jobs SET status = 'cancelled' WHERE id = %s", (response.json()["job_id"],))

    real_compute = backtests.compute_backtest
    entered, release = threading.Event(), threading.Event()
    calls: list[int] = []

    def gated_compute(*args: Any, **kwargs: Any) -> Any:
        calls.append(1)
        if len(calls) == 1:  # the first copy stalls inside its computation
            entered.set()
            assert release.wait(60)
        return real_compute(*args, **kwargs)

    monkeypatch.setattr(backtests, "compute_backtest", gated_compute)
    results: dict[str, Any] = {}

    def first_copy() -> None:
        results["first"] = backtests.run_backtest_job(
            platform.database, platform.settings, org_id, backtest_id
        )

    thread = threading.Thread(target=first_copy)
    thread.start()
    try:
        assert entered.wait(30)
        results["second"] = backtests.run_backtest_job(
            platform.database, platform.settings, org_id, backtest_id
        )
    finally:
        release.set()
        thread.join(60)
    assert "candidate_model_version_id" in results["second"]
    assert results["first"] == {"backtest_id": str(backtest_id), "already_finished": True}
    assert (
        _count(
            admin_conn,
            "SELECT count(*) FROM model_versions WHERE metrics->>'backtest_id' = %s",
            str(backtest_id),
        )
        == 1
    )
    assert (
        _count(
            admin_conn,
            "SELECT count(*) FROM audit_log WHERE action = 'backtest.completed' AND target_id = %s",
            str(backtest_id),
        )
        == 1
    )
    summary = admin_conn.execute("SELECT summary FROM backtests WHERE id = %s", (backtest_id,)).fetchone()
    assert summary is not None
    assert summary[0]["candidate_model_version_id"] == results["second"]["candidate_model_version_id"]


def test_a_late_copy_that_fails_does_not_overwrite_the_finished_backtest(
    platform: Platform,
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    admin_conn: psycopg.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two copies of one backtest job as above, but the late copy's computation fails deterministically (it
    loaded different demand, or a family was unavailable on its worker). The finished result must survive
    (regression: _mark_failed overwrote the succeeded backtest with ``failed`` and an error summary)."""
    owner = make_account("owner")
    org_id = make_org(owner)
    load_panel(platform, owner, org_id, trend_panel(n_skus=4))
    response = owner.browser.post(f"/api/v1/orgs/{org_id}/backtests", {"families": ["naive"]})
    assert response.status_code == 202, response.text
    backtest_id = uuid.UUID(response.json()["id"])
    admin_conn.execute("UPDATE jobs SET status = 'cancelled' WHERE id = %s", (response.json()["job_id"],))

    real_compute = backtests.compute_backtest
    entered, release = threading.Event(), threading.Event()
    calls: list[int] = []

    def gated_compute(*args: Any, **kwargs: Any) -> Any:
        calls.append(1)
        if len(calls) == 1:  # the first copy stalls, then fails once the other copy has finished
            entered.set()
            assert release.wait(60)
            raise ValueError("every chosen model family was unavailable")
        return real_compute(*args, **kwargs)

    monkeypatch.setattr(backtests, "compute_backtest", gated_compute)
    results: dict[str, Any] = {}

    def first_copy() -> None:
        try:
            results["first"] = backtests.run_backtest_job(
                platform.database, platform.settings, org_id, backtest_id
            )
        except Exception as exc:
            results["first_error"] = exc

    thread = threading.Thread(target=first_copy)
    thread.start()
    try:
        assert entered.wait(30)
        results["second"] = backtests.run_backtest_job(
            platform.database, platform.settings, org_id, backtest_id
        )
    finally:
        release.set()
        thread.join(60)
    assert "first_error" not in results, results.get("first_error")
    assert results["first"] == {"backtest_id": str(backtest_id), "already_finished": True}
    row = admin_conn.execute("SELECT status, summary FROM backtests WHERE id = %s", (backtest_id,)).fetchone()
    assert row is not None
    assert row[0] == "succeeded"
    assert row[1]["candidate_model_version_id"] == results["second"]["candidate_model_version_id"]


# --- duplicate job submissions ------------------------------------------------------------------------------


@pytest.fixture
def org_with_champion(
    platform: Platform, make_account: Callable[..., Account], make_org: Callable[..., uuid.UUID]
) -> tuple[Account, uuid.UUID]:
    owner = make_account("owner")
    org_id = make_org(owner)
    load_panel(platform, owner, org_id, trend_panel(n_skus=4))
    candidate = run_backtest(platform, owner, org_id, ["naive"])["summary"]["candidate_model_version_id"]
    assert promote(owner, org_id, candidate).json()["decision"]["outcome"] == "promote"
    return owner, org_id


def test_simultaneous_forecast_requests_queue_one_job(
    platform: Platform, org_with_champion: tuple[Account, uuid.UUID], admin_conn: psycopg.Connection
) -> None:
    owner, org_id = org_with_champion
    access = _access(platform, org_id, owner.user_id)
    first, second, blocked = _twice(
        platform, lambda db: forecasting.request_forecast(db, access, now=utcnow()).id
    )
    assert blocked  # serialised on the organisation row (regression: both used to pass the check)
    assert first == second
    assert (
        _count(
            admin_conn,
            "SELECT count(*) FROM jobs WHERE org_id = %s AND kind = 'forecast' AND status = 'queued'",
            org_id,
        )
        == 1
    )
    assert (
        _count(
            admin_conn,
            "SELECT coalesce(sum(value), 0) FROM usage WHERE org_id = %s AND metric = 'forecast_runs'",
            org_id,
        )
        == 1
    )


def test_simultaneous_cycle_requests_queue_one_job(
    platform: Platform,
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    admin_conn: psycopg.Connection,
) -> None:
    owner = make_account("owner")
    org_id = make_org(owner)
    access = _access(platform, org_id, owner.user_id)
    first, second, blocked = _twice(platform, lambda db: cycles.request_cycle(db, access).id)
    assert blocked
    assert first == second
    assert (
        _count(admin_conn, "SELECT count(*) FROM jobs WHERE org_id = %s AND kind = 'weekly_cycle'", org_id)
        == 1
    )
    assert (
        _count(
            admin_conn,
            "SELECT count(*) FROM audit_log WHERE org_id = %s AND action = 'cycle.requested'",
            org_id,
        )
        == 1
    )


def test_simultaneous_submissions_with_one_idempotency_key_create_one_job(
    platform: Platform, make_account: Callable[..., Account], make_org: Callable[..., uuid.UUID]
) -> None:
    owner = make_account("owner")
    org_id = make_org(owner)
    key = f"client-retry:{uuid.uuid4()}"
    first, second, blocked = _twice(
        platform,
        lambda db: enqueue(db, "rebuild_demand", org_id=org_id, payload={}, idempotency_key=key).id,
    )
    assert blocked  # waits on the uncommitted unique key, then returns the original job
    assert first == second


def test_simultaneous_identical_uploads_store_one_upload_and_one_ingest_job(
    platform: Platform,
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    admin_conn: psycopg.Connection,
) -> None:
    owner = make_account("owner")
    org_id = make_org(owner)
    data = to_csv(order_lines(trend_panel(n_skus=2, weeks=10)))

    def submit(db: Session) -> tuple[uuid.UUID, bool]:
        upload, created = uploads.register_upload(
            db,
            platform.settings,
            org_id,
            kind=UploadKind.ORDERS,
            filename="orders.csv",
            data=data,
            created_by=owner.user_id,
            actor=SYSTEM,
            via="upload",
            enqueue_ingest=True,
        )
        return upload.id, created

    (first_id, first_created), (second_id, second_created), blocked = _twice(platform, submit)
    assert blocked
    assert (first_id, first_created) == (second_id, True)
    assert second_created is False
    assert _count(admin_conn, "SELECT count(*) FROM uploads WHERE org_id = %s", org_id) == 1
    assert (
        _count(admin_conn, "SELECT count(*) FROM jobs WHERE org_id = %s AND kind = 'ingest_upload'", org_id)
        == 1
    )


def test_simultaneous_product_ingests_cannot_exceed_the_plan_sku_limit(
    platform: Platform,
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    admin_conn: psycopg.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner = make_account("owner")
    org_id = make_org(owner)  # free plan: 500 SKUs
    upload_ids = []
    for tag in ("A", "B"):
        data = ("sku\n" + "".join(f"{tag}{k:04d}\n" for k in range(300))).encode()
        response = upload(owner.browser, org_id, "products", data, f"{tag}.csv")
        assert response.status_code == 201, response.text
        upload_ids.append(uuid.UUID(response.json()["id"]))

    # Hold each ingest just after its plan-limit check until the other one reaches it too. Without a shared
    # lock both pass the check on the old count before either writes; with it the second waits for the first
    # to commit, the barrier times out, and the second then sees 300 SKUs and is rejected.
    barrier = threading.Barrier(2, timeout=BLOCK_SECONDS * 3)
    real_check = uploads.ensure_within_limit

    def gated_check(*args: Any, **kwargs: Any) -> None:
        real_check(*args, **kwargs)
        with contextlib.suppress(threading.BrokenBarrierError):
            barrier.wait()

    monkeypatch.setattr(uploads, "ensure_within_limit", gated_check)
    results: dict[uuid.UUID, Any] = {}

    def ingest(upload_id: uuid.UUID) -> None:
        try:
            results[upload_id] = uploads.ingest_upload(
                platform.database, platform.settings, org_id, upload_id, now=utcnow()
            )
        except Exception as exc:
            results[upload_id] = exc

    threads = [threading.Thread(target=ingest, args=(upload_id,)) for upload_id in upload_ids]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    assert not any(thread.is_alive() for thread in threads)

    assert _count(admin_conn, "SELECT count(*) FROM products WHERE org_id = %s", org_id) == 300
    statuses = sorted(
        str(row[0])
        for row in admin_conn.execute("SELECT status FROM uploads WHERE org_id = %s", (org_id,)).fetchall()
    )
    assert statuses == ["accepted", "rejected"], results
    rejected = admin_conn.execute(
        "SELECT report FROM uploads WHERE org_id = %s AND status = 'rejected'", (org_id,)
    ).fetchone()
    assert rejected is not None
    assert rejected[0]["errors"][0]["code"] == "plan_limit_exceeded"


def test_simultaneous_duplicate_webhook_deliveries_are_applied_once(
    platform: Platform, settings: Settings, admin_conn: psycopg.Connection
) -> None:
    stripe = settings.model_copy(update={"stripe_webhook_secret": SecretStr("whsec_reliability")})
    event_id = f"evt_{uuid.uuid4().hex}"
    payload = json.dumps(
        {"id": event_id, "type": "customer.created", "created": int(time.time()), "data": {"object": {}}}
    ).encode()
    signature = sign_payload(payload, "whsec_reliability", int(time.time()))
    first, second, blocked = _twice(
        platform,
        lambda db: billing.handle_webhook(db, stripe, payload, signature, now=utcnow()).status,
    )
    assert blocked  # the second delivery waits on the first one's event row
    assert (first, second) == ("ignored", "duplicate")
    assert (
        _count(admin_conn, "SELECT count(*) FROM billing_events WHERE provider_event_id = %s", event_id) == 1
    )


# --- champion invariant -------------------------------------------------------------------------------------


@pytest.fixture
def champion_and_challengers(
    platform: Platform, make_account: Callable[..., Account], make_org: Callable[..., uuid.UUID]
) -> dict[str, Any]:
    """A moving-average champion and two naive challengers evaluated against it (two admins)."""
    owner, admin = make_account("owner"), make_account("admin")
    org_id = make_org(owner, {Role.ADMIN: [admin]})
    load_panel(platform, owner, org_id, trend_panel())
    champion = run_backtest(platform, owner, org_id, ["moving_average"])["summary"][
        "candidate_model_version_id"
    ]
    assert promote(owner, org_id, champion).json()["decision"]["outcome"] == "promote"
    challengers = [
        run_backtest(platform, owner, org_id, families)["summary"]["candidate_model_version_id"]
        for families in (["naive"], ["naive", "moving_average"])
    ]
    return {
        "owner": owner,
        "admin": admin,
        "org_id": org_id,
        "champion": champion,
        "challengers": challengers,
    }


def _champions(conn: psycopg.Connection, org_id: uuid.UUID) -> list[str]:
    rows = conn.execute(
        "SELECT id::text FROM model_versions WHERE org_id = %s AND stage = 'champion'", (org_id,)
    ).fetchall()
    return [r[0] for r in rows]


def _simultaneously(*calls: Callable[[], httpx.Response]) -> list[httpx.Response]:
    barrier = threading.Barrier(len(calls))
    responses: list[httpx.Response | None] = [None] * len(calls)

    def run(index: int) -> None:
        barrier.wait()
        responses[index] = calls[index]()

    threads = [threading.Thread(target=run, args=(i,)) for i in range(len(calls))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    return [r for r in responses if r is not None]


def test_two_admins_promoting_at_once_leave_exactly_one_champion(
    champion_and_challengers: dict[str, Any], admin_conn: psycopg.Connection
) -> None:
    owner, admin = champion_and_challengers["owner"], champion_and_challengers["admin"]
    org_id = champion_and_challengers["org_id"]
    first, second = champion_and_challengers["challengers"]
    models = f"/api/v1/orgs/{org_id}/models"
    responses = _simultaneously(
        lambda: owner.browser.post(f"{models}/{first}/promote"),
        lambda: admin.browser.post(f"{models}/{second}/promote"),
    )
    assert len(responses) == 2
    assert all(r.status_code < 500 for r in responses), [r.text for r in responses]
    champions = _champions(admin_conn, org_id)
    assert len(champions) == 1
    promoted = [
        r.json()["model"]["id"]
        for r in responses
        if r.status_code == 200 and r.json()["model"]["stage"] == "champion"
    ]
    assert promoted == champions  # exactly one approval won; the other was decided against the new champion
    # The database itself refuses a second champion, whatever the application does.
    with pytest.raises(psycopg.errors.UniqueViolation):
        admin_conn.execute(
            "UPDATE model_versions SET stage = 'champion' WHERE org_id = %s AND id::text = ANY(%s)",
            (org_id, [first, second]),
        )


def test_a_rollback_racing_a_promotion_never_rolls_back_the_new_champion(
    platform: Platform, champion_and_challengers: dict[str, Any], admin_conn: psycopg.Connection
) -> None:
    """Admin A promotes a challenger while admin B rolls back the (old) champion B is looking at. B's request
    must be judged against the champion as it is once A has committed: not_champion (regression: it used
    to roll back A's freshly promoted model instead)."""
    org_id = champion_and_challengers["org_id"]
    old_champion = uuid.UUID(champion_and_challengers["champion"])
    challenger = uuid.UUID(champion_and_challengers["challengers"][0])
    promoting = _access(platform, org_id, champion_and_challengers["admin"].user_id)
    rolling_back = _access(platform, org_id, champion_and_challengers["owner"].user_id)

    def roll_back_old(db: Session) -> str:
        try:
            registry.rollback(db, rolling_back, old_champion, now=utcnow())
        except ConflictError as exc:
            return exc.code
        return "rolled_back"

    decision, second, blocked = _race(
        platform,
        lambda db: registry.promote(db, platform.settings, promoting, challenger, now=utcnow())[0].outcome,
        roll_back_old,
    )
    assert decision == "promote"
    assert blocked
    assert second == "not_champion"
    assert _champions(admin_conn, org_id) == [str(challenger)]
