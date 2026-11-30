"""Record types shared by the parsers, the generator and (later) the matcher.

All money fields are ``int`` paise. Dates are ``datetime.date``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal


@dataclass(frozen=True)
class BookEntry:
    """One row of the buyer's purchase register."""

    entry_id: str
    supplier_gstin: str
    supplier_name: str
    invoice_no: str
    invoice_date: date
    place_of_supply: str
    rate: Decimal
    taxable: int
    igst: int
    cgst: int
    sgst: int
    cess: int
    invoice_value: int
    reverse_charge: bool = False

    @property
    def total_tax(self) -> int:
        return self.igst + self.cgst + self.sgst + self.cess


@dataclass(frozen=True)
class TwoBInvoice:
    """One B2B invoice as it appears in the buyer's GSTR-2B for a return period."""

    return_period: str  # MMYYYY of the GSTR-2B it appears in
    supplier_gstin: str  # "ctin"
    supplier_trade_name: str
    supplier_period: str  # MMYYYY of the supplier's GSTR-1 that reported it
    invoice_no: str
    invoice_date: date
    place_of_supply: str
    invoice_value: int
    taxable: int
    igst: int
    cgst: int
    sgst: int
    cess: int
    reverse_charge: bool
    itc_available: bool

    @property
    def ref(self) -> str:
        """Stable key used by ground truth and match results."""
        return f"{self.return_period}|{self.supplier_gstin}|{self.invoice_no}"

    @property
    def total_tax(self) -> int:
        return self.igst + self.cgst + self.sgst + self.cess
