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
from stockwright.app.services import backtests, forecasting, monitoring, uploads
from stockwright.app.services.panel import customer_ref, json_safe, lead_time_profile, supply_inputs
from stockwright.ml.constants import LEVELS, level_cols
from stockwright.ml.decision import LeadTime, order_up_to
from stockwright.ml.stats import clopper_pearson, paired_bootstrap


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


def _coverage_rows(hit_rates: list[float], rows_per_sku: list[int]) -> pd.DataFrame:
    """Scored rows whose 80 % and 95 % intervals cover a given share of each SKU's rows."""
    frames = []
    for i, (rate, n) in enumerate(zip(hit_rates, rows_per_sku, strict=True)):
        covered = np.arange(n) < round(rate * n)
        frames.append(
            pd.DataFrame(
                {
                    "sku": f"S{i:02d}",
                    "y": 5.0,
                    "q0.1": np.where(covered, 0.0, 6.0),
                    "q0.9": 10.0,
                    "q0.025": np.where(covered, 0.0, 6.0),
                    "q0.975": 10.0,
                }
            )
        )
    return pd.concat(frames, ignore_index=True)


def test_headline_coverage_interval_resamples_skus_not_dependent_rows() -> None:
    assert level_cols((0.1, 0.9, 0.025, 0.975)) == ["q0.1", "q0.9", "q0.025", "q0.975"]
    protocol = backtests.Protocol(families=("naive",), scored_origins=12, warmup_origins=4)
    # 30 SKUs x 12 origins x 8 horizons; pooled 80 % coverage is on target, per-SKU coverage is not.
    rates = [0.4 + 0.6 * i / 29 for i in range(30)]
    rows = _coverage_rows(rates, [96] * 30)
    per_sku = {"naive": pd.Series(1.0, index=sorted(rows["sku"].unique()))}
    uncalibrated = rows.assign(model="naive")

    def headline(frame: pd.DataFrame) -> backtests.Headline:
        return backtests._headline(
            "naive", "seasonal_naive", frame, uncalibrated=uncalibrated, per_sku=per_sku, protocol=protocol
        )

    cov = headline(rows).coverage_80
    flags = rows["q0.1"].to_numpy() <= rows["y"].to_numpy()
    assert cov.estimate == pytest.approx(flags.mean())
    # With equal rows per SKU the interval is the SKU bootstrap of per-SKU coverage, as for SQL ...
    reference = paired_bootstrap(
        flags.reshape(30, 96).mean(axis=1), n=protocol.bootstrap_resamples, seed=protocol.seed
    )
    assert (cov.ci_low, cov.ci_high) == pytest.approx((reference.ci_low, reference.ci_high), abs=1e-12)
    # ... and far wider than a binomial interval that treats the 2,880 dependent rows as independent.
    binomial_low, binomial_high = clopper_pearson(int(flags.sum()), flags.size)
    assert cov.ci_high - cov.ci_low > 3 * (binomial_high - binomial_low)

    # Unequal row counts keep the pooled estimate (covered rows / rows), not the mean of per-SKU means.
    uneven = _coverage_rows([1.0, 0.5, 0.5], [40, 8, 8])
    cov95 = headline(uneven).coverage_95
    assert cov95.estimate == pytest.approx(48 / 56)
    assert cov95.ci_low is not None
    assert cov95.ci_high is not None
    assert cov95.ci_low <= cov95.estimate <= cov95.ci_high
    # One SKU is one resampling unit: no interval.
    single = headline(_coverage_rows([0.75], [96])).coverage_80
    assert single.estimate == pytest.approx(0.75)
    assert single.ci_low is None
    assert single.ci_high is None


