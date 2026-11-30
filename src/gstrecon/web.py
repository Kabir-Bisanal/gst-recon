"""Entry points for the in-browser dashboard (run under Pyodide).

Each function returns a JSON string so the JavaScript side only has to
``JSON.parse`` it. Nothing here touches the network: uploaded files arrive as
text from the browser and results go straight back.
"""

from __future__ import annotations

import csv
import io
import json
import tempfile
import time
from collections import Counter
from pathlib import Path

from .evaluate import TruthRow, baseline_reconcile, evaluate
from .io import read_gstr2b, read_purchase_register
from .match import Match, reconcile
from .records import BookEntry, TwoBInvoice
from .report import RESULT_COLUMNS, result_rows, supplier_summary, totals
from .synth import SynthConfig, generate


def _csv_text(columns: list[str], rows: list[dict]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=columns, lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue()


def _package(books: list[BookEntry], twob: list[TwoBInvoice], matches: list[Match],
             seconds: float, buyer: str, evaluation: dict | None = None) -> dict:
    rows = result_rows(matches)
    suppliers = supplier_summary(matches)
    periods = sorted({i.return_period for i in twob}, key=lambda p: (p[2:], p[:2]))
    return {
        "buyer_gstin": buyer,
        "periods": periods,
        "counts": {"books": len(books), "gstr2b": len(twob)},
        "seconds": round(seconds, 2),
        "totals": totals(matches),
        "ims": dict(Counter(r["ims_suggestion"] for r in rows if r["ims_suggestion"])),
        "rows": rows,
        "suppliers": suppliers,
        "evaluation": evaluation,
        "csv": {
            "reconciliation": _csv_text(RESULT_COLUMNS, rows),
            "suppliers": _csv_text(list(suppliers[0]) if suppliers else [], suppliers),
        },
    }


def _guard(fn):
    def wrapper(*args, **kwargs) -> str:
        try:
            return json.dumps(fn(*args, **kwargs), ensure_ascii=False)
        except ValueError as exc:  # our own messages are written for the user
            return json.dumps({"error": str(exc)})
        except Exception as exc:  # anything else: show the type so it can be reported
            return json.dumps({"error": f"Unexpected error ({type(exc).__name__}: {exc})"})
    return wrapper


@_guard
def run_demo(seed: int = 42, difficulty: str = "normal", suppliers: int = 150) -> dict:
    make = SynthConfig.hard if difficulty == "hard" else SynthConfig
    cfg = make(seed=int(seed), n_suppliers=int(suppliers))
    result = generate(cfg)
    books = result.books
    twob = [i for v in result.gstr2b.values() for i in v]

    t0 = time.perf_counter()
    matches = reconcile(books, twob)
    seconds = time.perf_counter() - t0

    truth = [TruthRow(t.invoice_id, t.books_entry_ids, t.gstr2b_ref, {l.value for l in t.labels})
             for t in result.truth]
    engine = evaluate(matches, truth)
    base = evaluate(baseline_reconcile(books, twob), truth)
    evaluation = {
        "engine": {k: engine[k] for k in ("auto_match", "review", "missing_in_2b",
                                          "missing_in_books", "duplicates",
                                          "itc_wrongly_flagged_missing_paise")},
        "baseline": {k: base[k] for k in ("auto_match", "missing_in_2b", "missing_in_books",
                                          "duplicates", "itc_wrongly_flagged_missing_paise")},
        "seed": cfg.seed,
        "difficulty": difficulty,
    }
    return _package(books, twob, matches, seconds, result.buyer_gstin, evaluation)


@_guard
def run_files(register_csv: str, gstr2b_jsons: list[str], names: list[str] | None = None) -> dict:
    if not gstr2b_jsons:
        raise ValueError("Add at least one GSTR-2B JSON file.")
    names = list(names or [f"GSTR-2B file {n + 1}" for n in range(len(gstr2b_jsons))])
    with tempfile.TemporaryDirectory() as tmp:
        reg = Path(tmp) / "register.csv"
        reg.write_text(register_csv, encoding="utf-8")
        try:
            books = read_purchase_register(reg)
        except (KeyError, ValueError) as exc:
            raise ValueError(f"The purchase register couldn't be read: {exc}. "
                             "Download the sample files to see the expected columns.") from None
        twob: list[TwoBInvoice] = []
        buyers = set()
        for n, text in enumerate(gstr2b_jsons):
            p = Path(tmp) / f"2b_{n}.json"
            p.write_text(text, encoding="utf-8")
            try:
                buyer, _, invoices = read_gstr2b(p)
            except json.JSONDecodeError:
                raise ValueError(f"{names[n]} isn't valid JSON. Download GSTR-2B again from the portal.") from None
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError(f"{names[n]} doesn't look like a GSTR-2B download "
                                 f"(problem with field {exc}).") from None
            buyers.add(buyer)
            twob.extend(invoices)
    if len(buyers) > 1:
        raise ValueError(f"the GSTR-2B files belong to different GSTINs: {', '.join(sorted(buyers))}")

    t0 = time.perf_counter()
    matches = reconcile(books, twob)
    seconds = time.perf_counter() - t0
    return _package(books, twob, matches, seconds, buyers.pop())


@_guard
def sample_files(seed: int = 42) -> dict:
    """Small sample inputs users can download to see the expected file formats."""
    from .io import write_gstr2b, write_purchase_register

    result = generate(SynthConfig(seed=int(seed), n_suppliers=25, months=3))
    with tempfile.TemporaryDirectory() as tmp:
        reg = Path(tmp) / "purchase_register.csv"
        write_purchase_register(reg, result.books)
        files = {"purchase_register.csv": reg.read_text(encoding="utf-8")}
        for period, invoices in result.gstr2b.items():
            p = Path(tmp) / f"GSTR2B_{period}.json"
            m, y = int(period[:2]), int(period[2:])
            from datetime import date
            write_gstr2b(p, result.buyer_gstin, period, invoices,
                         date(y + (m == 12), m % 12 + 1, 14))
            files[p.name] = p.read_text(encoding="utf-8")
    return files
