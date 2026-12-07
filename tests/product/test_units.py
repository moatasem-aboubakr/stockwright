"""Unit tests of product helpers that need no database: payload checks, the breach rule, JSON conversion, the
service-level quantiles of the decision replay and customer references."""

from __future__ import annotations

import gzip
import itertools
import math
import uuid
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest
from pydantic import SecretStr

from stockwright.app.config import Settings
from stockwright.app.models import Product, SupplySettings
from stockwright.app.services import backtests, monitoring, uploads
from stockwright.app.services.panel import customer_ref, json_safe, lead_time_profile, supply_inputs
from stockwright.ml.decision import LeadTime, order_up_to


def _gz(data: bytes) -> bytes:
    return gzip.compress(data, mtime=0)


def test_payload_checks() -> None:
    uploads.check_payload(b"\xef\xbb\xbfsku\nA\n", cap=1024)  # a UTF-8 BOM is fine
    uploads.check_payload(_gz("sku\nCaf\u00e9\n".encode()), cap=1024)
    with pytest.raises(uploads.PayloadError) as bomb:
        uploads.check_payload(_gz(b"0" * 10_000), cap=4_096)
    assert bomb.value.code == "decompressed_too_large"
    with pytest.raises(uploads.PayloadError) as plain:
        uploads.check_payload(b"x" * 5_000, cap=4_096)
    assert plain.value.code == "file_too_large"
    with pytest.raises(uploads.PayloadError) as latin:
        uploads.check_payload("Caf\u00e9".encode("latin-1"), cap=1024)
    assert latin.value.code == "bad_encoding"
    with pytest.raises(uploads.PayloadError) as truncated:
        uploads.check_payload(_gz(b"sku\nA\n" * 100)[:-10], cap=1024)
    assert truncated.value.code == "malformed_gzip"
    # A multi-byte character split across decompression chunks still decodes.
    text = ("\u00e9" * (1 << 20)).encode()
    uploads.check_payload(_gz(text), cap=len(text) + 1)
    with pytest.raises(uploads.PayloadError) as empty:
        uploads.check_payload(_gz(b""), cap=1024)
    assert empty.value.code == "empty_file"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("../../etc/passwd.csv", "passwd.csv"),
        ("C:\\Users\\me\\orders.csv", "orders.csv"),
        ("bad\x00name\n.csv", "badname.csv"),
        ("", "upload.csv"),
        (None, "upload.csv"),
        ("/", "upload.csv"),
    ],
)
def test_clean_filename(raw: str | None, expected: str) -> None:
    assert uploads.clean_filename(raw) == expected


def test_read_table_parses_strings_and_reports_errors() -> None:
    frame = uploads.read_table("sku,quantity\n007,1.50\n", max_rows=10)
    assert frame.to_dict("records") == [{"sku": "007", "quantity": "1.50"}]
    assert len(uploads.read_table("a\n" + "1\n" * 50, max_rows=5)) == 6  # one past the limit, then stop
    with pytest.raises(uploads.PayloadError) as malformed:
        uploads.read_table('a,b\n"x,1\n', max_rows=10)
    assert malformed.value.code == "malformed_csv"


def _weeks(n: int) -> list[date]:
    return [date(2026, 1, 5) + timedelta(weeks=k) for k in range(n)]


def test_breach_rule() -> None:
    weeks = _weeks(6)
    healthy = [(w, 0.8, 50) for w in weeks]
    check = monitoring.breach_check(healthy, window=4, alpha=0.01, min_observations=30)
    assert check is not None
    assert not check.breach
    assert check.n == 200
    assert check.covered == 160
    assert check.window_end == weeks[-1]
    # Only the most recent window counts: early misses do not matter once coverage recovers.
    recovered = [(w, 0.1, 50) for w in weeks[:2]] + healthy[2:]
    assert not monitoring.breach_check(recovered, window=4, alpha=0.01, min_observations=30).breach  # type: ignore[union-attr]
    broken = healthy[:2] + [(w, 0.55, 50) for w in weeks[2:]]
    result = monitoring.breach_check(broken, window=4, alpha=0.01, min_observations=30)
    assert result is not None
    assert result.breach
    assert result.upper_bound < 0.8
    # Too few weeks or observations: no verdict.
    assert monitoring.breach_check(broken[:3], window=4, alpha=0.01, min_observations=30) is None
    assert (
        monitoring.breach_check([(w, 0.0, 5) for w in weeks], window=4, alpha=0.01, min_observations=30)
        is None
    )
    # Slightly low coverage on few observations is not significant.
    near = [(w, 0.7, 10) for w in weeks]
    assert not monitoring.breach_check(near, window=4, alpha=0.01, min_observations=30).breach  # type: ignore[union-attr]
    # Points without a coverage value are ignored.
    gaps = [(weeks[0], None, 10), *healthy[1:]]
    assert monitoring.breach_check(gaps, window=4, alpha=0.01, min_observations=30) is not None


