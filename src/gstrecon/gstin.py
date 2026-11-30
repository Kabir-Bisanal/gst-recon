"""GSTIN parsing, validation and generation.

A GSTIN has 15 characters:

    27  AABCU9603R  1  Z  M
    │   │           │  │  └─ check character (mod-36 checksum over the first 14)
    │   │           │  └──── always "Z" today
    │   │           └─────── entity number for this PAN in this state (1-9, then A-Z)
    │   └─────────────────── PAN of the business
    └─────────────────────── state code
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass

CHARSET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"

# GST state / UT codes (numeric part of the GSTIN).
STATE_CODES: dict[str, str] = {
    "01": "Jammu and Kashmir", "02": "Himachal Pradesh", "03": "Punjab",
    "04": "Chandigarh", "05": "Uttarakhand", "06": "Haryana", "07": "Delhi",
    "08": "Rajasthan", "09": "Uttar Pradesh", "10": "Bihar", "11": "Sikkim",
    "12": "Arunachal Pradesh", "13": "Nagaland", "14": "Manipur", "15": "Mizoram",
    "16": "Tripura", "17": "Meghalaya", "18": "Assam", "19": "West Bengal",
    "20": "Jharkhand", "21": "Odisha", "22": "Chhattisgarh", "23": "Madhya Pradesh",
    "24": "Gujarat", "26": "Dadra and Nagar Haveli and Daman and Diu",
    "27": "Maharashtra", "29": "Karnataka", "30": "Goa", "31": "Lakshadweep",
    "32": "Kerala", "33": "Tamil Nadu", "34": "Puducherry",
    "35": "Andaman and Nicobar Islands", "36": "Telangana", "37": "Andhra Pradesh",
    "38": "Ladakh", "97": "Other Territory", "99": "Centre Jurisdiction",
}

# 4th character of a PAN: the holder type.
PAN_HOLDER_TYPES = "ABCFGHLJPT"

_GSTIN_RE = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")


def checksum_char(first14: str) -> str:
    """Compute the GSTIN check character for the first 14 characters."""
    if len(first14) != 14:
        raise ValueError("need exactly 14 characters")
    total = 0
    for i, ch in enumerate(first14.upper()):
        value = CHARSET.index(ch)
        product = value * (2 if i % 2 else 1)
        total += product // 36 + product % 36
    return CHARSET[(36 - total % 36) % 36]


@dataclass(frozen=True)
class GstinCheck:
    valid: bool
    reason: str = ""


def validate(gstin: str) -> GstinCheck:
    """Check format, state code and checksum. Returns a reason when invalid."""
    g = (gstin or "").strip().upper()
    if len(g) != 15:
        return GstinCheck(False, f"length {len(g)}, expected 15")
    if not _GSTIN_RE.match(g):
        return GstinCheck(False, "does not match GSTIN pattern")
    if g[:2] not in STATE_CODES:
        return GstinCheck(False, f"unknown state code {g[:2]}")
    if g[5] not in PAN_HOLDER_TYPES:
        return GstinCheck(False, f"unknown PAN holder type {g[5]!r}")
    expected = checksum_char(g[:14])
    if g[14] != expected:
        return GstinCheck(False, f"checksum {g[14]!r}, expected {expected!r}")
    return GstinCheck(True)


def is_valid(gstin: str) -> bool:
    return validate(gstin).valid


def state_code(gstin: str) -> str:
    return gstin[:2]


def pan(gstin: str) -> str:
    return gstin[2:12]


def build(state: str, pan_: str, entity: str = "1") -> str:
    """Assemble a valid GSTIN from its parts."""
    first14 = f"{state}{pan_}{entity}Z"
    return first14 + checksum_char(first14)


def random_pan(rng: random.Random, holder_type: str | None = None) -> str:
    letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    holder = holder_type or rng.choice("CFP")  # company, firm, individual
    return (
        "".join(rng.choice(letters) for _ in range(3))
        + holder
        + rng.choice(letters)
        + f"{rng.randrange(10_000):04d}"
        + rng.choice(letters)
    )


def random_gstin(rng: random.Random, state: str, holder_type: str | None = None) -> str:
    return build(state, random_pan(rng, holder_type), "1")
