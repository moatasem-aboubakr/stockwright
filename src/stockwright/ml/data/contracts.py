"""Product ingest contracts for the order-line, product and inventory CSV templates (ARCHITECTURE §3.3).

Every validator returns a :class:`ValidationResult`. File-level problems (schema drift, size limits) reject
the whole file and are reported in ``errors``; row-level problems move the row to ``quarantined`` with
exactly one :class:`ReasonCode` (the first failing check, in the order the checks are listed in each
validator) and the row's original 1-based record number. ``flagged`` lists rows that were accepted with a
warning, and ``warnings`` holds file-level observations that do not reject the file.

The order-line checks are designed to catch the five pre-registered fault types (PREREGISTRATION §8, H5):

* unit x1000 batch: quantity or price far from the SKU's reference median (``unit_scale_jump``), either per
  line or for an order or run of rows whose lines are jointly scaled;
* duplicated invoices: exact duplicate lines within the file and order ids already ingested
  (``duplicate_line``);
* shifted date column: dates after ``as_of`` (``future_date``), orders whose lines carry different dates, and
  blocks of rows whose dates break the file's chronological order (``date_shift_suspected``);
* schema drift: missing, renamed, duplicated or unexpected columns (file-level reject);
* negative-quantity burst: negative rows are handled as cancellations/returns (``cancellation``) and an
  unusually high share of them raises the ``negative_quantity_burst`` warning.
"""

from __future__ import annotations

import difflib
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Final

import numpy as np
import pandas as pd

from stockwright.ml.data.cancellations import CANCELLATION_WINDOW, match_cancellations


class ReasonCode(StrEnum):
    """Closed set of row-level reason codes."""

    MISSING_VALUE = "missing_value"
    BAD_DATE = "bad_date"
    BAD_NUMBER = "bad_number"
    NON_POSITIVE_PRICE = "non_positive_price"
    NON_PRODUCT_CODE = "non_product_code"
    DUPLICATE_LINE = "duplicate_line"
    FUTURE_DATE = "future_date"
    QUANTITY_OUTLIER = "quantity_outlier"
    CANCELLATION = "cancellation"
    UNIT_SCALE_JUMP = "unit_scale_jump"
    DATE_SHIFT_SUSPECTED = "date_shift_suspected"


class IssueCode(StrEnum):
    """Closed set of file-level issue codes (errors reject the file, warnings do not)."""

    EMPTY_FILE = "empty_file"
    MISSING_COLUMNS = "missing_columns"
    UNEXPECTED_COLUMNS = "unexpected_columns"
    DUPLICATE_COLUMNS = "duplicate_columns"
    TOO_MANY_ROWS = "too_many_rows"
    TOO_MANY_COLUMNS = "too_many_columns"
    CELL_TOO_LONG = "cell_too_long"
    NEGATIVE_QUANTITY_BURST = "negative_quantity_burst"


@dataclass(frozen=True)
class ContractIssue:
    code: IssueCode
    message: str
    details: Mapping[str, object] = field(default_factory=dict)

    def to_dict(self) -> dict[str, object]:
        return {"code": self.code.value, "message": self.message, "details": dict(self.details)}


# ARCHITECTURE §3.3 names the file-level problems in ``ValidationResult.errors`` ContractError.
ContractError = ContractIssue


@dataclass(frozen=True)
class Limits:
    """Hard limits applied before any row is parsed (ARCHITECTURE §7, uploads)."""

    max_rows: int = 1_000_000
    max_columns: int = 64
    max_cell_length: int = 1_000

    def __post_init__(self) -> None:
        if min(self.max_rows, self.max_columns, self.max_cell_length) < 1:
            raise ValueError("limits must be positive")


# Largest order-line quantity or unit price accepted. Larger values are no real retail line (they are
# unit or parsing errors) and break downstream arithmetic: two lines near the float limit overflow the
# weekly demand sum. ``order_lines`` enforces the same bound in the database.
MAX_LINE_VALUE: Final = 1_000_000_000

_ONE_DAY: Final = pd.Timedelta(days=1)
_FOUR_WEEKS: Final = pd.Timedelta(days=28)


