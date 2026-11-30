# gst-recon

Reconcile an Indian business's **purchase register** against its monthly **GSTR-2B**, find the input tax credit (ITC) at risk, suggest Invoice Management System (IMS) actions, and rank suppliers by how much ITC they're holding up.

Pure Python, no third-party runtime dependencies. The dashboard runs the same engine in your browser, so GST files never leave your device.

**Live dashboard:** https://kabir-bisanal.github.io/gst-recon/

## Dashboard

A static page that runs this package inside the browser with [Pyodide](https://pyodide.org) (Python compiled to WebAssembly). There's no server: uploaded files are read in the browser and never sent anywhere.

- Upload a purchase register CSV and one or more GSTR-2B JSON files, or run the sample data (normal or messy, any seed)
- The headline is the ITC in your books that GSTR-2B doesn't back yet, followed by claimable, unrecorded, suspicious and duplicate ITC
- Every invoice shows your books and GSTR-2B side by side, with the differing fields marked, the match score broken down, and the reasons
- Suppliers ranked by ITC at risk, and IMS accept / keep pending / reject suggestions
- With sample data, the page also scores the matcher against the known answers and against an exact lookup
- CSV downloads of both tables

Preview locally:

```powershell
.venv\Scripts\python scripts/build_site.py
.venv\Scripts\python -m http.server 8000 -d _site
```

The GitHub Actions workflow in `.github/workflows/pages.yml` runs the tests on every push and deploys `_site` to GitHub Pages from `main`. Matching ~2,000 invoices takes about 8 seconds in the browser, against 1–2 seconds natively.

## Why

A buyer can only claim ITC on invoices its suppliers have reported, which show up in GSTR-2B. Every month the buyer has to compare its own books with GSTR-2B. Invoice numbers are formatted differently, dates are mistyped, suppliers file late or under a second GSTIN, the wrong tax type gets charged, and amounts get rounded. A spreadsheet VLOOKUP on (GSTIN, invoice number) misses many genuine matches, and every miss shows up as ITC "at risk" that isn't.

## Results

Evaluated against the generator's ground truth. "Exact match" is a VLOOKUP-style join on (GSTIN, invoice number).

| | Normal dataset (seed 42) | | Hard dataset (seed 7, ~3–5× errors) | |
|---|---|---|---|---|
| | **engine** | exact match | **engine** | exact match |
| Auto-match precision | **100%** | 100% | **100%** | 100% |
| Auto-match recall | **100%** | 81.1% | **99.9%** | 49.7% |
| Sent to human review | 0 | – | 3 | – |
| Missing-in-2B precision | **100%** | 26% | **100%** | 13% |
| ITC wrongly flagged as missing | **₹0** | ₹27.5 lakh | **₹0** | ₹68.1 lakh |
| Runtime (~2,000 invoices) | ~1–2 s | | ~2 s | |

Difference detection on correctly matched pairs (hard dataset): amount, tax head, GSTIN, rounding and format at 100% precision and recall; date 100% / 99.8%; late filing 95.3% / 100%. The late-filing false positives happen when a supplier's date error moves the invoice into the previous month, which the data can't tell apart from a real late filing.

Also checked: seeds 1–5 on both difficulties and a 1,000-supplier hard run. None produced a wrong auto-match, and recall stayed at 99.9% or above.

> **Read these numbers carefully.** The generator and the matcher were written by the same person, so the matcher has seen every error *type* the generator injects (though not these seeds). Real purchase registers will contain patterns neither of them models. The baseline comparison and the regression tests matter more than the headline 100%.

## How matching works

```
books + GSTR-2B
  │
  ├─ 1. duplicates      identical (GSTIN, normalised no., date, amounts) in books → DUPLICATE_IN_BOOKS
  ├─ 2. blocking        compare only within the same supplier PAN (catches a second GSTIN)
  ├─ 3. scoring         0.50 invoice no. + 0.20 date + 0.25 amount + 0.05 GSTIN, each logged
  ├─ 4. assignment      Hungarian algorithm per PAN, with a "stay unmatched" option for every entry
  ├─ 5. decision        auto-match only if the invoice no. agrees AND the date or amount backs it up;
  │                     weaker pairs → REVIEW; the rest → MISSING_IN_2B / MISSING_IN_BOOKS
  └─ 6. differences     AMOUNT, TAX_HEAD, DATE, GSTIN, LATE (+ informational FORMAT, ROUNDING)
```

- **Invoice-number normalisation** turns `INV/0042/25-26`, `inv-42`, `INV00422526` and `No.INV/42` into the same key. It removes the financial-year marker for the invoice's own FY, drops leading zeros, and ignores separators and case. Both numbers are normalised with both dates, so a day/month typo that crosses into another financial year still matches.
- **Precision over recall.** A wrong auto-match can mean claiming ITC the business isn't entitled to, while a missed match only costs a reviewer a minute. The auto-match rule needs two independent signals to agree.
- **One-to-one.** Two books entries can never claim the same GSTR-2B invoice. Every entry also gets a "stay unmatched" option: without it, the assignment has to pair every entry, and a weak forced pair can push out a perfect one. There's a regression test for this bug.
- **Audit trail.** Every row in `reconciliation.csv` carries its score and the reason for each component, e.g. `dates 2025-01-06 / 2025-06-01 look like a day-month swap`.

## ITC and IMS rules

| Outcome | ITC treatment | IMS suggestion |
|---|---|---|
| Matched | claimable = min(books tax, 2B tax) | Accept |
| Amount differs, 2B lower | claim 2B, the rest is at risk | Accept, chase the difference |
| Amount differs, 2B higher | claim books amount | Pending: confirm or ask for a credit note |
| Wrong tax head (IGST vs CGST+SGST) | all at risk until amended | Reject, ask supplier to amend |
| Review | at risk until confirmed | Pending |
| Missing in 2B | at risk | – |
| Missing in books, known supplier | unrecorded ITC | Pending: check goods were received |
| Missing in books, unknown supplier | suspicious | Reject: possible misuse of your GSTIN |
| Duplicate in books | double-counted | – |

These rules are deliberately simple and live in [`report.py`](src/gstrecon/report.py) so a CA can check and change them. **They are reconciliation aids, not tax advice.**

## Quick start

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\python -m pytest

# make data, then score the engine against ground truth
.venv\Scripts\python -m gstrecon synth --out data/synthetic
.venv\Scripts\python -m gstrecon evaluate --data data/synthetic
.venv\Scripts\python -m gstrecon synth --out data/synthetic_hard --difficulty hard --seed 7
.venv\Scripts\python -m gstrecon evaluate --data data/synthetic_hard

# reconcile your own files
.venv\Scripts\python -m gstrecon reconcile --register books.csv --gstr2b gstr2b_folder --out results
```

`reconcile` writes:

| File | Contents |
|---|---|
| `reconciliation.csv` | One row per pair or unmatched record: status, differences, both sides' values, score, IMS suggestion, ITC columns, reasons |
| `supplier_followups.csv` | One row per supplier, ranked by ITC at risk: who to chase first |
| `summary.json` | Counts by status and ITC totals |

## Project layout

```
src/gstrecon/
  money.py           amounts as integer paise, Decimal parsing, half-up rounding, ₹ formatting
  gstin.py           GSTIN format, state code and mod-36 checksum
  records.py         BookEntry and TwoBInvoice
  io.py              purchase register CSV and GSTR-2B JSON readers/writers
  match/
    normalize.py     invoice-number normalisation, Levenshtein similarity
    assign.py        Hungarian algorithm (pure Python, tested against brute force)
    engine.py        scoring, blocking, assignment, decisions, differences
  report.py          ITC, IMS suggestions, supplier follow-ups, CSV/JSON output
  evaluate.py        metrics against ground truth + exact-match baseline
  synth/             synthetic data generator with labelled, injected errors
  web.py             JSON entry points for the browser dashboard
  cli.py             reconcile / evaluate / synth
web/                 dashboard page, styles, UI script, Pyodide worker
scripts/build_site.py  assembles web/ + the package into _site/ for GitHub Pages
tests/               61 tests
```

## Synthetic data

`gstrecon synth` builds suppliers with filing "personalities" (reliable, late, sloppy, non-filer, second GSTIN, wrong tax head) and a year of invoices. It then derives the buyer's books and the monthly GSTR-2B files, injecting these errors and recording every one in `ground_truth.csv`:

`FORMAT_DIFF`, `BOOKS_DATE_TYPO`, `DATE_MISMATCH`, `ROUNDING`, `AMOUNT_MISMATCH`, `TAX_HEAD_MISMATCH`, `GSTIN_MISMATCH`, `LATE_FILED`, `MISSING_IN_2B`, `MISSING_IN_BOOKS`, `DUPLICATE_IN_BOOKS`, `UNEXPECTED_IN_2B`.

The same seed gives byte-identical files.

## Design choices

- **Money is `int` paise everywhere.** Floats are rejected at the boundary.
- **No compiled dependencies.** Similarity and assignment are written in plain Python. Invoice numbers are short and supplier groups are small, so this is fast enough (~1 s per 2,000 invoices). It also runs where policy blocks numpy/scipy DLLs.
- **Deterministic.** Matching results don't depend on input order (tested).

## Caveats

- GSTN does not publish an official GSTR-2B JSON schema. The layout here is modelled on the portal download and its user guide. Check field names against a real file before using the parser on production data.
- Tax rates in the generator default to 5/18/40 and can be changed in `SynthConfig`.
- Not modelled yet: credit/debit notes (CDNR), amendments (B2BA), reverse charge, imports, ISD, and the IMS accept/reject state already recorded on the portal.

## Roadmap

1. Credit/debit notes and amendments
2. 180-day payment rule (ITC reversal when a supplier isn't paid) and Section 16(4) deadline alerts
3. Supplier follow-up messages (email/WhatsApp drafts) from `supplier_followups.csv`
4. Manual review workflow: accept or override a pair, logged to the audit trail
5. Saved review decisions in the dashboard (accept or override a pair)
