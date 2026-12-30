"""Real-time verdict coherence watchdog and human-friendly exact-outs explainer (PolyForm Shield 1.0.0)."""

from __future__ import annotations

from typing import Any, Sequence

from .equity import RANK_TO_IDX, RANKS, SUITS, normalize_card

_SUIT_SYMBOL = {"s": "♠", "h": "♥", "d": "♦", "c": "♣"}
_SUIT_PLURAL_ES = {"s": "picas", "h": "corazones", "d": "diamantes", "c": "tréboles"}
_RANK_PLURAL_ES = {
    "2": "los 2",
    "3": "los 3",
    "4": "los 4",
    "5": "los 5",
    "6": "los 6",
    "7": "los 7",
    "8": "los 8",
    "9": "los 9",
    "T": "los 10",
    "J": "las J",
    "Q": "las Q",
    "K": "las K",
    "A": "los Ases",
}

_STRAIGHT_MASKS: tuple[int, ...] = tuple(
    [0b1_0000_0000_1111] + [0b11111 << shift for shift in range(9)]
)


def _has_straight(mask: int) -> bool:
    return any((mask & sm) == sm for sm in _STRAIGHT_MASKS)


def _fmt_card_es(card: str) -> str:
    rank = "10" if card[0] == "T" else card[0]
    return f"{rank}{_SUIT_SYMBOL[card[1]]}"


def explain_exact_outs(
    hero_cards: Sequence[str],
    board_cards: Sequence[str],
) -> dict[str, Any] | None:
    """
    Enumerate the exact deck cards that complete Hero's flush or straight draw on Flop/Turn,
    including 'dirty' cards that simultaneously open a flush danger on board.
    """
    if len(hero_cards) != 2 or len(board_cards) not in (3, 4):
        return None

    hero = [normalize_card(c) for c in hero_cards]
    board = [normalize_card(c) for c in board_cards]
    visible = set(hero) | set(board)
    rem_cards = [f"{r}{s}" for r in RANKS for s in SUITS if f"{r}{s}" not in visible]
    rem_count = len(rem_cards)
    if rem_count <= 0:
        return None

    # Current flush / straight status (avoid reporting draws if already made)
    suit_board = {s: sum(1 for c in board if c[1] == s) for s in SUITS}
    suit_hero = {s: sum(1 for c in hero if c[1] == s) for s in SUITS}
    already_flush = any((suit_board[s] + suit_hero[s]) >= 5 for s in SUITS)

    board_mask = 0
    for c in board:
        board_mask |= 1 << RANK_TO_IDX[c[0]]
    full_mask = board_mask
    for c in hero:
        full_mask |= 1 << RANK_TO_IDX[c[0]]
    already_straight = _has_straight(full_mask)

    flush_suit: str | None = None
    flush_cards: list[str] = []
    if not already_flush:
        for s in SUITS:
            if suit_hero[s] >= 1 and (suit_hero[s] + suit_board[s]) == 4:
                flush_suit = s
                flush_cards = [c for c in rem_cards if c[1] == s]
                break

    straight_cards: list[str] = []
    straight_ranks: list[str] = []
    dirty_flush_cards: list[str] = []
    if not already_straight:
        seen_ranks: set[str] = set()
        for r in RANKS:
            bit = 1 << RANK_TO_IDX[r]
            if _has_straight(full_mask | bit) and not _has_straight(board_mask | bit):
                seen_ranks.add(r)
                for s in SUITS:
                    cand = f"{r}{s}"
                    if cand not in visible:
                        straight_cards.append(cand)
                        # Card completes Hero's straight but puts 3+ suited cards on board (and isn't Hero's own flush)
                        if suit_board[s] >= 2 and s != flush_suit and suit_hero[s] < 2:
                            dirty_flush_cards.append(cand)
        straight_ranks = sorted(seen_ranks, key=lambda rk: RANK_TO_IDX[rk])

    unique_outs = sorted(set(flush_cards) | set(straight_cards))
    total_outs = len(unique_outs)
    if total_outs == 0:
        return None

    next_card_pct = round((total_outs / rem_count) * 100.0, 1)
    if len(board) == 3:
        miss_both = ((rem_count - total_outs) / rem_count) * ((rem_count - 1 - total_outs) / (rem_count - 1))
        by_river_pct = round((1.0 - miss_both) * 100.0, 1)
    else:
        by_river_pct = next_card_pct

    parts: list[str] = []
    if flush_suit is not None and flush_cards:
        parts.append(
            f"{len(flush_cards)} {_SUIT_PLURAL_ES[flush_suit]} ({_SUIT_SYMBOL[flush_suit]}) completan tu color"
        )
    if straight_cards and straight_ranks:
        rank_words = " y ".join(_RANK_PLURAL_ES[rk] for rk in straight_ranks)
        parts.append(f"{len(straight_cards)} cartas completan tu escalera ({rank_words})")

    prob_txt = (
        f"~{round(next_card_pct)}% en la próxima carta, ~{round(by_river_pct)}% al River"
        if len(board) == 3
        else f"~{round(by_river_pct)}% en el River"
    )
    summary = " + ".join(parts) + f" ({prob_txt})"
    if dirty_flush_cards and len(dirty_flush_cards) <= 4:
        dirty_pretty = ", ".join(_fmt_card_es(c) for c in dirty_flush_cards)
        summary += f". Ojo: {dirty_pretty} también abren peligro de color rival"
    summary += "."

    return {
        "total_outs": total_outs,
        "flush_suit": flush_suit,
        "flush_outs": len(flush_cards),
        "straight_outs": len(straight_cards),
        "straight_ranks": straight_ranks,
        "dirty_cards": [_fmt_card_es(c) for c in dirty_flush_cards],
        "cards_pretty": [_fmt_card_es(c) for c in unique_outs],
        "next_card_pct": next_card_pct,
        "by_river_pct": by_river_pct,
        "summary_es": summary,
    }


