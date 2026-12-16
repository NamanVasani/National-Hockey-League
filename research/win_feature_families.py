"""Moved to the project root as `nhl_context_features.py` (2026-12-16), because the live winner model now uses it.

This name stays so the earlier research scripts and their tests keep working unchanged.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nhl_context_features import *  # noqa: E402,F401,F403
from nhl_context_features import _games_in_prior_days, _prior  # noqa: E402,F401
