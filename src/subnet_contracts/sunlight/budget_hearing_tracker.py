"""Fiscal-year budget milestone tracking and line-item year-over-year deltas.

Municipal and county budgets move through a fixed sequence of public
milestones before they take effect: the tentative budget is *filed*, one or
more *public hearings* are held, the draft may be *amended*, and the governing
body finally *adopts* it.  :class:`BudgetYear` records those milestones next to
the line items of the official budget table for one fiscal year and rejects
calendars that are out of order.

:func:`compare_budget_years` matches the line items of a prior year against a
proposed year by line code and reports strictly factual deltas: the dollar
change ``proposed - prior`` and the percent change ``delta / |prior| * 100``
rounded half-even to two places (``None`` when the prior amount is zero).  No
characterisation ("cut", "increase") is added beyond the arithmetic sign.

:func:`render_budget_summary_md` renders a comparison as Markdown.

Only the Python standard library is used and all money arithmetic is
:class:`decimal.Decimal` arithmetic carried out in an exact local context.
"""
from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass, field
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation, localcontext

__all__ = [
    "ADOPTION",
    "AMENDMENT",
    "MILESTONE_KINDS",
    "PUBLIC_HEARING",
    "TENTATIVE_FILING",
    "BudgetComparison",
    "BudgetLineItem",
    "BudgetMilestone",
    "BudgetYear",
    "LineItemDelta",
    "compare_budget_years",
    "render_budget_summary_md",
]

TENTATIVE_FILING = "tentative_filing"
PUBLIC_HEARING = "public_hearing"
AMENDMENT = "amendment"
ADOPTION = "adoption"
MILESTONE_KINDS = (TENTATIVE_FILING, PUBLIC_HEARING, AMENDMENT, ADOPTION)

_MILESTONE_LABELS = {
    TENTATIVE_FILING: "Tentative budget filed",
    PUBLIC_HEARING: "Public hearing",
    AMENDMENT: "Amendment",
    ADOPTION: "Adopted",
}
_SINGLE_OCCURRENCE = (TENTATIVE_FILING, ADOPTION)

_ZERO = Decimal(0)
_HUNDRED = Decimal(100)
_CENT = Decimal("0.01")
# Large enough that sums and differences of budget amounts are never rounded.
_EXACT_PRECISION = 200


def _to_decimal(value: object, label: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (Decimal, int, str)):
        raise TypeError(f"{label}: must be a Decimal, int or decimal string")
    try:
        amount = Decimal(value.strip()) if isinstance(value, str) else Decimal(value)
    except InvalidOperation:
        raise ValueError(f"{label}: {value!r} is not a decimal amount") from None
    if not amount.is_finite():
        raise ValueError(f"{label}: must be finite")
    # Canonicalise signed zero so equal amounts render identically.
    return _ZERO if amount == 0 else amount


def _non_blank(value: object, label: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{label}: must be a string")
    text = " ".join(value.split())
    if not text:
        raise ValueError(f"{label}: must not be blank")
    return text


@dataclass(frozen=True)
class BudgetLineItem:
    """One row of an official budget table.

    ``amount`` accepts a :class:`~decimal.Decimal`, an ``int`` or a decimal
    string and is stored as a ``Decimal``; floats are rejected because they
    cannot represent cents exactly.
    """

    code: str
    description: str
    amount: Decimal
    fund: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "code", _non_blank(self.code, "code"))
        object.__setattr__(
            self, "description", _non_blank(self.description, "description")
        )
        object.__setattr__(self, "amount", _to_decimal(self.amount, "amount"))
        if self.fund is not None:
            object.__setattr__(self, "fund", _non_blank(self.fund, "fund"))


@dataclass(frozen=True)
class BudgetMilestone:
    """A dated step in a fiscal year's budget process."""

    kind: str
    on: _dt.date
    note: str | None = None

    def __post_init__(self) -> None:
        if self.kind not in MILESTONE_KINDS:
            raise ValueError(f"kind: unknown milestone {self.kind!r}")
        if isinstance(self.on, _dt.datetime) or not isinstance(self.on, _dt.date):
            raise TypeError("on: must be a datetime.date")
        if self.note is not None:
            object.__setattr__(self, "note", _non_blank(self.note, "note"))


