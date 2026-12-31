"""Exploitative Tight-Aggressive (TAG) decision advisor for No-Limit Texas Hold'em."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
from pathlib import Path
import time
from typing import Any, Iterable, Sequence

from .auditor import audit_verdict, explain_exact_outs
from .bayesian_exploit import compute_three_layer_decision
from .equity import (
    RANKS,
    RANK_TO_IDX,
    calculate_equity_detailed,
    canonicalize_starting_hand,
    get_evaluator,
    normalize_card,
    parse_cards,
)
from .subgame_solver import (
    analyze_board_texture,
    build_next_street_plan,
    compute_remaining_stack_bb,
    solve_river_realtime_subgame,
    solve_turn_depth_limited,
)

VALID_POSITIONS = ("UTG", "MP", "CO", "BTN", "SB", "BB")
VALID_ACTIONS = ("FOLD", "CHECK", "CALL", "RAISE")
RANGES_PATH = Path(__file__).resolve().parent / "preflop_ranges.json"

# TAG exploitative response ranges when Hero opened and faces a 3-Bet
_FOUR_BET_STANDARD_EARLY = frozenset({"AA", "KK", "QQ", "AKs", "AKo"})
_FOUR_BET_STANDARD_LATE = frozenset({"AA", "KK", "QQ", "JJ", "AKs", "AKo", "A5s"})
_FOUR_BET_RECREATIONAL = frozenset({"AA", "KK", "QQ", "AKs", "AKo"})
_FOUR_BET_NIT = frozenset({"AA", "KK"})
_FOUR_BET_MANIAC = frozenset({"AA", "KK", "QQ", "JJ", "TT", "AKs", "AQs", "AKo", "AQo"})

_CALL_3BET_STANDARD_OOP = frozenset({"JJ", "TT", "99", "AQs", "AJs", "KQs", "AQo"})
_CALL_3BET_STANDARD_IP = frozenset({"JJ", "TT", "99", "88", "AQs", "AJs", "ATs", "KQs", "KJs", "QJs", "JTs", "AQo"})
_CALL_3BET_RECREATIONAL = frozenset({"JJ", "TT", "99", "88", "77", "AQs", "AJs", "KQs", "QJs", "JTs", "AQo"})
_CALL_3BET_NIT = frozenset({"QQ", "JJ", "TT", "AKs", "AKo"})
_CALL_3BET_MANIAC = frozenset({"99", "88", "77", "66", "AJs", "ATs", "A9s", "KQs", "KJs", "KTs", "QJs", "QTs", "JTs", "AJo", "ATo", "KQo"})

_DEFAULT_3BET_VILLAIN_RANGE = "TT+, AQs+, AKo, KQs"
_DEFAULT_3BET_VILLAIN_RANGE_NIT = "QQ+, AKs, AKo"
_DEFAULT_3BET_VILLAIN_RANGE_MANIAC = "77+, A8s+, ATo+, KTs+, KJo+, QJs, JTs"
_DEFAULT_5BET_VILLAIN_RANGE = "QQ+, AKs, AKo"
_DEFAULT_5BET_VILLAIN_RANGE_NIT = "AA, KK"
_DEFAULT_5BET_VILLAIN_RANGE_MANIAC = "TT+, AQs+, AKo"
_FIVE_BET_SHOVE = frozenset({"AA", "KK"})
_FIVE_BET_CALL_STD = frozenset({"QQ", "AKs"})
_FIVE_BET_CALL_MANIAC = frozenset({"QQ", "JJ", "AKs", "AKo"})

PROFILE_NAMES_ES: dict[str, str] = {
    "standard": "mesa normal (GGPoker)",
    "recreational": "rival pagador (no se tira)",
    "nit": "rival muy cerrado (Nit)",
    "maniac": "rival maníaco (hiper-agresivo)",
}


def _resolve_history_range(
    hand_history: Sequence[str] | None,
    profile: str,
) -> tuple[str | None, str | None, bool]:
    """
    Derive narrowed villain range and concise Spanish memory label from prior streets.

    Returns (inferred_range, memory_label, has_prior_reraise).
    """
    if not hand_history:
        return None, None, False

    events = {e.strip().lower() for e in hand_history if str(e).strip()}
    has_pf_5bet = "pf_5bet" in events
    has_pf_3bet = "pf_3bet" in events
    has_pf_raise = "pf_raise" in events
    post_4bets = [e for e in events if e in {"flop_4bet", "turn_4bet", "river_4bet"}]
    post_raises = [e for e in events if e in {"flop_raise", "turn_raise", "river_raise"}]
    post_big = [e for e in events if e in {"flop_big_bet", "turn_big_bet", "river_big_bet"}]

    if has_pf_5bet:
        if profile == "nit":
            return _DEFAULT_5BET_VILLAIN_RANGE_NIT, "Bote 5-Bet vs Nit (AA, KK)", True
        if profile == "maniac":
            return _DEFAULT_5BET_VILLAIN_RANGE_MANIAC, "Bote 5-Bet vs Maníaco (TT+, AQs+, AK)", True
        return _DEFAULT_5BET_VILLAIN_RANGE, "Bote 5-Bet / All-in preflop (QQ+, AK)", True

    if post_4bets:
        rng = "top 4%" if profile == "nit" else ("top 5%" if profile == "recreational" else ("top 12%" if profile == "maniac" else "top 7%"))
        st = "Turn" if "turn_4bet" in post_4bets else "Flop"
        return rng, f"4-Bet / All-in en {st} ({rng})", True

    if (has_pf_3bet and post_raises) or len(post_raises) >= 2:
        rng = "top 6%" if profile == "nit" else ("top 8%" if profile == "recreational" else ("top 16%" if profile == "maniac" else "top 10%"))
        lbl = "Bote 3-Bet + resubida" if has_pf_3bet else "Múltiples resubidas"
        return rng, f"{lbl} ({rng})", True

    if post_raises:
        rng = "top 9%" if profile == "nit" else ("top 12%" if profile == "recreational" else ("top 24%" if profile == "maniac" else "top 16%"))
        street_txt = "Turn" if "turn_raise" in post_raises else "Flop"
        return rng, f"Resubida en {street_txt} ({rng})", True

    if has_pf_3bet:
        if profile == "nit":
            return _DEFAULT_3BET_VILLAIN_RANGE_NIT, "Bote 3-Bet vs Nit (QQ+, AK)", True
        if profile == "maniac":
            return _DEFAULT_3BET_VILLAIN_RANGE_MANIAC, "Bote 3-Bet vs Maníaco (amplio)", True
        return _DEFAULT_3BET_VILLAIN_RANGE, "Bote 3-Bet preflop (Top 10%)", True

    if post_big:
        rng = "top 14%" if profile == "nit" else ("top 30%" if profile == "recreational" else ("top 40%" if profile == "maniac" else "top 22%"))
        street_txt = "Turn" if "turn_big_bet" in post_big else "Flop"
        return rng, f"Apuesta fuerte en {street_txt} ({rng})", False

    if has_pf_raise:
        rng = "top 12%" if profile == "nit" else ("top 32%" if profile == "recreational" else ("top 44%" if profile == "maniac" else "top 24%"))
        return rng, f"Rival abrió preflop ({rng})", False

    return None, None, False

ACTION_LABELS_ES: dict[str, str] = {
    "FOLD": "RETIRARSE",
    "CHECK": "PASAR GRATIS",
    "CALL": "IGUALAR (PAGAR)",
    "RAISE": "SUBIR / APOSTAR",
}

POSITION_LABELS_ES: dict[str, str] = {
    "UTG": "UTG (primero en hablar)",
    "MP": "MP (posición media)",
    "CO": "CO (penúltimo)",
    "BTN": "BTN (Botón, mejor posición)",
    "SB": "SB (Ciega Pequeña)",
    "BB": "BB (Ciega Grande)",
}

RANK_NAMES_ES: dict[str, str] = {
    "A": "As",
    "K": "Rey",
    "Q": "Reina",
    "J": "Jota",
    "T": "10",
    "9": "9",
    "8": "8",
    "7": "7",
    "6": "6",
    "5": "5",
    "4": "4",
    "3": "3",
    "2": "2",
}

RANK_PLURAL_ES: dict[str, str] = {
    "A": "Ases",
    "K": "Reyes",
    "Q": "Reinas",
    "J": "Jotas",
    "T": "10s",
    "9": "9s",
    "8": "8s",
    "7": "7s",
    "6": "6s",
    "5": "5s",
    "4": "4s",
    "3": "3s",
    "2": "2s",
}

_STRAIGHT_MASKS: tuple[int, ...] = tuple(
    [0b1_0000_0000_1111]  # Wheel: A-2-3-4-5 (bit 12 is Ace, bits 0..3 are 2..5)
    + [0b11111 << shift for shift in range(9)]  # 2-6 up to T-A
)


@dataclass(frozen=True)
class PostflopHandAnalysis:
    score: int
    rank_class: int
    hand_strength: float
    category_es: str
    flush_draw: bool
    straight_outs: int
    draw_outs: int
    has_strong_draw: bool
    is_top_or_overpair: bool = False


@dataclass(frozen=True)
class AdviceResult:
    action: str
    action_es: str
    suggested_size: float | None
    suggested_size_label: str | None
    explanation: str
    street: str
    canonical_hand: str
    canonical_hand_es: str
    hand_category: str
    hand_strength: float
    equity: float
    win_rate: float
    tie_rate: float
    pot_odds: float
    implied_odds_bonus: float
    ev_call: float
    position: str
    position_es: str
    table_profile: str
    table_size: str
    num_opponents: int
    memory_summary: str | None
    elapsed_ms: float
    three_layer: dict[str, Any] | None = None
    stack_bb: float = 100.0
    spr: float | None = None
    outs_detail: dict[str, Any] | None = None
    audit: dict[str, Any] | None = None
    read_confidence: float = 1.0
    button_order: dict[str, Any] | None = None
    plan_b: dict[str, Any] | None = None
    remaining_stack_bb: float | None = None
    board_texture: dict[str, Any] | None = None
    next_street_plan: dict[str, Any] | None = None
    subgame_solver: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _build_button_order(
    *,
    street: str,
    action: str,
    suggested_size: float | None,
    suggested_label: str | None,
    pot: float,
    bet_to_call: float,
    big_blind: float,
    is_rfi: bool = False,
    is_vs_3bet: bool = False,
) -> dict[str, Any]:
    """Map an engine verdict directly to the exact GGPoker-style button on screen (zero mental math)."""
    is_allin = bool(suggested_label and suggested_label.startswith("All-in"))
    if action == "FOLD":
        return {
            "headline_es": "RETÍRATE",
            "button_label_es": "FOLD",
            "pot_pct_bucket": None,
            "bb_mult": None,
            "spoken_short_es": "Retírate",
        }
    if action == "CHECK":
        return {
            "headline_es": "PASA GRATIS",
            "button_label_es": "CHECK",
            "pot_pct_bucket": None,
            "bb_mult": None,
            "spoken_short_es": "Pasa gratis",
        }
    if action == "CALL":
        return {
            "headline_es": "PAGA ALL-IN" if is_allin else "PAGA",
            "button_label_es": "CALL ALL-IN" if is_allin else "CALL",
            "pot_pct_bucket": None,
            "bb_mult": None,
            "spoken_short_es": "Paga todo" if is_allin else "Paga",
        }

    # action == "RAISE"
    if is_allin:
        return {
            "headline_es": "VE ALL-IN",
            "button_label_es": "ALL-IN",
            "pot_pct_bucket": 100,
            "bb_mult": None,
            "spoken_short_es": "Ve all in",
        }

    if street == "PREFLOP":
        if is_rfi or bet_to_call <= 0:
            raw_bb = (suggested_size or (2.5 * big_blind)) / max(big_blind, 1e-6)
            snapped_bb = round(raw_bb * 2.0) / 2.0
            bb_txt = f"{int(snapped_bb)}" if abs(snapped_bb - round(snapped_bb)) < 1e-6 else f"{snapped_bb:.1f}"
            spoken_bb = bb_txt.replace(".5", " y medio")
            return {
                "headline_es": f"PULSA {bb_txt} BB",
                "button_label_es": f"{bb_txt} BB",
                "pot_pct_bucket": None,
                "bb_mult": snapped_bb,
                "spoken_short_es": f"Pulsa {spoken_bb} ciegas",
            }
        mult_txt = "2.5x" if is_vs_3bet else "3x"
        spoken_m = "dos y medio equis" if is_vs_3bet else "tres equis"
        return {
            "headline_es": f"SUBE {mult_txt}",
            "button_label_es": f"SUBE {mult_txt}",
            "pot_pct_bucket": None,
            "bb_mult": 2.5 if is_vs_3bet else 3.0,
            "spoken_short_es": f"Sube {spoken_m}",
        }

    # Postflop RAISE / BET
    if bet_to_call <= 0:
        base_pot = max(pot, big_blind, 1e-6)
        ratio = (suggested_size or (0.5 * base_pot)) / base_pot
        if ratio >= 1.15:
            pct_over = int(round(ratio * 100 / 5.0) * 5)
            return {
                "headline_es": "PULSA BOTE+",
                "button_label_es": f"{pct_over}% BOTE",
                "pot_pct_bucket": 125,
                "bb_mult": None,
                "spoken_short_es": "Apuesta fuerte",
            }
        if ratio < 0.36:
            bucket = 25
        elif ratio < 0.62:
            bucket = 50
        elif ratio < 0.88:
            bucket = 75
        else:
            bucket = 100
        return {
            "headline_es": f"PULSA {bucket}%",
            "button_label_es": f"{bucket}% BOTE",
            "pot_pct_bucket": bucket,
            "bb_mult": None,
            "spoken_short_es": f"Pulsa {bucket}",
        }

    return {
        "headline_es": "SUBE 3x",
        "button_label_es": "SUBE 3x",
        "pot_pct_bucket": 100,
        "bb_mult": 3.0,
        "spoken_short_es": "Sube tres equis",
    }


def _format_plan_b_payload(
    *,
    normal_action: str,
    normal_es: str,
    allin_action: str,
    allin_es: str,
    memory_event: str,
) -> dict[str, Any]:
    if normal_action == "FOLD" and allin_action == "FOLD":
        summary_es = "Si te resuben → FOLD"
        spoken_es = "Si resuben, retírate"
        tone = "fold"
    elif normal_es == allin_es:
        summary_es = f"Si te resuben → {normal_es}"
        spoken_es = "Si resuben, all in" if "ALL-IN" in normal_es or normal_action == "RAISE" else "Si resuben, paga"
        tone = "raise" if normal_action == "RAISE" else "call"
    else:
        summary_es = f"Si te resuben → {normal_es} · (All-in: {allin_es})"
        spoken_es = (
            "Si resuben, resube"
            if normal_action == "RAISE"
            else ("Si resuben, solo paga" if normal_action == "CALL" else "Si resuben, retírate")
        )
        tone = "raise" if normal_action == "RAISE" else ("call" if normal_action == "CALL" else "fold")
    return {
        "normal_action": normal_action,
        "normal_es": normal_es,
        "allin_action": allin_action,
        "allin_es": allin_es,
        "summary_es": summary_es,
        "spoken_es": spoken_es,
        "tone": tone,
        "memory_event": memory_event,
    }


def _build_preflop_plan_b(
    *,
    action: str,
    suggested_label: str | None,
    canonical: str,
    pos: str,
    profile: str,
    low_conf: bool,
    stack_bb: float,
    is_rfi: bool,
    is_vs_3bet: bool,
    is_vs_5bet: bool,
) -> dict[str, Any] | None:
    """Pre-compute Hero's instant Plan B if re-raised after a Preflop open or 3-Bet (<0.05 ms)."""
    is_allin = bool(suggested_label and suggested_label.startswith("All-in"))
    if action != "RAISE" or is_allin or is_vs_5bet:
        return None

    # All-in response (vs 5-Bet shove)
    if canonical in _FIVE_BET_SHOVE:
        allin_action, allin_es = "RAISE", "PAGA ALL-IN"
    elif (
        (canonical in _FIVE_BET_CALL_STD and profile == "standard")
        or (canonical in _FIVE_BET_CALL_MANIAC and profile == "maniac" and not low_conf)
        or (profile == "recreational" and canonical in _FIVE_BET_CALL_STD)
    ):
        allin_action, allin_es = "CALL", "PAGA ALL-IN"
    else:
        allin_action, allin_es = "FOLD", "FOLD"

    if is_vs_3bet or not is_rfi:
        # Hero already 3-bet or 4-bet; next re-raise IS a 4-bet/5-bet jam spot
        norm_act = "FOLD" if allin_action == "FOLD" else allin_action
        norm_es = "VE ALL-IN" if canonical in _FIVE_BET_SHOVE else allin_es
        return _format_plan_b_payload(
            normal_action=norm_act,
            normal_es=norm_es,
            allin_action=allin_action,
            allin_es=allin_es,
            memory_event="pf_5bet",
        )

    # Hero opened (RFI) -> what if opponent 3-Bets?
    is_ip = pos in {"CO", "BTN"}
    if profile == "nit" and not low_conf:
        four_bet_set = _FOUR_BET_NIT
        call_3bet_set = _CALL_3BET_NIT
    elif profile == "maniac" and not low_conf:
        four_bet_set = _FOUR_BET_MANIAC
        call_3bet_set = _CALL_3BET_MANIAC
    elif profile == "recreational":
        four_bet_set = _FOUR_BET_RECREATIONAL
        call_3bet_set = _CALL_3BET_RECREATIONAL
    else:
        four_bet_set = _FOUR_BET_STANDARD_LATE if pos in {"CO", "BTN", "SB"} else _FOUR_BET_STANDARD_EARLY
        call_3bet_set = _CALL_3BET_STANDARD_IP if is_ip else _CALL_3BET_STANDARD_OOP

    if canonical in four_bet_set:
        normal_action = "RAISE"
        normal_es = "VE ALL-IN" if stack_bb <= 28.0 else "RESUBE (4-Bet)"
    elif stack_bb <= 24.0 and not is_ip and canonical not in {"JJ", "TT", "AQs"}:
        normal_action = "FOLD"
        normal_es = "FOLD"
    elif canonical in call_3bet_set:
        normal_action = "CALL"
        normal_es = "SOLO PAGA"
    else:
        normal_action = "FOLD"
        normal_es = "FOLD"

    return _format_plan_b_payload(
        normal_action=normal_action,
        normal_es=normal_es,
        allin_action=allin_action,
        allin_es=allin_es,
        memory_event="pf_3bet",
    )