def test_decision_replay_installs_stock_at_the_origin_and_serves_the_following_weeks() -> None:
    """PREREGISTRATION §7 timing, as in experiments/pipeline/decisions.replay_levels: levels set at origin o_t
    never see the demand they serve. Stock ceil(S(o_0)) is installed at o_0, replay week t is calendar week
    o_t + 1, and its review uses S(o_{t+1}) (the last week repeats the previous level)."""
    weeks = pd.date_range("2026-01-05", periods=30, freq="7D")
    protocol = backtests.Protocol(families=("naive",), scored_origins=3, warmup_origins=1, sample_paths=50)
    scored = backtests.select_origins(weeks[-1], protocol)[-3:]
    # Steady demand of 2 with a spike in the week of the first scored origin.
    panel = pd.DataFrame(
        [
            {"sku": sku, "week": week, "y": 100.0 if week == scored[0] else 2.0, "price": 5.0}
            for sku in ("A", "B")
            for week in weeks
        ]
    )
    # Every forecast quantile at origin t is c_t, so S(o_t) = 2 c_t (R + L = 2 weeks of protection).
    best_rows = pd.DataFrame(
        [
            {"sku": sku, "origin": origin, "h": h, **dict.fromkeys(level_cols(LEVELS), c)}
            for origin, c in zip(scored, (3.0, 5.0, 7.0), strict=True)
            for sku in ("A", "B")
            for h in range(1, protocol.horizon + 1)
        ]
    )
    settings = SupplySettings(
        holding_cost_rate=0.25, default_lead_time_mean_weeks=1.0, default_lead_time_cv=0.0
    )
    supply = backtests.SupplyContext(
        review_period_weeks=1,
        service_level=0.9,
        rule_cover_weeks=4,
        rule_lookback_weeks=8,
        inputs=supply_inputs(["A", "B"], {}, pd.Series({"A": 5.0, "B": 5.0}), settings),
    )
    inputs = backtests._replay_inputs(best_rows, scored, supply)
    policy, rule, actual = backtests._policy_levels(
        panel, best_rows, scored, inputs=inputs, supply=supply, protocol=protocol
    )
    np.testing.assert_allclose(policy[:, :, 0], [[6.0, 10.0, 14.0]] * 2)
    # The spike at o_0 is in the information behind S(o_0) but not in the demand the replay serves.
    np.testing.assert_array_equal(actual, np.full((2, 3), 2.0))
    np.testing.assert_allclose(rule[:, 0, inputs.cover_weeks.index(4.0)], 4.0 * (7 * 2.0 + 100.0) / 8)

    runs = backtests._replay_sweep(policy, actual, inputs, protocol.seed)
    assert runs[0].initial_on_hand.tolist() == [6.0, 6.0]
    # End of week o_1: 6 - 2 = 4 on hand, order up to S(o_1) = 10; then up to S(o_2) = 14 twice
    # (lead time 1: the first order arrives at the start of the third replay week).
    np.testing.assert_array_equal(runs[0].orders, [[6.0, 6.0, 2.0]] * 2)
    np.testing.assert_array_equal(runs[0].fill_rate, [1.0, 1.0])
    rule_runs = backtests._replay_sweep(rule, actual, inputs, protocol.seed)
    assert rule_runs[inputs.cover_weeks.index(4.0)].initial_on_hand.tolist() == [57.0, 57.0]


def test_expected_total_is_the_mean_not_a_sum_of_weekly_medians() -> None:
    """The forecast list's horizon total: weekly means estimated from the quantiles, summed. A slow mover's
    weekly median is 0, so the earlier sum of medians showed 0 units for the whole horizon."""
    weights = np.asarray(forecasting.mean_weights(LEVELS))
    assert weights.sum() == pytest.approx(1.0)
    assert (weights > 0).all()
    # Exact for a quantile function that is linear between the outer levels (a uniform distribution).
    uniform = 10.0 * np.asarray(LEVELS)
    tails = 10.0 * (LEVELS[0] ** 2 / 2 + (1 - LEVELS[-1]) * (1 + LEVELS[-1]) / 2)  # exact tail integrals
    held = 10.0 * (LEVELS[0] * LEVELS[0] + (1 - LEVELS[-1]) * LEVELS[-1])  # tails held at the outer quantiles
    assert float(weights @ uniform) == pytest.approx(5.0 - tails + held)
    # A slow mover: one unit in 30 % of weeks. Every weekly median is 0, the expected total is not.
    slow = np.where(np.asarray(LEVELS) > 0.7, 1.0, 0.0)
    weekly_mean = float(weights @ slow)
    assert slow[LEVELS.index(0.5)] == 0.0
    assert 0.2 < weekly_mean < 0.35  # true mean 0.3; linear interpolation of the step shaves a little
    assert 8 * weekly_mean > 1.5  # over the 8-week horizon
