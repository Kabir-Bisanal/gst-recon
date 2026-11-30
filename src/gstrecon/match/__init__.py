"""Matching engine: normalise, score, assign one-to-one, classify differences."""

from .engine import Diff, Match, MatchConfig, Score, Status, reconcile

__all__ = ["Diff", "Match", "MatchConfig", "Score", "Status", "reconcile"]