def _build_postflop_plan_b(
    *,
    street: str,
    action: str,
    suggested_label: str | None,
    analysis: PostflopHandAnalysis,
    is_unpaired_air: bool,
    equity: float,
    profile: str,
    conf: float,
    raise_level: int,
) -> dict[str, Any] | None:
    """Pre-compute Hero's instant Plan B if raised / check-raised after betting postflop (<0.05 ms)."""
    is_allin = bool(suggested_label and suggested_label.startswith("All-in"))
    if action != "RAISE" or is_allin or raise_level >= 2:
        return None

    # 1. Response vs All-in shove back (single pairs fold per Baluga / 4-bet discipline)
    if analysis.rank_class <= 6:
        allin_action, allin_es = "CALL", "PAGA ALL-IN"
    elif analysis.rank_class == 7 and (profile != "nit" or equity >= 0.76) and equity >= 0.68:
        allin_action, allin_es = "CALL", "PAGA ALL-IN"
    elif street == "FLOP" and analysis.draw_outs >= 12 and equity >= 0.50:
        allin_action, allin_es = "CALL", "PAGA ALL-IN"
    else:
        allin_action, allin_es = "FOLD", "FOLD"

    # 2. Response vs normal ~3x Raise / Check-Raise
    if is_unpaired_air and not analysis.has_strong_draw:
        normal_action, normal_es = "FOLD", "FOLD"
    elif analysis.rank_class <= 6:
        normal_action, normal_es = "RAISE", "VE ALL-IN"
    elif analysis.rank_class == 7:
        if profile == "nit" and conf >= 0.70 and equity < 0.78:
            normal_action, normal_es = "CALL", "SOLO PAGA"
        elif equity >= 0.74:
            normal_action, normal_es = "RAISE", "RESUBE / ALL-IN"
        else:
            normal_action, normal_es = "CALL", "SOLO PAGA"
    elif street == "FLOP" and analysis.draw_outs >= 12 and equity >= 0.48:
        normal_action, normal_es = "RAISE", "VE ALL-IN"
    elif analysis.has_strong_draw and street in {"FLOP", "TURN"} and equity >= 0.35:
        normal_action, normal_es = "CALL", "SOLO PAGA"
    elif analysis.is_top_or_overpair:
        if profile == "nit" and conf >= 0.70:
            normal_action, normal_es = "FOLD", "FOLD"
        elif equity >= 0.55:
            normal_action, normal_es = "CALL", "SOLO PAGA"
        else:
            normal_action, normal_es = "FOLD", "FOLD"
    else:
        normal_action, normal_es = "FOLD", "FOLD"

    return _format_plan_b_payload(
        normal_action=normal_action,
        normal_es=normal_es,
        allin_action=allin_action,
        allin_es=allin_es,
        memory_event=f"{street.lower()}_raise",
    )


def describe_canonical_hand(canonical: str) -> str:
    """Translate canonical notation ('AKs', 'AQo', 'TT') into clear Spanish."""
    if len(canonical) == 2 and canonical[0] == canonical[1]:
        return f"Pareja de {RANK_PLURAL_ES[canonical[0]]}"
    r1 = RANK_NAMES_ES[canonical[0]]
    r2 = RANK_NAMES_ES[canonical[1]]
    if canonical.endswith("s"):
        return f"{r1} y {r2} del mismo palo"
    return f"{r1} y {r2} de distinto palo"


def calculate_pot_odds(pot: float, bet_to_call: float) -> float:
    """
    Compute required pot odds ratio: bet_to_call / (pot + bet_to_call).

    Returns 0.0 when bet_to_call == 0.
    """
    if pot < 0:
        raise ValueError("El bote (pot) no puede ser negativo.")
    if bet_to_call < 0:
        raise ValueError("La apuesta a pagar (bet_to_call) no puede ser negativa.")
    if bet_to_call == 0:
        return 0.0
    total = pot + bet_to_call
    return bet_to_call / total if total > 0 else 0.0


def normalize_profile(profile: str) -> str:
    """Normalize Spanish/English table profile labels to 'standard', 'recreational', 'nit', or 'maniac'."""
    key = profile.strip().lower()
    if key in {"standard", "estandar", "estándar", "tag", "regular", "normal"}:
        return "standard"
    if key in {
        "recreational",
        "recreativa",
        "recreativo",
        "calling_station",
        "calling station",
        "calling-station",
        "station",
        "pagador",
        "fish",
        "recreativa/calling station",
    }:
        return "recreational"
    if key in {"nit", "cerrado", "roca", "rock", "tight", "muy cerrado", "cerrado (nit)"}:
        return "nit"
    if key in {
        "maniac",
        "maniaco",
        "maníaco",
        "hiperagresivo",
        "hiper-agresivo",
        "lag",
        "agresivo",
        "loco",
    }:
        return "maniac"
    raise ValueError(
        f"Perfil de mesa inválido: {profile!r}. Usa 'standard', 'recreational', 'nit' o 'maniac'."
    )


def _clamp_confidence(read_confidence: float | None, profile: str) -> float:
    if profile == "standard" or read_confidence is None:
        return 1.0
    return max(0.25, min(1.0, float(read_confidence)))


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def normalize_table_size(table_size: str) -> str:
    """Normalize table size string to '6-max' or '9-max'."""
    key = table_size.strip().lower().replace("_", "-").replace(" ", "-")
    if key in {"6-max", "6max", "6"}:
        return "6-max"
    if key in {"9-max", "9max", "9", "full-ring", "fullring"}:
        return "9-max"
    raise ValueError(f"Tamaño de mesa inválido: {table_size!r}. Usa '6-max' o '9-max'.")


def normalize_position(position: str) -> str:
    pos = position.strip().upper()
    if pos not in VALID_POSITIONS:
        raise ValueError(f"Posición inválida: {position!r}. Posiciones válidas: {VALID_POSITIONS}.")
    return pos


def _combo_count_for_hand(hand: str) -> int:
    if len(hand) == 2:
        return 6
    return 4 if hand.endswith("s") else 12


def _range_percentage(hands: Iterable[str]) -> float:
    combos = sum(_combo_count_for_hand(h) for h in hands)
    return (combos / 1326.0) * 100.0


def _has_straight(rank_mask: int) -> bool:
    return any((rank_mask & sm) == sm for sm in _STRAIGHT_MASKS)


def _count_straight_outs(hero_norm: list[str], board_norm: list[str]) -> int:
    """Count non-made straight outs (0, 4 for gutshot, 8 for OESD/double-gutshot) on flop/turn."""
    if len(board_norm) not in (3, 4):
        return 0
    board_mask = 0
    for c in board_norm:
        board_mask |= 1 << RANK_TO_IDX[c[0]]

    full_mask = board_mask
    for c in hero_norm:
        full_mask |= 1 << RANK_TO_IDX[c[0]]

    if _has_straight(full_mask):
        return 0

    completing_ranks = 0
    visible_cards = set(hero_norm) | set(board_norm)
    for r_idx, r_char in enumerate(RANKS):
        bit = 1 << r_idx
        if _has_straight(full_mask | bit) and not _has_straight(board_mask | bit):
            avail_in_rank = sum(1 for s in "shdc" if f"{r_char}{s}" not in visible_cards)
            completing_ranks += avail_in_rank
    return completing_ranks


