"""Turn match results into money: ITC claimable, ITC at risk, IMS suggestions,
and a supplier follow-up list.

These are reconciliation aids, not tax advice. The rules are deliberately simple
and written out so a CA can check and change them.
"""

from __future__ import annotations

import csv
import json
from collections import defaultdict
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from .match import Diff, Match, Status
from .money import format_inr, to_rupees_str


class Ims(str, Enum):
    ACCEPT = "ACCEPT"
    REJECT = "REJECT"
    PENDING = "PENDING"


@dataclass(frozen=True)
class ItcView:
    claimable: int = 0      # ITC the buyer can take now on this row
    at_risk: int = 0        # ITC in the books that GSTR-2B does not (yet) support
    unrecorded: int = 0     # ITC in GSTR-2B that the books don't show
    duplicate: int = 0      # ITC double-counted in the books
    suspicious: int = 0     # ITC from suppliers the buyer doesn't know


def itc_for(m: Match) -> ItcView:
    books_tax = m.entry.total_tax if m.entry else 0
    twob_tax = m.invoice.total_tax if m.invoice and m.invoice.itc_available else 0

    if m.status in (Status.MATCHED, Status.MATCHED_WITH_DIFFERENCES):
        if Diff.TAX_HEAD in m.diffs:
            # Wrong tax type charged: credit is not usable until the supplier amends.
            return ItcView(at_risk=books_tax)
        claimable = min(books_tax, twob_tax)
        return ItcView(claimable=claimable, at_risk=books_tax - claimable)
    if m.status in (Status.REVIEW, Status.MISSING_IN_2B):
        return ItcView(at_risk=books_tax)
    if m.status is Status.MISSING_IN_BOOKS:
        if Diff.UNKNOWN_SUPPLIER in m.diffs:
            return ItcView(suspicious=twob_tax)
        return ItcView(unrecorded=twob_tax)
    if m.status is Status.DUPLICATE_IN_BOOKS:
        return ItcView(duplicate=books_tax)
    return ItcView()


def ims_suggestion(m: Match) -> tuple[Ims | None, str]:
    """Suggested IMS action for the GSTR-2B side of a row (None when there is no 2B invoice)."""
    if m.invoice is None:
        return None, ""
    if m.status is Status.MATCHED:
        return Ims.ACCEPT, "matches books"
    if m.status is Status.MATCHED_WITH_DIFFERENCES:
        if Diff.TAX_HEAD in m.diffs:
            return Ims.REJECT, "wrong tax type (IGST vs CGST+SGST); ask supplier to amend"
        if Diff.AMOUNT in m.diffs and m.invoice.total_tax > m.entry.total_tax:
            return Ims.PENDING, "supplier reported more tax than the books; confirm or ask for a credit note"
        if Diff.AMOUNT in m.diffs:
            return Ims.ACCEPT, "supplier reported less tax than the books; accept and chase the difference"
        return Ims.ACCEPT, "same invoice; differences don't change the tax"
    if m.status is Status.REVIEW:
        return Ims.PENDING, "possible match; confirm before accepting"
    if m.status is Status.MISSING_IN_BOOKS:
        if Diff.UNKNOWN_SUPPLIER in m.diffs:
            return Ims.REJECT, "supplier not in purchase register; check for misuse of your GSTIN"
        return Ims.PENDING, "not in books; check whether goods/services were received"
    return None, ""


# --------------------------------------------------------------------------- outputs

RESULT_COLUMNS = [
    "status", "differences", "books_entry_id", "gstr2b_ref", "supplier_gstin", "supplier_name",
    "invoice_no_books", "invoice_no_2b", "date_books", "date_2b", "taxable_books", "taxable_2b",
    "tax_books", "tax_2b", "tax_type_books", "tax_type_2b", "value_books", "value_2b",
    "score", "score_invoice", "score_date", "score_amount", "score_gstin",
    "ims_suggestion", "ims_reason", "itc_claimable", "itc_at_risk",
    "itc_unrecorded", "itc_duplicate", "itc_suspicious", "reasons",
]


def _tax_type(x) -> str:
    if x is None:
        return ""
    if x.igst and not (x.cgst or x.sgst):
        return "IGST"
    if (x.cgst or x.sgst) and not x.igst:
        return "CGST+SGST"
    return "mixed" if x.igst else "none"


def _d(x) -> str:
    return x.strftime("%d-%m-%Y") if x else ""


def _r(x: int | None) -> str:
    return "" if x is None else to_rupees_str(x)