def test_service_quantiles_match_order_up_to() -> None:
    rng = np.random.default_rng(3)
    paths = rng.gamma(2.0, 3.0, size=(5, 400, 8))
    lead = LeadTime(2.0, 0.4)
    levels = (0.5, 0.8, 0.9, 0.95)
    expected = np.column_stack(
        [order_up_to(paths, lead, 1, level, np.random.default_rng(11)).level for level in levels]
    )
    demand = order_up_to(paths, lead, 1, 0.5, np.random.default_rng(11)).demand
    np.testing.assert_array_equal(backtests.service_quantiles(demand.protection, levels), expected)


def test_json_safe() -> None:
    value = {
        "a": np.float64(1.5),
        "b": float("nan"),
        "c": np.int64(3),
        "d": [np.inf, pd.Timestamp("2026-01-05"), pd.Timestamp("2026-01-05 10:30")],
        "e": np.array([1, 2]),
        "f": uuid.UUID(int=1),
        "g": date(2026, 1, 1),
        "h": pd.NA,
        "i": np.bool_(True),
    }
    assert json_safe(value) == {
        "a": 1.5,
        "b": None,
        "c": 3,
        "d": [None, "2026-01-05", "2026-01-05T10:30:00"],
        "e": [1, 2],
        "f": "00000000-0000-0000-0000-000000000001",
        "g": "2026-01-01",
        "h": None,
        "i": True,
    }


def test_customer_ref_is_keyed_and_stable() -> None:
    key_a = SecretStr("A" * 43 + "=")
    key_b = SecretStr("B" * 43 + "=")
    a = Settings(environment="test", secret_encryption_key=key_a)
    b = Settings(environment="test", secret_encryption_key=key_b)
    assert customer_ref(a, "C123") == customer_ref(a, " C123 ")
    assert customer_ref(a, "C123") != customer_ref(b, "C123")
    assert len(customer_ref(a, "C123")) == 32
    assert "C123" not in customer_ref(a, "C123")


def test_supply_inputs_fall_back_and_simulate_costs() -> None:
    supply = SupplySettings(
        holding_cost_rate=0.25, default_lead_time_mean_weeks=3.0, default_lead_time_cv=0.5
    )
    products = {
        "A": Product(
            sku="A",
            unit_cost=2.0,
            unit_price=5.0,
            moq=10,
            case_pack=6,
            lead_time_mean_weeks=1.0,
            lead_time_cv=0.2,
        ),
        "B": Product(sku="B", unit_cost=None, unit_price=None, moq=1, case_pack=1),
    }
    prices = pd.Series({"A": 4.0, "B": 10.0})
    inputs = supply_inputs(["A", "B", "C"], products, prices, supply)
    assert inputs.skus == ["A", "B"]
    assert inputs.skipped == {"C": "no_price"}
    assert inputs.cost_source == ["product", "simulated"]
    assert inputs.costs.unit_cost.tolist() == [2.0, 6.0]
    assert inputs.costs.unit_price.tolist() == [5.0, 10.0]
    assert inputs.lead_time_source == ["product", "default"]
    assert inputs.lead_times[1].mean_weeks == 3.0
    assert inputs.moq.tolist() == [10, 1]
    assert inputs.case_pack.tolist() == [6, 1]
    long = lead_time_profile(8.0, 0.5)
    assert long.max_weeks >= 20
    assert math.isclose(long.pmf().sum(), 1.0)
    assert lead_time_profile(1.0, 0.0).max_weeks == 6


def test_protocol_bounds_and_origins() -> None:
    settings = Settings(environment="test", backtest_families=("naive", "moving_average"))
    protocol = backtests.protocol_for(settings, None)
    assert protocol.families == ("naive", "moving_average")
    # warm-up 4 + selection 6 + held-out evaluation 12 origins, horizon 8, 13 weeks of minimum history
    assert (protocol.warmup_origins, protocol.selection_origins, protocol.scored_origins) == (4, 6, 12)
    assert protocol.required_weeks == 8 + 22 + 13
    origins = backtests.select_origins(pd.Timestamp("2026-06-29"), protocol)
    assert len(origins) == 22
    assert origins[-1] == pd.Timestamp("2026-05-04")
    assert all((b - a).days == 7 for a, b in itertools.pairwise(origins))
    with pytest.raises(Exception, match="Unavailable model families"):
        backtests.protocol_for(settings, ["lightgbm"])
    with_chronos = Settings(environment="test", chronos_model_path="/weights/chronos-2")
    assert "chronos2" in backtests.available_families(with_chronos)
    with pytest.raises(ValueError, match="BACKTEST_FAMILIES"):
        Settings(environment="test", backtest_families=("prophet",))