@dataclass(frozen=True)
class QualityThresholds:
    """Tunable thresholds of the order-line quality checks.

    Ratios compare a line with its SKU's median line quantity or median unit price. Tier pricing and
    wholesale orders move these ratios by one order of magnitude at most for the overwhelming majority of
    lines, while a unit change moves them by about three.
    """

    quantity_outlier_factor: float = 20.0
    """Lines at least this many times the SKU median quantity are kept but flagged ``quantity_outlier``."""
    quantity_scale_factor: float = 100.0
    """A single line this far from the SKU median quantity (either direction) is ``unit_scale_jump``."""
    price_scale_factor: float = 30.0
    """A unit price this far from the SKU median price (either direction) is ``unit_scale_jump``."""
    batch_scale_factor: float = 30.0
    """A batch (one order, or a run of consecutive elevated rows) whose median quantity ratio reaches this
    was scaled as a whole."""
    batch_line_factor: float = 10.0
    """Inside a scaled batch, lines at least this far above the SKU median are ``unit_scale_jump``."""
    min_batch_lines: int = 3
    """Lines with a usable reference a batch needs before the batch rule applies."""
    min_reference_lines: int = 5
    """Lines a SKU needs (in the reference or, failing that, in the file) before scale checks apply to it."""
    future_tolerance: pd.Timedelta = _ONE_DAY
    """Allowance for time zones and clock skew before a timestamp counts as being in the future."""
    max_order_span: pd.Timedelta = _ONE_DAY
    """An order's lines are placed together; a wider spread of timestamps within one order is a date shift."""
    sequence_jump: pd.Timedelta = _FOUR_WEEKS
    """Date jumps between consecutive rows above this split the file into runs for the sequence check."""
    min_sorted_share: float = 0.9
    """Share of consecutive date changes that must go one way before the file counts as chronological."""
    max_sequence_runs: int = 2_000
    """Above this many runs the dates are too fragmented for the sequence check, which is then skipped."""
    burst_share: float = 0.2
    """Share of negative-quantity rows from which the file gets the ``negative_quantity_burst`` warning."""
    burst_min_rows: int = 10
    """Minimum number of negative-quantity rows for the burst warning."""


# Codes that denote postage, fees, adjustments, samples and vouchers rather than products. Modelled on the
# non-product codes in UCI Online Retail II and common shop-system exports; matched case-insensitively against
# the whole (stripped) SKU. UCI's single-letter codes (M, D, S, B) are left out: in a merchant's own
# catalogue a one-letter SKU is as likely to be a product.
NON_PRODUCT_CODE: Final[re.Pattern[str]] = re.compile(
    r"POST(?:AGE)?|DOT|MANUAL|C2|CARRIAGE|DISCOUNT|SAMPLES?|CRUK|PADS|BANK CHARGES|AMAZONFEE"
    r"|ADJUST\d*|TEST\d*|GIFT_\d+(?:_\d+)?|DCGS\w*|SHIPPING|DELIVERY|FEE|SERVICE CHARGE",
    re.IGNORECASE,
)

_MIN_DATE: Final = pd.Timestamp("1900-01-01")
_MAX_DATE: Final = pd.Timestamp("2200-01-01")
_NS_PER_DAY: Final[float] = 86_400e9

ORDER_REQUIRED: Final[tuple[str, ...]] = ("order_id", "sku", "ordered_at", "quantity", "unit_price")
ORDER_OPTIONAL: Final[tuple[str, ...]] = ("customer_id",)
PRODUCT_REQUIRED: Final[tuple[str, ...]] = ("sku",)
PRODUCT_OPTIONAL: Final[tuple[str, ...]] = (
    "description",
    "unit_cost",
    "unit_price",
    "moq",
    "case_pack",
    "lead_time_mean_weeks",
    "lead_time_cv",
)
INVENTORY_REQUIRED: Final[tuple[str, ...]] = ("sku", "as_of", "on_hand")
INVENTORY_OPTIONAL: Final[tuple[str, ...]] = ("on_order",)
ORDER_LINE_COLUMNS: Final[tuple[str, ...]] = ORDER_REQUIRED + ORDER_OPTIONAL
MAX_LEAD_TIME_WEEKS: Final[float] = 52.0
MAX_LEAD_TIME_CV: Final[float] = 3.0
MAX_ORDER_MULTIPLE: Final[int] = 1_000_000  # moq / case_pack upper bound, as PATCH /products enforces


@dataclass(frozen=True)
class IngestReference:
    """What the tenant already has: per-SKU line statistics and the order ids already ingested.

    ``sku_stats`` is indexed by SKU with columns ``median_quantity``, ``median_price`` and ``n_lines``.
    """

    sku_stats: pd.DataFrame
    known_order_ids: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        missing = {"median_quantity", "median_price", "n_lines"} - set(self.sku_stats.columns)
        if missing:
            raise ValueError(f"sku_stats lacks columns {sorted(missing)}")

    @classmethod
    def from_order_lines(cls, lines: pd.DataFrame) -> IngestReference:
        """Build the reference from previously accepted OrderLines."""
        sales = lines.loc[lines["quantity"] > 0]
        grouped = sales.groupby("sku", sort=True)
        stats = pd.DataFrame(
            {
                "median_quantity": grouped["quantity"].median(),
                "median_price": grouped["unit_price"].median(),
                "n_lines": grouped.size(),
            }
        )
        return cls(sku_stats=stats, known_order_ids=frozenset(lines["order_id"].astype(str)))


