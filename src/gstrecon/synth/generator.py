"""Generate a buyer's purchase register and monthly GSTR-2B files with known errors.

How it works
------------
1. Create suppliers. Each gets a GSTIN, a state, an invoice-numbering style and a
   *personality* that drives how it files (reliable, late, sloppy, never files,
   files under a second GSTIN, reports the wrong tax head).
2. Create the *true* invoices for every month.
3. Derive two views of each true invoice:
   - the **books** view (what the buyer's accountant typed), which may reformat the
     invoice number, mistype the date, skip the invoice or enter it twice;
   - the **GSTR-2B** view (what the supplier reported), which may be late, missing,
     rounded, wrong in amount, date or tax head, or under another GSTIN.
4. Record every injected difference as a label in ``ground_truth.csv``, so a
   matcher's output can be scored exactly.

Everything is driven by one seeded ``random.Random``, so the same config always
produces byte-identical files.
"""

from __future__ import annotations

import csv
import json
import math
import random
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from enum import Enum
from pathlib import Path

from .. import gstin as G
from ..io import write_gstr2b, write_purchase_register
from ..money import percent_of, to_paise
from ..records import BookEntry, TwoBInvoice


class Label(str, Enum):
    EXACT = "EXACT"                          # both sides identical
    FORMAT_DIFF = "FORMAT_DIFF"              # invoice number formatted differently in books
    BOOKS_DATE_TYPO = "BOOKS_DATE_TYPO"      # accountant mistyped the date
    DATE_MISMATCH = "DATE_MISMATCH"          # supplier reported a different date
    ROUNDING = "ROUNDING"                    # supplier rounded invoice value to the rupee
    AMOUNT_MISMATCH = "AMOUNT_MISMATCH"      # supplier reported a different taxable value
    TAX_HEAD_MISMATCH = "TAX_HEAD_MISMATCH"  # IGST vs CGST+SGST swapped
    GSTIN_MISMATCH = "GSTIN_MISMATCH"        # supplier filed under another GSTIN, same PAN
    LATE_FILED = "LATE_FILED"                # appears in a later month's GSTR-2B
    MISSING_IN_2B = "MISSING_IN_2B"          # never reported within the horizon
    MISSING_IN_BOOKS = "MISSING_IN_BOOKS"    # in GSTR-2B, not in the purchase register
    DUPLICATE_IN_BOOKS = "DUPLICATE_IN_BOOKS"  # entered twice in the register
    UNEXPECTED_IN_2B = "UNEXPECTED_IN_2B"    # unknown supplier reported a sale to this buyer


class Personality(str, Enum):
    RELIABLE = "reliable"
    LATE = "late"
    SLOPPY = "sloppy"
    NON_FILER = "non_filer"
    WRONG_GSTIN = "wrong_gstin"
    WRONG_TAX_HEAD = "wrong_tax_head"


@dataclass
class SynthConfig:
    seed: int = 42
    buyer_state: str = "27"            # Maharashtra
    start_year: int = 2025
    start_month: int = 4               # April = start of FY 2025-26
    months: int = 12
    n_suppliers: int = 150
    interstate_share: float = 0.45
    # Rates after the September 2025 GST rate rationalisation (5 / 18 / 40).
    rates: tuple[int, ...] = (5, 18, 40)
    rate_weights: tuple[float, ...] = (0.30, 0.65, 0.05)
    personality_weights: dict[str, float] = field(default_factory=lambda: {
        Personality.RELIABLE.value: 0.60,
        Personality.LATE.value: 0.12,
        Personality.SLOPPY.value: 0.13,
        Personality.NON_FILER.value: 0.05,
        Personality.WRONG_GSTIN.value: 0.05,
        Personality.WRONG_TAX_HEAD.value: 0.05,
    })
    # Per-invoice probabilities. Supplier-side rates are multiplied for SLOPPY suppliers.
    p_books_format: float = 0.15
    p_books_date_typo: float = 0.02
    p_books_missing: float = 0.02
    p_books_duplicate: float = 0.01
    p_2b_rounding: float = 0.06
    p_2b_amount: float = 0.015
    p_2b_date: float = 0.02
    p_2b_wrong_recipient: float = 0.01
    p_late_invoice: float = 0.6        # share of a LATE supplier's invoices filed late
    sloppy_multiplier: float = 4.0
    unexpected_share: float = 0.01     # extra 2B invoices from unknown suppliers

    @classmethod
    def hard(cls, **overrides) -> "SynthConfig":
        """Several times the default error rates, for stress-testing a matcher."""
        preset = dict(
            p_books_format=0.5, p_books_date_typo=0.10, p_books_missing=0.05,
            p_books_duplicate=0.03, p_2b_rounding=0.2, p_2b_amount=0.08, p_2b_date=0.10,
            p_2b_wrong_recipient=0.03, sloppy_multiplier=5.0, unexpected_share=0.03,
        )
        return cls(**{**preset, **overrides})

    def period(self, offset: int) -> tuple[int, int]:
        m0 = self.start_month - 1 + offset
        return self.start_year + m0 // 12, m0 % 12 + 1