def result_rows(matches: list[Match]) -> list[dict[str, str]]:
    rows = []
    for m in sorted(matches, key=_sort_key):
        e, i, itc = m.entry, m.invoice, itc_for(m)
        ims, why = ims_suggestion(m)
        reasons = list(m.reasons)
        if m.duplicate_of:
            reasons.append(f"duplicate of {m.duplicate_of}")
        rows.append({
            "status": m.status.value,
            "differences": ";".join(d.value for d in m.diffs),
            "books_entry_id": e.entry_id if e else "",
            "gstr2b_ref": i.ref if i else "",
            "supplier_gstin": m.supplier_gstin,
            "supplier_name": e.supplier_name if e else i.supplier_trade_name,
            "invoice_no_books": e.invoice_no if e else "",
            "invoice_no_2b": i.invoice_no if i else "",
            "date_books": _d(e.invoice_date if e else None),
            "date_2b": _d(i.invoice_date if i else None),
            "taxable_books": _r(e.taxable if e else None),
            "taxable_2b": _r(i.taxable if i else None),
            "tax_books": _r(e.total_tax if e else None),
            "tax_2b": _r(i.total_tax if i else None),
            "tax_type_books": _tax_type(e),
            "tax_type_2b": _tax_type(i),
            "value_books": _r(e.invoice_value if e else None),
            "value_2b": _r(i.invoice_value if i else None),
            "score": f"{m.score.total:.2f}" if m.score else "",
            "score_invoice": f"{m.score.invoice:.2f}" if m.score else "",
            "score_date": f"{m.score.date:.2f}" if m.score else "",
            "score_amount": f"{m.score.amount:.2f}" if m.score else "",
            "score_gstin": f"{m.score.gstin:.2f}" if m.score else "",
            "ims_suggestion": ims.value if ims else "",
            "ims_reason": why,
            "itc_claimable": _r(itc.claimable),
            "itc_at_risk": _r(itc.at_risk),
            "itc_unrecorded": _r(itc.unrecorded),
            "itc_duplicate": _r(itc.duplicate),
            "itc_suspicious": _r(itc.suspicious),
            "reasons": " | ".join(reasons),
        })
    return rows


def _sort_key(m: Match):
    e, i = m.entry, m.invoice
    d = e.invoice_date if e else i.invoice_date
    return (d, m.supplier_gstin, e.entry_id if e else "", i.ref if i else "")


def supplier_summary(matches: list[Match]) -> list[dict[str, str]]:
    """One row per supplier, ranked by ITC at risk: who to chase first."""
    agg: dict[str, dict] = defaultdict(lambda: defaultdict(int))
    names: dict[str, str] = {}
    for m in matches:
        g = m.entry.supplier_gstin if m.entry else m.invoice.supplier_gstin
        names.setdefault(g, m.entry.supplier_name if m.entry else m.invoice.supplier_trade_name)
        a = agg[g]
        a[m.status.value] += 1
        itc = itc_for(m)
        a["at_risk"] += itc.at_risk
        a["claimable"] += itc.claimable
        a["unrecorded"] += itc.unrecorded
        a["suspicious"] += itc.suspicious
    out = []
    for g, a in sorted(agg.items(), key=lambda kv: (-kv[1]["at_risk"], kv[0])):
        out.append({
            "supplier_gstin": g,
            "supplier_name": names[g],
            "matched": str(a[Status.MATCHED.value] + a[Status.MATCHED_WITH_DIFFERENCES.value]),
            "with_differences": str(a[Status.MATCHED_WITH_DIFFERENCES.value]),
            "review": str(a[Status.REVIEW.value]),
            "missing_in_2b": str(a[Status.MISSING_IN_2B.value]),
            "missing_in_books": str(a[Status.MISSING_IN_BOOKS.value]),
            "duplicates": str(a[Status.DUPLICATE_IN_BOOKS.value]),
            "itc_at_risk": to_rupees_str(a["at_risk"]),
            "itc_claimable": to_rupees_str(a["claimable"]),
            "itc_unrecorded": to_rupees_str(a["unrecorded"]),
            "itc_suspicious": to_rupees_str(a["suspicious"]),
        })
    return out


def totals(matches: list[Match]) -> dict:
    t = defaultdict(int)
    by_status = defaultdict(int)
    for m in matches:
        by_status[m.status.value] += 1
        itc = itc_for(m)
        for k in ("claimable", "at_risk", "unrecorded", "duplicate", "suspicious"):
            t[k] += getattr(itc, k)
    return {
        "rows_by_status": dict(sorted(by_status.items())),
        "itc_paise": dict(t),
        "itc_display": {k: format_inr(v) for k, v in t.items()},
    }


def write_outputs(matches: list[Match], out_dir: Path) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    _write_csv(out_dir / "reconciliation.csv", RESULT_COLUMNS, result_rows(matches))
    sup = supplier_summary(matches)
    if sup:
        _write_csv(out_dir / "supplier_followups.csv", list(sup[0]), sup)
    summary = totals(matches)
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False),
                                          encoding="utf-8")
    return summary


def _write_csv(path: Path, columns: list[str], rows: list[dict[str, str]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=columns)
        w.writeheader()
        w.writerows(rows)