@dataclass(frozen=True)
class ValidationResult:
    accepted: pd.DataFrame
    quarantined: pd.DataFrame
    """``row_number`` (1-based data record), ``reason_code`` and the row's original cells."""
    flagged: pd.DataFrame
    """Accepted rows carrying a warning: ``row_number`` and ``reason_code``."""
    errors: list[ContractIssue]
    warnings: list[ContractIssue]
    rows_total: int

    @property
    def rejected(self) -> bool:
        return bool(self.errors)

    def reason_counts(self) -> dict[str, int]:
        counts = self.quarantined["reason_code"].value_counts()
        return {str(code): int(n) for code, n in counts.sort_index().items()}

    def to_report(self) -> dict[str, object]:
        """JSON-serialisable summary for the upload record."""
        flagged = self.flagged["reason_code"].value_counts()
        return {
            "rows_total": self.rows_total,
            "rows_accepted": len(self.accepted),
            "rows_quarantined": len(self.quarantined),
            "rejected": self.rejected,
            "quarantine_reasons": self.reason_counts(),
            "flagged_reasons": {str(code): int(n) for code, n in flagged.sort_index().items()},
            "errors": [issue.to_dict() for issue in self.errors],
            "warnings": [issue.to_dict() for issue in self.warnings],
        }


# Shared machinery


def _normalise_header(name: object) -> str:
    return str(name).strip().lower()


def _file_issues(
    df_raw: pd.DataFrame, required: Sequence[str], optional: Sequence[str], limits: Limits
) -> list[ContractIssue]:
    issues: list[ContractIssue] = []
    n_rows, n_cols = df_raw.shape
    if n_cols > limits.max_columns:
        issues.append(
            ContractIssue(
                IssueCode.TOO_MANY_COLUMNS,
                f"the file has {n_cols} columns; the limit is {limits.max_columns}",
                {"columns": n_cols, "limit": limits.max_columns},
            )
        )
    if n_rows > limits.max_rows:
        issues.append(
            ContractIssue(
                IssueCode.TOO_MANY_ROWS,
                f"the file has {n_rows} rows; the limit is {limits.max_rows}",
                {"rows": n_rows, "limit": limits.max_rows},
            )
        )
    if issues:
        return issues

    headers = [_normalise_header(c) for c in df_raw.columns]
    duplicated = sorted({h for h in headers if headers.count(h) > 1})
    if duplicated:
        issues.append(
            ContractIssue(
                IssueCode.DUPLICATE_COLUMNS,
                f"columns appear more than once: {', '.join(duplicated)}",
                {"columns": duplicated},
            )
        )
    missing = [c for c in required if c not in headers]
    unexpected = sorted(set(headers) - set(required) - set(optional))
    if missing:
        suggestions = {
            m: match for m in missing if (match := difflib.get_close_matches(m, unexpected, n=1, cutoff=0.5))
        }
        hint = "".join(f"; '{s[0]}' looks like a renamed '{m}'" for m, s in suggestions.items())
        issues.append(
            ContractIssue(
                IssueCode.MISSING_COLUMNS,
                f"required columns are missing: {', '.join(missing)}{hint}",
                {"missing": missing, "renamed_candidates": {m: s[0] for m, s in suggestions.items()}},
            )
        )
    if unexpected:
        issues.append(
            ContractIssue(
                IssueCode.UNEXPECTED_COLUMNS,
                f"columns not in the template: {', '.join(unexpected)}",
                {"columns": unexpected, "allowed": [*required, *optional]},
            )
        )
    if n_rows == 0:
        issues.append(ContractIssue(IssueCode.EMPTY_FILE, "the file has a header but no data rows"))
    if issues:
        return issues

    longest = 0
    for column in df_raw.columns:
        lengths = df_raw[column].astype("string").str.len()
        if lengths.notna().any():
            longest = max(longest, int(lengths.max()))
    if longest > limits.max_cell_length:
        issues.append(
            ContractIssue(
                IssueCode.CELL_TOO_LONG,
                f"a cell has {longest} characters; the limit is {limits.max_cell_length}",
                {"length": longest, "limit": limits.max_cell_length},
            )
        )
    return issues


def _text(df: pd.DataFrame, column: str) -> pd.Series:
    """Stripped text with empty cells as NA; an absent optional column is all NA."""
    if column not in df.columns:
        return pd.Series(pd.NA, index=df.index, dtype="string")
    stripped = df[column].astype("string").str.strip()
    return stripped.mask(stripped == "")