@dataclass
class Supplier:
    gstin: str
    name: str
    trade_name: str       # how the name shows in GSTR-2B
    state: str
    personality: Personality
    style: str
    monthly_rate: float
    alt_gstin: str | None = None
    next_seq: int = 1


@dataclass
class TrueInvoice:
    invoice_id: str
    supplier: Supplier
    invoice_no: str
    invoice_date: date
    place_of_supply: str
    rate: int
    taxable: int
    igst: int
    cgst: int
    sgst: int
    cess: int

    @property
    def value(self) -> int:
        return self.taxable + self.igst + self.cgst + self.sgst + self.cess


@dataclass
class TruthRow:
    invoice_id: str
    supplier_gstin: str
    invoice_no: str
    invoice_date: date
    books_entry_ids: list[str]
    gstr2b_ref: str
    gstr2b_period: str
    labels: set[Label]


@dataclass
class SynthResult:
    buyer_gstin: str
    books: list[BookEntry]
    gstr2b: dict[str, list[TwoBInvoice]]   # return period (MMYYYY) -> invoices
    truth: list[TruthRow]
    suppliers: list[Supplier]


# --------------------------------------------------------------------------- helpers

_NAME_A = ["Shree", "Sai", "Om", "Balaji", "Krishna", "Lakshmi", "Navkar", "Global",
           "National", "Apex", "Sunrise", "Vardhman", "Jai Ambe", "Bharat", "Royal",
           "Prime", "Siddhi", "Ganesh", "Kaveri", "Everest", "Trimurti", "Unity"]
_NAME_B = ["Traders", "Enterprises", "Industries", "Steel", "Packaging", "Logistics",
           "Chemicals", "Electricals", "Textiles", "Plastics", "Hardware", "Agencies",
           "Polymers", "Tech Solutions", "Paper Mills", "Fasteners", "Auto Parts"]
_STYLES = ["INV/{seq:04d}/{fy}", "{pfx}-{seq}", "{seq:06d}", "{fyl}/{seq}", "GST{seq:05d}",
           "{pfx}/{fy}/{seq:03d}"]


def _poisson(rng: random.Random, lam: float) -> int:
    limit, k, p = math.exp(-lam), 0, 1.0
    while True:
        p *= rng.random()
        if p <= limit:
            return k
        k += 1


def _fy(d: date) -> tuple[str, str]:
    start = d.year if d.month >= 4 else d.year - 1
    return f"{start % 100:02d}-{(start + 1) % 100:02d}", f"{start}-{(start + 1) % 100:02d}"


def _period_str(year: int, month: int) -> str:
    return f"{month:02d}{year}"


def _period_offset(cfg: SynthConfig, d: date) -> int:
    return (d.year - cfg.start_year) * 12 + d.month - cfg.start_month


def _weighted(rng: random.Random, weights: dict[str, float]) -> str:
    keys = list(weights)
    return rng.choices(keys, weights=[weights[k] for k in keys])[0]


def _taxes(taxable: int, rate: int, interstate: bool) -> tuple[int, int, int]:
    """(igst, cgst, sgst) in paise."""
    if interstate:
        return percent_of(taxable, rate), 0, 0
    half = Decimal(rate) / 2
    return 0, percent_of(taxable, half), percent_of(taxable, half)


def books_variant(invoice_no: str, rng: random.Random) -> str:
    """A different-looking spelling of the same invoice number, as an accountant might type it."""
    import re

    transforms = [
        lambda s: re.sub(r"[/-]?\d{2}-\d{2}$|^\d{4}-\d{2}[/-]?|[/-]\d{2}-\d{2}(?=[/-])", "", s),  # drop FY
        lambda s: re.sub(r"\b0+(\d)", r"\1", s),                                               # drop leading zeros
        lambda s: s.replace("/", "-") if "/" in s else s.replace("-", "/"),                    # swap separators
        lambda s: re.sub(r"^[A-Za-z]+[/-]?", "", s),                                           # drop prefix
        lambda s: re.sub(r"[/-]", "", s),                                                      # squash separators
        lambda s: s.lower(),
        lambda s: re.sub(r"[/-]", " ", s) if re.search(r"[/-]", s) else f"NO.{s}",            # spaces / "No." prefix
    ]
    for _ in range(8):
        candidate = rng.choice(transforms)(invoice_no)
        if candidate and candidate != invoice_no and candidate.strip():
            return candidate[:16]
    return invoice_no


