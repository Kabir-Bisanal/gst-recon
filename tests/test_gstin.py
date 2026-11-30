import random

import pytest

from gstrecon import gstin as G


def test_build_produces_valid_gstin():
    g = G.build("27", "AABCU9603R", "1")
    assert len(g) == 15
    assert G.is_valid(g)
    assert G.state_code(g) == "27"
    assert G.pan(g) == "AABCU9603R"


def test_random_gstins_are_valid():
    rng = random.Random(1)
    for state in ("27", "29", "07", "33"):
        for _ in range(50):
            assert G.is_valid(G.random_gstin(rng, state))


def test_single_character_change_breaks_checksum():
    g = G.build("29", "AAACF1234K", "1")
    tampered = g[:7] + ("9" if g[7] != "9" else "8") + g[8:]
    check = G.validate(tampered)
    assert not check.valid
    assert "checksum" in check.reason


@pytest.mark.parametrize("bad, reason", [
    ("27AABCU9603R1Z", "length"),
    ("27AABCU9603R1XM", "pattern"),
    ("28AABCU9603R1ZM", "state code"),
    ("27AABQU9603R1ZM", "holder type"),
])
def test_validate_reasons(bad, reason):
    check = G.validate(bad)
    assert not check.valid
    assert reason in check.reason


def test_lowercase_and_spaces_are_tolerated():
    g = G.build("27", "AABCU9603R", "1")
    assert G.is_valid(f"  {g.lower()} ")