def _number(text: pd.Series) -> np.ndarray:
    """Parse numbers; unparseable or non-finite values become NaN (the caller separates them from blanks)."""
    parsed = (
        pd.to_numeric(text, errors="coerce").astype("Float64").to_numpy(dtype=np.float64, na_value=np.nan)
    )
    parsed[~np.isfinite(parsed)] = np.nan
    return parsed


def _integers(values: np.ndarray, valid: np.ndarray) -> pd.Series:
    """Nullable integers; rows that failed the integer check (and are quarantined) become NA."""
    return pd.Series(np.where(valid, values, np.nan), dtype="Float64").astype("Int64")


def _datetime(text: pd.Series) -> pd.Series:
    """Parse ISO 8601 timestamps; offsets are converted to UTC and dropped. Out-of-range values become NaT."""
    parsed = pd.to_datetime(text, format="ISO8601", errors="coerce", utc=True).dt.tz_convert(None)
    parsed = parsed.mask((parsed < _MIN_DATE) | (parsed >= _MAX_DATE))
    return parsed.astype("datetime64[ns]")


class _Reasons:
    """First-failing-check bookkeeping: a row keeps the first reason assigned to it."""

    def __init__(self, n: int) -> None:
        self.codes = np.full(n, None, dtype=object)

    @property
    def clean(self) -> np.ndarray:
        return np.asarray(pd.isna(self.codes), dtype=bool)

    def assign(self, mask: np.ndarray, code: ReasonCode) -> None:
        self.codes[np.asarray(mask, dtype=bool) & self.clean] = code.value


def _assemble(
    df_raw: pd.DataFrame,
    reasons: _Reasons,
    accepted: pd.DataFrame,
    *,
    outliers: np.ndarray | None = None,
    warnings: Sequence[ContractIssue] = (),
) -> ValidationResult:
    bad = ~reasons.clean
    original = df_raw.astype("string").set_axis([_normalise_header(c) for c in df_raw.columns], axis=1)
    quarantined = original.loc[bad].reset_index(drop=True)
    quarantined.insert(0, "reason_code", reasons.codes[bad].astype(str))
    quarantined.insert(0, "row_number", np.flatnonzero(bad) + 1)
    flagged_rows = (
        np.flatnonzero(outliers & ~bad) + 1 if outliers is not None else np.array([], dtype=np.int64)
    )
    flagged = pd.DataFrame({"row_number": flagged_rows, "reason_code": ReasonCode.QUANTITY_OUTLIER.value})
    return ValidationResult(
        accepted=accepted.loc[~bad].reset_index(drop=True),
        quarantined=quarantined,
        flagged=flagged,
        errors=[],
        warnings=list(warnings),
        rows_total=len(df_raw),
    )


def _rejected(df_raw: pd.DataFrame, columns: Sequence[str], errors: list[ContractIssue]) -> ValidationResult:
    return ValidationResult(
        accepted=pd.DataFrame({c: pd.Series(dtype=object) for c in columns}),
        quarantined=pd.DataFrame(
            {"row_number": pd.Series(dtype=np.int64), "reason_code": pd.Series(dtype=str)}
        ),
        flagged=pd.DataFrame({"row_number": pd.Series(dtype=np.int64), "reason_code": pd.Series(dtype=str)}),
        errors=errors,
        warnings=[],
        rows_total=len(df_raw),
    )


def _normalised(df_raw: pd.DataFrame) -> pd.DataFrame:
    return df_raw.set_axis([_normalise_header(c) for c in df_raw.columns], axis=1).reset_index(drop=True)


def _resolve_as_of(as_of: pd.Timestamp | None) -> pd.Timestamp:
    if as_of is None:
        return pd.Timestamp.now(tz="UTC").tz_localize(None)
    if as_of.tzinfo is not None:
        return as_of.tz_convert("UTC").tz_localize(None)
    return as_of


# Order lines


