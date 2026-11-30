"""Money helpers.

Every amount inside the system is an ``int`` number of paise. Floats never touch
money: input strings are parsed with ``Decimal`` and rounded half-up (the usual
convention on Indian tax invoices), and rupee strings are produced only at the
edges (CSV/JSON output, display).
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

Paise = int

_HUNDRED = Decimal(100)


def to_paise(value: str | int | Decimal) -> Paise:
    """Convert a rupee amount (``"1,18,000.50"``, ``"118000.5"``, ``Decimal``) to paise.

    Rounds half-up to the nearest paisa. ``int`` input is treated as whole rupees.
    Floats are rejected on purpose.
    """
    if isinstance(value, bool) or isinstance(value, float):
        raise TypeError("money must not be passed as float or bool; use str or Decimal")
    if isinstance(value, int):
        return value * 100
    if isinstance(value, str):
        cleaned = value.strip().replace(",", "").replace("₹", "")
        if not cleaned:
            raise ValueError("empty amount")
        try:
            value = Decimal(cleaned)
        except InvalidOperation as exc:
            raise ValueError(f"not a valid amount: {value!r}") from exc
    if not value.is_finite():
        raise ValueError(f"not a finite amount: {value!r}")
    return int((value * _HUNDRED).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def to_rupees_str(paise: Paise) -> str:
    """Format paise as a plain rupee string with two decimals, e.g. ``11800050 -> "118000.50"``."""
    sign = "-" if paise < 0 else ""
    whole, frac = divmod(abs(paise), 100)
    return f"{sign}{whole}.{frac:02d}"


def to_rupees_decimal(paise: Paise) -> Decimal:
    return Decimal(paise) / _HUNDRED


def format_inr(paise: Paise) -> str:
    """Indian digit grouping for display: ``11800050 -> "₹1,18,000.50"``."""
    sign = "-" if paise < 0 else ""
    whole, frac = divmod(abs(paise), 100)
    digits = str(whole)
    if len(digits) > 3:
        head, tail = digits[:-3], digits[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        digits = ",".join(groups + [tail])
    return f"{sign}₹{digits}.{frac:02d}"


def percent_of(base: Paise, rate_percent: Decimal | int | str) -> Paise:
    """Tax on ``base`` at ``rate_percent``, rounded half-up to the paisa."""
    rate = Decimal(str(rate_percent))
    return int((Decimal(base) * rate / _HUNDRED).quantize(Decimal(1), rounding=ROUND_HALF_UP))
