from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from gstrecon import gstin as G
from gstrecon.evaluate import TruthRow, baseline_reconcile, evaluate
from gstrecon.match import Diff, Status, reconcile
from gstrecon.records import BookEntry, TwoBInvoice
from gstrecon.report import Ims, itc_for, ims_suggestion, supplier_summary
from gstrecon.synth import SynthConfig, generate

SUP = G.build("27", "AABCS1234K", "1")        # same state as buyer: CGST + SGST
SUP_ALT = G.build("27", "AABCS1234K", "2")    # second registration, same PAN
OTHER = G.build("29", "AAFCO9876Q", "1")


def book(entry_id="PR1", no="INV/0042/25-26", d=date(2025, 11, 4), taxable=100_000_00,
         gstin=SUP, **kw) -> BookEntry:
    cgst = sgst = taxable * 9 // 100
    base = dict(entry_id=entry_id, supplier_gstin=gstin, supplier_name="Shree Traders",
                invoice_no=no, invoice_date=d, place_of_supply="27", rate=Decimal(18),
                taxable=taxable, igst=0, cgst=cgst, sgst=sgst, cess=0,
                invoice_value=taxable + cgst + sgst)
    base.update(kw)
    return BookEntry(**base)


def twob(no="INV/0042/25-26", d=date(2025, 11, 4), taxable=100_000_00, gstin=SUP,
         period="112025", **kw) -> TwoBInvoice:
    cgst = sgst = taxable * 9 // 100
    base = dict(return_period=period, supplier_gstin=gstin, supplier_trade_name="SHREE TRADERS",
                supplier_period=period, invoice_no=no, invoice_date=d, place_of_supply="27",
                invoice_value=taxable + cgst + sgst, taxable=taxable, igst=0, cgst=cgst,
                sgst=sgst, cess=0, reverse_charge=False, itc_available=True)
    base.update(kw)
    return TwoBInvoice(**base)


def only(results, status):
    hits = [m for m in results if m.status is status]
    assert len(hits) == 1, [m.status for m in results]
    return hits[0]


def test_exact_match():
    m = only(reconcile([book()], [twob()]), Status.MATCHED)
    assert m.diffs == ()
    assert m.score.total == 1.0
    assert ims_suggestion(m)[0] is Ims.ACCEPT
    assert itc_for(m).claimable == 18_000_00 and itc_for(m).at_risk == 0


def test_formatting_and_rounding_are_informational():
    i = twob(no="INV-42", invoice_value=book().invoice_value + 40)
    m = only(reconcile([book()], [i]), Status.MATCHED)
    assert set(m.diffs) == {Diff.FORMAT, Diff.ROUNDING}


def test_amount_difference_is_matched_and_flagged():
    i = twob(taxable=90_000_00)
    m = only(reconcile([book()], [i]), Status.MATCHED_WITH_DIFFERENCES)
    assert Diff.AMOUNT in m.diffs
    itc = itc_for(m)
    assert itc.claimable == 16_200_00
    assert itc.at_risk == 1_800_00
    assert ims_suggestion(m)[0] is Ims.ACCEPT  # 2B lower than books: accept, chase the rest


def test_supplier_overstating_tax_is_left_pending():
    m = only(reconcile([book()], [twob(taxable=110_000_00)]), Status.MATCHED_WITH_DIFFERENCES)
    assert ims_suggestion(m)[0] is Ims.PENDING


def test_tax_head_swap_blocks_itc_and_suggests_reject():
    b = book()
    i = twob(igst=b.cgst + b.sgst, cgst=0, sgst=0)
    m = only(reconcile([b], [i]), Status.MATCHED_WITH_DIFFERENCES)
    assert Diff.TAX_HEAD in m.diffs and Diff.ROUNDING not in m.diffs
    assert itc_for(m).at_risk == b.total_tax
    assert ims_suggestion(m)[0] is Ims.REJECT


def test_second_registration_same_pan_is_matched():
    m = only(reconcile([book()], [twob(gstin=SUP_ALT)]), Status.MATCHED_WITH_DIFFERENCES)
    assert Diff.GSTIN in m.diffs


def test_late_filing_is_flagged():
    m = only(reconcile([book()], [twob(period="012026")]), Status.MATCHED_WITH_DIFFERENCES)
    assert m.diffs == (Diff.LATE,)