def analyze_postflop_hand(hero_cards: Sequence[str], board_cards: Sequence[str]) -> PostflopHandAnalysis:
    """Evaluate relative made-hand strength and draw potential on Flop, Turn, or River."""
    evaluator = get_evaluator()
    hero_norm = [normalize_card(c) for c in hero_cards]
    board_norm = [normalize_card(c) for c in board_cards]
    hero_ints = parse_cards(hero_norm)
    board_ints = parse_cards(board_norm)

    score = evaluator.evaluate(board_ints, hero_ints)
    rank_class = evaluator.get_rank_class(score)
    hand_strength = 1.0 - ((score - 1) / 7461.0)

    # Detect 4-to-a-flush draw using at least one hole card (only relevant before river and if not already flush+)
    flush_draw = False
    if len(board_norm) in (3, 4) and rank_class > 4:
        for suit in "shdc":
            hero_suit = sum(1 for c in hero_norm if c[1] == suit)
            board_suit = sum(1 for c in board_norm if c[1] == suit)
            if hero_suit >= 1 and (hero_suit + board_suit) == 4:
                flush_draw = True
                break

    straight_outs = _count_straight_outs(hero_norm, board_norm) if rank_class > 5 else 0
    if flush_draw and straight_outs > 0:
        draw_outs = 9 + max(1, round(straight_outs * 0.75))
    elif flush_draw:
        draw_outs = 9
    else:
        draw_outs = straight_outs

    has_strong_draw = len(board_norm) in (3, 4) and draw_outs >= 8

    # Descriptive Spanish category with plain-language explanations
    hero_r = [RANK_TO_IDX[c[0]] for c in hero_norm]
    board_r = sorted((RANK_TO_IDX[c[0]] for c in board_norm), reverse=True)

    is_top_or_overpair = rank_class <= 7
    if rank_class <= 1:
        base_cat = "Escalera real / de color"
    elif rank_class == 2:
        base_cat = "Póker (4 cartas iguales)"
    elif rank_class == 3:
        base_cat = "Full House (trío + pareja)"
    elif rank_class == 4:
        base_cat = "Color completo (5 del mismo palo)"
    elif rank_class == 5:
        base_cat = "Escalera completa"
    elif rank_class == 6:
        base_cat = "Trío / Set"
    elif rank_class == 7:
        base_cat = "Doble pareja"
    elif rank_class == 8:
        if hero_r[0] == hero_r[1] and hero_r[0] > board_r[0]:
            base_cat = "Pareja superior a la mesa (Overpair)"
            is_top_or_overpair = True
        elif board_r[0] in hero_r:
            base_cat = "Pareja máxima (Top Pair)"
            is_top_or_overpair = True
        elif len(board_r) > 1 and board_r[1] in hero_r:
            base_cat = "Segunda pareja"
        elif hero_r[0] == hero_r[1]:
            base_cat = "Pareja en mano (media/baja)"
        elif any(r in board_r for r in hero_r):
            base_cat = "Pareja baja"
        else:
            base_cat = "Solo pareja común en mesa"
    else:
        base_cat = "Carta alta (sin pareja)"

    if rank_class == 9:
        if flush_draw and straight_outs >= 4:
            category_es = f"Proyecto combinado de color + escalera ({draw_outs} outs / cartas útiles)"
        elif flush_draw:
            category_es = "Proyecto de color (9 outs / cartas útiles)"
        elif straight_outs >= 6:
            category_es = f"Proyecto de escalera abierta ({straight_outs} outs / cartas útiles)"
        elif straight_outs >= 3:
            category_es = f"Proyecto de escalera interna — gutshot ({straight_outs} outs)"
        else:
            category_es = base_cat
    elif has_strong_draw and rank_class >= 8:
        category_es = f"{base_cat} + proyecto ({draw_outs} outs / cartas útiles)"
    else:
        category_es = base_cat

    return PostflopHandAnalysis(
        score=score,
        rank_class=rank_class,
        hand_strength=hand_strength,
        category_es=category_es,
        flush_draw=flush_draw,
        straight_outs=straight_outs,
        draw_outs=draw_outs,
        has_strong_draw=has_strong_draw,
        is_top_or_overpair=is_top_or_overpair,
    )


def _fmt_num(val: float) -> str:
    return f"{val:.1f}" if abs(val - round(val)) >= 0.05 else f"{round(val):.0f}"