def validate_order_lines(
    df_raw: pd.DataFrame,
    *,
    limits: Limits = Limits(),
    reference: IngestReference | None = None,
    as_of: pd.Timestamp | None = None,
    thresholds: QualityThresholds = QualityThresholds(),
    non_product_codes: re.Pattern[str] = NON_PRODUCT_CODE,
) -> ValidationResult:
    """Validate an order-line upload (template: order_id, sku, ordered_at, quantity, unit_price and an
    optional customer_id).

    Row checks, in order: ``missing_value``, ``bad_date``, ``bad_number`` (unparseable, non-finite or zero
    quantity/price, or a quantity/price magnitude above ``MAX_LINE_VALUE``), ``non_positive_price``,
    ``non_product_code``, ``future_date`` (after ``as_of`` plus the tolerance; ``as_of`` defaults to now,
    UTC), ``cancellation`` (negative quantity), ``duplicate_line``,
    ``date_shift_suspected``, ``unit_scale_jump``. Cancellations are then matched one-to-one to earlier
    sales in the file (PREREGISTRATION §2.1 rule 4; a repeated cancellation line and one whose order id was
    already ingested match nothing) and the matched sales are quarantined as
    ``cancellation`` too, unless the file has a negative-quantity burst, in which case the negative rows are
    suspect and no sale is removed. Accepted lines at or above ``quantity_outlier_factor`` times the SKU
    median are kept and flagged ``quantity_outlier``.
    """
    errors = _file_issues(df_raw, ORDER_REQUIRED, ORDER_OPTIONAL, limits)
    if errors:
        return _rejected(df_raw, ORDER_LINE_COLUMNS, errors)

    df = _normalised(df_raw)
    n = len(df)
    now = _resolve_as_of(as_of)
    order_id = _text(df, "order_id")
    sku = _text(df, "sku")
    customer = _text(df, "customer_id")
    ordered_text = _text(df, "ordered_at")
    quantity_text = _text(df, "quantity")
    price_text = _text(df, "unit_price")
    ordered_at = _datetime(ordered_text)
    quantity = _number(quantity_text)
    price = _number(price_text)

    reasons = _Reasons(n)
    reasons.assign(
        (
            order_id.isna() | sku.isna() | ordered_text.isna() | quantity_text.isna() | price_text.isna()
        ).to_numpy(),
        ReasonCode.MISSING_VALUE,
    )
    reasons.assign(ordered_at.isna().to_numpy(), ReasonCode.BAD_DATE)
    too_large = (np.abs(quantity) > MAX_LINE_VALUE) | (np.abs(price) > MAX_LINE_VALUE)
    reasons.assign(np.isnan(quantity) | np.isnan(price) | (quantity == 0) | too_large, ReasonCode.BAD_NUMBER)
    reasons.assign(price <= 0, ReasonCode.NON_POSITIVE_PRICE)
    is_non_product = sku.fillna("").map(lambda code: non_product_codes.fullmatch(code) is not None)
    reasons.assign(is_non_product.to_numpy(dtype=bool), ReasonCode.NON_PRODUCT_CODE)
    reasons.assign((ordered_at > now + thresholds.future_tolerance).to_numpy(), ReasonCode.FUTURE_DATE)
    reasons.assign(quantity < 0, ReasonCode.CANCELLATION)

    keyed = pd.DataFrame(
        {
            "order_id": order_id,
            "sku": sku,
            "ordered_at": ordered_at,
            "quantity": quantity,
            "unit_price": price,
            "customer_id": customer,
        }
    )
    # Cancellation rows keep their reason code but are deduplicated too (cleaning rule 3 also runs before
    # rule 4): a repeated cancellation line, or one from an order already ingested, must not remove a sale.
    cancellation = reasons.codes == ReasonCode.CANCELLATION.value
    candidate = reasons.clean | cancellation
    duplicated = np.zeros(n, dtype=bool)
    duplicated[candidate] = keyed.loc[candidate].duplicated(keep="first").to_numpy()
    if reference is not None and reference.known_order_ids:
        duplicated |= order_id.isin(reference.known_order_ids).fillna(False).to_numpy(dtype=bool)
    reasons.assign(duplicated, ReasonCode.DUPLICATE_LINE)

    reasons.assign(_date_shift_mask(keyed, reasons.clean, thresholds), ReasonCode.DATE_SHIFT_SUSPECTED)

    quantity_ratio, price_ratio = _scale_ratios(keyed, reasons.clean, reference, thresholds)
    reasons.assign(
        _unit_scale_mask(keyed, quantity_ratio, price_ratio, thresholds), ReasonCode.UNIT_SCALE_JUMP
    )

    warnings: list[ContractIssue] = []
    negative = quantity < 0
    n_negative = int(negative.sum())
    if n_negative >= thresholds.burst_min_rows and n_negative / n >= thresholds.burst_share:
        warnings.append(
            ContractIssue(
                IssueCode.NEGATIVE_QUANTITY_BURST,
                f"{n_negative} of {n} rows have negative quantities; they were quarantined as cancellations "
                "and no earlier sale was removed because the burst is suspect",
                {"negative_rows": n_negative, "rows": n},
            )
        )
    else:
        match = match_cancellations(
            customer=customer,
            sku=sku,
            quantity=pd.Series(quantity),
            timestamp=ordered_at,
            is_sale=reasons.clean & (quantity > 0),
            is_cancellation=cancellation & ~duplicated,
            window=CANCELLATION_WINDOW,
        )
        reasons.assign(match.sale_removed, ReasonCode.CANCELLATION)

    accepted = pd.DataFrame(
        {
            "order_id": order_id.astype(str),
            "sku": sku.astype(str),
            "ordered_at": ordered_at,
            "quantity": quantity,
            "unit_price": price,
            "customer_id": customer,
        }
    )
    outlier = np.nan_to_num(quantity_ratio, nan=0.0) >= thresholds.quantity_outlier_factor
    return _assemble(df_raw, reasons, accepted, outliers=outlier, warnings=warnings)


