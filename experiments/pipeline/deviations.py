"""Machine-readable deviations from the pre-registration, collected by every stage into the run manifest.

Kinds:

- ``data``: an observed quantity differs from the value frozen in PREREGISTRATION.md;
- ``method``: the library implements a step differently from the pre-registered text (stage-1 contract
  changes);
- ``unspecified_detail``: the pre-registration is silent and the pipeline had to choose;
- ``analysis_addition``: an analysis that is reported but was not pre-registered;
- ``model_unavailable`` / ``missing_output``: something pre-registered could not run or has no output;
- ``parameter_note``: a pre-registered parameter whose effective value differs from its nominal value;
- ``smoke_mode`` / ``synthetic_input``: the run is a plumbing check, not an experiment;
- ``protocol_override``: a full-mode run whose effective config differs from
  ``experiments/config/full.json`` (``--set``, ``--origins``, ``--max-skus`` or another ``--config``), so it
  is not the pre-registered experiment.

Runs carrying a deviation of a kind in :data:`NOT_A_RESULT_KINDS` are never published and their report carries
a banner (``publish``, ``report``).

A deviation is identified by ``id``; collecting the same id twice keeps the last record.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import Any, Final, Literal

from experiments.pipeline.config import FULL_CONFIG, load_document

DeviationKind = Literal[
    "data",
    "method",
    "unspecified_detail",
    "analysis_addition",
    "model_unavailable",
    "missing_output",
    "parameter_note",
    "smoke_mode",
    "synthetic_input",
    "protocol_override",
]
KINDS: Final[tuple[str, ...]] = (
    "data",
    "method",
    "unspecified_detail",
    "analysis_addition",
    "model_unavailable",
    "missing_output",
    "parameter_note",
    "smoke_mode",
    "synthetic_input",
    "protocol_override",
)
NOT_A_RESULT_KINDS: Final[frozenset[str]] = frozenset({"smoke_mode", "synthetic_input", "protocol_override"})
"""Deviation kinds that make a run a plumbing check rather than the pre-registered experiment."""
_IGNORED_TOP_LEVEL_KEYS: Final[frozenset[str]] = frozenset({"name", "description"})


@dataclass(frozen=True)
class Deviation:
    id: str
    kind: DeviationKind
    section: str
    """PREREGISTRATION.md section the deviation refers to (e.g. "2.2")."""
    description: str
    expected: Any = None
    observed: Any = None
    stage: str = ""

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise ValueError(f"unknown deviation kind {self.kind!r}")
        if not self.id or not self.description:
            raise ValueError("a deviation needs an id and a description")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Deviation:
        return cls(
            id=str(data["id"]),
            kind=data["kind"],
            section=str(data.get("section", "")),
            description=str(data["description"]),
            expected=data.get("expected"),
            observed=data.get("observed"),
            stage=str(data.get("stage", "")),
        )


def library_deviations() -> list[Deviation]:
    """Deviations that follow from how the stage-1 library implements the protocol (always present)."""
    return [
        Deviation(
            id="gate_studentised_block_bootstrap",
            kind="method",
            section="8 (H4)",
            description=(
                "The gate uses a studentised moving-block bootstrap (bootstrap-t, Kunsch 1989; Gotze & "
                "Kunsch 1996) instead of a percentile bootstrap of the mean: the percentile version promoted "
                "equal challengers about 10% of the time at 8-12 origins against a nominal 2.5%. Looks are "
                "numbered from 1, so look 1 is tested at alpha_1 = 0.025 and the spent alphas sum to 0.05."
            ),
            expected="percentile moving-block bootstrap",
            observed="studentised moving-block bootstrap (bootstrap-t)",
        ),
        Deviation(
            id="tracking_bin_scale",
            kind="unspecified_detail",
            section="6",
            description=(
                "The tracking variant's 'bin scale' is the bin's mean absolute residual; the offset "
                "starts at "
                "the mondrian value and takes one pinball-gradient step per target week over the same window."
            ),
        ),
        Deviation(
            id="calibration_first_origin",
            kind="unspecified_detail",
            section="3",
            description=(
                "The first origin has no eligible residual, so fitted calibration variants have no forecast "
                "there; the origin is in the warm-up and is never scored."
            ),
        ),
        Deviation(
            id="lead_time_truncation_mean",
            kind="parameter_note",
            section="2.3",
            description=(
                "Lead times are a discretised gamma truncated to 1-6 weeks and renormalised, so the "
                "effective "
                "mean of a long-tailed profile is below its nominal mean (see the prepare summary for the "
                "effective means)."
            ),
        ),
        Deviation(
            id="calibration_normalising_scale",
            kind="method",
            section="6",
            description=(
                "Conformal residuals are divided by a per-SKU normalising scale before pooling and offsets "
                "are multiplied back by it (D12). The scale is the mean absolute one-step naive error up to "
                "the origin with each step winsorised at 3x the median non-zero step "
                "(ml.calibration.normalising_scale), not the unwinsorised metric scale, so one "
                "wholesale-sized week cannot multiply a SKU's calibrated quantiles (D14; "
                "experiments/studies/calibration_scale)."
            ),
            expected="per-level split conformal offsets in demand units",
            observed="normalised conformal offsets, winsorised naive-error scale",
        ),
        Deviation(
            id="selection_before_confirmation",
            kind="method",
            section="3",
            description=(
                "Choices (calibration variant, champion) use development rows whose target week is at or "
                "before the first confirmation origin. Development origins forecast 8 weeks ahead, so their "
                "later targets are weeks the confirmation window scores; in the pre-registered calendar the "
                "choices would otherwise see 7 of the 11 confirmation target weeks (D15)."
            ),
            expected="choices on development origins",
            observed="choices on development origins, target weeks <= first confirmation origin",
        ),
        Deviation(
            id="variant_selection_pooling",
            kind="unspecified_detail",
            section="6",
            description=(
                "The calibration variant is chosen once for all models and tenants: per model, mean "
                "|coverage - nominal| over the 80/90/95/98% intervals on the selection window (development "
                "origins, target weeks up to the first confirmation origin), averaged over the ladder models "
                "with equal weight; ties broken by the same average of SQL (PREREGISTRATION D15, D17)."
            ),
        ),
        Deviation(
            id="champion_selection_rule",
            kind="unspecified_detail",
            section="3, 8",
            description=(
                "The champion is the ladder model with the lowest mean SQL on the selection window "
                "(development origins, target weeks up to the first confirmation origin) under the selected "
                "calibration variant, chosen per tenant for the decision replay and H2 (the product's "
                "behaviour, ADR-0004); H3's 'best model' is the champion pooled over tenants (D15, D17)."
            ),
        ),
        Deviation(
            id="aa_arms_second_seed",
            kind="unspecified_detail",
            section="8 (H4)",
            description=(
                "A/A replays need two equally good arms on real losses. The second arm is LightGBM "
                "refit with "
                "seed 20261208 (constants.SEED + 1); arms are swapped per SKU at random in each replay "
                "(gate.aa_replay). The losses are the per-origin SKU SQL averaged over horizons under the "
                "selected calibration variant, on development and confirmation origins."
            ),
        ),
        Deviation(
            id="replay_timing",
            kind="unspecified_detail",
            section="7",
            description=(
                "The replay installs each policy at the end of the first development origin with on-hand = "
                "ceil(S) from that origin's forecast, then simulates the 16 following weeks; the "
                "review at the "
                "end of week t uses the forecast made at origin t. The last week has no forecast of "
                "its own and "
                "repeats the previous level, which cannot change any outcome because its order arrives after "
                "the replay ends."
            ),
        ),
        Deviation(
            id="unit_cost_window",
            kind="unspecified_detail",
            section="2.3",
            description=(
                "'Median unit price before the first origin' is the median line unit price over order lines "
                "in weeks up to and including the first origin week (the last week observed at origin 1)."
            ),
        ),
        Deviation(
            id="dm_hln_supplementary",
            kind="analysis_addition",
            section="9",
            description=(
                "Diebold-Mariano tests with the Harvey-Leybourne-Newbold correction (per horizon, on the "
                "per-origin SKU-mean SQL difference of the best model and the baseline) are reported as a "
                "supplementary analysis, separately for development and confirmation origins."
            ),
        ),
        Deviation(
            id="gate_lineage_replay",
            kind="analysis_addition",
            section="8 (H4)",
            description=(
                "Besides the single-look A/A rate, a lineage replay applies looks k = 1, 2, ... on growing "
                "windows of origins and reports the share of replays promoted at any look (the family-wise "
                "rate the alpha spending bounds)."
            ),
        ),
    ]


def _config_differences(expected: Any, observed: Any, path: str = "") -> list[tuple[str, Any, Any]]:
    """Dotted paths where ``observed`` differs from ``expected``; lists of labelled objects match by label."""
    if isinstance(expected, Mapping) and isinstance(observed, Mapping):
        found: list[tuple[str, Any, Any]] = []
        for key in sorted(set(expected) | set(observed)):
            if not path and key in _IGNORED_TOP_LEVEL_KEYS:
                continue
            child = f"{path}.{key}" if path else str(key)
            found += _config_differences(expected.get(key), observed.get(key), child)
        return found
    if (
        isinstance(expected, list)
        and isinstance(observed, list)
        and all(isinstance(item, Mapping) and "label" in item for item in [*expected, *observed])
    ):
        by_label_expected = {item["label"]: item for item in expected}
        by_label_observed = {item["label"]: item for item in observed}
        if len(by_label_expected) == len(expected) and len(by_label_observed) == len(observed):
            return _config_differences(by_label_expected, by_label_observed, path)
    return [] if expected == observed else [(path, expected, observed)]


def config_deviations(document: Mapping[str, Any]) -> list[Deviation]:
    """Deviations that follow from the run's effective config document (recomputed with the manifest).

    - a smoke run is marked ``smoke_mode`` whatever its input;
    - a full-mode run whose document differs from ``experiments/config/full.json`` (ignoring ``name`` and
      ``description``) gets a ``protocol_override`` deviation listing every differing path;
    - LightGBM models trained with ``num_threads`` other than 1 get a ``parameter_note``: PREREGISTRATION D4
      records ``num_threads = 1``, and LightGBM's ``deterministic`` flag only guarantees identical models for
      the same thread count;
    - a non-zero ``decisions.autocorrelation_shrinkage`` gets a ``method`` deviation: frozen §7 uses the SKU's
      lag-1 autocorrelation, and the shrinkage pulls it towards 0 (PREREGISTRATION D7, closed by D13).
    """
    deviations: list[Deviation] = []
    decisions = document.get("decisions")
    shrinkage = decisions.get("autocorrelation_shrinkage") if isinstance(decisions, Mapping) else None
    if isinstance(shrinkage, int | float) and not isinstance(shrinkage, bool) and shrinkage != 0:
        deviations.append(
            Deviation(
                id="copula_autocorrelation_shrinkage",
                kind="method",
                section="7 (D7, D13)",
                description=(
                    "The Gaussian copula's lag-1 autocorrelation is the SKU's sample estimate before the "
                    f"origin multiplied by k / (k + {shrinkage:g}), where k is the number of weeks with "
                    "positive demand, instead of the plain sample estimate. It pulls rho towards 0 for "
                    "intermittent SKUs, which narrows multi-week protection-demand distributions and lowers "
                    "high-service order-up-to levels where the true rho is positive (decision replay, H1)."
                ),
                expected="sample lag-1 autocorrelation (shrinkage 0)",
                observed=f"shrunk by k / (k + {shrinkage:g})",
            )
        )
    if document.get("mode") == "smoke":
        deviations.append(
            Deviation(
                id="smoke_run",
                kind="smoke_mode",
                section="3",
                description=(
                    "Smoke run: shortened calendar, small panel and few resamples. A plumbing check, not the "
                    "pre-registered experiment."
                ),
            )
        )
    elif document.get("mode") == "full":
        differences = _config_differences(load_document(FULL_CONFIG), document)
        if differences:
            deviations.append(
                Deviation(
                    id="protocol_override",
                    kind="protocol_override",
                    section="3-9",
                    description=(
                        "The effective config differs from experiments/config/full.json, the pre-registered "
                        "protocol, at: "
                        + ", ".join(path for path, _, _ in differences)
                        + ". This run is not the pre-registered experiment."
                    ),
                    expected={path: value for path, value, _ in differences},
                    observed={path: value for path, _, value in differences},
                )
            )
    threads = {
        str(m.get("label")): (m.get("params") or {}).get("num_threads", 1)
        for m in document.get("models", [])
        if isinstance(m, Mapping) and m.get("name") == "lightgbm"
    }
    changed = {label: value for label, value in threads.items() if value != 1}
    if changed:
        deviations.append(
            Deviation(
                id="lightgbm_num_threads",
                kind="parameter_note",
                section="4.1 (D4)",
                description=(
                    "PREREGISTRATION D4 records num_threads = 1 for LightGBM; this run trains with more "
                    "threads to fit the Kaggle session. Seed, deterministic = true and every pre-registered "
                    "setting are unchanged, but LightGBM guarantees identical models only for the same "
                    "thread count, so forecasts can differ from a single-thread fit at floating-point level."
                ),
                expected=1,
                observed=changed,
            )
        )
    return deviations


def not_a_result(deviations: list[dict[str, Any]]) -> list[str]:
    """Ids of the manifest deviations that make the run a plumbing check rather than a result."""
    return sorted(str(d["id"]) for d in deviations if d.get("kind") in NOT_A_RESULT_KINDS)


def merge(deviations: list[Deviation]) -> list[Deviation]:
    """Deduplicate by id (last record wins) and sort by kind order, then id."""
    by_id: dict[str, Deviation] = {}
    for d in deviations:
        by_id[d.id] = d
    return sorted(by_id.values(), key=lambda d: (KINDS.index(d.kind), d.id))
