"""Depth-Limited Turn/River Real-Time Subgame Solver, Board-Danger Engine & Multiway Shield.

Implements a fast (<150 ms on PC) Pluribus-inspired decision refinement layer:
1. Board Texture & Scare-Card Analyzer (suit danger, 5-rank straight windows, Turn/River arrivals).
2. Tactical Next-Street Foresight ("Plan adelantado": which Turn/River cards brake or unlock value).
3. Multiway Discipline Shield (2 vs 3+ active opponents: bluff suppression & protection sizing).
4. Depth-Limited Turn Lookahead & Exact River Multi-Size CFR+ Integration with smart rival risk:
   - Maximizes value sizing (33% / 66% / 100% / Overbet & All-in) by $ EV.
   - Enables blocker-backed bluffs ONLY vs Normal/Cerrado (strictly zero bluffs vs Pagadores).
"""

from __future__ import annotations

from typing import Any, Sequence

from .bayesian_exploit import SUIT_SYMBOLS, analyze_blockers
from .equity import RANKS, RANK_TO_IDX, SUITS, get_evaluator, normalize_card, parse_cards
from .river_solver import _build_river_range, solve_river_cfr

_STRAIGHT_WINDOWS: tuple[int, ...] = tuple(
    [0b1_0000_0000_1111] + [0b11111 << s for s in range(9)]
)