def _date_shift_mask(keyed: pd.DataFrame, clean: np.ndarray, thresholds: QualityThresholds) -> np.ndarray:
    mask = np.zeros(len(keyed), dtype=bool)
    rows = keyed.loc[clean, ["order_id", "ordered_at"]]
    if rows.empty:
        return mask
    timestamps = rows.groupby("order_id")["ordered_at"]
    span = timestamps.transform("max") - timestamps.transform("min")
    mask[np.flatnonzero(clean)[(span > thresholds.max_order_span).to_numpy()]] = True
    days = rows["ordered_at"].to_numpy(dtype="datetime64[ns]").astype(np.int64) / _NS_PER_DAY
    out_of_sequence = out_of_sequence_rows(
        days,
        jump_days=thresholds.sequence_jump / pd.Timedelta(days=1),
        min_sorted_share=thresholds.min_sorted_share,
        max_runs=thresholds.max_sequence_runs,
    )
    mask[np.flatnonzero(clean)[out_of_sequence]] = True
    return mask


def out_of_sequence_rows(
    days: np.ndarray, *, jump_days: float, min_sorted_share: float, max_runs: int
) -> np.ndarray:
    """Rows of a chronologically ordered file whose dates break that order (a shifted block of dates).

    Consecutive rows are split into runs wherever the date jumps by more than ``jump_days``. The longest
    (by rows) chain of runs that can follow one another in time is the file's real sequence; rows in runs off
    that chain are returned. A one-way gap (the shop was closed) keeps the chain intact, whereas a block whose
    dates were moved forward or back and then return to the original timeline cannot belong to it. Files that
    are not chronological (fewer than ``min_sorted_share`` of date changes in one direction) or too fragmented
    (more than ``max_runs`` runs) are left alone. Descending files are handled by symmetry.
    """
    n = days.size
    flagged = np.zeros(n, dtype=bool)
    if n < 3:
        return flagged
    steps = np.diff(days)
    moving = steps[steps != 0]
    if moving.size == 0:
        return flagged
    ascending_share = float(np.mean(moving > 0))
    if ascending_share < 0.5:
        days = -days
        steps = -steps
        ascending_share = 1.0 - ascending_share
    if ascending_share < min_sorted_share:
        return flagged
    starts = np.r_[0, np.flatnonzero(np.abs(steps) > jump_days) + 1]
    n_runs = starts.size
    if n_runs == 1 or n_runs > max_runs:
        return flagged
    run_min = np.minimum.reduceat(days, starts)
    run_max = np.maximum.reduceat(days, starts)
    size = np.diff(np.r_[starts, n])

    # Weighted longest chain: run j may follow run i < j when run i ends no later than run j starts (+ jump).
    best = size.astype(np.float64)
    previous = np.full(n_runs, -1, dtype=np.int64)
    for j in range(1, n_runs):
        compatible = np.flatnonzero(run_max[:j] <= run_min[j] + jump_days)
        if compatible.size:
            i = int(compatible[np.argmax(best[compatible])])
            best[j] = best[i] + size[j]
            previous[j] = i
    on_chain = np.zeros(n_runs, dtype=bool)
    j = int(np.argmax(best))
    while j >= 0:
        on_chain[j] = True
        j = int(previous[j])
    return np.repeat(~on_chain, size)


def _scale_ratios(
    keyed: pd.DataFrame, clean: np.ndarray, reference: IngestReference | None, thresholds: QualityThresholds
) -> tuple[np.ndarray, np.ndarray]:
    """Line quantity and price over the SKU median (reference first, else the file itself); NaN if unknown."""
    sales = clean & (keyed["quantity"].to_numpy() > 0)
    in_file = (
        keyed.loc[sales]
        .groupby("sku")
        .agg(
            median_quantity=("quantity", "median"),
            median_price=("unit_price", "median"),
            n_lines=("quantity", "size"),
        )
    )
    in_file = in_file.loc[in_file["n_lines"] >= thresholds.min_reference_lines]
    medians = in_file[["median_quantity", "median_price"]]
    if reference is not None:
        known = reference.sku_stats.loc[reference.sku_stats["n_lines"] >= thresholds.min_reference_lines]
        known_medians = known[["median_quantity", "median_price"]]
        medians = pd.concat([known_medians, medians.loc[~medians.index.isin(known_medians.index)]])
    aligned = medians.reindex(keyed["sku"].to_numpy())
    with np.errstate(divide="ignore", invalid="ignore"):
        quantity_ratio = keyed["quantity"].to_numpy() / aligned["median_quantity"].to_numpy(dtype=np.float64)
        price_ratio = keyed["unit_price"].to_numpy() / aligned["median_price"].to_numpy(dtype=np.float64)
    quantity_ratio[~sales | ~np.isfinite(quantity_ratio)] = np.nan
    price_ratio[~sales | ~np.isfinite(price_ratio)] = np.nan
    return quantity_ratio, price_ratio


