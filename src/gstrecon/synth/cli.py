"""Command line: ``python -m gstrecon.synth --out data/synthetic``."""

from __future__ import annotations

import argparse
from pathlib import Path

from .generator import SynthConfig, generate, write_dataset


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description="Generate a synthetic purchase register and GSTR-2B files.")
    p.add_argument("--out", type=Path, default=Path("data/synthetic"))
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--suppliers", type=int, default=150)
    p.add_argument("--months", type=int, default=12)
    p.add_argument("--start", default="2025-04", help="first month, YYYY-MM")
    p.add_argument("--difficulty", choices=["normal", "hard"], default="normal",
                   help="hard = several times the default error rates")
    args = p.parse_args(argv)

    year, month = (int(x) for x in args.start.split("-"))
    make = SynthConfig.hard if args.difficulty == "hard" else SynthConfig
    cfg = make(seed=args.seed, n_suppliers=args.suppliers, months=args.months,
               start_year=year, start_month=month)
    manifest = write_dataset(generate(cfg), cfg, args.out)

    c = manifest["counts"]
    print(f"Buyer GSTIN:       {manifest['buyer_gstin']}")
    print(f"Book entries:      {c['book_entries']}")
    print(f"GSTR-2B invoices:  {c['gstr2b_invoices']} across {args.months} files")
    print(f"Ground-truth rows: {c['truth_rows']}")
    print("Labels:")
    for label, n in c["labels"].items():
        print(f"  {label:<20} {n}")
    print(f"Written to {args.out.resolve()}")


if __name__ == "__main__":
    main()