class PokerAdvisor:
    """Decision engine combining preflop JSON range lookup and postflop TAG math."""

    def __init__(self, ranges_path: Path | str = RANGES_PATH) -> None:
        raw = json.loads(Path(ranges_path).read_text(encoding="utf-8"))
        self.metadata: dict[str, Any] = raw["metadata"]
        self.ranges: dict[str, dict[str, dict[str, dict[str, set[str]]]]] = {}
        self.range_pcts: dict[str, dict[str, dict[str, dict[str, float]]]] = {}

        for t_size, profiles in raw["ranges"].items():
            self.ranges[t_size] = {}
            self.range_pcts[t_size] = {}
            for prof, positions in profiles.items():
                self.ranges[t_size][prof] = {}
                self.range_pcts[t_size][prof] = {}
                for pos, actions in positions.items():
                    self.ranges[t_size][prof][pos] = {
                        act: set(hand_list) for act, hand_list in actions.items()
                    }
                    self.range_pcts[t_size][prof][pos] = {
                        act: _range_percentage(hand_list) for act, hand_list in actions.items()
                    }

    def advise(
        self,
        hero_cards: Sequence[str],
        board_cards: Sequence[str] = (),
        position: str = "BTN",
        pot: float = 1.5,
        bet_to_call: float = 0.0,
        table_profile: str = "standard",
        table_size: str = "6-max",
        num_opponents: int = 1,
        villain_range: str | Iterable[str] | None = None,
        big_blind: float = 1.0,
        preflop_scenario: str = "auto",
        facing_raise: bool = False,
        raise_level: int = 0,
        hand_history: Sequence[str] | None = None,
        implied_odds: bool | None = None,
        bayesian_pool: dict[str, Any] | None = None,
        stack_bb: float = 100.0,
        remaining_stack_bb: float | None = None,
        auto_stack_deduct: bool = False,
        use_subgame_solver: bool = True,
        use_pluribus_shield: bool = True,
        open_raise_to: float | None = None,
        limpers: int | None = None,
        read_confidence: float = 1.0,
        iterations: int = 2000,
        seed: int | None = None,
    ) -> AdviceResult:
        t0 = time.perf_counter()

        if big_blind <= 0:
            raise ValueError("La ciega grande (big_blind) debe ser mayor que 0.")

        pos = normalize_position(position)
        profile = normalize_profile(table_profile)
        conf = _clamp_confidence(read_confidence, profile)
        t_size = normalize_table_size(table_size)
        pot_odds = calculate_pot_odds(pot, bet_to_call)
        canonical = canonicalize_starting_hand(hero_cards)
        canonical_es = describe_canonical_hand(canonical)
        eff_raise_level = max(int(raise_level), 1 if facing_raise else 0)

        street_map = {0: "PREFLOP", 3: "FLOP", 4: "TURN", 5: "RIVER"}
        street = street_map[len(board_cards)]

        hist_range, memory_summary, prior_reraise = (
            _resolve_history_range(hand_history, profile) if street != "PREFLOP" else (None, None, False)
        )

        # Narrow villain range using current-street re-raise/all-in, rival profile, and Trust-the-Read confidence
        effective_villain_range = villain_range
        board_filter: dict[str, float] | None = None
        if effective_villain_range is None:
            pf_low = preflop_scenario.strip().lower()
            if street == "PREFLOP" and pf_low in {"vs_5bet", "5bet", "allin", "facing_5bet"}:
                if profile == "nit" and conf >= 0.70:
                    effective_villain_range = _DEFAULT_5BET_VILLAIN_RANGE_NIT
                elif profile == "maniac" and conf >= 0.70:
                    effective_villain_range = _DEFAULT_5BET_VILLAIN_RANGE_MANIAC
                else:
                    effective_villain_range = _DEFAULT_5BET_VILLAIN_RANGE
            elif street == "PREFLOP" and pf_low in {"vs_3bet", "3bet", "facing_3bet"}:
                if profile == "nit" and conf >= 0.70:
                    effective_villain_range = _DEFAULT_3BET_VILLAIN_RANGE_NIT
                elif profile == "maniac" and conf >= 0.70:
                    effective_villain_range = _DEFAULT_3BET_VILLAIN_RANGE_MANIAC
                else:
                    effective_villain_range = _DEFAULT_3BET_VILLAIN_RANGE
            elif street != "PREFLOP" and eff_raise_level >= 2 and bet_to_call > 0:
                base_pct = 7.0
                target_pct = 4.0 if profile == "nit" else (5.0 if profile == "recreational" else (14.0 if profile == "maniac" else 7.0))
                effective_villain_range = f"top {round(_lerp(base_pct, target_pct, conf))}%"
                air_target = 0.03 if profile == "nit" else (0.18 if profile == "maniac" else 0.08)
                board_filter = {"air_weight": _lerp(0.08, air_target, conf), "draw_weight": 0.65, "underpair_weight": 0.15}
            elif street != "PREFLOP" and eff_raise_level == 1 and bet_to_call > 0:
                base_pct = 10.0 if prior_reraise else 18.0
                if profile == "nit":
                    target_pct = 6.0 if prior_reraise else 9.0
                    air_target = 0.04
                elif profile == "recreational":
                    target_pct = 8.0 if prior_reraise else 12.0
                    air_target = 0.08
                elif profile == "maniac":
                    target_pct = 18.0 if prior_reraise else 28.0
                    air_target = 0.28 if street == "FLOP" else 0.22
                else:
                    target_pct = base_pct
                    air_target = 0.12 if street == "FLOP" else 0.08
                effective_villain_range = f"top {round(_lerp(base_pct, target_pct, conf))}%"
                std_air = 0.12 if street == "FLOP" else 0.08
                board_filter = {
                    "air_weight": _lerp(std_air, air_target, conf),
                    "draw_weight": 0.75 if street != "RIVER" else 0.15,
                    "underpair_weight": 0.25 if street == "FLOP" else 0.10,
                }
            elif street != "PREFLOP" and hist_range is not None:
                effective_villain_range = hist_range
                if bet_to_call > 0:
                    std_air = 0.22 if street == "FLOP" else (0.16 if street == "TURN" else 0.12)
                    air_target = (
                        std_air * 0.35 if profile == "nit"
                        else (min(0.45, std_air * 1.8) if profile == "maniac" else std_air)
                    )
                    board_filter = {
                        "air_weight": _lerp(std_air, air_target, conf),
                        "draw_weight": 0.85 if street != "RIVER" else 0.18,
                        "underpair_weight": 0.40 if street == "FLOP" else (0.22 if street == "TURN" else 0.10),
                    }
            elif street != "PREFLOP" and bet_to_call > 0:
                # Board-Aware Monte Carlo calibrated to real GGPoker tables + 4 profiles with Trust-the-Read blending
                pot_before_bet = max(pot - bet_to_call, big_blind)
                bet_ratio = bet_to_call / pot_before_bet
                is_big = bet_ratio >= 0.65
                std_pct = 24.0 if (street == "RIVER" and is_big) else (30.0 if is_big else 38.0)
                std_air = (0.24 if is_big else 0.32) if street == "FLOP" else (
                    (0.16 if is_big else 0.22) if street == "TURN" else (0.13 if is_big else 0.18)
                )
                if profile == "recreational":
                    target_pct = 40.0 if is_big else 50.0
                    target_air = 0.24 if street == "FLOP" else (0.16 if street == "TURN" else 0.10)
                elif profile == "nit":
                    target_pct = 11.0 if is_big else 16.0
                    target_air = 0.08 if street == "FLOP" else (0.05 if street == "TURN" else 0.04)
                elif profile == "maniac":
                    target_pct = 48.0 if is_big else 58.0
                    target_air = 0.44 if street == "FLOP" else (0.38 if street == "TURN" else 0.34)
                else:
                    target_pct = std_pct
                    target_air = std_air
                effective_villain_range = f"top {round(_lerp(std_pct, target_pct, conf))}%"
                board_filter = {
                    "air_weight": _lerp(std_air, target_air, conf),
                    "draw_weight": 0.85 if street != "RIVER" else (0.28 if profile == "maniac" else 0.18),
                    "underpair_weight": 0.45 if street == "FLOP" else (0.25 if street == "TURN" else 0.10),
                }
            elif street != "PREFLOP" and bet_to_call == 0 and profile == "nit" and conf >= 0.70:
                effective_villain_range = "top 18%"
            elif street != "PREFLOP" and bet_to_call == 0 and profile == "maniac" and conf >= 0.70:
                effective_villain_range = "top 50%"

        mc_iters = min(iterations, 850) if (street == "RIVER" and num_opponents == 1 and use_subgame_solver) else iterations
        eq_res = calculate_equity_detailed(
            hero_cards=hero_cards,
            board_cards=board_cards,
            num_opponents=num_opponents,
            villain_range=effective_villain_range,
            iterations=mc_iters,
            seed=seed,
            board_filter=board_filter,
        )
        equity = eq_res.equity
        ev_call = equity * (pot + bet_to_call) - bet_to_call

        if street == "PREFLOP":
            return self._advise_preflop(
                hero_cards=hero_cards,
                canonical=canonical,
                canonical_es=canonical_es,
                pos=pos,
                pot=pot,
                bet_to_call=bet_to_call,
                profile=profile,
                t_size=t_size,
                num_opponents=num_opponents,
                big_blind=big_blind,
                preflop_scenario=preflop_scenario,
                equity=equity,
                win_rate=eq_res.win_rate,
                tie_rate=eq_res.tie_rate,
                pot_odds=pot_odds,
                ev_call=ev_call,
                bayesian_pool=bayesian_pool,
                stack_bb=max(0.5, float(stack_bb)),
                open_raise_to=open_raise_to,
                limpers=limpers,
                read_confidence=conf,
                t0=t0,
            )

        return self._advise_postflop(
            hero_cards=hero_cards,
            board_cards=board_cards,
            canonical=canonical,
            canonical_es=canonical_es,
            street=street,
            pos=pos,
            pot=pot,
            bet_to_call=bet_to_call,
            profile=profile,
            t_size=t_size,
            num_opponents=num_opponents,
            big_blind=big_blind,
            raise_level=eff_raise_level,
            prior_reraise=prior_reraise,
            memory_summary=memory_summary,
            implied_odds=implied_odds,
            bayesian_pool=bayesian_pool,
            stack_bb=max(0.5, float(stack_bb)),
            remaining_stack_bb=remaining_stack_bb,
            auto_stack_deduct=auto_stack_deduct,
            use_subgame_solver=use_subgame_solver,
            use_pluribus_shield=use_pluribus_shield,
            villain_range_str=effective_villain_range if isinstance(effective_villain_range, str) else None,
            iterations=iterations,
            read_confidence=conf,
            equity=equity,
            win_rate=eq_res.win_rate,
            tie_rate=eq_res.tie_rate,
            pot_odds=pot_odds,
            ev_call=ev_call,
            t0=t0,
        )

    def _advise_preflop(
        self,
        *,
        hero_cards: Sequence[str],
        canonical: str,
        canonical_es: str,
        pos: str,
        pot: float,
        bet_to_call: float,
        profile: str,
        t_size: str,
        num_opponents: int,
        big_blind: float,
        preflop_scenario: str,
        equity: float,
        win_rate: float,
        tie_rate: float,
        pot_odds: float,
        ev_call: float,
        bayesian_pool: dict[str, Any] | None,
        stack_bb: float,
        open_raise_to: float | None,
        limpers: int | None,
        read_confidence: float,
        t0: float,
    ) -> AdviceResult:
        pos_ranges = self.ranges[t_size][profile][pos]
        pos_pcts = self.range_pcts[t_size][profile][pos]
        std_ranges = self.ranges[t_size]["standard"][pos]
        prof_meta = self.metadata["profiles"][profile]
        prof_name = PROFILE_NAMES_ES.get(profile, "mesa normal")
        pos_es = POSITION_LABELS_ES[pos]
        low_conf = profile != "standard" and read_confidence < 0.70

        scen = preflop_scenario.strip().lower()
        is_vs_3bet = False
        is_vs_5bet = False
        if scen == "auto":
            is_rfi = bet_to_call <= 0 or (bet_to_call <= big_blind and pot <= 3.5 * big_blind)
        elif scen in {"rfi", "unopened", "open"}:
            is_rfi = True
        elif scen in {"vs_raise", "open_raise", "facing_raise"}:
            is_rfi = False
        elif scen in {"vs_3bet", "3bet", "facing_3bet"}:
            is_rfi = False
            is_vs_3bet = True
        elif scen in {"vs_5bet", "5bet", "allin", "facing_5bet"}:
            is_rfi = False
            is_vs_5bet = True
        else:
            raise ValueError(f"preflop_scenario inválido: {preflop_scenario!r}")

        hand_strength = equity

        if is_vs_5bet:
            if canonical in _FIVE_BET_SHOVE:
                action = "RAISE"
                suggested_size = round(max(bet_to_call * 2.0, pot + bet_to_call), 2)
                suggested_label = "All-in (máximo valor)"
                hand_cat = f"Monstruo ante 5-Bet / All-in: {canonical_es}"
                line1 = (
                    f"Preflop ante 5-Bet / All-in: {canonical} ({canonical_es}) tiene {equity * 100:.1f}% "
                    f"incluso frente al rango más fuerte posible (QQ+, AK)."
                )
                line2 = (
                    f"Paga o mete todas tus fichas (All-in) por valor máximo "
                    f"(mínimo requerido: {pot_odds * 100:.1f}%)."
                )
            elif (
                (canonical in _FIVE_BET_CALL_STD and profile == "standard" and equity >= pot_odds - 0.02)
                or (canonical in _FIVE_BET_CALL_MANIAC and profile == "maniac" and read_confidence >= 0.70 and equity >= pot_odds - 0.04)
                or (profile != "nit" and equity >= pot_odds + 0.02)
            ):
                action = "CALL"
                suggested_size = None
                suggested_label = None
                hand_cat = f"Pagar 5-Bet / All-in por precio: {canonical_es}"
                line1 = (
                    f"Preflop ante 5-Bet / All-in: {canonical} ({canonical_es}) tiene {equity * 100:.1f}% "
                    f"frente a rango extremo (QQ+, AK) y el bote pide {pot_odds * 100:.1f}%."
                )
                line2 = (
                    f"Por el precio que ya da el bote, iguala (CALL) el All-in con ventaja matemática."
                )
            else:
                action = "FOLD"
                suggested_size = None
                suggested_label = None
                hand_cat = f"Retirada disciplinada ante 5-Bet / All-in ({canonical_es})"
                line1 = (
                    f"Preflop ante 5-Bet / All-in: {canonical} ({canonical_es}) solo tiene {equity * 100:.1f}% "
                    f"frente a rango monstruo (QQ+, AK) y necesitas {pot_odds * 100:.1f}%."
                )
                line2 = (
                    f"Contra una 5-Bet / All-in estas manos van muy por detrás: haz FOLD y protege tu stack."
                )
        elif is_vs_3bet:
            is_ip = pos in {"CO", "BTN"}
            if profile == "nit" and not low_conf:
                four_bet_set = _FOUR_BET_NIT
                call_3bet_set = _CALL_3BET_NIT
            elif profile == "maniac" and not low_conf:
                four_bet_set = _FOUR_BET_MANIAC
                call_3bet_set = _CALL_3BET_MANIAC
            elif profile == "recreational":
                four_bet_set = _FOUR_BET_RECREATIONAL
                call_3bet_set = _CALL_3BET_RECREATIONAL
            else:
                four_bet_set = _FOUR_BET_STANDARD_LATE if pos in {"CO", "BTN", "SB"} else _FOUR_BET_STANDARD_EARLY
                call_3bet_set = _CALL_3BET_STANDARD_IP if is_ip else _CALL_3BET_STANDARD_OOP

            fb_mult = 2.4 if is_ip else 2.7
            stack_chips = stack_bb * big_blind
            fb_size = round(min(stack_chips, max(bet_to_call, big_blind * 8.0) * fb_mult), 2)
            is_short_trap = stack_bb <= 24.0 and bet_to_call >= 0.22 * stack_chips

            if canonical in four_bet_set:
                action = "RAISE"
                if stack_bb <= 28.0:
                    suggested_size = round(stack_chips, 2)
                    suggested_label = f"All-in ({stack_bb:.0f} BB — valor)"
                    line2 = f"Con stack corto ({stack_bb:.0f} BB), mete todas tus fichas (All-in) por valor máximo."
                else:
                    suggested_size = fb_size
                    suggested_label = f"{_fmt_num(fb_size)} (4-Bet {fb_mult:.1f}x su 3-Bet)"
                    line2 = (
                        f"Vuelve a subir (4-Bet) a {_fmt_num(fb_size)} ({fb_mult:.1f}x su 3-Bet) "
                        f"para castigar y jugar por el bote grande por valor."
                    )
                hand_cat = f"Mano de 4-Bet (resubir su 3-Bet): {canonical_es}"
                line1 = (
                    f"Preflop ante 3-Bet desde {pos_es}: {canonical} ({canonical_es}) tiene {equity * 100:.1f}% "
                    f"de probabilidad frente a un rango fuerte de resubida en {prof_name}."
                )
            elif is_short_trap and not is_ip and canonical not in {"JJ", "TT", "AQs"}:
                action = "FOLD"
                suggested_size = None
                suggested_label = None
                hand_cat = f"Trampa de stack corto ({stack_bb:.0f} BB) ante 4-Bet/3-Bet"
                line1 = (
                    f"Con stack corto ({stack_bb:.0f} BB), pagar {_fmt_num(bet_to_call)} con {canonical} "
                    f"compromete >45% de tu caja contra rango fuerte (QQ+, AK)."
                )
                line2 = (
                    f"Con <24 BB evita pagar media caja fuera de posición con manos dominables: "
                    f"haz FOLD disciplinado y guarda tu stack."
                )
            elif canonical in call_3bet_set and not (pot_odds > 0.45 and equity < pot_odds):
                action = "CALL"
                suggested_size = None
                suggested_label = None
                hand_cat = f"Defensa vs 3-Bet (pagar): {canonical_es}"
                line1 = (
                    f"Preflop ante 3-Bet desde {pos_es}: {canonical} ({canonical_es}) suma {equity * 100:.1f}% "
                    f"frente a rango de 3-Bet con Pot Odds de {pot_odds * 100:.1f}%."
                )
                line2 = (
                    f"Iguala (CALL) la resubida para ver el flop con buena jugabilidad "
                    f"sin sobrecomprometer fichas con un 4-Bet."
                )
            else:
                action = "FOLD"
                suggested_size = None
                suggested_label = None
                hand_cat = f"Fuera de defensa ante 3-Bet ({canonical_es})"
                line1 = (
                    f"Preflop ante 3-Bet desde {pos_es}: {canonical} ({canonical_es}) solo tiene {equity * 100:.1f}% "
                    f"frente al rango fuerte del rival que te resubió."
                )
                line2 = (
                    f"Pagar una resubida con mano dominada pierde fichas a largo plazo: "
                    f"retírate disciplinado (FOLD)."
                )
        elif is_rfi:
            # Trust the Read: at low confidence (<70%), avoid wide unverified steals vs suspected Nit
            rfi_set = std_ranges["rfi"] if (low_conf and profile == "nit") else pos_ranges["rfi"]
            rfi_pct = self.range_pcts[t_size]["standard"][pos]["rfi"] if (low_conf and profile == "nit") else pos_pcts["rfi"]
            base_mult = float(prof_meta["open_size_bb"][pos])
            if stack_bb <= 25.0:
                base_mult = min(base_mult, 2.2)
            if limpers is not None:
                extra_limpers = max(0, min(4, int(limpers)))
            elif bet_to_call == 0 and pos != "BB" and pot <= 3.5 * big_blind:
                # Posted missed/live blind in CO/MP creates dead pot without actual limpers
                extra_limpers = 0
            else:
                extra_limpers = max(0, min(4, int((pot - 1.5 * big_blind) // big_blind)))
            open_size = round(min(stack_bb * big_blind, (base_mult + extra_limpers) * big_blind), 2)

            if canonical in rfi_set:
                action = "RAISE"
                suggested_size = open_size
                size_bb = open_size / big_blind
                suggested_label = f"{_fmt_num(open_size)} ({size_bb:.1f} ciegas grandes / BB)"
                hand_cat = f"Mano de apertura (RFI): {canonical_es} — entra en el mejor {rfi_pct:.1f}% desde {pos}"
                line1 = (
                    f"Preflop desde {pos_es}: {canonical} ({canonical_es}) entra en el rango de apertura "
                    f"(RFI: {rfi_pct:.1f}% manos en {prof_name}) con {equity * 100:.1f}% de probabilidad de ganar."
                )
                line2 = (
                    f"Sube (RAISE) a {_fmt_num(open_size)} ({size_bb:.1f} ciegas grandes sobre bote {_fmt_num(pot)}) "
                    f"para tomar la iniciativa y construir bote por valor."
                )
            elif pos == "BB" and bet_to_call == 0:
                action = "CHECK"
                suggested_size = None
                suggested_label = None
                hand_cat = f"Opción gratis en Ciega Grande: {canonical_es}"
                line1 = (
                    f"Preflop desde {pos_es}: {canonical} ({canonical_es}, {equity * 100:.1f}% de probabilidad) "
                    f"no justifica subir por valor (solo top {rfi_pct:.1f}% en {prof_name})."
                )
                line2 = (
                    f"Como no hay apuesta que pagar (0 fichas, Pot Odds 0.0% en bote {_fmt_num(pot)}), "
                    f"pasa gratis (CHECK) y mira el flop sin riesgo."
                )
            else:
                action = "FOLD"
                suggested_size = None
                suggested_label = None
                hand_cat = f"Fuera de rango de apertura ({canonical_es} en {pos})"
                line1 = (
                    f"Preflop desde {pos_es}: {canonical} ({canonical_es}, {equity * 100:.1f}% de probabilidad) "
                    f"queda fuera del rango selectivo de apertura ({rfi_pct:.1f}% manos en {prof_name})."
                )
                line2 = (
                    f"Entrar desde esta posición expone tu mano a quedar dominada (bote {_fmt_num(pot)}): "
                    f"retírate (FOLD) y espera una mejor oportunidad."
                )
        else:
            three_bet_set = pos_ranges["three_bet"]
            call_set = pos_ranges["call"]
            if low_conf:
                # Trust the Read (<70%): stay disciplined without extreme light 3-bets or reckless calls
                if profile == "maniac":
                    three_bet_set = std_ranges["three_bet"] | (pos_ranges["three_bet"] & std_ranges["call"])
                    call_set = std_ranges["call"] | (pos_ranges["three_bet"] - three_bet_set)
                elif profile == "nit":
                    three_bet_set = pos_ranges["three_bet"]
                    call_set = pos_ranges["call"] | (std_ranges["call"] & {"QQ", "JJ", "TT", "AQs", "AJs", "KQs", "AQo"})
            tb_pct = pos_pcts["three_bet"]
            call_pct = pos_pcts["call"]
            is_ip = pos in {"CO", "BTN"}
            tb_mult = float(prof_meta["three_bet_mult_ip"] if is_ip else prof_meta["three_bet_mult_oop"])
            stack_chips = stack_bb * big_blind
            if open_raise_to is not None and open_raise_to > 0:
                villain_open = max(float(open_raise_to), 2.0 * big_blind)
            elif pos == "BB" and bet_to_call <= 1.5 * big_blind:
                villain_open = max(2.0 * big_blind, bet_to_call + big_blind)
            elif pos == "SB" and bet_to_call <= 1.75 * big_blind:
                villain_open = max(2.0 * big_blind, bet_to_call + 0.5 * big_blind)
            else:
                villain_open = max(bet_to_call, 2.0 * big_blind)
            squeeze_extra = max(
                0,
                min(3, int(round((pot - 1.5 * big_blind - villain_open) / max(villain_open, big_blind)))),
            )
            tb_size = round(min(stack_chips, villain_open * tb_mult + squeeze_extra * villain_open), 2)
            is_oversized_open = villain_open >= 4.5 * big_blind
            tight_call_set = _CALL_3BET_STANDARD_IP if is_ip else _CALL_3BET_STANDARD_OOP
            oversized_call_ok = (
                canonical in tight_call_set
                or (
                    canonical in call_set
                    and equity >= pot_odds + 0.04
                    and stack_bb >= (villain_open / big_blind) * 15.0
                )
            )
            short_jam_set = {"AA", "KK", "QQ", "JJ", "TT", "AKs", "AKo", "AQs"}
            short_flat_set = {"KQs", "AJs", "ATs", "KJs", "QJs", "JTs", "99", "88", "77", "AQo"}

            if stack_bb <= 18.0 and canonical in short_jam_set:
                action = "RAISE"
                suggested_size = round(stack_chips, 2)
                suggested_label = f"All-in ({stack_bb:.0f} BB — Push por valor)"
                hand_cat = f"All-in Directo con stack corto ({stack_bb:.0f} BB): {canonical_es}"
                line1 = (
                    f"Con solo {stack_bb:.0f} BB en {pos_es}, {canonical} ({canonical_es}, {equity * 100:.1f}%) "
                    f"NO debe hacer 3-Bet pequeño ni solo pagar."
                )
                line2 = (
                    f"Mete All-in directo ({_fmt_num(suggested_size)}): cobras el bote muerto si foldean "
                    f"o vas por delante/flip con todo tu stack sin quedar atrapado en el flop."
                )
            elif stack_bb <= 20.0 and canonical in short_flat_set and canonical in three_bet_set:
                action = "CALL"
                suggested_size = None
                suggested_label = None
                hand_cat = f"Pago disciplinado con stack corto ({stack_bb:.0f} BB): {canonical_es}"
                line1 = (
                    f"Con {stack_bb:.0f} BB, hacer 3-Bet con {canonical} compromete ~25–30% de tu caja "
                    f"y te deja atrapado si el rival mete 4-Bet con QQ+/AK."
                )
                line2 = (
                    f"Iguala barato (CALL {_fmt_num(bet_to_call)}) para ver el flop con buena jugabilidad "
                    f"sin arriesgar toda tu caja preflop."
                )
            elif canonical in three_bet_set:
                action = "RAISE"
                suggested_size = tb_size
                suggested_label = f"{_fmt_num(tb_size)} ({tb_mult:.1f}x la subida rival)"
                hand_cat = f"Mano de resubida (3-Bet): {canonical_es} — top {tb_pct:.1f}% en {pos}"
                line1 = (
                    f"Preflop desde {pos_es}: {canonical} ({canonical_es}) entra en rango de resubida "
                    f"(3-Bet: {tb_pct:.1f}% en {prof_name}) con {equity * 100:.1f}% de probabilidad vs {pot_odds * 100:.1f}% requerido."
                )
                line2 = (
                    f"Resube (3-Bet) a {_fmt_num(tb_size)} ({tb_mult:.1f}x la subida rival de {_fmt_num(villain_open)}) "
                    f"para castigar y aislar con ventaja matemática."
                )
            elif canonical in call_set and not (pot_odds > 0.44 and equity < pot_odds) and (not is_oversized_open or oversized_call_ok):
                action = "CALL"
                suggested_size = None
                suggested_label = None
                hand_cat = f"Mano para igualar (CALL): {canonical_es} — rango {call_pct:.1f}%"
                line1 = (
                    f"Preflop desde {pos_es}: {canonical} ({canonical_es}) entra en el rango de igualar "
                    f"({call_pct:.1f}% en {prof_name}) con {equity * 100:.1f}% de probabilidad y precio de bote {pot_odds * 100:.1f}%."
                )
                line2 = (
                    f"Iguala (CALL) {_fmt_num(bet_to_call)} en bote de {_fmt_num(pot)} para ver el flop "
                    f"con buena jugabilidad y potencial de ganancia futura."
                )
            else:
                action = "FOLD"
                suggested_size = None
                suggested_label = None
                hand_cat = f"Fuera de rango frente a subida ({canonical_es})"
                line1 = (
                    f"Preflop desde {pos_es}: {canonical} ({canonical_es}, {equity * 100:.1f}% de probabilidad) "
                    f"no entra en resubida ({tb_pct:.1f}%) ni en igualar ({call_pct:.1f}%) en {prof_name}."
                )
                line2 = (
                    f"Pagar {_fmt_num(bet_to_call)} por bote {_fmt_num(pot)} (exige {pot_odds * 100:.1f}% de éxito) "
                    f"es poco rentable ante una subida: retírate (FOLD)."
                )

        # If calling puts Hero all-in (0 chips behind), Hero physically cannot raise
        if bet_to_call > 0 and bet_to_call >= stack_bb * big_blind - 1e-6 and action == "RAISE":
            action = "CALL"
            suggested_size = None
            suggested_label = "All-in (igualar resto de tu caja)"

        three_layer = compute_three_layer_decision(
            street="PREFLOP",
            pot=pot,
            bet_to_call=bet_to_call,
            big_blind=big_blind,
            equity=equity,
            pot_odds=pot_odds,
            hand_strength=hand_strength,
            rank_class=9,
            is_unpaired_air=False,
            has_strong_draw=False,
            draw_outs=0,
            is_top_or_overpair=False,
            raise_level=0,
            hero_cards=hero_cards,
            board_cards=(),
            base_action=action,
            base_size=suggested_size,
            base_size_label=suggested_label,
            profile=profile,
            bayesian_pool=bayesian_pool,
            read_confidence=read_confidence,
        )

        if low_conf:
            line2 = f"{line2} (Confianza {round(read_confidence * 100)}%: ajuste moderado hasta confirmar al rival)."

        explanation = f"{line1}\n{line2}"
        verdict_audit = audit_verdict(
            street="PREFLOP",
            action=action,
            suggested_size=suggested_size,
            pot=pot,
            bet_to_call=bet_to_call,
            equity=equity,
            pot_odds=pot_odds,
            ev_call=ev_call,
            implied_odds_bonus=0.0,
            stack_bb=stack_bb,
            big_blind=big_blind,
            explanation=explanation,
        )

        button_order = _build_button_order(
            street="PREFLOP",
            action=action,
            suggested_size=suggested_size,
            suggested_label=suggested_label,
            pot=pot,
            bet_to_call=bet_to_call,
            big_blind=big_blind,
            is_rfi=is_rfi,
            is_vs_3bet=is_vs_3bet,
        )
        plan_b = _build_preflop_plan_b(
            action=action,
            suggested_label=suggested_label,
            canonical=canonical,
            pos=pos,
            profile=profile,
            low_conf=low_conf,
            stack_bb=stack_bb,
            is_rfi=is_rfi,
            is_vs_3bet=is_vs_3bet,
            is_vs_5bet=is_vs_5bet,
        )

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return AdviceResult(
            action=action,
            action_es=ACTION_LABELS_ES[action],
            suggested_size=suggested_size,
            suggested_size_label=suggested_label,
            explanation=explanation,
            street="PREFLOP",
            canonical_hand=canonical,
            canonical_hand_es=canonical_es,
            hand_category=hand_cat,
            hand_strength=hand_strength,
            equity=equity,
            win_rate=win_rate,
            tie_rate=tie_rate,
            pot_odds=pot_odds,
            implied_odds_bonus=0.0,
            ev_call=ev_call,
            position=pos,
            position_es=pos_es,
            table_profile=profile,
            table_size=t_size,
            num_opponents=num_opponents,
            memory_summary=None,
            elapsed_ms=elapsed_ms,
            three_layer=three_layer,
            stack_bb=round(stack_bb, 1),
            spr=round((stack_bb * big_blind) / max(pot, big_blind), 2),
            outs_detail=None,
            audit=verdict_audit,
            read_confidence=round(read_confidence, 2),
            button_order=button_order,
            plan_b=plan_b,
            remaining_stack_bb=round(stack_bb, 1),
        )

    def _advise_postflop(
        self,
        *,
        hero_cards: Sequence[str],
        board_cards: Sequence[str],
        canonical: str,
        canonical_es: str,
        street: str,
        pos: str,
        pot: float,
        bet_to_call: float,
        profile: str,
        t_size: str,
        num_opponents: int,
        big_blind: float,
        raise_level: int,
        prior_reraise: bool,
        memory_summary: str | None,
        implied_odds: bool | None,
        bayesian_pool: dict[str, Any] | None,
        stack_bb: float,
        remaining_stack_bb: float | None = None,
        auto_stack_deduct: bool = False,
        use_subgame_solver: bool = True,
        use_pluribus_shield: bool = True,
        villain_range_str: str | None = None,
        iterations: int = 2000,
        read_confidence: float,
        equity: float,
        win_rate: float,
        tie_rate: float,
        pot_odds: float,
        ev_call: float,
        t0: float,
    ) -> AdviceResult:
        analysis = analyze_postflop_hand(hero_cards, board_cards)
        texture = analyze_board_texture(board_cards)
        wetness = float(texture["wetness"])
        prof_name = PROFILE_NAMES_ES.get(profile, "mesa normal")
        pos_es = POSITION_LABELS_ES[pos]
        base_pot = max(pot, big_blind)
        eff_stack_bb = compute_remaining_stack_bb(
            starting_stack_bb=stack_bb,
            pot=pot,
            bet_to_call=bet_to_call,
            big_blind=big_blind,
            street=street,
            num_opponents=num_opponents,
            remaining_stack_bb=remaining_stack_bb,
            auto_deduct=auto_stack_deduct,
        )
        stack_chips = eff_stack_bb * big_blind
        spr = round(stack_chips / base_pot, 2)
        facing_raise = raise_level >= 1
        facing_4bet = raise_level >= 2
        conf = _clamp_confidence(read_confidence, profile)
        is_multiway = num_opponents >= 2
        is_crowd = num_opponents >= 3
        hero_is_ip = pos in {"BTN", "CO"}

        # Implied odds bonus only before River, when holding a strong draw at a reasonable price (none vs 4-bet all-in)
        if bet_to_call <= 0 or street == "RIVER" or implied_odds is False or facing_4bet:
            implied_bonus = 0.0
        elif implied_odds is True:
            implied_bonus = 0.05 if profile == "recreational" else 0.025
        elif analysis.has_strong_draw and bet_to_call <= 0.75 * max(pot, 0.01):
            # Multiway non-nut draws carry reverse implied odds discount
            mw_disc = 0.65 if is_crowd else (0.85 if is_multiway else 1.0)
            implied_bonus = (0.045 if profile == "recreational" else 0.02) * mw_disc
        else:
            implied_bonus = 0.0

        # Equity Realization & Multiway Burden-of-Defense Shield (Pluribus multiway discipline):
        # Against 2 or 3+ active opponents, bettors bluff dramatically less and fragile pairs bleed EV.
        realization = 1.0
        if bet_to_call > 0:
            if not use_pluribus_shield:
                if street in {"FLOP", "TURN"}:
                    if num_opponents >= 2:
                        realization = (0.86 if street == "FLOP" else 0.90) if (analysis.rank_class >= 8 and not analysis.has_strong_draw) else 0.96
                    elif pos in {"SB", "BB", "UTG", "MP"} and analysis.rank_class >= 8 and not analysis.has_strong_draw and not analysis.is_top_or_overpair:
                        realization = 0.92
            elif street in {"FLOP", "TURN"}:
                if is_crowd:
                    if analysis.rank_class >= 8 and not analysis.has_strong_draw and not analysis.is_top_or_overpair:
                        realization = 0.76 if street == "FLOP" else 0.80
                    elif analysis.rank_class >= 8 and not analysis.has_strong_draw:
                        realization = 0.86 if street == "FLOP" else 0.90
                    else:
                        realization = 0.95
                elif is_multiway:
                    if analysis.rank_class >= 8 and not analysis.has_strong_draw and not analysis.is_top_or_overpair:
                        realization = 0.83 if street == "FLOP" else 0.88
                    elif analysis.rank_class >= 8 and not analysis.has_strong_draw:
                        realization = 0.86 if street == "FLOP" else 0.90
                    else:
                        realization = 0.96
                elif pos in {"SB", "BB", "UTG", "MP"} and analysis.rank_class >= 8 and not analysis.has_strong_draw and not analysis.is_top_or_overpair:
                    realization = 0.92
            elif street == "RIVER" and is_multiway and analysis.rank_class >= 8 and not analysis.is_top_or_overpair:
                realization = 0.86 if is_crowd else 0.92
            # Scare-card arrival penalty when facing a bet with an unimproved weak/medium 1-pair hand
            if use_pluribus_shield and (texture["scare_completed_flush"] or texture["scare_completed_straight"]) and analysis.rank_class >= 8 and not analysis.has_strong_draw and not analysis.is_top_or_overpair:
                realization *= 0.94
            # Extreme board danger (4-flush or simultaneous 3-flush + 4-straight): bare 1-pair (even overpair) degrades to bluff-catcher
            if (
                use_pluribus_shield
                and analysis.rank_class >= 8
                and not analysis.has_strong_draw
                and (texture["is_four_flush"] or (texture["is_monotone"] and texture["four_to_straight"]))
            ):
                realization *= 0.85 if profile in {"nit", "recreational"} else 0.92

        realized_equity = equity * realization
        # Profile-aware postflop exploit margin damped by Trust-the-Read confidence
        profile_call_shift = 0.0
        if bet_to_call > 0:
            if profile == "nit":
                # Nits massively under-bluff postflop: demand higher equity before paying off
                base_pen = 0.08 if (street in {"TURN", "RIVER"} or facing_raise) else 0.05
                profile_call_shift = -base_pen * conf
            elif profile == "maniac":
                # Maniacs heavily over-bluff: defend pairs and strong Ace-high more often
                if analysis.rank_class <= 8 or (analysis.rank_class == 9 and num_opponents == 1):
                    base_bon = 0.06 if (street in {"TURN", "RIVER"} and not facing_4bet) else 0.04
                    profile_call_shift = base_bon * conf

        effective_equity = realized_equity + implied_bonus + profile_call_shift
        edge_pct = (equity - pot_odds) * 100.0

        hero_norm_ranks = [normalize_card(c)[0] for c in hero_cards]
        board_norm_ranks = {normalize_card(c)[0] for c in board_cards}
        hero_rank_indices = [RANK_TO_IDX[r] for r in hero_norm_ranks]
        has_ace_high = 12 in hero_rank_indices
        max_hero_rank = max(hero_rank_indices)
        hero_has_own_pair = (
            hero_norm_ranks[0] == hero_norm_ranks[1]
            or hero_norm_ranks[0] in board_norm_ranks
            or hero_norm_ranks[1] in board_norm_ranks
        )
        is_unpaired_air = analysis.rank_class == 9 or (analysis.rank_class == 8 and not hero_has_own_pair)

        if bet_to_call == 0:
            if profile == "recreational":
                if equity >= 0.65 and (not is_unpaired_air or analysis.draw_outs >= 12):
                    size = round(base_pot * 0.80, 2)
                    action = "RAISE"
                    suggested_size = size
                    suggested_label = f"{_fmt_num(size)} (80% del bote)"
                    line1 = (
                        f"{street}: Tu mano ({analysis.category_es}) tiene {equity * 100:.1f}% de probabilidad de ganar "
                        f"(fuerza {analysis.hand_strength * 100:.1f}%) contra {num_opponents} rival(es)."
                    )
                    line2 = (
                        f"Ante {prof_name}, apuesta fuerte por valor: sube a {_fmt_num(size)} "
                        f"(80% del bote de {_fmt_num(pot)}) porque suelen pagar con manos peores."
                    )
                elif equity >= 0.54 and (
                    (analysis.rank_class <= 8 and not is_unpaired_air)
                    or analysis.draw_outs >= 12
                ):
                    size = round(base_pot * 0.65, 2)
                    action = "RAISE"
                    suggested_size = size
                    suggested_label = f"{_fmt_num(size)} (65% del bote)"
                    line1 = (
                        f"{street}: Tu mano ({analysis.category_es}) alcanza {equity * 100:.1f}% de probabilidad de ganar "
                        f"(fuerza {analysis.hand_strength * 100:.1f}%) sin apuesta previa."
                    )
                    line2 = (
                        f"Saca valor contra jugadores pagadores apostando {_fmt_num(size)} "
                        f"(65% del bote de {_fmt_num(pot)})."
                    )
                else:
                    action = "CHECK"
                    suggested_size = None
                    suggested_label = None
                    line1 = (
                        f"{street}: Tu mano ({analysis.category_es}) tiene {equity * 100:.1f}% de probabilidad de ganar "
                        f"(fuerza {analysis.hand_strength * 100:.1f}%) en un bote de {_fmt_num(pot)}."
                    )
                    line2 = (
                        f"Contra {prof_name} los faroles no funcionan porque rara vez se retiran: "
                        f"pasa gratis (CHECK) y controla el bote."
                    )
            elif profile == "nit":
                # Nits fold ~63-71% on Flop/Turn: attack unclaimed pots smaller/wider, value-bet medium cleanly
                nit_stab_eq = _lerp(0.54, 0.36, conf)
                if equity >= 0.68 and not is_unpaired_air:
                    size = round(base_pot * 0.60, 2)
                    action = "RAISE"
                    suggested_size = size
                    suggested_label = f"{_fmt_num(size)} (60% del bote)"
                    line1 = (
                        f"{street}: Tu mano ({analysis.category_es}) domina con {equity * 100:.1f}% frente a {prof_name}."
                    )
                    line2 = (
                        f"Apuesta {_fmt_num(size)} (60% del bote) para cobrar valor sin espantar a un rival tan cerrado."
                    )
                elif (
                    (equity >= 0.50 and not is_unpaired_air)
                    or (street in {"FLOP", "TURN"} and num_opponents == 1 and (analysis.draw_outs >= 4 or equity >= nit_stab_eq))
                ):
                    size = round(base_pot * 0.45, 2)
                    action = "RAISE"
                    suggested_size = size
                    suggested_label = f"{_fmt_num(size)} (45% del bote — presión a Nit)"
                    line1 = (
                        f"{street}: Nadie apostó contra {prof_name} ({analysis.category_es}, {equity * 100:.1f}%)."
                    )
                    line2 = (
                        f"Un jugador muy cerrado se tira demasiado cuando falla la mesa: apuesta {_fmt_num(size)} (45%) para llevarte el bote barato."
                    )
                else:
                    action = "CHECK"
                    suggested_size = None
                    suggested_label = None
                    line1 = (
                        f"{street}: Tu mano ({analysis.category_es}) tiene {equity * 100:.1f}% en bote de {_fmt_num(pot)}."
                    )
                    line2 = (
                        f"Pasa gratis (CHECK) y ahorra fichas sin forzar el bote contra {prof_name}."
                    )
            elif profile == "maniac":
                # Maniacs over-bluff when checked to: value-bet strong hands big, check medium bluff-catchers to induce!
                if equity >= 0.66 and not is_unpaired_air:
                    size = round(base_pot * 0.78, 2)
                    action = "RAISE"
                    suggested_size = size
                    suggested_label = f"{_fmt_num(size)} (78% del bote — valor)"
                    line1 = (
                        f"{street}: Tu mano ({analysis.category_es}) domina con {equity * 100:.1f}% contra {prof_name}."
                    )
                    line2 = (
                        f"Apuesta fuerte {_fmt_num(size)} (78%): un maníaco paga y resube con mucho menos."
                    )
                elif analysis.has_strong_draw and equity >= 0.45 and num_opponents == 1:
                    size = round(base_pot * 0.55, 2)
                    action = "RAISE"
                    suggested_size = size
                    suggested_label = f"{_fmt_num(size)} (55% del bote)"
                    line1 = (
                        f"{street}: Proyecto muy fuerte ({analysis.category_es}, {equity * 100:.1f}%) contra {prof_name}."
                    )
                    line2 = (
                        f"Construye bote apostando {_fmt_num(size)} (55%) con mucha probabilidad de mejorar."
                    )
                else:
                    action = "CHECK"
                    suggested_size = None
                    suggested_label = None
                    line1 = (
                        f"{street}: Tu mano ({analysis.category_es}) tiene {equity * 100:.1f}% frente a {prof_name}."
                    )
                    line2 = (
                        f"Pasa gratis (CHECK) para controlar el bote y dejar que el rival hiper-agresivo farolee solo."
                    )
            else:
                if equity >= 0.68 and not is_unpaired_air:
                    size = round(base_pot * 0.70, 2)
                    action = "RAISE"
                    suggested_size = size
                    suggested_label = f"{_fmt_num(size)} (70% del bote)"
                    line1 = (
                        f"{street}: Tu mano ({analysis.category_es}) domina con {equity * 100:.1f}% de probabilidad de ganar "
                        f"(fuerza {analysis.hand_strength * 100:.1f}%) frente a {num_opponents} rival(es)."
                    )
                    line2 = (
                        f"Apuesta por valor para agrandar el bote: sube a {_fmt_num(size)} "
                        f"(70% del bote de {_fmt_num(pot)})."
                    )
                elif (
                    (equity >= 0.54 and analysis.is_top_or_overpair)
                    or (equity >= 0.62 and not is_unpaired_air)
                    or (analysis.has_strong_draw and equity >= 0.36 and num_opponents <= 2)
                ):
                    size = round(base_pot * 0.55, 2)
                    action = "RAISE"
                    suggested_size = size
                    suggested_label = f"{_fmt_num(size)} (55% del bote)"
                    motive = "semi-farol (puedes ganar si se retiran o completando tu proyecto)" if is_unpaired_air else "valor y protección"
                    line1 = (
                        f"{street}: Tu mano ({analysis.category_es}) tiene {equity * 100:.1f}% de probabilidad de ganar "
                        f"({analysis.draw_outs} cartas útiles de mejora) en {prof_name}."
                    )
                    line2 = (
                        f"Presiona por {motive} apostando {_fmt_num(size)} "
                        f"(55% del bote de {_fmt_num(pot)})."
                    )
                else:
                    action = "CHECK"
                    suggested_size = None
                    suggested_label = None
                    line1 = (
                        f"{street}: Tu mano ({analysis.category_es}) tiene {equity * 100:.1f}% de probabilidad de ganar "
                        f"(fuerza {analysis.hand_strength * 100:.1f}%) en bote de {_fmt_num(pot)}."
                    )
                    line2 = (
                        f"Sin apuesta rival (0%), controla el tamaño del bote y pasa gratis (CHECK) "
                        f"para no inflar el bote con mano media/débil."
                    )
        else:
            # Facing a 4-Bet / All-in postflop: rivals rarely 4-bet shove postflop without Two Pair+,
            # Set, Straight or Flush; fold single pairs/high card unless pot-committed (very low pot odds)
            single_pair_4bet_fold = (
                facing_4bet
                and analysis.rank_class >= 8
                and pot_odds >= (0.25 if profile == "recreational" else 0.35)
            )
            # Pure unimproved air (High Card or playing only a board pair with no strong draw)
            # facing a real postflop bet: vs a betting villain range, calling with air is -EV.
            pure_air_fold = is_unpaired_air and not (profile == "maniac" and conf >= 0.70 and has_ace_high and pot_odds <= 0.30 and num_opponents == 1) and (
                (street in {"TURN", "RIVER"} and not analysis.has_strong_draw and not has_ace_high and pot_odds >= 0.16)
                or (street in {"TURN", "RIVER"} and not analysis.has_strong_draw and has_ace_high and pot_odds >= 0.28 and equity < pot_odds + 0.12)
                or (street == "FLOP" and analysis.draw_outs < 4 and not has_ace_high and num_opponents >= 2 and pot_odds >= 0.16)
                or (street == "FLOP" and analysis.draw_outs < 4 and not has_ace_high and pot_odds >= 0.22)
                or (street == "FLOP" and analysis.draw_outs < 4 and has_ace_high and pot_odds >= 0.28 and equity < pot_odds + 0.12)
            )
            # Nit postflop raise/big-bet discipline: one-pair hands bleed massive money paying off a Nit's heavy aggression
            nit_agg_fold = (
                profile == "nit"
                and conf >= 0.70
                and analysis.rank_class >= 8
                and not analysis.has_strong_draw
                and (
                    (facing_raise and pot_odds >= 0.22 and equity < pot_odds + 0.14)
                    or (street in {"TURN", "RIVER"} and pot_odds >= 0.30 and not analysis.is_top_or_overpair and equity < pot_odds + 0.10)
                )
            )
            if effective_equity < pot_odds or single_pair_4bet_fold or pure_air_fold or nit_agg_fold:
                action = "FOLD"
                suggested_size = None
                suggested_label = None
                imp_txt = (
                    f"ni sumando +{implied_bonus * 100:.1f}% de ganancias futuras"
                    if implied_bonus > 0
                    else "sin ganancias futuras / odds implícitas"
                )
                ctx = "Ante 4-Bet / All-in rival (rango monstruo)" if facing_4bet else ("Ante resubida rival (rango fuerte)" if facing_raise else f"{street}")
                if single_pair_4bet_fold:
                    line1 = (
                        f"{ctx}: Aunque {analysis.category_es} marca {equity * 100:.1f}% ante rango preflop, "
                        f"un 4-Bet/All-in en {street} representa Doble pareja, Trío/Set o mejor (pide {pot_odds * 100:.1f}%)."
                    )
                    line2 = (
                        f"Con una sola pareja vas casi siempre dominado ante fuerza extrema en {street}: "
                        f"haz FOLD disciplinado y protege tu stack."
                    )
                elif nit_agg_fold:
                    line1 = (
                        f"{ctx} contra {prof_name}: Un jugador muy cerrado casi nunca apuesta/resube fuerte de farol "
                        f"en {street} (tu {analysis.category_es} suele ir dominada frente a Doble pareja o Trío)."
                    )
                    line2 = (
                        f"Pagarle manos monstruosas a un Nit es la fuga más cara del póker: haz FOLD disciplinado."
                    )
                elif pure_air_fold:
                    line1 = (
                        f"{ctx}: Solo llevas {analysis.category_es} sin pareja ni proyecto frente a una apuesta real "
                        f"(el bote pide {pot_odds * 100:.1f}%)."
                    )
                    line2 = (
                        f"Un rival que apuesta en {street} rara vez tiene menos que una pareja o proyecto: "
                        f"haz FOLD disciplinado y guarda tus fichas."
                    )
                else:
                    line1 = (
                        f"{ctx}: Tu probabilidad ({equity * 100:.1f}%) no compensa el mínimo del bote "
                        f"({pot_odds * 100:.1f}%, margen {edge_pct:+.1f}% {imp_txt}, {analysis.category_es})."
                    )
                    line2 = (
                        f"Contra fuerza extrema en {street}, igualar arriesga demasiado (EV {ev_call:+.2f}): retírate (FOLD)."
                        if facing_4bet
                        else f"Igualar {_fmt_num(bet_to_call)} por bote {_fmt_num(pot)} tiene EV {ev_call:+.2f} "
                        f"(pierdes {abs(ev_call):.2f} fichas en promedio): retírate (FOLD)."
                    )
            else:
                if facing_4bet:
                    should_raise_rec = profile == "recreational" and equity >= 0.75 and analysis.rank_class <= 6
                    should_raise_std = profile in {"standard", "nit", "maniac"} and equity >= 0.72 and analysis.rank_class <= 6
                elif facing_raise or prior_reraise:
                    should_raise_rec = profile == "recreational" and equity >= 0.74 and analysis.rank_class <= 7
                    should_raise_std = (
                        (profile == "standard" and ((equity >= 0.72 and analysis.rank_class <= 7) or (street == "FLOP" and analysis.draw_outs >= 12 and equity >= 0.50)))
                        or (profile == "nit" and equity >= 0.78 and analysis.rank_class <= 6)
                        or (profile == "maniac" and equity >= 0.74 and analysis.rank_class <= 7)
                    )
                else:
                    should_raise_rec = profile == "recreational" and equity >= 0.72 and analysis.rank_class <= 8
                    should_raise_std = (
                        (profile == "standard" and (equity >= 0.70 or (street == "FLOP" and analysis.draw_outs >= 12 and equity >= 0.45 and bet_to_call <= 0.6 * max(pot, 0.01))))
                        or (profile == "nit" and equity >= 0.76 and analysis.rank_class <= 7)
                        or (profile == "maniac" and equity >= 0.78 and analysis.rank_class <= 7)
                    )

                if should_raise_rec or should_raise_std:
                    if facing_4bet:
                        size = round(max(bet_to_call * 2.2, (pot + bet_to_call) * 0.8), 2)
                        action = "RAISE"
                        suggested_size = size
                        suggested_label = "All-in (valor máximo)"
                        line1 = (
                            f"Ante 4-Bet / All-in rival: Tu {analysis.category_es} domina con {equity * 100:.1f}% "
                            f"incluso frente al rango más fuerte (pide {pot_odds * 100:.1f}%)."
                        )
                        line2 = f"Ve All-in por valor máximo (EV directo de solo igualar: {ev_call:+.2f} fichas)."
                    elif should_raise_rec:
                        mult = 2.6 if facing_raise else 3.2
                        size = round(max(bet_to_call * mult, (pot + bet_to_call) * 0.75), 2)
                        action = "RAISE"
                        suggested_size = size
                        suggested_label = f"{_fmt_num(size)} ({size / bet_to_call:.1f}x la resubida)" if facing_raise else f"{_fmt_num(size)} ({size / bet_to_call:.1f}x la apuesta rival)"
                        ctx = "Ante resubida rival" if facing_raise else f"{street}"
                        line1 = (
                            f"{ctx}: Tu probabilidad ({equity * 100:.1f}%) domina incluso el rango fuerte del rival "
                            f"(mínimo {pot_odds * 100:.1f}%, ventaja {edge_pct:+.1f}% con {analysis.category_es})."
                        )
                        line2 = (
                            f"Aprovecha que paga de más subiendo a {_fmt_num(size)} "
                            f"(ganancia esperada de solo igualar: {ev_call:+.2f} fichas)."
                        )
                    else:
                        mult = 2.5 if facing_raise else 2.8
                        size = round(max(bet_to_call * mult, (pot + bet_to_call) * 0.65), 2)
                        action = "RAISE"
                        suggested_size = size
                        suggested_label = f"{_fmt_num(size)} ({size / bet_to_call:.1f}x la resubida)" if facing_raise else f"{_fmt_num(size)} ({size / bet_to_call:.1f}x la apuesta rival)"
                        ctx = "Ante resubida rival" if facing_raise else f"{street}"
                        line1 = (
                            f"{ctx}: Tu probabilidad ({equity * 100:.1f}%) supera claramente el mínimo del bote "
                            f"({pot_odds * 100:.1f}%, ventaja {edge_pct:+.1f}% con {analysis.category_es})."
                        )
                        line2 = (
                            f"Juega agresivo resubiendo a {_fmt_num(size)} sobre {_fmt_num(bet_to_call)} "
                            f"(EV base de igualar: {ev_call:+.2f} fichas)."
                        )
                else:
                    action = "CALL"
                    suggested_size = None
                    suggested_label = None
                    imp_note = (
                        f" (+{implied_bonus * 100:.1f}% por ganancias futuras si completas)"
                        if implied_bonus > 0 and equity < pot_odds
                        else ""
                    )
                    ctx = "Ante 4-Bet / All-in rival" if facing_4bet else ("Ante resubida rival (rango fuerte)" if facing_raise else f"{street}")
                    line1 = (
                        f"{ctx}: Tu probabilidad ({equity * 100:.1f}%{imp_note}) cubre el mínimo del bote "
                        f"({pot_odds * 100:.1f}%, margen {edge_pct:+.1f}% con {analysis.category_es})."
                    )
                    line2 = (
                        f"Iguala (CALL) {_fmt_num(bet_to_call)} para controlar el bote sin inflarlo de más "
                        f"(EV directo: {ev_call:+.2f} en {prof_name})."
                    )

        # If calling puts Hero all-in (0 chips behind), Hero physically cannot raise
        if bet_to_call > 0 and bet_to_call >= stack_chips - 1e-6 and action == "RAISE":
            action = "CALL"
            suggested_size = None
            suggested_label = "All-in (igualar resto de tu caja)"

        # --- PLURIBUS MULTIWAY SHIELD & BOARD-DANGER ENGINE (Flop / Turn / River) ---
        if use_pluribus_shield and bet_to_call <= 0:
            # 1. Multiway bluff & thin-stab suppression (2+ and 3+ opponents; fair share is 33% 3-way, 25% 4-way)
            if is_crowd and action == "RAISE":
                if (is_unpaired_air and analysis.draw_outs < 12) or (not is_unpaired_air and not analysis.is_top_or_overpair and equity < 0.44 and analysis.draw_outs < 12):
                    action = "CHECK"
                    suggested_size = None
                    suggested_label = None
                    line2 = (
                        f"Con {num_opponents} rivales activos en el bote los faroles y parejas flojas pierden dinero: "
                        f"pasa gratis (CHECK) y controla el bote."
                    )
            elif is_multiway and action == "RAISE":
                if (is_unpaired_air and analysis.draw_outs < 9) or (not is_unpaired_air and not analysis.is_top_or_overpair and equity < 0.48 and analysis.draw_outs < 9):
                    action = "CHECK"
                    suggested_size = None
                    suggested_label = None
                    line2 = (
                        f"En bote de 3 jugadores evita presionar sin pareja fuerte ni proyecto sólido: "
                        f"pasa gratis (CHECK) y mira la siguiente carta."
                    )

            # 2. Scare-card arrival brake on Turn/River for unprotected non-overpair weak/medium One-Pair hands
            if (
                action == "RAISE"
                and street in {"TURN", "RIVER"}
                and (texture["scare_completed_flush"] or texture["scare_completed_straight"])
                and analysis.rank_class == 8
                and not analysis.is_top_or_overpair
                and not analysis.has_strong_draw
                and equity < 0.56
            ):
                action = "CHECK"
                suggested_size = None
                suggested_label = None
                scare_note = texture["scare_arrival"] or "Se completó proyecto en la mesa"
                line2 = f"{scare_note}: con pareja media frena y pasa gratis (CHECK) para controlar el bote."

            # 3. Dynamic two-tone wet-board protection sizing (never oversize on monotone/4-straight or vs Maniacs)
            if (
                action == "RAISE"
                and suggested_size is not None
                and not is_unpaired_air
                and analysis.is_top_or_overpair
                and analysis.rank_class in {6, 7, 8}
                and wetness >= 0.48
                and not texture["is_monotone"]
                and not texture["four_to_straight"]
                and profile not in {"maniac", "nit"}
                and (street == "FLOP" or is_multiway)
            ):
                cur_frac = suggested_size / base_pot
                boost = 0.12 if wetness >= 0.58 else 0.08
                if is_multiway:
                    boost += 0.04
                cap_frac = (0.95 if is_multiway else 0.80) if profile == "recreational" else 0.75
                target_frac = min(cap_frac, cur_frac + boost)
                if target_frac > cur_frac + 0.03:
                    new_sz = round(base_pot * target_frac, 2)
                    suggested_size = new_sz
                    pct_lbl = int(round(target_frac * 100))
                    suggested_label = f"{_fmt_num(new_sz)} ({pct_lbl}% del bote — protección)"
                    line2 = (
                        f"{texture['label_es']}: sube fuerte a {_fmt_num(new_sz)} ({pct_lbl}% del bote) "
                        f"para cobrar caro a los proyectos antes de la siguiente carta."
                    )

        three_layer = compute_three_layer_decision(
            street=street,
            pot=pot,
            bet_to_call=bet_to_call,
            big_blind=big_blind,
            equity=equity,
            pot_odds=pot_odds,
            hand_strength=analysis.hand_strength,
            rank_class=analysis.rank_class,
            is_unpaired_air=is_unpaired_air,
            has_strong_draw=analysis.has_strong_draw,
            draw_outs=analysis.draw_outs,
            is_top_or_overpair=analysis.is_top_or_overpair,
            raise_level=raise_level,
            hero_cards=hero_cards,
            board_cards=board_cards,
            base_action=action,
            base_size=suggested_size,
            base_size_label=suggested_label,
            profile=profile,
            bayesian_pool=bayesian_pool,
            read_confidence=conf,
        )

        # When Bayesian Pool evidence is provided & armed (|z| clears noise), apply Layer-3 calibrated exploit
        # (Respecting multiway anti-bluff shield: never fire pure air bluffs into 2+ opponents!)
        l3 = three_layer["layer3_exploit"]
        if bayesian_pool is not None and l3["armed"]:
            allow_l3 = not (is_multiway and bet_to_call <= 0 and l3["action"] == "RAISE" and is_unpaired_air and analysis.draw_outs < 9)
            if allow_l3 and (l3["action"] != action or (l3["size"] is not None and l3["size"] != suggested_size)):
                action = l3["action"]
                suggested_size = l3["size"]
                suggested_label = l3["size_label"]
                line2 = l3["reason_es"]

        # --- REAL-TIME DEPTH-LIMITED TURN & EXACT MULTI-SIZE RIVER SUBGAME SOLVER (Heads-Up 1v1) ---
        subgame_info: dict[str, Any] | None = None
        if use_subgame_solver and num_opponents == 1 and street == "TURN":
            subgame_info = solve_turn_depth_limited(
                hero_cards=hero_cards,
                board_cards=board_cards,
                pot=base_pot,
                bet_to_call=bet_to_call,
                effective_stack=stack_chips,
                equity=equity,
                rank_class=analysis.rank_class,
                is_unpaired_air=is_unpaired_air,
                has_strong_draw=analysis.has_strong_draw,
                draw_outs=analysis.draw_outs,
                is_top_or_overpair=analysis.is_top_or_overpair,
                profile=profile,
                conf=conf,
                texture=texture,
            )
            if bet_to_call <= 0 and subgame_info.get("best_size"):
                best_t = subgame_info["best_size"]
                bluff_bon = float((subgame_info.get("blockers") or {}).get("bluff_bonus") or 0.0)
                if action == "RAISE" and not is_unpaired_air and best_t["ev_gain_usd"] > 0.02 * base_pot:
                    suggested_size = best_t["bet_size_usd"]
                    if best_t["label"] == "All-in":
                        suggested_label = f"All-in ({_fmt_num(suggested_size)} — máximo EV)"
                    else:
                        pct_t = int(round(best_t["bet_frac_pot"] * 100))
                        suggested_label = f"{_fmt_num(suggested_size)} ({pct_t}% del bote — máximo EV)"
                    line2 = (
                        f"Sub-solver Turn: apostar {_fmt_num(suggested_size)} ({best_t['label']}) maximiza tu ganancia "
                        f"(EV +${best_t['ev_gain_usd']:.2f} sobre pasar en {texture['label_es'].lower()})."
                    )
                elif (
                    action == "CHECK"
                    and profile in {"standard", "nit"}
                    and is_unpaired_air
                    and ((analysis.draw_outs >= 4 and bluff_bon >= 0.02) or (profile == "nit" and conf >= 0.70 and bluff_bon >= 0.035))
                    and best_t["ev_gain_usd"] >= 0.07 * base_pot
                ):
                    action = "RAISE"
                    suggested_size = best_t["bet_size_usd"]
                    pct_t = int(round(best_t["bet_frac_pot"] * 100))
                    suggested_label = f"{_fmt_num(suggested_size)} ({pct_t}% bote — presión bloqueador)"
                    line2 = (
                        f"Tus cartas bloquean jugadas fuertes del rival y el cálculo de Turn da +${best_t['ev_gain_usd']:.2f} "
                        f"presionando {_fmt_num(suggested_size)} ({pct_t}% del bote)."
                    )
        elif use_subgame_solver and num_opponents == 1 and street == "RIVER":
            subgame_info = solve_river_realtime_subgame(
                hero_cards=hero_cards,
                board_cards=board_cards,
                pot=pot if bet_to_call > 0 else base_pot,
                bet_to_call=bet_to_call,
                effective_stack=stack_chips,
                hero_is_ip=hero_is_ip,
                villain_range=villain_range_str,
                profile=profile,
                conf=conf,
                facing_raise=facing_raise,
            )
            blk_obj = subgame_info.get("blockers") or {}
            bluff_bon = float(blk_obj.get("bluff_bonus") or 0.0)
            call_bon = float(blk_obj.get("call_bonus") or 0.0)
            has_antiblocker = bool(blk_obj.get("anti_blocker"))
            if bet_to_call <= 0 and subgame_info.get("best_size"):
                best_r = subgame_info["best_size"]
                if (
                    profile == "recreational"
                    and action == "RAISE"
                    and not is_unpaired_air
                    and equity >= 0.65
                    and not texture["is_four_flush"]
                    and not texture["four_to_straight"]
                ):
                    fat_rows = [
                        r
                        for r in (subgame_info.get("size_comparison") or [])
                        if r["bet_frac_pot"] >= 0.65 and r["ev_gain_usd"] > 0.01 * base_pot and r["bet_freq"] >= 0.25
                    ]
                    if fat_rows:
                        best_r = fat_rows[0]
                if action == "RAISE" and not is_unpaired_air:
                    if best_r["ev_gain_usd"] < -0.05 * base_pot and equity < 0.58 and profile != "recreational":
                        action = "CHECK"
                        suggested_size = None
                        suggested_label = None
                        line2 = "Solver River CFR+: cuando te pagan esta apuesta media sueles ir superado; pasa gratis (CHECK)."
                    elif best_r["ev_gain_usd"] > 0.01 * base_pot and best_r["bet_freq"] >= 0.30 and not (
                        profile == "recreational" and equity >= 0.65 and best_r["bet_frac_pot"] < 0.65 and not texture["is_four_flush"] and not texture["four_to_straight"]
                    ):
                        suggested_size = best_r["bet_size_usd"]
                        if best_r["label"] == "All-in":
                            suggested_label = f"All-in ({_fmt_num(suggested_size)} — máximo EV)"
                        else:
                            pct_r = int(round(best_r["bet_frac_pot"] * 100))
                            suggested_label = f"{_fmt_num(suggested_size)} ({pct_r}% del bote — máximo EV)"
                        line2 = (
                            f"Solver River CFR+: el tamaño óptimo es {_fmt_num(suggested_size)} ({best_r['label']}), "
                            f"ganando +${best_r['ev_gain_usd']:.2f} más que pasar gratis."
                        )
                elif (
                    action == "CHECK"
                    and is_unpaired_air
                    and profile in {"standard", "nit"}
                    and equity < 0.38
                    and (bluff_bon >= 0.035 or (profile == "nit" and conf >= 0.70 and bluff_bon >= 0.02))
                    and best_r["ev_gain_usd"] >= 0.05 * base_pot
                    and best_r["bet_freq"] >= 0.40
                ):
                    # Smart Blocker Bluff: strictly enabled ONLY vs Normal / Nit, ZERO vs Recreational!
                    bluff_pick = best_r
                    if profile == "nit":
                        eff_cands = [r for r in (subgame_info.get("size_comparison") or []) if r["bet_frac_pot"] <= 0.70 and r["ev_gain_usd"] >= 0.03 * base_pot]
                        if eff_cands:
                            bluff_pick = eff_cands[0]
                    action = "RAISE"
                    suggested_size = bluff_pick["bet_size_usd"]
                    if bluff_pick["label"] == "All-in":
                        suggested_label = f"All-in ({_fmt_num(suggested_size)} — farol bloqueador)"
                    else:
                        pct_r = int(round(bluff_pick["bet_frac_pot"] * 100))
                        suggested_label = f"{_fmt_num(suggested_size)} ({pct_r}% bote — farol bloqueador)"
                    blk_txt = blk_obj.get("summary_es") or "Tus cartas bloquean la jugada máxima del rival"
                    line2 = (
                        f"{blk_txt}: farol rentable en River apostando {_fmt_num(suggested_size)} "
                        f"(+${bluff_pick['ev_gain_usd']:.2f} de ganancia en CFR+)."
                    )
            elif bet_to_call > 0 and not facing_4bet:
                c_freq = float(subgame_info.get("call_freq") or 0.0)
                c_ev = float(subgame_info.get("call_ev_usd") or 0.0)
                r_freq = float(subgame_info.get("raise_freq") or 0.0)
                r_ev = subgame_info.get("raise_ev_usd")
                r_sz = subgame_info.get("raise_size_usd")
                if (
                    action == "FOLD"
                    and not is_unpaired_air
                    and profile in {"standard", "maniac"}
                    and effective_equity >= pot_odds - 0.045
                    and call_bon >= 0.025
                    and c_freq >= 0.55
                    and c_ev > 0.03 * base_pot
                ):
                    action = "CALL"
                    suggested_size = None
                    suggested_label = None
                    line2 = (
                        f"Solver River CFR+: tus cartas bloquean sus manos fuertes y pagar gana +${c_ev:.2f} "
                        f"(caza-faroles rentable)."
                    )
                elif (
                    action == "CALL"
                    and profile != "maniac"
                    and analysis.rank_class >= 8
                    and (
                        (effective_equity < pot_odds + 0.04 and has_antiblocker and c_freq <= 0.24 and c_ev < -0.04 * base_pot)
                        or (
                            profile in {"nit", "recreational"}
                            and conf >= 0.70
                            and (texture["is_monotone"] or texture["four_to_straight"])
                            and c_freq <= 0.18
                            and c_ev < -0.05 * max(big_blind, pot - bet_to_call)
                        )
                    )
                ):
                    action = "FOLD"
                    suggested_size = None
                    suggested_label = None
                    line2 = (
                        f"Solver River CFR+: en mesa peligrosa este rival rara vez farolea grande (EV ${c_ev:.2f}); "
                        f"ahorra fichas y retírate (FOLD)."
                        if not has_antiblocker
                        else f"Solver River CFR+: tus cartas bloquean los proyectos fallidos del rival (EV ${c_ev:.2f}); "
                        f"ahorra fichas y retírate (FOLD)."
                    )
                elif (
                    action == "CALL"
                    and analysis.rank_class <= 7
                    and equity >= 0.76
                    and r_ev is not None
                    and r_sz is not None
                    and r_freq >= 0.45
                    and r_ev > c_ev + 0.08 * base_pot
                ):
                    action = "RAISE"
                    suggested_size = round(min(stack_chips, float(r_sz)), 2)
                    suggested_label = f"{_fmt_num(suggested_size)} (resubida por valor CFR+)"
                    line2 = (
                        f"Solver River CFR+: resubir a {_fmt_num(suggested_size)} extrae +${(r_ev - c_ev):.2f} "
                        f"más que solo igualar."
                    )

        # Low-SPR short-stack commitment (SPR <= 2.2): strong draws (12+ outs) & Top Pair+ jam cleanly
        if (
            eff_stack_bb <= 25.0
            and spr <= 2.2
            and bet_to_call > 0
            and action == "CALL"
            and ((analysis.draw_outs >= 12 and street in {"FLOP", "TURN"}) or (analysis.is_top_or_overpair and equity >= 0.58))
        ):
            action = "RAISE"
            suggested_size = round(stack_chips, 2)
            suggested_label = f"All-in (SPR {spr:.1f} — compromete caja)"
            line2 = (
                f"Con SPR bajo ({spr:.1f}, {eff_stack_bb:.0f} BB restantes) y {equity * 100:.0f}% de equity, "
                f"ve All-in para maximizar fold equity y realizar toda tu equity sin quedar a medias."
            )

        # If calling puts Hero all-in (0 chips behind), Hero physically cannot raise
        if bet_to_call > 0 and bet_to_call >= stack_chips - 1e-6 and action == "RAISE":
            action = "CALL"
            suggested_size = None
            suggested_label = "All-in (igualar resto de tu caja)"

        # Snap near-all-in bets (>= 86% of remaining stack) or over-stack bets cleanly to All-in
        if action == "RAISE" and suggested_size is not None and suggested_size >= stack_chips * 0.86:
            suggested_size = round(stack_chips, 2)
            suggested_label = f"All-in ({_fmt_num(suggested_size)} — {eff_stack_bb:.0f} BB)"

        # Coherence self-heal: never FOLD postflop when checking is free ($0)
        if bet_to_call <= 0 and action == "FOLD":
            action = "CHECK"
            suggested_size = None
            suggested_label = None

        outs_detail = explain_exact_outs(hero_cards, board_cards)
        next_plan = build_next_street_plan(
            hero_cards=hero_cards,
            board_cards=board_cards,
            action=action,
            rank_class=analysis.rank_class,
            is_unpaired_air=is_unpaired_air,
            has_strong_draw=analysis.has_strong_draw,
            draw_outs=analysis.draw_outs,
            equity=equity,
            outs_detail=outs_detail,
        )
        if profile != "standard" and conf < 0.99:
            line2 = f"{line2} (Confianza {round(conf * 100)}%: ajuste amortiguado)."
        explanation = f"{line1}\n{line2}"
        verdict_audit = audit_verdict(
            street=street,
            action=action,
            suggested_size=suggested_size,
            pot=pot,
            bet_to_call=bet_to_call,
            equity=equity,
            pot_odds=pot_odds,
            ev_call=ev_call,
            implied_odds_bonus=implied_bonus,
            stack_bb=eff_stack_bb,
            big_blind=big_blind,
            explanation=explanation,
        )

        button_order = _build_button_order(
            street=street,
            action=action,
            suggested_size=suggested_size,
            suggested_label=suggested_label,
            pot=pot,
            bet_to_call=bet_to_call,
            big_blind=big_blind,
        )
        plan_b = _build_postflop_plan_b(
            street=street,
            action=action,
            suggested_label=suggested_label,
            analysis=analysis,
            is_unpaired_air=is_unpaired_air,
            equity=equity,
            profile=profile,
            conf=conf,
            raise_level=raise_level,
        )

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return AdviceResult(
            action=action,
            action_es=ACTION_LABELS_ES[action],
            suggested_size=suggested_size,
            suggested_size_label=suggested_label,
            explanation=explanation,
            street=street,
            canonical_hand=canonical,
            canonical_hand_es=canonical_es,
            hand_category=analysis.category_es,
            hand_strength=analysis.hand_strength,
            equity=equity,
            win_rate=win_rate,
            tie_rate=tie_rate,
            pot_odds=pot_odds,
            implied_odds_bonus=implied_bonus,
            ev_call=ev_call,
            position=pos,
            position_es=pos_es,
            table_profile=profile,
            table_size=t_size,
            num_opponents=num_opponents,
            memory_summary=memory_summary,
            elapsed_ms=elapsed_ms,
            three_layer=three_layer,
            stack_bb=round(stack_bb, 1),
            spr=spr,
            outs_detail=outs_detail,
            audit=verdict_audit,
            read_confidence=round(conf, 2),
            button_order=button_order,
            plan_b=plan_b,
            remaining_stack_bb=round(eff_stack_bb, 1),
            board_texture=texture,
            next_street_plan=next_plan,
            subgame_solver=subgame_info,
        )


_DEFAULT_ADVISOR = PokerAdvisor()


def advise(
    hero_cards: Sequence[str],
    board_cards: Sequence[str] = (),
    position: str = "BTN",
    pot: float = 1.5,
    bet_to_call: float = 0.0,
    table_profile: str = "standard",
    table_size: str = "6-max",
    num_opponents: int = 1,
    villain_range: str | Iterable[str] | None = None,
    big_blind: float = 1.0,
    preflop_scenario: str = "auto",
    facing_raise: bool = False,
    raise_level: int = 0,
    hand_history: Sequence[str] | None = None,
    implied_odds: bool | None = None,
    bayesian_pool: dict[str, Any] | None = None,
    stack_bb: float = 100.0,
    remaining_stack_bb: float | None = None,
    auto_stack_deduct: bool = False,
    use_subgame_solver: bool = True,
    use_pluribus_shield: bool = True,
    open_raise_to: float | None = None,
    limpers: int | None = None,
    read_confidence: float = 1.0,
    iterations: int = 2000,
    seed: int | None = None,
) -> AdviceResult:
    """Module-level shortcut using the preloaded PokerAdvisor singleton."""
    return _DEFAULT_ADVISOR.advise(
        hero_cards=hero_cards,
        board_cards=board_cards,
        position=position,
        pot=pot,
        bet_to_call=bet_to_call,
        table_profile=table_profile,
        table_size=table_size,
        num_opponents=num_opponents,
        villain_range=villain_range,
        big_blind=big_blind,
        preflop_scenario=preflop_scenario,
        facing_raise=facing_raise,
        raise_level=raise_level,
        hand_history=hand_history,
        implied_odds=implied_odds,
        bayesian_pool=bayesian_pool,
        stack_bb=stack_bb,
        remaining_stack_bb=remaining_stack_bb,
        auto_stack_deduct=auto_stack_deduct,
        use_subgame_solver=use_subgame_solver,
        use_pluribus_shield=use_pluribus_shield,
        open_raise_to=open_raise_to,
        limpers=limpers,
        read_confidence=read_confidence,
        iterations=iterations,
        seed=seed,
    )
