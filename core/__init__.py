"""Core engine package for poker-advisor (Exploitative TAG No-Limit Hold'em)."""

from .equity import EquityResult, calculate_equity, calculate_equity_detailed, canonicalize_starting_hand
from .advisor import AdviceResult, PokerAdvisor, advise, calculate_pot_odds

__all__ = [
    "AdviceResult",
    "EquityResult",
    "PokerAdvisor",
    "advise",
    "calculate_equity",
    "calculate_equity_detailed",
    "calculate_pot_odds",
    "canonicalize_starting_hand",
]
