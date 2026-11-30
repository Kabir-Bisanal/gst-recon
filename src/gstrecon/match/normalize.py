"""Invoice-number normalisation and string similarity.

The same invoice is often spelled differently by the supplier (in GSTR-1, hence
GSTR-2B) and by the buyer's accountant (in the purchase register)::

    INV/0042/25-26   inv-42   0042/25-26   INV004225-26   No.INV/42

``normalize`` reduces each spelling to a *key* (letters + numbers with leading
zeros dropped and the financial-year marker removed) and a *core* (just the
numbers). Both sides go through the same function, so the transformation only
has to be consistent, not perfect.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from functools import lru_cache

_PREFIX = re.compile(r"^(NO\.|NO\s|#)\s*")
_TOKENS = re.compile(r"[A-Z]+|\d+")


@dataclass(frozen=True)
class NormInvoice:
    key: str
    core: str


def _fy_patterns(d: date) -> list[re.Pattern[str]]:
    start = d.year if d.month >= 4 else d.year - 1
    a, b = start % 100, (start + 1) % 100
    sep = r"[-/ ]?"
    return [
        re.compile(rf"{start}{sep}{start + 1}"),   # 2025-2026
        re.compile(rf"{start}{sep}{b:02d}"),       # 2025-26
        re.compile(rf"{a:02d}{sep}{b:02d}"),       # 25-26, 2526
    ]


@lru_cache(maxsize=65536)
def normalize(invoice_no: str, invoice_date: date | None = None) -> NormInvoice:
    s = _PREFIX.sub("", invoice_no.strip().upper())
    if invoice_date is not None:
        for pat in _fy_patterns(invoice_date):
            if not pat.search(s):
                continue
            stripped = pat.sub(" ", s, count=1)
            if re.search(r"[A-Z0-9]", stripped):  # never strip the whole number away
                s = stripped
            break
    tokens = [str(int(t)) if t.isdigit() else t for t in _TOKENS.findall(s)]
    return NormInvoice(
        key="".join(tokens),
        core="".join(t for t in tokens if t.isdigit()),
    )


def levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def similarity(a: str, b: str) -> float:
    """1.0 for identical strings, 0.0 for completely different ones."""
    if not a and not b:
        return 1.0
    return 1.0 - levenshtein(a, b) / max(len(a), len(b))
