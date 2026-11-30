"""Synthetic purchase registers and GSTR-2B files with labelled, injected errors."""

from .generator import Label, SynthConfig, SynthResult, generate

__all__ = ["Label", "SynthConfig", "SynthResult", "generate"]
