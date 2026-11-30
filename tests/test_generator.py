import csv
import hashlib
from pathlib import Path

import pytest

from gstrecon import gstin as G
from gstrecon.io import read_gstr2b, read_purchase_register
from gstrecon.synth import Label, SynthConfig, generate
from gstrecon.synth.generator import write_dataset

SMALL = SynthConfig(seed=7, n_suppliers=40, months=6)


@pytest.fixture(scope="module")
def dataset(tmp_path_factory):
    out = tmp_path_factory.mktemp("synth")
    result = generate(SMALL)
    manifest = write_dataset(result, SMALL, out)
    return result, manifest, out


def _hash_dir(path: Path) -> str:
    h = hashlib.sha256()
    for f in sorted(path.rglob("*")):
        if f.is_file():
            h.update(f.relative_to(path).as_posix().encode())
            h.update(f.read_bytes())
    return h.hexdigest()


def test_same_seed_gives_identical_files(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    write_dataset(generate(SMALL), SMALL, a)
    write_dataset(generate(SMALL), SMALL, b)
    assert _hash_dir(a) == _hash_dir(b)


def test_files_round_trip_through_parsers(dataset):
    result, _, out = dataset
    assert read_purchase_register(out / "purchase_register.csv") == result.books

    files = sorted((out / "gstr2b").glob("*.json"))
    assert len(files) == SMALL.months
    for f in files:
        buyer, period, invoices = read_gstr2b(f)
        assert buyer == result.buyer_gstin
        expected = sorted(result.gstr2b[period], key=lambda i: (i.supplier_gstin, i.invoice_date, i.invoice_no))
        assert sorted(invoices, key=lambda i: (i.supplier_gstin, i.invoice_date, i.invoice_no)) == expected


def test_all_gstins_valid(dataset):
    result, _, _ = dataset
    assert G.is_valid(result.buyer_gstin)
    assert all(G.is_valid(e.supplier_gstin) for e in result.books)
    assert all(G.is_valid(i.supplier_gstin) for invs in result.gstr2b.values() for i in invs)


def test_book_entries_are_arithmetically_consistent(dataset):
    result, _, _ = dataset
    for e in result.books:
        assert e.invoice_value == e.taxable + e.total_tax
        assert (e.igst == 0) or (e.cgst == 0 and e.sgst == 0)


def test_ground_truth_links_every_record_exactly_once(dataset):
    result, _, out = dataset
    with (out / "ground_truth.csv").open(encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))

    entry_ids = [eid for r in rows for eid in r["books_entry_ids"].split(";") if eid]
    assert sorted(entry_ids) == sorted(e.entry_id for e in result.books)

    refs = [r["gstr2b_ref"] for r in rows if r["gstr2b_ref"]]
    all_refs = [i.ref for invs in result.gstr2b.values() for i in invs]
    assert len(set(all_refs)) == len(all_refs), "GSTR-2B refs must be unique"
    assert sorted(refs) == sorted(all_refs)


def test_labels_are_consistent_with_presence(dataset):
    result, _, _ = dataset
    for r in result.truth:
        if Label.MISSING_IN_2B in r.labels:
            assert r.books_entry_ids and not r.gstr2b_ref
        if Label.MISSING_IN_BOOKS in r.labels or Label.UNEXPECTED_IN_2B in r.labels:
            assert r.gstr2b_ref and not r.books_entry_ids
        if Label.DUPLICATE_IN_BOOKS in r.labels:
            assert len(r.books_entry_ids) == 2
        if Label.EXACT in r.labels:
            assert r.labels == {Label.EXACT}


def test_every_error_type_appears_in_default_size_dataset():
    result = generate(SynthConfig(seed=42))
    seen = {label for r in result.truth for label in r.labels}
    assert seen == set(Label)