# --------------------------------------------------------------------------- main


def generate(cfg: SynthConfig | None = None) -> SynthResult:
    cfg = cfg or SynthConfig()
    rng = random.Random(cfg.seed)
    buyer_gstin = G.random_gstin(rng, cfg.buyer_state, "C")
    other_states = [s for s in G.STATE_CODES if s not in (cfg.buyer_state, "97", "99")]

    # 1. suppliers -----------------------------------------------------------------
    suppliers: list[Supplier] = []
    used_names: set[str] = set()
    for _ in range(cfg.n_suppliers):
        holder = rng.choice("CCFP")
        while True:
            base = f"{rng.choice(_NAME_A)} {rng.choice(_NAME_B)}"
            if base not in used_names:
                used_names.add(base)
                break
            if len(used_names) >= len(_NAME_A) * len(_NAME_B):
                base = f"{base} {len(used_names)}"
                used_names.add(base)
                break
        name = {"C": f"{base} Pvt Ltd", "F": f"{base} & Co", "P": base}[holder]
        trade = name.upper().replace("PVT LTD", "PRIVATE LIMITED")
        state = rng.choice(other_states) if rng.random() < cfg.interstate_share else cfg.buyer_state
        personality = Personality(_weighted(rng, cfg.personality_weights))
        gstin = G.random_gstin(rng, state, holder)
        alt = G.build(state, G.pan(gstin), "2") if personality is Personality.WRONG_GSTIN else None
        suppliers.append(Supplier(
            gstin=gstin, name=name, trade_name=trade, state=state, personality=personality,
            style=rng.choice(_STYLES),
            monthly_rate=rng.choices([0.3, 0.6, 1.0, 2.0, 4.0], weights=[3, 3, 3, 2, 1])[0],
            alt_gstin=alt,
        ))

    def make_invoice_no(s: Supplier, d: date) -> str:
        fy, fyl = _fy(d)
        pfx = "".join(w[0] for w in s.name.split()[:2]).upper()
        no = s.style.format(seq=s.next_seq, fy=fy, fyl=fyl, pfx=pfx)
        s.next_seq += 1
        return no[:16]

    def make_true_invoice(inv_id: str, s: Supplier, d: date) -> TrueInvoice:
        rate = rng.choices(cfg.rates, weights=cfg.rate_weights)[0]
        taxable_rupees = min(5_000_000, max(500, int(rng.lognormvariate(math.log(25_000), 1.1))))
        if rng.random() < 0.4:
            taxable_rupees = round(taxable_rupees, -2) or 100
        taxable = to_paise(taxable_rupees) + (rng.randrange(100) if rng.random() < 0.3 else 0)
        interstate = s.state != cfg.buyer_state
        igst, cgst, sgst = _taxes(taxable, rate, interstate)
        return TrueInvoice(inv_id, s, make_invoice_no(s, d), d, cfg.buyer_state,
                           rate, taxable, igst, cgst, sgst, 0)

    # 2. true invoices ---------------------------------------------------------------
    true_invoices: list[TrueInvoice] = []
    for m in range(cfg.months):
        y, mo = cfg.period(m)
        first = date(y, mo, 1)
        days = ((date(y + (mo == 12), mo % 12 + 1, 1)) - first).days
        for s in suppliers:
            for _ in range(_poisson(rng, s.monthly_rate)):
                d = first + timedelta(days=rng.randrange(days))
                true_invoices.append(make_true_invoice(f"T{len(true_invoices) + 1:06d}", s, d))
    true_invoices.sort(key=lambda t: (t.invoice_date, t.invoice_id))

    # 3. derive books and GSTR-2B views ----------------------------------------------
    books: list[BookEntry] = []
    gstr2b: dict[str, list[TwoBInvoice]] = {
        _period_str(*cfg.period(m)): [] for m in range(cfg.months)
    }
    truth: list[TruthRow] = []

    def next_entry_id() -> str:
        return f"PR{len(books) + 1:06d}"

    for t in true_invoices:
        s = t.supplier
        labels: set[Label] = set()
        k = cfg.sloppy_multiplier if s.personality is Personality.SLOPPY else 1.0

        # ---- books side
        entry_ids: list[str] = []
        if rng.random() >= cfg.p_books_missing:
            b_no = t.invoice_no
            if rng.random() < cfg.p_books_format:
                b_no = books_variant(t.invoice_no, rng)
                if b_no != t.invoice_no:
                    labels.add(Label.FORMAT_DIFF)
            b_date = t.invoice_date
            if rng.random() < cfg.p_books_date_typo:
                b_date = _typo_date(rng, t.invoice_date)
                if b_date != t.invoice_date:
                    labels.add(Label.BOOKS_DATE_TYPO)
            entry = BookEntry(
                entry_id=next_entry_id(), supplier_gstin=s.gstin, supplier_name=s.name,
                invoice_no=b_no, invoice_date=b_date, place_of_supply=t.place_of_supply,
                rate=Decimal(t.rate), taxable=t.taxable, igst=t.igst, cgst=t.cgst,
                sgst=t.sgst, cess=t.cess, invoice_value=t.value,
            )
            books.append(entry)
            entry_ids.append(entry.entry_id)
            if rng.random() < cfg.p_books_duplicate:
                dup = BookEntry(**{**asdict(entry), "entry_id": next_entry_id()})
                books.append(dup)
                entry_ids.append(dup.entry_id)
                labels.add(Label.DUPLICATE_IN_BOOKS)

        # ---- supplier / GSTR-2B side
        ref, ref_period = "", ""
        reported = s.personality is not Personality.NON_FILER
        if reported and rng.random() < cfg.p_2b_wrong_recipient * k:
            reported = False  # supplier keyed in someone else's GSTIN
        offset = _period_offset(cfg, t.invoice_date)
        if reported and s.personality is Personality.LATE and rng.random() < cfg.p_late_invoice:
            offset += rng.choice([1, 1, 2, 3])
            labels.add(Label.LATE_FILED)
        if reported and offset >= cfg.months:
            reported = False
            labels.discard(Label.LATE_FILED)

        if reported:
            taxable, igst, cgst, sgst = t.taxable, t.igst, t.cgst, t.sgst
            interstate = s.state != cfg.buyer_state
            if rng.random() < cfg.p_2b_amount * k:
                taxable = _wrong_amount(rng, taxable)
                igst, cgst, sgst = _taxes(taxable, t.rate, interstate)
                labels.add(Label.AMOUNT_MISMATCH)
            if s.personality is Personality.WRONG_TAX_HEAD and rng.random() < 0.7:
                igst, cgst, sgst = _taxes(taxable, t.rate, not interstate)
                labels.add(Label.TAX_HEAD_MISMATCH)
            value = taxable + igst + cgst + sgst
            if rng.random() < cfg.p_2b_rounding * k:
                rounded = (value + 50) // 100 * 100
                if rounded != value:
                    value = rounded
                    labels.add(Label.ROUNDING)
            inv_date = t.invoice_date
            if rng.random() < cfg.p_2b_date * k:
                inv_date = t.invoice_date + timedelta(days=rng.choice([-5, -2, -1, 1, 2, 3, 7, 10]))
                labels.add(Label.DATE_MISMATCH)
            ctin = s.gstin
            if s.alt_gstin and rng.random() < 0.7:
                ctin = s.alt_gstin
                labels.add(Label.GSTIN_MISMATCH)

            period = _period_str(*cfg.period(offset))
            two_b = TwoBInvoice(
                return_period=period, supplier_gstin=ctin, supplier_trade_name=s.trade_name,
                supplier_period=period, invoice_no=t.invoice_no, invoice_date=inv_date,
                place_of_supply=t.place_of_supply, invoice_value=value, taxable=taxable,
                igst=igst, cgst=cgst, sgst=sgst, cess=0, reverse_charge=False,
                itc_available=True,
            )
            gstr2b[period].append(two_b)
            ref, ref_period = two_b.ref, period
        elif entry_ids:
            # Only one side exists, so books-side formatting differences can't be observed.
            labels = {Label.MISSING_IN_2B} | (labels & {Label.DUPLICATE_IN_BOOKS})

        if not entry_ids:
            if not ref:
                continue  # neither side saw it: nothing to reconcile
            # Supplier-side differences can't be observed without a books entry.
            labels = {Label.MISSING_IN_BOOKS}

        truth.append(TruthRow(
            invoice_id=t.invoice_id, supplier_gstin=s.gstin, invoice_no=t.invoice_no,
            invoice_date=t.invoice_date, books_entry_ids=entry_ids, gstr2b_ref=ref,
            gstr2b_period=ref_period, labels=labels or {Label.EXACT},
        ))

    # 4. invoices from unknown suppliers that show up only in GSTR-2B -------------------
    n_unexpected = round(len(true_invoices) * cfg.unexpected_share)
    strangers = [
        Supplier(gstin=G.random_gstin(rng, rng.choice(other_states)), name=f"Unknown Vendor {i + 1}",
                 trade_name=f"UNKNOWN VENDOR {i + 1}", state="", personality=Personality.RELIABLE,
                 style=rng.choice(_STYLES), monthly_rate=0)
        for i in range(max(1, n_unexpected // 3))
    ]
    for s in strangers:
        s.state = s.gstin[:2]
    for i in range(n_unexpected):
        s = rng.choice(strangers)
        m = rng.randrange(cfg.months)
        y, mo = cfg.period(m)
        t = make_true_invoice(f"U{i + 1:06d}", s, date(y, mo, rng.randint(1, 28)))
        period = _period_str(y, mo)
        two_b = TwoBInvoice(
            return_period=period, supplier_gstin=s.gstin, supplier_trade_name=s.trade_name,
            supplier_period=period, invoice_no=t.invoice_no, invoice_date=t.invoice_date,
            place_of_supply=t.place_of_supply, invoice_value=t.value, taxable=t.taxable,
            igst=t.igst, cgst=t.cgst, sgst=t.sgst, cess=0, reverse_charge=False,
            itc_available=True,
        )
        gstr2b[period].append(two_b)
        truth.append(TruthRow(t.invoice_id, s.gstin, t.invoice_no, t.invoice_date, [],
                              two_b.ref, period, {Label.UNEXPECTED_IN_2B}))

    return SynthResult(buyer_gstin, books, gstr2b, truth, suppliers)


def _typo_date(rng: random.Random, d: date) -> date:
    if d.day <= 12 and d.day != d.month and rng.random() < 0.5:
        return date(d.year, d.day, d.month)  # dd/mm swapped
    return d + timedelta(days=rng.choice([-1, 1, 10, -10]))


def _wrong_amount(rng: random.Random, taxable: int) -> int:
    if rng.random() < 0.3:
        digits = list(str(taxable // 100))
        if len(digits) >= 2:
            i = rng.randrange(len(digits) - 1)
            digits[i], digits[i + 1] = digits[i + 1], digits[i]
            swapped = int("".join(digits)) * 100 + taxable % 100
            if swapped != taxable and swapped > 0:
                return swapped
    factor = Decimal(rng.choice([50, 80, 90, 95, 105, 110, 125, 150])) / 100
    return int(Decimal(taxable) * factor)


# --------------------------------------------------------------------------- output


def write_dataset(result: SynthResult, cfg: SynthConfig, out_dir: Path) -> dict:
    """Write register CSV, one GSTR-2B JSON per month, ground truth and a manifest."""
    out_dir.mkdir(parents=True, exist_ok=True)
    write_purchase_register(out_dir / "purchase_register.csv", result.books)

    for period, invoices in result.gstr2b.items():
        month, year = int(period[:2]), int(period[2:])
        gen = date(year + (month == 12), month % 12 + 1, 14)
        write_gstr2b(out_dir / "gstr2b" / f"GSTR2B_{result.buyer_gstin}_{period}.json",
                     result.buyer_gstin, period, invoices, gen)

    with (out_dir / "ground_truth.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["invoice_id", "supplier_gstin", "invoice_no", "invoice_date",
                    "books_entry_ids", "gstr2b_ref", "gstr2b_period", "labels"])
        for r in result.truth:
            w.writerow([r.invoice_id, r.supplier_gstin, r.invoice_no,
                        r.invoice_date.strftime("%d-%m-%Y"), ";".join(r.books_entry_ids),
                        r.gstr2b_ref, r.gstr2b_period,
                        ";".join(sorted(label.value for label in r.labels))])

    with (out_dir / "suppliers.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["gstin", "name", "state", "personality", "alt_gstin"])
        for s in result.suppliers:
            w.writerow([s.gstin, s.name, s.state, s.personality.value, s.alt_gstin or ""])

    counts: dict[str, int] = {}
    for r in result.truth:
        for label in r.labels:
            counts[label.value] = counts.get(label.value, 0) + 1
    manifest = {
        "buyer_gstin": result.buyer_gstin,
        "config": {k: (list(v) if isinstance(v, tuple) else v) for k, v in asdict(cfg).items()},
        "counts": {
            "book_entries": len(result.books),
            "gstr2b_invoices": sum(len(v) for v in result.gstr2b.values()),
            "truth_rows": len(result.truth),
            "labels": dict(sorted(counts.items())),
        },
        "note": "Synthetic data. GSTR-2B layout is modelled on the portal download, not an official schema.",
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest
