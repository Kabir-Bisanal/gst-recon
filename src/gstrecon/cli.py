"""Command line.

    python -m gstrecon reconcile --register books.csv --gstr2b gstr2b_dir --out results
    python -m gstrecon evaluate  --data data/synthetic
    python -m gstrecon synth     --out data/synthetic
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from .evaluate import baseline_reconcile, evaluate, format_report, load_truth
from .io import read_gstr2b, read_purchase_register
from .match import reconcile
from .records import TwoBInvoice
from .report import write_outputs


def load_gstr2b_dir(path: Path) -> list[TwoBInvoice]:
    files = sorted(path.glob("*.json")) if path.is_dir() else [path]
    if not files:
        raise SystemExit(f"no GSTR-2B JSON files found in {path}")
    out: list[TwoBInvoice] = []
    buyers = set()
    for f in files:
        buyer, _, invoices = read_gstr2b(f)
        buyers.add(buyer)
        out.extend(invoices)
    if len(buyers) > 1:
        raise SystemExit(f"GSTR-2B files belong to different GSTINs: {sorted(buyers)}")
    return out


def cmd_reconcile(args) -> None:
    books = read_purchase_register(args.register)
    twob = load_gstr2b_dir(args.gstr2b)
    t0 = time.perf_counter()
    matches = reconcile(books, twob)
    elapsed = time.perf_counter() - t0
    summary = write_outputs(matches, args.out)
    print(f"Reconciled {len(books)} book entries against {len(twob)} GSTR-2B invoices "
          f"in {elapsed:.2f}s")
    for status, n in summary["rows_by_status"].items():
        print(f"  {status:<26} {n}")
    print("ITC:")
    for k, v in summary["itc_display"].items():
        print(f"  {k:<26} {v}")
    print(f"Written to {args.out.resolve()}")


def cmd_evaluate(args) -> None:
    data: Path = args.data
    books = read_purchase_register(data / "purchase_register.csv")
    twob = load_gstr2b_dir(data / "gstr2b")
    truth = load_truth(data / "ground_truth.csv")

    t0 = time.perf_counter()
    matches = reconcile(books, twob)
    elapsed = time.perf_counter() - t0
    engine = evaluate(matches, truth)
    base = evaluate(baseline_reconcile(books, twob), truth)

    print(f"{len(books)} book entries, {len(twob)} GSTR-2B invoices, reconciled in {elapsed:.2f}s\n")
    print(format_report(engine, base))
    out = args.out or data / "evaluation.json"
    out.write_text(json.dumps({"engine": engine, "baseline_exact_match": base,
                               "seconds": round(elapsed, 3)}, indent=2, ensure_ascii=False),
                   encoding="utf-8")
    write_outputs(matches, data / "results")
    print(f"\nMetrics: {out.resolve()}\nResults: {(data / 'results').resolve()}")


def main(argv: list[str] | None = None) -> None:
    # Windows consoles default to cp1252, which has no ₹.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["synth"]:
        from .synth.cli import main as synth_main
        return synth_main(argv[1:])
    p = argparse.ArgumentParser(prog="gstrecon")
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("reconcile", help="match a purchase register against GSTR-2B files")
    r.add_argument("--register", type=Path, required=True)
    r.add_argument("--gstr2b", type=Path, required=True, help="a JSON file or a folder of them")
    r.add_argument("--out", type=Path, default=Path("results"))
    r.set_defaults(func=cmd_reconcile)

    e = sub.add_parser("evaluate", help="score the engine on a synthetic dataset")
    e.add_argument("--data", type=Path, default=Path("data/synthetic"))
    e.add_argument("--out", type=Path, default=None)
    e.set_defaults(func=cmd_evaluate)

    sub.add_parser("synth", help="generate a synthetic dataset (see: gstrecon synth --help)")

    args = p.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
