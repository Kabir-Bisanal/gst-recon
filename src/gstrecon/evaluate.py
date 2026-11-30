"""Score match results against the generator's ``ground_truth.csv``.

Headline metrics
----------------
- **Auto-match precision**: of the pairs the engine matched on its own, how many
  are the right pair. This is the number that matters most: a wrong auto-match
  can mean claiming ITC the business isn't entitled to.
- **Auto-match recall**: of the invoices present on both sides, how many were
  matched without a human.
- **Review load**: pairs sent to a person.
- **Missing / duplicate detection**: precision and recall for each one-sided status.
- **Difference detection**: on correctly matched pairs, precision and recall for
  each kind of difference (amount, tax head, date, GSTIN, late, rounding, format).
- **ITC wrongly flagged**: books ITC reported as "missing in 2B" although the
  invoice was there. This is the cost of a poor matcher in rupees.

The same metrics run on a naive exact-match baseline for comparison.
"""

from __future__ import annotations

import csv
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from .match import Diff, Match, Status
from .money import format_inr
from .records import BookEntry, TwoBInvoice

LABEL_TO_DIFF = {
    "FORMAT_DIFF": Diff.FORMAT,
    "BOOKS_DATE_TYPO": Diff.DATE,
    "DATE_MISMATCH": Diff.DATE,
    "ROUNDING": Diff.ROUNDING,
    "AMOUNT_MISMATCH": Diff.AMOUNT,
    "TAX_HEAD_MISMATCH": Diff.TAX_HEAD,
    "GSTIN_MISMATCH": Diff.GSTIN,
    "LATE_FILED": Diff.LATE,
}
CHECKED_DIFFS = [Diff.AMOUNT, Diff.TAX_HEAD, Diff.DATE, Diff.GSTIN, Diff.LATE, Diff.ROUNDING, Diff.FORMAT]


@dataclass
class TruthRow:
    invoice_id: str
    entry_ids: list[str]
    ref: str
    labels: set[str]


def load_truth(path: Path) -> list[TruthRow]:
    with path.open(encoding="utf-8") as fh:
        return [
            TruthRow(r["invoice_id"], [x for x in r["books_entry_ids"].split(";") if x],
                     r["gstr2b_ref"], set(r["labels"].split(";")))
            for r in csv.DictReader(fh)
        ]


def _pr(tp: int, fp: int, fn: int) -> dict:
    p = tp / (tp + fp) if tp + fp else 1.0
    r = tp / (tp + fn) if tp + fn else 1.0
    return {"tp": tp, "fp": fp, "fn": fn, "precision": round(p, 4), "recall": round(r, 4)}


def evaluate(matches: list[Match], truth: list[TruthRow]) -> dict:
    # ---- expected outcomes
    pair_of_entry: dict[str, str] = {}       # entry id -> correct 2B ref
    both_sides: list[TruthRow] = []
    exp_missing_2b: set[str] = set()
    exp_missing_books: set[str] = set()
    exp_dups: set[str] = set()
    expected_diffs: dict[str, set[Diff]] = {}  # ref -> diffs
    tax_by_entry: dict[str, int] = {}

    for t in truth:
        if t.entry_ids and t.ref:
            both_sides.append(t)
            for eid in t.entry_ids:
                pair_of_entry[eid] = t.ref
            diffs = {LABEL_TO_DIFF[label] for label in t.labels if label in LABEL_TO_DIFF}
            if Diff.AMOUNT in diffs:
                diffs.discard(Diff.ROUNDING)  # an amount difference subsumes rounding
            expected_diffs[t.ref] = diffs
        elif t.entry_ids:
            exp_missing_2b.add(t.entry_ids[0])
        else:
            exp_missing_books.add(t.ref)
        exp_dups.update(t.entry_ids[1:])

    # ---- predictions
    auto = [m for m in matches if m.status in (Status.MATCHED, Status.MATCHED_WITH_DIFFERENCES)]
    review = [m for m in matches if m.status is Status.REVIEW]
    pred_missing_2b = {m.entry.entry_id for m in matches if m.status is Status.MISSING_IN_2B}
    pred_missing_books = {m.invoice.ref for m in matches if m.status is Status.MISSING_IN_BOOKS}
    pred_dups = {m.entry.entry_id for m in matches if m.status is Status.DUPLICATE_IN_BOOKS}
    for m in matches:
        if m.entry:
            tax_by_entry[m.entry.entry_id] = m.entry.total_tax

    def correct(m: Match) -> bool:
        return pair_of_entry.get(m.entry.entry_id) == m.invoice.ref

    auto_ok = [m for m in auto if correct(m)]
    review_ok = [m for m in review if correct(m)]
    refs_auto_ok = {m.invoice.ref for m in auto_ok}

    # ---- difference detection on correctly auto-matched pairs
    diff_stats = {}
    for d in CHECKED_DIFFS:
        tp = fp = fn = 0
        for m in auto_ok:
            exp = d in expected_diffs[m.invoice.ref]
            got = d in m.diffs
            tp += exp and got
            fp += got and not exp
            fn += exp and not got
        diff_stats[d.value] = _pr(tp, fp, fn)

    # ---- per-label outcome
    per_label: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    review_refs = {m.invoice.ref for m in review_ok}
    for t in truth:
        if t.entry_ids and t.ref:
            outcome = ("auto_matched" if t.ref in refs_auto_ok
                       else "sent_to_review" if t.ref in review_refs else "missed")
        elif t.entry_ids:
            outcome = "detected" if t.entry_ids[0] in pred_missing_2b else "missed"
        else:
            outcome = "detected" if t.ref in pred_missing_books else "missed"
        for label in t.labels:
            per_label[label]["n"] += 1
            per_label[label][outcome] += 1

    wrongly_flagged = sum(tax_by_entry[e] for e in pred_missing_2b if e in pair_of_entry)

    return {
        "auto_match": {
            "pairs_expected": len(both_sides),
            "auto_matched": len(auto),
            "correct": len(auto_ok),
            "precision": round(len(auto_ok) / len(auto), 4) if auto else 1.0,
            "recall": round(len(auto_ok) / len(both_sides), 4) if both_sides else 1.0,
        },
        "review": {
            "sent_to_review": len(review),
            "correct_suggestions": len(review_ok),
            "share_of_pairs": round(len(review) / len(both_sides), 4) if both_sides else 0.0,
        },
        "missing_in_2b": _pr(len(pred_missing_2b & exp_missing_2b),
                             len(pred_missing_2b - exp_missing_2b),
                             len(exp_missing_2b - pred_missing_2b)),
        "missing_in_books": _pr(len(pred_missing_books & exp_missing_books),
                                len(pred_missing_books - exp_missing_books),
                                len(exp_missing_books - pred_missing_books)),
        "duplicates": _pr(len(pred_dups & exp_dups), len(pred_dups - exp_dups),
                          len(exp_dups - pred_dups)),
        "differences": diff_stats,
        "per_label": {k: dict(v) for k, v in sorted(per_label.items())},
        "itc_wrongly_flagged_missing_paise": wrongly_flagged,
        "itc_wrongly_flagged_missing": format_inr(wrongly_flagged),
    }