def test_day_month_swap_across_financial_year():
    b = book(no="2025-26/8", d=date(2026, 8, 3))         # accountant typed 03-08 for 08-03
    i = twob(no="2025-26/8", d=date(2026, 3, 8), period="032026")
    m = only(reconcile([b], [i]), Status.MATCHED_WITH_DIFFERENCES)
    assert Diff.DATE in m.diffs


def test_missing_on_each_side_and_unknown_supplier():
    res = reconcile([book()], [twob(no="INV/0099/25-26", d=date(2025, 7, 1), taxable=5_000_00),
                               twob(gstin=OTHER, no="X-1")])
    assert only(res, Status.MISSING_IN_2B).entry.entry_id == "PR1"
    mib = [m for m in res if m.status is Status.MISSING_IN_BOOKS]
    assert len(mib) == 2
    unknown = [m for m in mib if Diff.UNKNOWN_SUPPLIER in m.diffs]
    assert len(unknown) == 1 and ims_suggestion(unknown[0])[0] is Ims.REJECT
    assert itc_for(unknown[0]).suspicious > 0


def test_duplicate_books_entry():
    res = reconcile([book("PR1"), book("PR2")], [twob()])
    dup = only(res, Status.DUPLICATE_IN_BOOKS)
    assert dup.entry.entry_id == "PR2" and dup.duplicate_of == "PR1"
    assert only(res, Status.MATCHED).entry.entry_id == "PR1"


def test_a_perfect_pair_is_never_displaced_by_a_forced_one():
    # Regression: with a square cost matrix the assignment had to pair every row,
    # and a weak forced pair pushed out a perfect one.
    books = [book("PR1", no="ET/25-26/004", d=date(2025, 5, 26), taxable=28_800_64),
             book("PR2", no="ET/25-26/034", d=date(2025, 12, 5), taxable=44_885_00)]
    invs = [twob(no="ET/25-26/004", d=date(2025, 5, 26), taxable=28_800_64, period="052025"),
            twob(no="ET/25-26/005", d=date(2025, 6, 3), taxable=29_000_36, period="062025")]
    res = reconcile(books, invs)
    m = only(res, Status.MATCHED)
    assert (m.entry.entry_id, m.invoice.invoice_no) == ("PR1", "ET/25-26/004")


def test_two_entries_never_share_one_2b_invoice():
    res = reconcile([book("PR1"), book("PR2", no="INV/0043/25-26")], [twob()])
    used = [m.invoice.ref for m in res if m.invoice and m.entry]
    assert len(used) == len(set(used))


def test_supplier_summary_ranks_by_itc_at_risk():
    res = reconcile([book("PR1"), book("PR2", no="INV/0050/25-26", gstin=OTHER, taxable=500_000_00)],
                    [twob()])
    rows = supplier_summary(res)
    assert rows[0]["supplier_gstin"] == OTHER


@pytest.mark.parametrize("cfg", [SynthConfig(seed=11, n_suppliers=60, months=6),
                                 SynthConfig.hard(seed=12, n_suppliers=60, months=6)])
def test_engine_on_synthetic_data_beats_baseline(cfg):
    r = generate(cfg)
    invs = [i for v in r.gstr2b.values() for i in v]
    truth = [TruthRow(t.invoice_id, t.books_entry_ids, t.gstr2b_ref, {l.value for l in t.labels})
             for t in r.truth]
    eng = evaluate(reconcile(r.books, invs), truth)
    base = evaluate(baseline_reconcile(r.books, invs), truth)
    assert eng["auto_match"]["precision"] >= 0.995
    assert eng["auto_match"]["recall"] >= 0.98
    assert eng["auto_match"]["recall"] > base["auto_match"]["recall"] + 0.1
    assert eng["missing_in_2b"]["precision"] >= 0.98


def test_reconcile_is_deterministic():
    r = generate(SynthConfig(seed=3, n_suppliers=30, months=4))
    invs = [i for v in r.gstr2b.values() for i in v]
    a = [(m.status, m.entry and m.entry.entry_id, m.invoice and m.invoice.ref) for m in reconcile(r.books, invs)]
    b = [(m.status, m.entry and m.entry.entry_id, m.invoice and m.invoice.ref)
         for m in reconcile(list(reversed(r.books)), list(reversed(invs)))]
    assert sorted(a, key=str) == sorted(b, key=str)