@dataclass(frozen=True)
class BudgetYear:
    """The budget table and milestone calendar of one fiscal year."""

    jurisdiction: str
    fiscal_year: str
    line_items: tuple[BudgetLineItem, ...]
    milestones: tuple[BudgetMilestone, ...] = field(default=())

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "jurisdiction", _non_blank(self.jurisdiction, "jurisdiction")
        )
        object.__setattr__(
            self, "fiscal_year", _non_blank(self.fiscal_year, "fiscal_year")
        )
        items = tuple(self.line_items)
        seen: set[str] = set()
        for item in items:
            if not isinstance(item, BudgetLineItem):
                raise TypeError("line_items: entries must be BudgetLineItem")
            if item.code in seen:
                raise ValueError(f"line_items: duplicate code {item.code!r}")
            seen.add(item.code)
        object.__setattr__(self, "line_items", items)
        milestones = tuple(self.milestones)
        for milestone in milestones:
            if not isinstance(milestone, BudgetMilestone):
                raise TypeError("milestones: entries must be BudgetMilestone")
        ordered = tuple(
            sorted(milestones, key=lambda m: (m.on, MILESTONE_KINDS.index(m.kind)))
        )
        _check_milestone_order(ordered)
        object.__setattr__(self, "milestones", ordered)

    @property
    def stage(self) -> str | None:
        """The most recent milestone kind reached, or ``None`` if none yet."""
        return self.milestones[-1].kind if self.milestones else None

    @property
    def is_adopted(self) -> bool:
        return self.stage == ADOPTION

    def milestones_of(self, kind: str) -> tuple[BudgetMilestone, ...]:
        if kind not in MILESTONE_KINDS:
            raise ValueError(f"kind: unknown milestone {kind!r}")
        return tuple(m for m in self.milestones if m.kind == kind)


def _check_milestone_order(milestones: tuple[BudgetMilestone, ...]) -> None:
    """Validate a date-sorted milestone calendar.

    Filing comes first, adoption last, and adoption requires at least one
    public hearing.  Hearings and amendments may repeat and interleave.
    """
    kinds = [m.kind for m in milestones]
    for kind in _SINGLE_OCCURRENCE:
        if kinds.count(kind) > 1:
            raise ValueError(f"milestones: {kind} may occur only once")
    if TENTATIVE_FILING in kinds and kinds[0] != TENTATIVE_FILING:
        raise ValueError("milestones: tentative_filing must precede all others")
    if ADOPTION in kinds:
        if kinds[-1] != ADOPTION:
            raise ValueError("milestones: adoption must be the final milestone")
        if PUBLIC_HEARING not in kinds:
            raise ValueError("milestones: adoption requires a public hearing")


@dataclass(frozen=True)
class LineItemDelta:
    """The year-over-year change of one budget line."""

    code: str
    description: str
    status: str  # "changed", "unchanged", "added" or "removed"
    prior: Decimal | None
    proposed: Decimal | None
    delta: Decimal
    percent: Decimal | None


@dataclass(frozen=True)
class BudgetComparison:
    """Result of :func:`compare_budget_years`."""

    jurisdiction: str
    prior_year: str
    proposed_year: str
    lines: tuple[LineItemDelta, ...]
    prior_total: Decimal
    proposed_total: Decimal
    total_delta: Decimal
    total_percent: Decimal | None
    milestones: tuple[BudgetMilestone, ...]


def _percent(delta: Decimal, base: Decimal) -> Decimal | None:
    if base == 0:
        return None
    with localcontext() as ctx:
        ctx.prec = _EXACT_PRECISION
        ctx.rounding = ROUND_HALF_EVEN
        return (delta * _HUNDRED / abs(base)).quantize(_CENT)