def _unit_scale_mask(
    keyed: pd.DataFrame, quantity_ratio: np.ndarray, price_ratio: np.ndarray, thresholds: QualityThresholds
) -> np.ndarray:
    """Lines whose scale jumped: single lines far off the SKU median, plus jointly scaled batches.

    A batch is either one order or a run of consecutive rows (in file order, ignoring rows without a usable
    reference) whose lines are all at least ``batch_line_factor`` above their SKU medians. A batch with at
    least ``min_batch_lines`` lines and a median ratio of ``batch_scale_factor`` or more is a unit change:
    every elevated line in it is quarantined, which also catches lines that were small before scaling.
    """
    with np.errstate(invalid="ignore"):
        log_q = np.abs(np.log(quantity_ratio))
        log_p = np.abs(np.log(price_ratio))
        line = (log_q >= np.log(thresholds.quantity_scale_factor)) | (
            log_p >= np.log(thresholds.price_scale_factor)
        )
    checkable = np.flatnonzero(~np.isnan(quantity_ratio))
    if checkable.size == 0:
        return np.asarray(line, dtype=bool)
    ratio = quantity_ratio[checkable]
    elevated = ratio >= thresholds.batch_line_factor
    candidates = pd.DataFrame(
        {
            "ratio": ratio,
            "order": keyed["order_id"].to_numpy()[checkable],
            # Consecutive elevated rows share a run id; a non-elevated row starts a new one.
            "run": np.cumsum(~elevated),
        }
    )
    batch = np.zeros(len(keyed), dtype=bool)
    for key, members in (("order", candidates), ("run", candidates.loc[elevated])):
        grouped = members.groupby(key)["ratio"]
        scaled = (grouped.transform("size") >= thresholds.min_batch_lines) & (
            grouped.transform("median") >= thresholds.batch_scale_factor
        )
        hits = members.index[
            scaled.to_numpy() & (members["ratio"] >= thresholds.batch_line_factor).to_numpy()
        ]
        batch[checkable[hits]] = True
    return np.asarray(line | batch, dtype=bool)


# Products and inventory snapshots


def validate_products(
    df_raw: pd.DataFrame,
    *,
    limits: Limits = Limits(),
    non_product_codes: re.Pattern[str] = NON_PRODUCT_CODE,
    stored_prices: pd.DataFrame | None = None,
) -> ValidationResult:
    """Validate a product master upload (template: sku[, description, unit_cost, unit_price, moq, case_pack,
    lead_time_mean_weeks, lead_time_cv]).

    Optional cells may be blank. Row checks, in order: ``missing_value`` (sku), ``bad_number`` (unparseable
    numbers, moq/case_pack not an integer in [1, MAX_ORDER_MULTIPLE], lead time outside (0, 52] weeks, CV
    outside [0, 3]),
    ``non_positive_price`` (unit cost or price <= 0), ``bad_number`` (unit price below unit cost, the rule
    ``PATCH /products`` enforces), ``non_product_code``, ``duplicate_line`` (repeated sku; the first
    occurrence is kept). ``stored_prices`` (indexed by sku, float columns ``unit_cost`` and ``unit_price``)
    holds the values already stored for known SKUs: a blank cell keeps the stored value, so the price rule
    is checked on the merged pair.
    """
    columns = PRODUCT_REQUIRED + PRODUCT_OPTIONAL
    errors = _file_issues(df_raw, PRODUCT_REQUIRED, PRODUCT_OPTIONAL, limits)
    if errors:
        return _rejected(df_raw, columns, errors)

    df = _normalised(df_raw)
    sku = _text(df, "sku")
    texts = {c: _text(df, c) for c in PRODUCT_OPTIONAL[1:]}
    values = {c: _number(t) for c, t in texts.items()}
    unparseable = np.zeros(len(df), dtype=bool)
    for column, text in texts.items():
        unparseable |= text.notna().to_numpy() & np.isnan(values[column])

    reasons = _Reasons(len(df))
    reasons.assign(sku.isna().to_numpy(), ReasonCode.MISSING_VALUE)
    with np.errstate(invalid="ignore"):
        bad_integer = np.zeros(len(df), dtype=bool)
        for column in ("moq", "case_pack"):
            v = values[column]
            bad_integer |= ~np.isnan(v) & ((v < 1) | (v > MAX_ORDER_MULTIPLE) | (v != np.round(v)))
        lead = values["lead_time_mean_weeks"]
        cv = values["lead_time_cv"]
        out_of_range = (~np.isnan(lead) & ((lead <= 0) | (lead > MAX_LEAD_TIME_WEEKS))) | (
            ~np.isnan(cv) & ((cv < 0) | (cv > MAX_LEAD_TIME_CV))
        )
        reasons.assign(unparseable | bad_integer | out_of_range, ReasonCode.BAD_NUMBER)
        reasons.assign(
            (values["unit_cost"] <= 0) | (values["unit_price"] <= 0), ReasonCode.NON_POSITIVE_PRICE
        )
        cost, price = values["unit_cost"].copy(), values["unit_price"].copy()
        if stored_prices is not None:
            stored = stored_prices.reindex(sku.fillna("").to_numpy())
            cost = np.where(np.isnan(cost), stored["unit_cost"].to_numpy(dtype=np.float64), cost)
            price = np.where(np.isnan(price), stored["unit_price"].to_numpy(dtype=np.float64), price)
        reasons.assign(price < cost, ReasonCode.BAD_NUMBER)
    is_non_product = sku.fillna("").map(lambda code: non_product_codes.fullmatch(code) is not None)
    reasons.assign(is_non_product.to_numpy(dtype=bool), ReasonCode.NON_PRODUCT_CODE)
    candidate = reasons.clean
    duplicated = np.zeros(len(df), dtype=bool)
    duplicated[candidate] = sku[candidate].duplicated(keep="first").to_numpy()
    reasons.assign(duplicated, ReasonCode.DUPLICATE_LINE)

    accepted = pd.DataFrame(
        {
            "sku": sku.astype(str),
            "description": _text(df, "description"),
            "unit_cost": values["unit_cost"],
            "unit_price": values["unit_price"],
            "moq": _integers(values["moq"], ~bad_integer),
            "case_pack": _integers(values["case_pack"], ~bad_integer),
            "lead_time_mean_weeks": lead,
            "lead_time_cv": cv,
        }
    )
    return _assemble(df_raw, reasons, accepted)


