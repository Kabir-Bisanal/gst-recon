import itertools
import random
from datetime import date

import pytest

from gstrecon.match.assign import assign
from gstrecon.match.normalize import levenshtein, normalize, similarity

D = date(2025, 11, 4)  # FY 2025-26


@pytest.mark.parametrize("spelling", [
    "INV/0042/25-26", "inv-42", "INV-0042-25-26", "INV004225-26", "INV00422526",
    "No.INV/42", "INV 0042 25 26", "INV/0042/2025-26",
])
def test_spellings_of_one_invoice_share_a_key(spelling):
    assert normalize(spelling, D).key == "INV42"


def test_prefix_dropped_still_shares_core():
    assert normalize("0042/25-26", D).core == normalize("INV/0042/25-26", D).core == "42"


def test_fy_marker_is_not_stripped_when_it_is_the_whole_number():
    assert normalize("2526", D).key == "2526"


def test_fy_depends_on_date():
    # In FY 2024-25 the "25-26" marker is just part of the number.
    assert normalize("INV/42/25-26", date(2024, 11, 4)).key == "INV422526"


def test_different_invoices_stay_different():
    assert normalize("INV/0042/25-26", D).key != normalize("INV/0043/25-26", D).key


def test_levenshtein_and_similarity():
    assert levenshtein("kitten", "sitting") == 3
    assert similarity("abc", "abc") == 1.0
    assert similarity("", "") == 1.0
    assert similarity("abcd", "abce") == 0.75


def _brute(cost):
    n, m = len(cost), len(cost[0])
    k = min(n, m)
    return min(
        sum(cost[r][p[i]] for i, r in enumerate(rows))
        for rows in itertools.combinations(range(n), k)
        for p in itertools.permutations(range(m), k)
    )


def test_assignment_is_optimal_on_random_matrices():
    rng = random.Random(0)
    for _ in range(500):
        n, m = rng.randint(1, 5), rng.randint(1, 5)
        cost = [[rng.choice([1e6, round(rng.random(), 2)]) for _ in range(m)] for _ in range(n)]
        pairs = assign(cost)
        assert len(pairs) == min(n, m)
        assert len({r for r, _ in pairs}) == len({c for _, c in pairs}) == len(pairs)
        assert sum(cost[r][c] for r, c in pairs) == pytest.approx(_brute(cost))


def test_assignment_empty():
    assert assign([]) == []
    assert assign([[]]) == []
