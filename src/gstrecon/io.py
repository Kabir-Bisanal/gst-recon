"""Read and write the two inputs: the purchase register (CSV) and GSTR-2B (JSON).

The GSTR-2B layout follows the structure of the JSON the GST portal lets you
download (``data.docdata.b2b[].inv[]``). GSTN does not publish an official
schema, so field names here are modelled on that download and the portal's user
guide. Check them against a real file before relying on the parser in production.
"""

from __future__ import annotations

import csv
import json
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Iterable

from .money import to_paise, to_rupees_str
from .records import BookEntry, TwoBInvoice

DATE_FMT = "%d-%m-%Y"  # the portal uses dd-mm-yyyy

REGISTER_COLUMNS = [
    "entry_id", "supplier_gstin", "supplier_name", "invoice_no", "invoice_date",
    "place_of_supply", "rate", "taxable_value", "igst", "cgst", "sgst", "cess",
    "invoice_value", "reverse_charge",
]


def parse_date(text: str) -> date:
    return datetime.strptime(text.strip(), DATE_FMT).date()


def format_date(d: date) -> str:
    return d.strftime(DATE_FMT)


# --------------------------------------------------------------------------- register


def write_purchase_register(path: Path, entries: Iterable[BookEntry]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(REGISTER_COLUMNS)
        for e in entries:
            w.writerow([
                e.entry_id, e.supplier_gstin, e.supplier_name, e.invoice_no,
                format_date(e.invoice_date), e.place_of_supply, str(e.rate),
                to_rupees_str(e.taxable), to_rupees_str(e.igst), to_rupees_str(e.cgst),
                to_rupees_str(e.sgst), to_rupees_str(e.cess), to_rupees_str(e.invoice_value),
                "Y" if e.reverse_charge else "N",
            ])


def read_purchase_register(path: Path) -> list[BookEntry]:
    with path.open(newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        missing = set(REGISTER_COLUMNS) - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"purchase register is missing columns: {sorted(missing)}")
        return [
            BookEntry(
                entry_id=row["entry_id"].strip(),
                supplier_gstin=row["supplier_gstin"].strip().upper(),
                supplier_name=row["supplier_name"].strip(),
                invoice_no=row["invoice_no"].strip(),
                invoice_date=parse_date(row["invoice_date"]),
                place_of_supply=row["place_of_supply"].strip().zfill(2),
                rate=Decimal(row["rate"].strip() or "0"),
                taxable=to_paise(row["taxable_value"]),
                igst=to_paise(row["igst"] or "0"),
                cgst=to_paise(row["cgst"] or "0"),
                sgst=to_paise(row["sgst"] or "0"),
                cess=to_paise(row["cess"] or "0"),
                invoice_value=to_paise(row["invoice_value"]),
                reverse_charge=row["reverse_charge"].strip().upper() == "Y",
            )
            for row in reader
        ]


# --------------------------------------------------------------------------- GSTR-2B


def _amount(paise: int) -> float:
    # JSON has no decimal type. A two-decimal rupee value below ~10^13 survives the
    # float round trip exactly because json uses the shortest repr, and the reader
    # parses floats straight into Decimal, so no binary rounding reaches the paise.
    return float(Decimal(to_rupees_str(paise)))


def write_gstr2b(
    path: Path,
    buyer_gstin: str,
    return_period: str,
    invoices: Iterable[TwoBInvoice],
    generated_on: date,
) -> None:
    by_supplier: dict[str, list[TwoBInvoice]] = {}
    for inv in invoices:
        by_supplier.setdefault(inv.supplier_gstin, []).append(inv)

    b2b = []
    for ctin in sorted(by_supplier):
        invs = sorted(by_supplier[ctin], key=lambda i: (i.invoice_date, i.invoice_no))
        first = invs[0]
        b2b.append({
            "ctin": ctin,
            "trdnm": first.supplier_trade_name,
            "supprd": first.supplier_period,
            "inv": [
                {
                    "inum": i.invoice_no,
                    "dt": format_date(i.invoice_date),
                    "val": _amount(i.invoice_value),
                    "typ": "R",
                    "pos": i.place_of_supply,
                    "rev": "Y" if i.reverse_charge else "N",
                    "itcavl": "Y" if i.itc_available else "N",
                    "rsn": "",
                    "diffprcnt": 1,
                    "srctyp": "",
                    "supprd": i.supplier_period,
                    "txval": _amount(i.taxable),
                    "igst": _amount(i.igst),
                    "cgst": _amount(i.cgst),
                    "sgst": _amount(i.sgst),
                    "cess": _amount(i.cess),
                }
                for i in invs
            ],
        })

    doc = {
        "data": {
            "gstin": buyer_gstin,
            "rtnprd": return_period,
            "version": "synthetic-0.1",
            "gendt": format_date(generated_on),
            "docdata": {"b2b": b2b},
        }
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=1), encoding="utf-8")


def read_gstr2b(path: Path) -> tuple[str, str, list[TwoBInvoice]]:
    """Return ``(buyer_gstin, return_period, invoices)`` from a GSTR-2B JSON file."""
    doc = json.loads(path.read_text(encoding="utf-8"), parse_float=Decimal, parse_int=Decimal)
    data = doc["data"]
    period = data["rtnprd"]
    out: list[TwoBInvoice] = []
    for sup in data.get("docdata", {}).get("b2b", []):
        ctin = sup["ctin"].strip().upper()
        for inv in sup.get("inv", []):
            out.append(
                TwoBInvoice(
                    return_period=period,
                    supplier_gstin=ctin,
                    supplier_trade_name=sup.get("trdnm", ""),
                    supplier_period=inv.get("supprd") or sup.get("supprd", period),
                    invoice_no=inv["inum"].strip(),
                    invoice_date=parse_date(inv["dt"]),
                    place_of_supply=str(inv.get("pos", "")).zfill(2),
                    invoice_value=to_paise(inv["val"]),
                    taxable=to_paise(inv.get("txval", Decimal(0))),
                    igst=to_paise(inv.get("igst", Decimal(0))),
                    cgst=to_paise(inv.get("cgst", Decimal(0))),
                    sgst=to_paise(inv.get("sgst", Decimal(0))),
                    cess=to_paise(inv.get("cess", Decimal(0))),
                    reverse_charge=inv.get("rev", "N") == "Y",
                    itc_available=inv.get("itcavl", "Y") == "Y",
                )
            )
    return data["gstin"], period, out