def validate_inventory(
    df_raw: pd.DataFrame,
    *,
    limits: Limits = Limits(),
    as_of: pd.Timestamp | None = None,
    thresholds: QualityThresholds = QualityThresholds(),
) -> ValidationResult:
    """Validate an inventory snapshot upload (template: sku, as_of, on_hand[, on_order]).

    ``as_of`` dates are normalised to midnight. Row checks, in order: ``missing_value``, ``bad_date``,
    ``bad_number`` (unparseable or negative stock), ``future_date``, ``duplicate_line`` (repeated (sku,
    as_of); the first occurrence is kept). A blank ``on_order`` means nothing is on order.
    """
    columns = INVENTORY_REQUIRED + INVENTORY_OPTIONAL
    errors = _file_issues(df_raw, INVENTORY_REQUIRED, INVENTORY_OPTIONAL, limits)
    if errors:
        return _rejected(df_raw, columns, errors)

    df = _normalised(df_raw)
    now = _resolve_as_of(as_of)
    sku = _text(df, "sku")
    date_text = _text(df, "as_of")
    on_hand_text = _text(df, "on_hand")
    on_order_text = _text(df, "on_order")
    snapshot = _datetime(date_text).dt.normalize()
    on_hand = _number(on_hand_text)
    on_order = _number(on_order_text)

    reasons = _Reasons(len(df))
    reasons.assign((sku.isna() | date_text.isna() | on_hand_text.isna()).to_numpy(), ReasonCode.MISSING_VALUE)
    reasons.assign(snapshot.isna().to_numpy(), ReasonCode.BAD_DATE)
    with np.errstate(invalid="ignore"):
        bad_on_order = on_order_text.notna().to_numpy() & ~(on_order >= 0)
        reasons.assign(~(on_hand >= 0) | bad_on_order, ReasonCode.BAD_NUMBER)
    reasons.assign((snapshot > now + thresholds.future_tolerance).to_numpy(), ReasonCode.FUTURE_DATE)
    keyed = pd.DataFrame({"sku": sku, "as_of": snapshot})
    candidate = reasons.clean
    duplicated = np.zeros(len(df), dtype=bool)
    duplicated[candidate] = keyed.loc[candidate].duplicated(keep="first").to_numpy()
    reasons.assign(duplicated, ReasonCode.DUPLICATE_LINE)

    accepted = pd.DataFrame(
        {
            "sku": sku.astype(str),
            "as_of": snapshot,
            "on_hand": on_hand,
            "on_order": np.nan_to_num(on_order, nan=0.0),
        }
    )
    return _assemble(df_raw, reasons, accepted)