def compare_budget_years(prior: BudgetYear, proposed: BudgetYear) -> BudgetComparison:
    """Compare two fiscal years' line items by code.

    Lines are returned sorted by code.  A line missing from one side counts as
    zero in the arithmetic and is reported as ``"added"`` or ``"removed"``; its
    percent change is ``None`` when the prior amount is zero.  The milestones
    of the proposed year are carried through for rendering.
    """
    if not isinstance(prior, BudgetYear) or not isinstance(proposed, BudgetYear):
        raise TypeError("prior and proposed must be BudgetYear instances")
    if prior.jurisdiction != proposed.jurisdiction:
        raise ValueError(
            f"jurisdiction mismatch: {prior.jurisdiction!r} "
            f"vs {proposed.jurisdiction!r}"
        )
    if prior.fiscal_year == proposed.fiscal_year:
        raise ValueError("prior and proposed must be different fiscal years")

    old = {item.code: item for item in prior.line_items}
    new = {item.code: item for item in proposed.line_items}
    lines = []
    with localcontext() as ctx:
        ctx.prec = _EXACT_PRECISION
        for code in sorted(old.keys() | new.keys()):
            before, after = old.get(code), new.get(code)
            before_amount = before.amount if before else None
            after_amount = after.amount if after else None
            delta = (after_amount or _ZERO) - (before_amount or _ZERO)
            if before is None:
                status = "added"
            elif after is None:
                status = "removed"
            else:
                status = "unchanged" if delta == 0 else "changed"
            lines.append(
                LineItemDelta(
                    code=code,
                    description=(after or before).description,
                    status=status,
                    prior=before_amount,
                    proposed=after_amount,
                    delta=_ZERO if delta == 0 else delta,
                    percent=_percent(delta, before_amount or _ZERO),
                )
            )
        prior_total = sum((item.amount for item in prior.line_items), _ZERO)
        proposed_total = sum((item.amount for item in proposed.line_items), _ZERO)
        total_delta = proposed_total - prior_total

    return BudgetComparison(
        jurisdiction=proposed.jurisdiction,
        prior_year=prior.fiscal_year,
        proposed_year=proposed.fiscal_year,
        lines=tuple(lines),
        prior_total=prior_total,
        proposed_total=proposed_total,
        total_delta=_ZERO if total_delta == 0 else total_delta,
        total_percent=_percent(total_delta, prior_total),
        milestones=proposed.milestones,
    )


# --- Markdown rendering ------------------------------------------------------


def _md_cell(text: str) -> str:
    return text.replace("\\", "\\\\").replace("|", "\\|")


def _money(amount: Decimal | None) -> str:
    if amount is None:
        return "—"
    # Show at least cents but keep any finer precision exactly.
    if amount.as_tuple().exponent > -2:  # type: ignore[operator]
        with localcontext() as ctx:
            ctx.prec = _EXACT_PRECISION
            amount = amount.quantize(_CENT)
    sign = "-" if amount < 0 else ""
    return f"{sign}${abs(amount):,f}"


def _signed_money(amount: Decimal) -> str:
    return f"+{_money(amount)}" if amount > 0 else _money(amount)


def _signed_percent(percent: Decimal | None) -> str:
    if percent is None:
        return "n/a"
    return f"+{percent}%" if percent > 0 else f"{percent}%"


def render_budget_summary_md(comparison: BudgetComparison) -> str:
    """Render a :class:`BudgetComparison` as a deterministic Markdown report."""
    if not isinstance(comparison, BudgetComparison):
        raise TypeError("comparison must be a BudgetComparison")
    out = [
        f"# {_md_cell(comparison.jurisdiction)} budget: "
        f"{_md_cell(comparison.proposed_year)} vs {_md_cell(comparison.prior_year)}",
        "",
        "## Milestones",
        "",
    ]
    if comparison.milestones:
        out += ["| Date | Milestone | Note |", "| --- | --- | --- |"]
        for m in comparison.milestones:
            note = _md_cell(m.note) if m.note else ""
            out.append(f"| {m.on.isoformat()} | {_MILESTONE_LABELS[m.kind]} | {note} |")
    else:
        out.append("No milestones recorded.")
    out += [
        "",
        "## Line items",
        "",
        f"| Code | Description | {_md_cell(comparison.prior_year)} "
        f"| {_md_cell(comparison.proposed_year)} | Change | Change % | Status |",
        "| --- | --- | ---: | ---: | ---: | ---: | --- |",
    ]
    for line in comparison.lines:
        out.append(
            f"| {_md_cell(line.code)} | {_md_cell(line.description)} "
            f"| {_money(line.prior)} | {_money(line.proposed)} "
            f"| {_signed_money(line.delta)} | {_signed_percent(line.percent)} "
            f"| {line.status} |"
        )
    out.append(
        f"| **Total** | | {_money(comparison.prior_total)} "
        f"| {_money(comparison.proposed_total)} "
        f"| {_signed_money(comparison.total_delta)} "
        f"| {_signed_percent(comparison.total_percent)} | |"
    )
    return "\n".join(out) + "\n"