def audit_verdict(
    *,
    street: str,
    action: str,
    suggested_size: float | None,
    pot: float,
    bet_to_call: float,
    equity: float,
    pot_odds: float,
    ev_call: float,
    implied_odds_bonus: float,
    stack_bb: float,
    big_blind: float,
    explanation: str,
) -> dict[str, Any]:
    """
    Verify hard mathematical and logical invariants before returning any recommendation.

    Returns `{ok, checks_passed, issues}` so contradictions are caught immediately in tests and runtime.
    """
    issues: list[str] = []
    checks = 7
    stack_chips = max(0.0, stack_bb * big_blind)

    # 1. Never fold postflop when checking is free
    if street != "PREFLOP" and bet_to_call <= 0 and action == "FOLD":
        issues.append("Contradicción: recomienda FOLD cuando pasar (CHECK) es gratis ($0).")

    # 2. Never check when facing a real bet
    if bet_to_call > 1e-6 and action == "CHECK":
        issues.append("Contradicción: recomienda CHECK cuando hay una apuesta real por pagar.")

    # 3. Never raise when calling already puts Hero all-in (0 chips behind)
    if bet_to_call > 0 and bet_to_call >= stack_chips - 1e-6 and action == "RAISE":
        issues.append("Contradicción: recomienda RAISE cuando igualar ya deja a Hero All-in sin fichas detrás.")

    # 4. Suggested raise/bet size must never exceed effective stack
    if suggested_size is not None and suggested_size > stack_chips + 0.05:
        issues.append(
            f"Tamaño fuera de stack: sugiere {suggested_size:.2f} cuando solo quedan {stack_chips:.2f} fichas."
        )

    # 5. RAISE must include a positive suggested_size
    if action == "RAISE" and (suggested_size is None or suggested_size <= 0):
        issues.append("Falta monto: acción RAISE sin tamaño sugerido positivo.")

    # 6. Pot odds formula exactness
    expected_po = (bet_to_call / (pot + bet_to_call)) if (bet_to_call > 0 and (pot + bet_to_call) > 0) else 0.0
    if abs(pot_odds - expected_po) > 1e-3:
        issues.append(f"Pot odds inconsistentes: reporta {pot_odds:.4f} vs exacto {expected_po:.4f}.")

    # 7. Equity / EV bounds and non-empty 2-line explanation
    if not (0.0 <= equity <= 1.0):
        issues.append(f"Equity fuera de rango [0, 1]: {equity}.")
    if len([ln for ln in explanation.splitlines() if ln.strip()]) < 2:
        issues.append("Explicación incompleta: debe contener exactamente 2 líneas claras.")

    return {
        "ok": len(issues) == 0,
        "checks_passed": checks - len(issues),
        "total_checks": checks,
        "issues": issues,
    }