RANK_SHORT_ES: dict[str, str] = {
    "A": "As",
    "K": "Rey",
    "Q": "Reina",
    "J": "J",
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


def _max_window_fill(rank_mask: int) -> tuple[int, int]:
    """Return (max_ranks_in_any_5_card_straight_window, count_of_windows_with_3plus)."""
    best = 0
    rich_windows = 0
    for w in _STRAIGHT_WINDOWS:
        c = (rank_mask & w).bit_count()
        if c > best:
            best = c
        if c >= 3:
            rich_windows += 1
    return best, rich_windows


def analyze_board_texture(board_cards: Sequence[str]) -> dict[str, Any]:
    """Classify Flop/Turn/River danger, draw density, and whether the newest card completed draws."""
    norm = [normalize_card(c) for c in board_cards]
    n = len(norm)
    if n < 3:
        return {
            "wetness": 0.0,
            "label_es": "Preflop",
            "is_monotone": False,
            "is_four_flush": False,
            "is_two_tone": False,
            "flush_suit": None,
            "two_tone_suits": [],
            "is_paired": False,
            "four_to_straight": False,
            "connected_draws": False,
            "scare_arrival": None,
            "scare_Completed_flush": False,
            "scare_completed_straight": False,
            "scare_paired": False,
            "scare_overcard": False,
        }

    suit_counts: dict[str, int] = {s: 0 for s in SUITS}
    rank_counts: dict[int, int] = {}
    rank_mask = 0
    for c in norm:
        r_idx = RANK_TO_IDX[c[0]]
        su = c[1]
        suit_counts[su] += 1
        rank_counts[r_idx] = rank_counts.get(r_idx, 0) + 1
        rank_mask |= 1 << r_idx

    flush_suit, max_suit = max(suit_counts.items(), key=lambda kv: kv[1])
    two_tone_suits = [s for s, cnt in suit_counts.items() if cnt == 2]
    is_four_flush = max_suit >= 4
    is_monotone = max_suit >= 3
    is_two_tone = max_suit == 2
    is_paired = any(cnt >= 2 for cnt in rank_counts.values())

    max_win, rich_win = _max_window_fill(rank_mask)
    four_to_straight = max_win >= 4
    connected_draws = max_win >= 3

    # Compute continuous wetness [0.0 .. 1.0]
    wet = 0.0
    if is_four_flush:
        wet += 0.68
    elif is_monotone:
        wet += 0.52
    elif len(two_tone_suits) >= 2:
        wet += 0.34
    elif is_two_tone:
        wet += 0.25

    if four_to_straight:
        wet += 0.48
    elif connected_draws:
        wet += 0.26 + (0.07 if rich_win >= 2 else 0.0)
    elif max_win == 2 and n == 3:
        # Check tight 3-span gapper like T-8-4
        sorted_r = sorted(rank_counts.keys())
        if len(sorted_r) >= 2 and min(sorted_r[i + 1] - sorted_r[i] for i in range(len(sorted_r) - 1)) <= 2:
            wet += 0.10

    broadways = sum(1 for r in rank_counts if r >= 8)  # T, J, Q, K, A
    if broadways >= 2:
        wet += 0.08
    if is_paired and not is_monotone and not four_to_straight:
        wet -= 0.06

    wetness = round(max(0.0, min(1.0, wet)), 3)
    if wetness >= 0.62:
        label_es = "Mesa muy peligrosa (color/escalera activa)"
    elif wetness >= 0.34:
        label_es = "Mesa con proyectos abiertos"
    else:
        label_es = "Mesa seca"

    # Detect Turn / River scare-card arrival on the latest board card
    scare_arrival: str | None = None
    scare_flush = False
    scare_straight = False
    scare_paired = False
    scare_over = False

    if n in (4, 5):
        prev = norm[:-1]
        last = norm[-1]
        last_r = RANK_TO_IDX[last[0]]
        last_s = last[1]
        prev_suit_cnt = sum(1 for c in prev if c[1] == last_s)
        prev_mask = 0
        prev_ranks: list[int] = []
        for c in prev:
            ri = RANK_TO_IDX[c[0]]
            prev_mask |= 1 << ri
            prev_ranks.append(ri)
        prev_win, _ = _max_window_fill(prev_mask)

        if prev_suit_cnt in (2, 3):
            scare_flush = True
            scare_arrival = f"Cayó 3ra/4ta carta de {SUIT_SYMBOLS[last_s]} (posible color completado)"
        elif prev_win < 4 and max_win >= 4:
            scare_straight = True
            scare_arrival = f"El {RANK_SHORT_ES[last[0]]} dejó 4 cartas de escalera en mesa"
        elif last_r in prev_ranks:
            scare_paired = True
            scare_arrival = f"Se dobló el {RANK_SHORT_ES[last[0]]} en la mesa"
        elif last_r >= 11 and last_r > max(prev_ranks):
            scare_over = True
            scare_arrival = f"Cayó carta alta ({RANK_SHORT_ES[last[0]]}) por encima del Flop"

    return {
        "wetness": wetness,
        "label_es": label_es,
        "is_monotone": is_monotone,
        "is_four_flush": is_four_flush,
        "is_two_tone": is_two_tone,
        "flush_suit": flush_suit if max_suit >= 2 else None,
        "two_tone_suits": two_tone_suits,
        "is_paired": is_paired,
        "four_to_straight": four_to_straight,
        "connected_draws": connected_draws,
        "scare_arrival": scare_arrival,
        "scare_completed_flush": scare_flush,
        "scare_completed_straight": scare_straight,
        "scare_paired": scare_paired,
        "scare_overcard": scare_over,
    }


def compute_remaining_stack_bb(
    *,
    starting_stack_bb: float,
    pot: float,
    bet_to_call: float,
    big_blind: float,
    street: str,
    num_opponents: int,
    remaining_stack_bb: float | None = None,
    auto_deduct: bool = False,
) -> float:
    """Compute Hero's effective remaining stack behind (in BB) on the current street."""
    start_bb = max(0.5, float(starting_stack_bb))
    if remaining_stack_bb is not None and remaining_stack_bb > 0:
        return round(max(0.5, min(start_bb, float(remaining_stack_bb))), 2)
    if not auto_deduct or street == "PREFLOP":
        return round(start_bb, 2)

    bb = max(0.01, float(big_blind))
    pot_before_bet_bb = max(0.0, (float(pot) - max(0.0, float(bet_to_call))) / bb)
    players_in_pot = max(2, int(num_opponents) + 1)
    # Approximate Hero's prior-street share of the pot already in the middle
    dead_blinds = 0.5 if players_in_pot == 2 else 0.0
    prior_hero_invested_bb = max(0.0, (pot_before_bet_bb - dead_blinds) / players_in_pot)
    rem_bb = max(1.0, start_bb - prior_hero_invested_bb)
    return round(rem_bb, 2)


def build_next_street_plan(
    *,
    hero_cards: Sequence[str],
    board_cards: Sequence[str],
    action: str,
    rank_class: int,
    is_unpaired_air: bool,
    has_strong_draw: bool,
    draw_outs: int,
    equity: float,
    outs_detail: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """Build a 1-line tactical foresight plan for the next street (Flop -> Turn, Turn -> River)."""
    n_board = len(board_cards)
    if n_board not in (3, 4) or action == "FOLD":
        return None

    next_street_es = "Turn" if n_board == 3 else "River"
    hero_norm = [normalize_card(c) for c in hero_cards]
    board_norm = [normalize_card(c) for c in board_cards]
    hero_suits = [c[1] for c in hero_norm]
    hero_ranks = [RANK_TO_IDX[c[0]] for c in hero_norm]
    board_ranks = [RANK_TO_IDX[c[0]] for c in board_norm]
    max_board_r = max(board_ranks)

    # Case 1: Hero is chasing a draw (unpaired draw or calling primarily on outs)
    if (is_unpaired_air and draw_outs >= 4) or (has_strong_draw and rank_class >= 8 and equity < 0.54):
        hit_parts: list[str] = []
        if outs_detail:
            f_suit = outs_detail.get("flush_suit")
            if f_suit in SUIT_SYMBOLS:
                hit_parts.append(SUIT_SYMBOLS[f_suit])
            s_ranks = outs_detail.get("straight_ranks") or []
            if s_ranks:
                hit_parts.append("/".join(str(r) for r in s_ranks[:3]))
        if not hit_parts:
            hi_cards = sorted({RANK_SHORT_ES[c[0]] for c in hero_norm}, reverse=True)
            hit_parts.append("/".join(hi_cards))
        target_txt = " o ".join(hit_parts)
        return {
            "next_street": next_street_es.upper(),
            "tone": "draw",
            "summary_es": f"Plan en {next_street_es}: si pega {target_txt} → cobra fuerte; si falla y apuestan → frena",
        }

    # Case 2: Hero has a made hand (Pair, Two Pair, Set, Straight, Flush+) -> scan exact danger cards!
    danger_parts: list[str] = []

    # A) Suit completing 3rd or 4th flush card when Hero lacks that flush (or high blocker Q+)
    suit_counts = {s: sum(1 for c in board_norm if c[1] == s) for s in SUITS}
    for s, cnt in suit_counts.items():
        if cnt in (2, 3) and rank_class > 4:
            hero_has_suit_hi = any(c[1] == s and RANK_TO_IDX[c[0]] >= 10 for c in hero_norm)
            hero_suit_cnt = sum(1 for c in hero_norm if c[1] == s)
            if not (cnt == 2 and hero_suit_cnt >= 2) and not (cnt == 3 and hero_has_suit_hi):
                danger_parts.append(SUIT_SYMBOLS[s])

    # B) Overcards above Hero's pair when Hero has One Pair (rank_class == 8)
    if rank_class == 8:
        hero_max_pair_r = max(hero_ranks)
        over_labels: list[str] = []
        if max_board_r < 12 and 12 not in hero_ranks and hero_max_pair_r < 12:
            over_labels.append("As")
        if max_board_r < 11 and 11 not in hero_ranks and hero_max_pair_r < 11:
            over_labels.append("Rey")
        if over_labels:
            danger_parts.append("/".join(over_labels))

    # C) 1-card straight completers on board when Hero only has Pair / Two Pair / Set (rank_class >= 6)
    if rank_class >= 6 and len(danger_parts) < 2:
        b_mask = 0
        for r in board_ranks:
            b_mask |= 1 << r
        prev_win, _ = _max_window_fill(b_mask)
        if prev_win < 4:
            scare_r_chars: list[str] = []
            for r_idx in range(12, -1, -1):
                if (b_mask & (1 << r_idx)) != 0:
                    continue
                nw, _ = _max_window_fill(b_mask | (1 << r_idx))
                if nw >= 4 and r_idx not in hero_ranks:
                    scare_r_chars.append(RANK_SHORT_ES[RANKS[r_idx]])
            if scare_r_chars:
                danger_parts.append("/".join(scare_r_chars[:2]))

    # D) Board pairing danger when Hero holds a Straight or Flush (rank_class in {4, 5})
    if rank_class in (4, 5) and not any(board_ranks.count(r) >= 2 for r in set(board_ranks)):
        return {
            "next_street": next_street_es.upper(),
            "tone": "safe",
            "summary_es": f"Plan en {next_street_es}: sigue cobrando fuerte; solo ten cuidado si se dobla la mesa y te resuben",
        }

    if danger_parts:
        scare_txt = " o ".join(danger_parts[:2])
        tail = "vuelve a cobrar" if equity >= 0.62 else "controla el bote"
        return {
            "next_street": next_street_es.upper(),
            "tone": "caution",
            "summary_es": f"Plan en {next_street_es}: si cae {scare_txt} → frena; en carta baja limpia → {tail}",
        }

    if equity >= 0.72:
        return {
            "next_street": next_street_es.upper(),
            "tone": "safe",
            "summary_es": f"Plan en {next_street_es}: casi ninguna carta te asusta → prepara apuesta grande por valor",
        }

    return {
        "next_street": next_street_es.upper(),
        "tone": "caution",
        "summary_es": f"Plan en {next_street_es}: si mejora tu mano cobra; si el rival mete presión fuerte → frena",
    }


def _evaluate_turn_runout_stability(
    hero_norm: list[str],
    board_norm: list[str],
    rank_class: int,
    draw_outs: int,
) -> dict[str, float]:
    """Scan all 46 unseen River cards in <2 ms to quantify Turn hand vulnerability & improvement rate."""
    dead = set(hero_norm) | set(board_norm)
    b_suits = {s: sum(1 for c in board_norm if c[1] == s) for s in SUITS}
    b_ranks = [RANK_TO_IDX[c[0]] for c in board_norm]
    h_ranks = [RANK_TO_IDX[c[0]] for c in hero_norm]
    b_mask = 0
    for r in b_ranks:
        b_mask |= 1 << r
    base_win, _ = _max_window_fill(b_mask)
    max_b = max(b_ranks)

    evaluator = get_evaluator()
    h_ints = parse_cards(hero_norm)
    b_ints = parse_cards(board_norm)
    cur_cls = rank_class

    scare_cards = 0
    improve_cards = 0
    total = 0

    for r_ch in RANKS:
        r_idx = RANK_TO_IDX[r_ch]
        for s_ch in SUITS:
            c_str = r_ch + s_ch
            if c_str in dead:
                continue
            total += 1
            c_int = parse_cards([c_str])[0]
            new_score = evaluator.evaluate(b_ints + [c_int], h_ints)
            new_cls = evaluator.get_rank_class(new_score)
            improved = new_cls < cur_cls or (cur_cls == 8 and r_idx in h_ranks)
            if improved:
                improve_cards += 1
                continue

            is_scare = False
            if b_suits[s_ch] in (2, 3) and new_cls > 4:
                is_scare = True
            elif base_win < 4 and _max_window_fill(b_mask | (1 << r_idx))[0] >= 4 and new_cls > 5:
                is_scare = True
            elif cur_cls >= 8 and r_idx > max_b and r_idx >= 10 and r_idx not in h_ranks:
                is_scare = True

            if is_scare:
                scare_cards += 1

    denom = max(1, total)
    return {
        "scare_rate": round(scare_cards / denom, 3),
        "improve_rate": round(improve_cards / denom, 3),
        "safe_rate": round(max(0.0, 1.0 - (scare_cards / denom)), 3),
    }


def _has_bricked_draw_antiblocker(hero_norm: list[str], board_norm: list[str], blockers: dict[str, Any]) -> bool:
    """Detect when Hero's bluff-catcher blocks Villain's missed flush draws on the River."""
    if len(board_norm) != 5 or float(blockers.get("call_bonus") or 0.0) > 0.005:
        return False
    suit_counts = {s: sum(1 for c in board_norm if c[1] == s) for s in SUITS}
    bricked = [s for s, cnt in suit_counts.items() if cnt == 2]
    if not bricked:
        return False
    hero_bricked = [c for c in hero_norm if c[1] in bricked]
    return len(hero_bricked) >= 2 or any(RANK_TO_IDX[c[0]] >= 11 for c in hero_bricked)


def solve_turn_depth_limited(
    *,
    hero_cards: Sequence[str],
    board_cards: Sequence[str],
    pot: float,
    bet_to_call: float,
    effective_stack: float,
    equity: float,
    rank_class: int,
    is_unpaired_air: bool,
    has_strong_draw: bool,
    draw_outs: int,
    is_top_or_overpair: bool,
    profile: str,
    conf: float,
    texture: dict[str, Any],
) -> dict[str, Any]:
    """Pluribus-style Depth-Limited 1-Street Turn Subgame Solver (<15 ms).

    Evaluates Turn candidate actions across the 46 River runouts using profile-calibrated
    fold equity + River leaf equity realization (penalizing free cards on dangerous boards).
    """
    hero_norm = [normalize_card(c) for c in hero_cards]
    board_norm = [normalize_card(c) for c in board_cards]
    P = max(0.01, float(pot))
    eff_stack = max(0.01, float(effective_stack))
    blockers = analyze_blockers(hero_norm, board_norm, rank_class)
    bluff_bon = float(blockers.get("bluff_bonus") or 0.0)
    call_bon = float(blockers.get("call_bonus") or 0.0)
    stab = _evaluate_turn_runout_stability(hero_norm, board_norm, rank_class, draw_outs)
    scare_rate = stab["scare_rate"]
    wetness = float(texture.get("wetness") or 0.0)

    if bet_to_call <= 0:
        # Leaf EV of CHECK: on wet boards with vulnerable made hands, checking forfeits protection equity
        protection_loss = 0.0
        if not is_unpaired_air and equity >= 0.52:
            protection_loss = P * (0.16 * scare_rate + 0.10 * wetness) * min(1.0, equity)
        check_ev = equity * P - protection_loss

        raw_candidates: list[tuple[str, float]] = [
            ("33% bote", round(min(eff_stack, P * 0.33), 2)),
            ("66% bote", round(min(eff_stack, P * 0.66), 2)),
        ]
        if profile == "recreational":
            raw_candidates.append(("100% bote", round(min(eff_stack, P * 1.00), 2)))
            if eff_stack > P * 1.12 and eff_stack <= P * 2.2:
                raw_candidates.append(("All-in", round(eff_stack, 2)))
            elif eff_stack > P * 2.2:
                raw_candidates.append(("130% bote", round(min(eff_stack, P * 1.30), 2)))
        elif not (profile == "nit" and conf >= 0.70 and equity < 0.80):
            cap_f = 0.80 if profile == "maniac" else 0.75
            lbl_f = "80% bote" if profile == "maniac" else "75% bote"
            raw_candidates.append((lbl_f, round(min(eff_stack, P * cap_f), 2)))
            if eff_stack <= P * 1.25:
                raw_candidates.append(("All-in", round(eff_stack, 2)))

        seen: set[float] = set()
        size_rows: list[dict[str, Any]] = []

        for lbl, b_usd in raw_candidates:
            if b_usd <= 0 or b_usd in seen:
                continue
            seen.add(b_usd)
            s_ratio = b_usd / P
            gto_fold = s_ratio / (1.0 + s_ratio)

            # Profile-calibrated fold probability on Turn
            if profile == "recreational":
                fold_p = gto_fold * (1.0 - 0.45 * conf)
            elif profile == "nit":
                fold_p = min(0.84, gto_fold * (1.0 + 0.32 * conf))
            elif profile == "maniac":
                fold_p = gto_fold * (1.0 - 0.30 * conf)
            else:
                fold_p = gto_fold

            # Positive nut blockers increase villain fold rate
            fold_p = max(0.04, min(0.88, fold_p + bluff_bon * 0.85))

            # Conditional equity when Villain calls a Turn bet of size s_ratio (narrower calling range for bigger bets)
            narrowing = 0.08 + 0.07 * min(1.5, s_ratio)
            if profile == "recreational":
                narrowing *= (1.0 - 0.42 * conf)  # Calling stations call wide even vs big bets!
            elif profile == "maniac":
                narrowing *= (1.0 - 0.25 * conf)
            elif profile == "nit":
                narrowing *= (1.0 + 0.45 * conf)  # Nits only continue with very strong hands vs big bets

            eq_when_called = max(0.03, min(0.98, equity - narrowing * (1.0 - equity * 0.65)))
            # Bigger Turn bets deny villain's River draw realization on wet boards
            denial_bonus = (0.04 * min(1.2, s_ratio) * (scare_rate + wetness * 0.5)) if not is_unpaired_air else 0.0
            realized_called_eq = min(0.98, eq_when_called + denial_bonus)

            # Future River extraction bonus when holding monster value (equity >= 0.74)
            river_extract = 0.0
            if equity >= 0.74 and not is_unpaired_air and eff_stack > b_usd:
                rem_after = eff_stack - b_usd
                fut_pot = P + 2.0 * b_usd
                extract_rate = 0.24 if profile == "recreational" else (0.10 if profile == "nit" else 0.16)
                river_extract = min(rem_after, fut_pot * 0.55) * extract_rate * (equity - 0.55)

            called_ev = realized_called_eq * (P + 2.0 * b_usd) - b_usd + river_extract
            bet_ev = fold_p * P + (1.0 - fold_p) * called_ev

            size_rows.append(
                {
                    "label": "All-in" if abs(b_usd - eff_stack) <= 0.02 else lbl,
                    "bet_size_usd": b_usd,
                    "bet_frac_pot": round(s_ratio, 2),
                    "fold_pct": round(fold_p * 100.0, 1),
                    "bet_ev_usd": round(bet_ev, 2),
                    "check_ev_usd": round(check_ev, 2),
                    "ev_gain_usd": round(bet_ev - check_ev, 2),
                }
            )

        size_rows.sort(key=lambda r: r["bet_ev_usd"], reverse=True)
        best = size_rows[0] if size_rows else None
        return {
            "engine": "turn_depth_limited_v1",
            "check_ev_usd": round(check_ev, 2),
            "best_size": best,
            "size_comparison": size_rows,
            "blockers": blockers,
            "stability": stab,
        }

    # Facing a Turn bet: compute 1-street realized EV accounting for River scare cards & blockers
    B = float(bet_to_call)
    pot_total = P + B
    future_pain = 0.0
    if rank_class >= 8 and not has_strong_draw:
        # Facing River barrel on bad cards when OOP / fragile pair
        future_pain = scare_rate * 0.055 * (1.25 if profile == "maniac" else 1.0)
    blocker_adj = call_bon * 0.85 if profile in {"standard", "maniac"} else 0.0
    adj_eq = max(0.0, min(1.0, equity - future_pain + blocker_adj))
    realized_call_ev = round(adj_eq * pot_total - B, 2)
    return {
        "engine": "turn_depth_limited_v1",
        "realized_equity": round(adj_eq, 4),
        "realized_call_ev_usd": realized_call_ev,
        "size_comparison": None,
        "blockers": blockers,
        "stability": stab,
    }


def solve_river_realtime_subgame(
    *,
    hero_cards: Sequence[str],
    board_cards: Sequence[str],
    pot: float,
    bet_to_call: float,
    effective_stack: float,
    hero_is_ip: bool,
    villain_range: str | None,
    profile: str,
    conf: float,
    facing_raise: bool = False,
) -> dict[str, Any]:
    """Run fast (<110 ms) exact 52-card-removal CFR+ on the River with multi-size EV comparison."""
    if profile == "recreational" and bet_to_call <= 0 and conf >= 0.70:
        v_rng = "top 56%"
    elif isinstance(villain_range, str) and villain_range.strip():
        v_rng = villain_range
    elif profile == "nit" and bet_to_call <= 0 and conf >= 0.70:
        v_rng = "top 20%"
    else:
        v_rng = "top 30%"
    h_rng = "top 28%" if hero_is_ip else "top 30%"
    lock = profile if profile in {"nit", "recreational", "maniac"} else "none"

    if bet_to_call <= 0:
        P = max(0.01, float(pot))
        eff = max(0.01, float(effective_stack))
        spot = "ip_after_check" if hero_is_ip else "root_oop"

        cands: list[tuple[str, float]] = [
            ("33% bote", round(min(eff, P * 0.33), 2)),
            ("66% bote", round(min(eff, P * 0.66), 2)),
        ]
        if profile == "recreational":
            cands.append(("100% bote", round(min(eff, P * 1.00), 2)))
            if eff > P * 1.12:
                if eff <= P * 1.85:
                    cands.append(("All-in", round(eff, 2)))
                else:
                    cands.append(("135% bote", round(min(eff, P * 1.35), 2)))
        elif profile == "maniac":
            cands.append(("80% bote", round(min(eff, P * 0.80), 2)))
            if eff <= P * 1.25:
                cands.append(("All-in", round(eff, 2)))
        else:
            cands.append(("75% bote", round(min(eff, P * 0.75), 2)))
            if eff <= P * 1.20 and profile != "nit":
                cands.append(("All-in", round(eff, 2)))

        seen: set[float] = set()
        rows: list[dict[str, Any]] = []
        primary_res: dict[str, Any] | None = None

        board_norm = [normalize_card(c) for c in board_cards]
        hero_norm = [normalize_card(c) for c in hero_cards]
        board_ints = parse_cards(board_norm)
        oop_rng_spec = h_rng if not hero_is_ip else v_rng
        ip_rng_spec = h_rng if hero_is_ip else v_rng
        shared_oop = _build_river_range(
            board_norm,
            board_ints,
            oop_rng_spec,
            must_include=None if hero_is_ip else (hero_norm[0], hero_norm[1]),
            max_combos=48,
        )
        shared_ip = _build_river_range(
            board_norm,
            board_ints,
            ip_rng_spec,
            must_include=(hero_norm[0], hero_norm[1]) if hero_is_ip else None,
            max_combos=48,
        )
        prebuilt = (shared_oop, shared_ip)

        for lbl, cand_b in cands:
            if cand_b <= 0 or cand_b in seen:
                continue
            seen.add(cand_b)
            sub = solve_river_cfr(
                hero_cards=hero_norm,
                board_cards=board_norm,
                pot=P,
                bet_size=cand_b,
                effective_stack=eff,
                hero_is_ip=hero_is_ip,
                spot=spot,
                oop_range=oop_rng_spec,
                ip_range=ip_rng_spec,
                iterations=48,
                max_combos=48,
                villain_lock=lock,
                lock_trust=conf if lock != "none" else 0.0,
                compare_sizes=False,
                _prebuilt_ranges=prebuilt,
            )
            if primary_res is None:
                primary_res = sub
            chk_ev = next((a["ev_usd"] for a in sub["actions"] if a["action"] == "CHECK"), 0.0)
            bet_act = next((a for a in sub["actions"] if a["action"].startswith("BET")), None)
            bet_ev = bet_act["ev_usd"] if bet_act else chk_ev
            bet_freq = bet_act["freq"] if bet_act else 0.0
            rows.append(
                {
                    "label": "All-in" if abs(cand_b - eff) <= 0.02 else lbl,
                    "bet_size_usd": cand_b,
                    "bet_frac_pot": round(cand_b / P, 2),
                    "bet_freq": bet_freq,
                    "bet_ev_usd": bet_ev,
                    "check_ev_usd": chk_ev,
                    "ev_gain_usd": round(bet_ev - chk_ev, 2),
                }
            )

        rows.sort(key=lambda r: (r["bet_ev_usd"], r["bet_freq"]), reverse=True)
        blk_dict = dict(primary_res["blockers"]) if primary_res else {}
        blk_dict["anti_blocker"] = _has_bricked_draw_antiblocker(
            [normalize_card(c) for c in hero_cards],
            [normalize_card(c) for c in board_cards],
            blk_dict,
        )
        return {
            "engine": "river_cfr_plus_v2",
            "spot": spot,
            "best_size": rows[0] if rows else None,
            "check_ev_usd": rows[0]["check_ev_usd"] if rows else 0.0,
            "size_comparison": rows,
            "blockers": blk_dict,
            "villain_lock": lock,
        }

    # Facing a River bet (or raise): pot passed into advise() already includes villain's bet_to_call
    B = max(0.01, float(bet_to_call))
    pot_before_bet = max(0.01, float(pot) - B)
    eff = max(B, float(effective_stack) + B)
    res = solve_river_cfr(
        hero_cards=hero_cards,
        board_cards=board_cards,
        pot=pot_before_bet,
        bet_size=B,
        effective_stack=eff,
        hero_is_ip=hero_is_ip,
        spot="facing_bet",
        oop_range=h_rng if not hero_is_ip else v_rng,
        ip_range=h_rng if hero_is_ip else v_rng,
        iterations=60,
        max_combos=52,
        villain_lock=lock,
        lock_trust=conf if lock != "none" else 0.0,
        compare_sizes=False,
    )
    call_act = next((a for a in res["actions"] if a["action"].startswith("CALL")), None)
    raise_act = next((a for a in res["actions"] if "RAISE" in a["action"]), None)
    fold_act = next((a for a in res["actions"] if a["action"] == "FOLD"), None)
    blk_dict = dict(res["blockers"])
    blk_dict["anti_blocker"] = _has_bricked_draw_antiblocker(
        [normalize_card(c) for c in hero_cards],
        [normalize_card(c) for c in board_cards],
        blk_dict,
    )
    return {
        "engine": "river_cfr_plus_v2",
        "spot": "facing_bet",
        "fold_freq": fold_act["freq"] if fold_act else 0.0,
        "call_freq": call_act["freq"] if call_act else 0.0,
        "call_ev_usd": call_act["ev_usd"] if call_act else 0.0,
        "raise_freq": raise_act["freq"] if raise_act else 0.0,
        "raise_ev_usd": raise_act["ev_usd"] if raise_act else None,
        "raise_size_usd": res.get("raise_size_usd"),
        "recommended_cfr": res["recommended_action"],
        "size_comparison": None,
        "blockers": blk_dict,
        "villain_lock": lock,
    }