# --------------------------------------------------------------------------- baseline


def baseline_reconcile(books: list[BookEntry], gstr2b: list[TwoBInvoice]) -> list[Match]:
    """What a spreadsheet VLOOKUP does: exact join on (GSTIN, invoice number)."""
    index: dict[tuple[str, str], TwoBInvoice] = {}
    for i in gstr2b:
        index.setdefault((i.supplier_gstin, i.invoice_no), i)
    used: set[str] = set()
    out: list[Match] = []
    for e in books:
        i = index.get((e.supplier_gstin, e.invoice_no))
        if i and i.ref not in used:
            used.add(i.ref)
            out.append(Match(Status.MATCHED, entry=e, invoice=i))
        else:
            out.append(Match(Status.MISSING_IN_2B, entry=e))
    out += [Match(Status.MISSING_IN_BOOKS, invoice=i) for i in gstr2b if i.ref not in used]
    return out


# --------------------------------------------------------------------------- display


def format_report(engine: dict, baseline: dict | None = None) -> str:
    lines = []

    def row(name: str, a, b=None):
        lines.append(f"  {name:<34}{a!s:>14}" + (f"{b!s:>14}" if b is not None else ""))

    head = f"  {'':<34}{'engine':>14}" + (f"{'exact match':>14}" if baseline else "")
    lines += ["Pairing", head]
    am, bm = engine["auto_match"], (baseline or {}).get("auto_match")
    row("auto-match precision", f"{am['precision']:.2%}", f"{bm['precision']:.2%}" if bm else None)
    row("auto-match recall", f"{am['recall']:.2%}", f"{bm['recall']:.2%}" if bm else None)
    row("pairs expected", am["pairs_expected"], bm["pairs_expected"] if bm else None)
    row("auto-matched (correct)", f"{am['auto_matched']} ({am['correct']})",
        f"{bm['auto_matched']} ({bm['correct']})" if bm else None)
    rv = engine["review"]
    row("sent to review (correct)", f"{rv['sent_to_review']} ({rv['correct_suggestions']})",
        "0" if baseline else None)
    for key, title in (("missing_in_2b", "missing-in-2B P / R"),
                       ("missing_in_books", "missing-in-books P / R"),
                       ("duplicates", "duplicates P / R")):
        e = engine[key]
        b = baseline[key] if baseline else None
        row(title, f"{e['precision']:.0%} / {e['recall']:.0%}",
            f"{b['precision']:.0%} / {b['recall']:.0%}" if b else None)
    row("ITC wrongly flagged as missing", engine["itc_wrongly_flagged_missing"],
        baseline["itc_wrongly_flagged_missing"] if baseline else None)

    lines += ["", "Differences found on correct auto-matches (precision / recall)"]
    for d, s in engine["differences"].items():
        lines.append(f"  {d:<12} {s['precision']:>7.1%} / {s['recall']:<7.1%}  (tp {s['tp']}, fp {s['fp']}, fn {s['fn']})")

    lines += ["", "Outcome by injected label"]
    for label, s in engine["per_label"].items():
        parts = ", ".join(f"{k} {v}" for k, v in s.items() if k != "n")
        lines.append(f"  {label:<20} n={s['n']:<5} {parts}")
    return "\n".join(lines)
