"""Reconcile purchase-register entries against GSTR-2B invoices.

Pipeline
--------
1. **Duplicates.** Books entries identical on (GSTIN, normalised invoice no, date,
   taxable value, invoice value) are flagged; only the first takes part in matching.
2. **Blocking.** Candidates are compared only within the same supplier PAN
   (characters 3-12 of the GSTIN). This catches suppliers who report under a
   second registration while keeping the comparison count small.
3. **Scoring.** Each candidate pair gets a 0-1 score from four components:
   invoice number, date, amount and GSTIN, each recorded for the audit trail.
4. **Assignment.** Within each PAN, the Hungarian algorithm picks the one-to-one
   pairing with the highest total score, so two books entries can never both
   claim the same GSTR-2B invoice.
5. **Decision.** An assigned pair is auto-matched only when the invoice number
   agrees *and* the date or amount corroborates it. Weaker pairs go to review.
   Everything else is reported as missing on one side.
6. **Differences.** Every auto-matched pair lists what differs (amount, tax head,
   date, GSTIN, late filing, rounding, formatting).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from enum import Enum

from ..money import to_rupees_str
from ..records import BookEntry, TwoBInvoice
from .assign import assign
from .normalize import normalize, similarity


class Status(str, Enum):
    MATCHED = "MATCHED"
    MATCHED_WITH_DIFFERENCES = "MATCHED_WITH_DIFFERENCES"
    REVIEW = "REVIEW"
    MISSING_IN_2B = "MISSING_IN_2B"
    MISSING_IN_BOOKS = "MISSING_IN_BOOKS"
    DUPLICATE_IN_BOOKS = "DUPLICATE_IN_BOOKS"


class Diff(str, Enum):
    FORMAT = "FORMAT"                  # informational
    ROUNDING = "ROUNDING"              # informational
    DATE = "DATE"
    AMOUNT = "AMOUNT"
    TAX_HEAD = "TAX_HEAD"
    GSTIN = "GSTIN"
    LATE = "LATE"
    UNKNOWN_SUPPLIER = "UNKNOWN_SUPPLIER"


INFORMATIONAL = {Diff.FORMAT, Diff.ROUNDING}


@dataclass(frozen=True)
class MatchConfig:
    w_invoice: float = 0.50
    w_date: float = 0.20
    w_amount: float = 0.25
    w_gstin: float = 0.05
    tolerance_paise: int = 100          # ±₹1 treated as rounding
    min_pair_score: float = 0.45        # below this a pair is never considered
    review_score: float = 0.55          # assigned pairs at or above this go to review
    auto_invoice_sim: float = 0.90      # invoice-number agreement needed to auto-match
    auto_date_sim: float = 0.50         # ...plus date or amount corroboration
    auto_amount_sim: float = 0.60


@dataclass(frozen=True)
class Score:
    invoice: float
    date: float
    amount: float
    gstin: float
    total: float


@dataclass
class Match:
    status: Status
    entry: BookEntry | None = None
    invoice: TwoBInvoice | None = None
    score: Score | None = None
    diffs: tuple[Diff, ...] = ()
    reasons: list[str] = field(default_factory=list)
    duplicate_of: str | None = None

    @property
    def supplier_gstin(self) -> str:
        return self.entry.supplier_gstin if self.entry else self.invoice.supplier_gstin


# --------------------------------------------------------------------------- scoring


def invoice_similarity(e: BookEntry, i: TwoBInvoice) -> tuple[float, str]:
    # Normalise both numbers with both dates: a mistyped date (e.g. 08-03 vs 03-08)
    # can land in another financial year and stop the FY marker being stripped.
    pairs = [(normalize(e.invoice_no, d), normalize(i.invoice_no, d))
             for d in {e.invoice_date, i.invoice_date}]
    a, b = max(pairs, key=lambda p: (p[0].key == p[1].key, p[0].core == p[1].core))
    if a.key == b.key and a.key:
        return 1.0, f"invoice no {e.invoice_no!r} ~ {i.invoice_no!r}: same key {a.key}"
    if a.core and a.core == b.core:
        return 0.9, f"invoice no {e.invoice_no!r} ~ {i.invoice_no!r}: same number {a.core}, prefix differs"
    sim = 0.8 * similarity(a.key, b.key)
    return sim, f"invoice no {e.invoice_no!r} vs {i.invoice_no!r}: keys {a.key}/{b.key} similarity {sim:.2f}"


def _swapped(a: date, b: date) -> bool:
    return a.day <= 12 and a.day != a.month and (a.year, a.day, a.month) == (b.year, b.month, b.day)


def date_similarity(a: date, b: date) -> tuple[float, str]:
    days = abs((a - b).days)
    if days == 0:
        return 1.0, "same date"
    if _swapped(a, b):
        return 0.8, f"dates {a} / {b} look like a day-month swap"
    for limit, sim in ((3, 0.8), (10, 0.5), (31, 0.2)):
        if days <= limit:
            return sim, f"dates {days} days apart"
    return 0.0, f"dates {days} days apart"


def _transposed(x: int, y: int) -> bool:
    sx, sy = str(x), str(y)
    if len(sx) != len(sy) or sx == sy:
        return False
    diff = [k for k in range(len(sx)) if sx[k] != sy[k]]
    return len(diff) == 2 and diff[1] == diff[0] + 1 and sx[diff[0]] == sy[diff[1]] and sx[diff[1]] == sy[diff[0]]


def amount_similarity(e: BookEntry, i: TwoBInvoice, tol: int) -> tuple[float, str]:
    d_taxable = abs(e.taxable - i.taxable)
    d_tax = abs(e.total_tax - i.total_tax)
    d_value = abs(e.invoice_value - i.invoice_value)
    if d_taxable <= tol and d_tax <= tol and d_value <= tol:
        return 1.0, "amounts agree" if d_value == 0 else f"amounts agree within ₹{to_rupees_str(d_value)}"
    rel = d_taxable / max(e.taxable, i.taxable, 1)
    desc = f"taxable ₹{to_rupees_str(e.taxable)} vs ₹{to_rupees_str(i.taxable)}"
    if rel <= 0.005:
        return 0.9, f"{desc} ({rel:.2%} apart)"
    if _transposed(e.taxable // 100, i.taxable // 100):
        return 0.6, f"{desc} (looks like transposed digits)"
    for limit, sim in ((0.05, 0.6), (0.5, 0.3)):
        if rel <= limit:
            return sim, f"{desc} ({rel:.1%} apart)"
    return 0.0, f"{desc} ({rel:.0%} apart)"


def score_pair(e: BookEntry, i: TwoBInvoice, cfg: MatchConfig) -> tuple[Score, list[str]]:
    inv, r1 = invoice_similarity(e, i)
    dt, r2 = date_similarity(e.invoice_date, i.invoice_date)
    amt, r3 = amount_similarity(e, i, cfg.tolerance_paise)
    gst = 1.0 if e.supplier_gstin == i.supplier_gstin else 0.0
    r4 = "same GSTIN" if gst else f"GSTIN {e.supplier_gstin} vs {i.supplier_gstin} (same PAN)"
    total = cfg.w_invoice * inv + cfg.w_date * dt + cfg.w_amount * amt + cfg.w_gstin * gst
    return Score(inv, dt, amt, gst, round(total, 4)), [r1, r2, r3, r4]


# --------------------------------------------------------------------------- differences


def differences(e: BookEntry, i: TwoBInvoice, tol: int) -> tuple[Diff, ...]:
    out: list[Diff] = []
    if e.invoice_no != i.invoice_no:
        out.append(Diff.FORMAT)
    if e.invoice_date != i.invoice_date:
        out.append(Diff.DATE)
    d_taxable = abs(e.taxable - i.taxable)
    d_tax = abs(e.total_tax - i.total_tax)
    tax_head = (e.igst > 0) != (i.igst > 0) or (e.cgst + e.sgst > 0) != (i.cgst + i.sgst > 0)
    if d_taxable > tol or d_tax > tol:
        out.append(Diff.AMOUNT)
    elif e.invoice_value != i.invoice_value and not (tax_head and abs(e.invoice_value - i.invoice_value) <= 1):
        # A 1-paisa gap after a tax-head swap comes from splitting tax into halves, not rounding.
        out.append(Diff.ROUNDING)
    if tax_head:
        out.append(Diff.TAX_HEAD)
    if e.supplier_gstin != i.supplier_gstin:
        out.append(Diff.GSTIN)
    period = int(i.return_period[2:]) * 12 + int(i.return_period[:2])
    if period > i.invoice_date.year * 12 + i.invoice_date.month:
        out.append(Diff.LATE)
    return tuple(out)


# --------------------------------------------------------------------------- reconcile


def _pan(gstin: str) -> str:
    return gstin[2:12]


def reconcile(
    books: list[BookEntry],
    gstr2b: list[TwoBInvoice],
    cfg: MatchConfig | None = None,
) -> list[Match]:
    cfg = cfg or MatchConfig()
    results: list[Match] = []

    # 1. duplicates in books
    seen: dict[tuple, str] = {}
    live: list[BookEntry] = []
    for e in sorted(books, key=lambda x: x.entry_id):
        k = (e.supplier_gstin, normalize(e.invoice_no, e.invoice_date).key,
             e.invoice_date, e.taxable, e.invoice_value)
        if k in seen:
            results.append(Match(Status.DUPLICATE_IN_BOOKS, entry=e, duplicate_of=seen[k],
                                 reasons=[f"same supplier, invoice, date and amount as {seen[k]}"]))
        else:
            seen[k] = e.entry_id
            live.append(e)

    # 2. blocking by PAN
    books_by_pan: dict[str, list[BookEntry]] = defaultdict(list)
    for e in live:
        books_by_pan[_pan(e.supplier_gstin)].append(e)
    twob_by_pan: dict[str, list[TwoBInvoice]] = defaultdict(list)
    for i in sorted(gstr2b, key=lambda x: x.ref):
        twob_by_pan[_pan(i.supplier_gstin)].append(i)

    for pan in sorted(set(books_by_pan) | set(twob_by_pan)):
        rows, cols = books_by_pan.get(pan, []), twob_by_pan.get(pan, [])
        paired_rows: set[int] = set()
        paired_cols: set[int] = set()

        if rows and cols:
            # 3. score every candidate pair
            scored = [[score_pair(e, i, cfg) for i in cols] for e in rows]
            infeasible = 1e6
            # Every books entry also gets "stay unmatched" columns. Without them the
            # assignment must pair every row, and a forced wrong pair can push out a
            # perfect one. Staying unmatched costs the same as the weakest allowed pair.
            unmatched = 1.0 - cfg.min_pair_score
            cost = [[(1.0 - s.total) if s.total >= cfg.min_pair_score else infeasible
                     for s, _ in row] + [unmatched] * len(rows) for row in scored]
            # 4. one-to-one assignment
            for r, c in assign(cost):
                if c >= len(cols) or cost[r][c] >= infeasible:
                    continue
                s, reasons = scored[r][c]
                e, i = rows[r], cols[c]
                # 5. decision
                auto = s.invoice >= cfg.auto_invoice_sim and (
                    s.date >= cfg.auto_date_sim or s.amount >= cfg.auto_amount_sim)
                if auto:
                    diffs = differences(e, i, cfg.tolerance_paise)
                    status = (Status.MATCHED if set(diffs) <= INFORMATIONAL
                              else Status.MATCHED_WITH_DIFFERENCES)
                elif s.total >= cfg.review_score:
                    diffs, status = differences(e, i, cfg.tolerance_paise), Status.REVIEW
                else:
                    continue
                results.append(Match(status, entry=e, invoice=i, score=s, diffs=diffs,
                                     reasons=[f"score {s.total:.2f}"] + reasons))
                paired_rows.add(r)
                paired_cols.add(c)

        for r, e in enumerate(rows):
            if r not in paired_rows:
                results.append(Match(Status.MISSING_IN_2B, entry=e,
                                     reasons=["no matching invoice in any GSTR-2B loaded"]))
        for c, i in enumerate(cols):
            if c not in paired_cols:
                diffs = () if rows else (Diff.UNKNOWN_SUPPLIER,)
                why = ("supplier not found in purchase register" if not rows
                       else "no matching entry in purchase register")
                results.append(Match(Status.MISSING_IN_BOOKS, invoice=i, diffs=diffs, reasons=[why]))

    return results
