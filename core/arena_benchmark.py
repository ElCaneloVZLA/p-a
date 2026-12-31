"""Offline Duplicate-Deck No-Limit Hold'em Bot Arena Benchmark (OpenPoker / ACPC style).

Evaluates PokerAdvisor's real winrate (in BB/100) across thousands of imperfect-information
hands against 4 distinct opponent archetypes (Pagador, Cerrado/Nit, Maníaco, TAG Normal),
including both 1v1 and 3-way/4-way multiway pots, and compares the upgraded Pluribus-Edge
engine (Turn/River subgame solver + Multiway Shield + Board Texture + Remaining Stack)
against the legacy baseline on identical duplicate card deals.
"""

from __future__ import annotations

import random
import time
from typing import Any

from .advisor import _DEFAULT_ADVISOR, analyze_postflop_hand
from .equity import RANKS, RANK_TO_IDX, SUITS, canonicalize_starting_hand, get_evaluator, parse_cards

FULL_DECK: tuple[str, ...] = tuple(f"{r}{s}" for r in RANKS for s in SUITS)

# Canonical preflop strength score [0..1] for realistic imperfect-information opponent bots
_PF_TIER_HIGH = frozenset({"AA", "KK", "QQ", "JJ", "AKs", "AKo", "AQs"})
_PF_TIER_SOLID = frozenset(
    {"TT", "99", "88", "AQo", "AJs", "ATs", "KQs", "KJs", "QJs", "JTs", "AJo", "KQo"}
)
_PF_TIER_PLAYABLE = frozenset(
    {
        "77", "66", "55", "44", "33", "22",
        "A9s", "A8s", "A7s", "A6s", "A5s", "A4s", "A3s", "A2s",
        "KTs", "K9s", "QTs", "Q9s", "J9s", "T9s", "98s", "87s", "76s", "65s", "54s",
        "ATo", "KJo", "KTo", "QJo", "JTo",
    }
)


def _bot_preflop_tier(cards: list[str]) -> int:
    c = canonicalize_starting_hand(cards)
    if c in _PF_TIER_HIGH:
        return 3
    if c in _PF_TIER_SOLID:
        return 2
    if c in _PF_TIER_PLAYABLE:
        return 1
    r1, r2 = RANK_TO_IDX[cards[0][0]], RANK_TO_IDX[cards[1][0]]
    if cards[0][1] == cards[1][1] or max(r1, r2) >= 10 or abs(r1 - r2) <= 2:
        return 0  # loose recreational playable
    return -1


def _bot_preflop_decision(
    bot_profile: str,
    cards: list[str],
    to_call: float,
    pot: float,
    rem_stack: float,
    rng: random.Random,
) -> tuple[str, float]:
    """Return ('FOLD'|'CHECK'|'CALL'|'RAISE', amount_added) for an autonomous bot."""
    tier = _bot_preflop_tier(cards)
    if to_call <= 1e-6:
        if bot_profile == "nit":
            if tier >= 2:
                return "RAISE", min(rem_stack, 2.5)
            return "CHECK", 0.0
        if bot_profile == "recreational":
            if tier >= 3:
                return "RAISE", min(rem_stack, 2.5)
            return "CHECK", 0.0
        if bot_profile == "maniac":
            if tier >= 0 or rng.random() < 0.45:
                return "RAISE", min(rem_stack, 3.0)
            return "CHECK", 0.0
        # standard
        if tier >= 1:
            return "RAISE", min(rem_stack, 2.5)
        return "CHECK", 0.0

    # Facing a preflop raise / 3-bet
    is_big = to_call > 4.0
    if bot_profile == "nit":
        if tier >= 3:
            if not is_big and rem_stack > to_call * 2.5 and rng.random() < 0.65:
                return "RAISE", min(rem_stack, to_call * 2.8)
            return "CALL", min(rem_stack, to_call)
        if not is_big and tier == 2 and rng.random() < 0.45:
            return "CALL", min(rem_stack, to_call)
        return "FOLD", 0.0

    if bot_profile == "recreational":
        if tier >= 3 and not is_big and rng.random() < 0.5:
            return "RAISE", min(rem_stack, to_call * 2.5)
        if is_big:
            if tier >= 1 or (tier == 0 and rng.random() < 0.30):
                return "CALL", min(rem_stack, to_call)
            return "FOLD", 0.0
        if tier >= 0 or rng.random() < 0.22:
            return "CALL", min(rem_stack, to_call)
        return "FOLD", 0.0

    if bot_profile == "maniac":
        if not is_big and (tier >= 2 or rng.random() < 0.24) and rem_stack > to_call * 2.6:
            return "RAISE", min(rem_stack, to_call * 3.0)
        if tier >= 0 or (not is_big and rng.random() < 0.35):
            return "CALL", min(rem_stack, to_call)
        return "FOLD", 0.0

    # standard TAG
    if tier >= 3 and not is_big and rem_stack > to_call * 2.6:
        return "RAISE", min(rem_stack, to_call * 2.8)
    if (not is_big and tier >= 1) or (is_big and tier >= 2):
        return "CALL", min(rem_stack, to_call)
    return "FOLD", 0.0


def _bot_postflop_decision(
    bot_profile: str,
    cards: list[str],
    board: list[str],
    to_call: float,
    pot: float,
    rem_stack: float,
    active_players: int,
    rng: random.Random,
) -> tuple[str, float]:
    """Imperfect-information postflop bot decision driven strictly by its own hand + board + profile."""
    info = analyze_postflop_hand(cards, board)
    rc = info.rank_class  # 1..7 two-pair+, 8 one-pair, 9 high-card
    is_top = info.is_top_or_overpair
    outs = info.draw_outs
    street_idx = len(board)  # 3=Flop, 4=Turn, 5=River
    has_own_pair = cards[0][0] == cards[1][0] or any(c[0] in {b[0] for b in board} for c in cards)
    has_ace = any(c[0] == "A" for c in cards)

    if rem_stack <= 1e-6:
        return ("CHECK", 0.0) if to_call <= 1e-6 else ("FOLD", 0.0)

    if to_call <= 1e-6:
        # Checking or leading/betting when free to act
        if bot_profile == "nit":
            if rc <= 7 or (is_top and rng.random() < 0.72):
                return "RAISE", round(min(rem_stack, max(1.0, pot * 0.62)), 2)
            if street_idx < 5 and outs >= 9 and active_players == 2 and rng.random() < 0.30:
                return "RAISE", round(min(rem_stack, max(1.0, pot * 0.50)), 2)
            return "CHECK", 0.0

        if bot_profile == "recreational":
            if rc <= 7 or (is_top and rng.random() < 0.65):
                return "RAISE", round(min(rem_stack, max(1.0, pot * 0.55)), 2)
            if rc == 8 and has_own_pair and rng.random() < 0.25:
                return "RAISE", round(min(rem_stack, max(1.0, pot * 0.35)), 2)
            if rng.random() < 0.06:
                return "RAISE", round(min(rem_stack, max(1.0, pot * 0.50)), 2)
            return "CHECK", 0.0

        if bot_profile == "maniac":
            if rc <= 7 or is_top:
                return "RAISE", round(min(rem_stack, max(1.0, pot * 0.80)), 2)
            bluff_rate = 0.52 if active_players == 2 else 0.34
            if outs >= 4 or rng.random() < bluff_rate:
                sz_f = 0.75 if rng.random() < 0.6 else 1.0
                return "RAISE", round(min(rem_stack, max(1.0, pot * sz_f)), 2)
            return "CHECK", 0.0

        # standard TAG
        if rc <= 7 or (is_top and rng.random() < 0.55):
            return "RAISE", round(min(rem_stack, max(1.0, pot * 0.66)), 2)
        if street_idx < 5 and outs >= 8 and active_players <= 3 and rng.random() < 0.50:
            return "RAISE", round(min(rem_stack, max(1.0, pot * 0.55)), 2)
        if street_idx == 5 and active_players == 2 and not has_own_pair and rng.random() < 0.16:
            return "RAISE", round(min(rem_stack, max(1.0, pot * 0.68)), 2)
        return "CHECK", 0.0

    # Facing a postflop bet of size `to_call` into `pot` (where `pot` already includes `to_call`)
    pot_before = max(1.0, pot - to_call)
    bet_ratio = to_call / pot_before

    if bot_profile == "nit":
        if rc <= 6 and rem_stack > to_call * 2.2 and rng.random() < 0.65:
            return "RAISE", round(min(rem_stack, to_call * 2.6), 2)
        if rc <= 7:
            return "CALL", min(rem_stack, to_call)
        if is_top and bet_ratio <= (0.75 if street_idx < 5 else 0.58):
            return "CALL", min(rem_stack, to_call)
        if street_idx < 5 and outs >= 9 and bet_ratio <= 0.60:
            return "CALL", min(rem_stack, to_call)
        return "FOLD", 0.0

    if bot_profile == "recreational":
        if rc <= 6 and rem_stack > to_call * 2.2 and rng.random() < 0.45:
            return "RAISE", round(min(rem_stack, to_call * 2.4), 2)
        if rc <= 7 or (rc == 8 and has_own_pair and bet_ratio <= 1.45):
            return "CALL", min(rem_stack, to_call)
        if rc == 8 and has_own_pair and bet_ratio > 1.45 and rng.random() < 0.55:
            return "CALL", min(rem_stack, to_call)
        if street_idx < 5 and outs >= 4 and bet_ratio <= 1.0:
            return "CALL", min(rem_stack, to_call)
        if has_ace and street_idx == 3 and bet_ratio <= 0.60 and rng.random() < 0.50:
            return "CALL", min(rem_stack, to_call)
        return "FOLD", 0.0

    if bot_profile == "maniac":
        if (rc <= 7 or (outs >= 8 and street_idx < 5) or rng.random() < 0.16) and rem_stack > to_call * 2.4 and bet_ratio <= 0.90:
            return "RAISE", round(min(rem_stack, to_call * 2.7), 2)
        if rc <= 7 or (rc == 8 and has_own_pair and bet_ratio <= 1.25):
            return "CALL", min(rem_stack, to_call)
        if street_idx < 5 and outs >= 4 and bet_ratio <= 0.90:
            return "CALL", min(rem_stack, to_call)
        if has_ace and bet_ratio <= 0.55 and rng.random() < 0.35:
            return "CALL", min(rem_stack, to_call)
        return "FOLD", 0.0

    # standard TAG
    if rc <= 6 and rem_stack > to_call * 2.3 and rng.random() < 0.55:
        return "RAISE", round(min(rem_stack, to_call * 2.6), 2)
    if rc <= 7:
        return "CALL", min(rem_stack, to_call)
    if is_top and bet_ratio <= (0.95 if street_idx < 5 else 0.80):
        return "CALL", min(rem_stack, to_call)
    if rc == 8 and has_own_pair and bet_ratio <= (0.74 if street_idx == 3 else (0.64 if street_idx == 4 else 0.50)):
        return "CALL", min(rem_stack, to_call)
    if street_idx < 5 and outs >= 8 and bet_ratio <= 0.78:
        return "CALL", min(rem_stack, to_call)
    return "FOLD", 0.0


def _play_single_hand(
    *,
    deck: list[str],
    hero_seat_pos: str,
    bot_profile: str,
    num_bots: int,
    starting_stack_bb: float,
    use_upgraded_engine: bool,
    mc_iterations: int,
    hand_seed: int,
) -> tuple[float, list[float]]:
    """Simulate 1 full NLHE hand (BB = 1.0) and return (hero_net_bb, latencies_ms)."""
    rng = random.Random(hand_seed)
    n_players = 1 + num_bots
    hero_cards = [deck[0], deck[1]]
    bot_hands = [[deck[2 + 2 * b], deck[3 + 2 * b]] for b in range(num_bots)]
    full_board = deck[2 + 2 * num_bots : 7 + 2 * num_bots]

    stacks = [float(starting_stack_bb)] * n_players  # idx 0 = Hero, 1..num_bots = Bots
    invested = [0.0] * n_players
    folded = [False] * n_players
    latencies: list[float] = []

    # Post blinds based on Hero's position (ensuring 1v1 IP/OOP order matches hero_seat_pos)
    if num_bots == 1:
        if hero_seat_pos in {"BTN", "CO"}:
            sb_idx, bb_idx = 0, 1  # Hero on Button (acts first preflop, last/IP postflop)
        elif hero_seat_pos == "BB":
            sb_idx, bb_idx = 1, 0  # Hero in BB (acts last preflop, first/OOP postflop)
        else:
            # SB / UTG / MP out-of-position vs IP caller
            sb_idx, bb_idx = 0, 1
    elif hero_seat_pos == "SB":
        sb_idx, bb_idx = 0, 1
    elif hero_seat_pos == "BB":
        sb_idx, bb_idx = num_bots, 0
    else:
        sb_idx, bb_idx = 1, 2

    sb_amt = min(stacks[sb_idx], 0.5)
    stacks[sb_idx] -= sb_amt
    invested[sb_idx] += sb_amt

    bb_amt = min(stacks[bb_idx], 1.0)
    stacks[bb_idx] -= bb_amt
    invested[bb_idx] += bb_amt

    pot = sb_amt + bb_amt
    hand_history: list[str] = []

    # Order of play
    if n_players == 2:
        pf_order = [sb_idx, bb_idx]
        post_order = [bb_idx, sb_idx] if hero_seat_pos in {"BTN", "CO", "BB"} else [0, 1]
    else:
        # BTN acts last postflop; blinds act last preflop
        others = [i for i in range(n_players) if i not in (sb_idx, bb_idx)]
        pf_order = others + [sb_idx, bb_idx]
        post_order = [sb_idx, bb_idx] + others

    streets = [("PREFLOP", []), ("FLOP", full_board[:3]), ("TURN", full_board[:4]), ("RIVER", full_board[:5])]

    for street_name, board in streets:
        active_alive = [i for i in range(n_players) if not folded[i]]
        if len(active_alive) <= 1:
            break
        # If at most 1 player still has chips behind, deal straight to showdown
        can_act_chips = [i for i in active_alive if stacks[i] > 1e-6]
        if len(can_act_chips) <= 1 and street_name != "PREFLOP":
            continue

        street_put = [0.0] * n_players
        if street_name == "PREFLOP":
            street_put[sb_idx] = sb_amt
            street_put[bb_idx] = bb_amt
            cur_high = bb_amt
        else:
            cur_high = 0.0

        order = pf_order if street_name == "PREFLOP" else post_order
        raises_this_street = 0
        acted = set()

        while True:
            progressed = False
            for p_idx in order:
                if folded[p_idx] or stacks[p_idx] <= 1e-6:
                    continue
                need = round(max(0.0, cur_high - street_put[p_idx]), 2)
                if p_idx in acted and need <= 1e-6:
                    continue

                alive_opps = sum(1 for k in range(n_players) if k != p_idx and not folded[k])
                if alive_opps <= 0:
                    break

                if p_idx == 0:
                    # Hero consults PokerAdvisor
                    t0 = time.perf_counter()
                    if use_upgraded_engine:
                        res = _DEFAULT_ADVISOR.advise(
                            hero_cards=hero_cards,
                            board_cards=board,
                            position=hero_seat_pos,
                            pot=round(pot, 2),
                            bet_to_call=need,
                            table_profile=bot_profile,
                            table_size="6-max",
                            num_opponents=alive_opps,
                            big_blind=1.0,
                            raise_level=min(2, max(0, raises_this_street - 1)) if street_name != "PREFLOP" else 0,
                            hand_history=hand_history,
                            stack_bb=starting_stack_bb,
                            remaining_stack_bb=max(0.5, stacks[0]),
                            use_subgame_solver=True,
                            iterations=mc_iterations,
                            seed=hand_seed + len(latencies),
                        )
                    else:
                        # Strict apples-to-apples legacy baseline: static starting stack, no Turn/River subgame solver
                        res = _DEFAULT_ADVISOR.advise(
                            hero_cards=hero_cards,
                            board_cards=board,
                            position=hero_seat_pos,
                            pot=round(pot, 2),
                            bet_to_call=need,
                            table_profile=bot_profile,
                            table_size="6-max",
                            num_opponents=alive_opps,
                            big_blind=1.0,
                            raise_level=min(2, max(0, raises_this_street - 1)) if street_name != "PREFLOP" else 0,
                            hand_history=hand_history,
                            stack_bb=starting_stack_bb,
                            remaining_stack_bb=None,
                            auto_stack_deduct=False,
                            use_subgame_solver=False,
                            use_pluribus_shield=False,
                            iterations=mc_iterations,
                            seed=hand_seed + len(latencies),
                        )
                    latencies.append((time.perf_counter() - t0) * 1000.0)
                    act = res.action
                    if act == "RAISE" and raises_this_street < 3:
                        raw_target = float(res.suggested_size or (cur_high * 2.5 + 2.0))
                        # Convert suggested total bet on this street into incremental chips added
                        target_total = max(cur_high + max(1.0, need), raw_target)
                        add_amt = round(min(stacks[0], target_total - street_put[0]), 2)
                        if add_amt <= need + 0.05:
                            act, add_amt = ("CALL", min(stacks[0], need)) if need > 0 else ("CHECK", 0.0)
                    elif act == "RAISE":
                        act, add_amt = ("CALL", min(stacks[0], need)) if need > 0 else ("CHECK", 0.0)
                    elif act == "CALL":
                        add_amt = min(stacks[0], need)
                    else:
                        add_amt = 0.0
                else:
                    b_cards = bot_hands[p_idx - 1]
                    if street_name == "PREFLOP":
                        act, add_amt = _bot_preflop_decision(bot_profile, b_cards, need, pot, stacks[p_idx], rng)
                    else:
                        act, add_amt = _bot_postflop_decision(
                            bot_profile, b_cards, board, need, pot, stacks[p_idx], alive_opps + 1, rng
                        )
                    if act == "RAISE" and raises_this_street >= 3:
                        act, add_amt = ("CALL", min(stacks[p_idx], need)) if need > 0 else ("CHECK", 0.0)
                    elif act == "RAISE":
                        # Ensure raise exceeds current high bet cleanly
                        add_amt = round(min(stacks[p_idx], max(need + 1.0, add_amt)), 2)
                        if street_put[p_idx] + add_amt <= cur_high + 0.05:
                            act, add_amt = ("CALL", min(stacks[p_idx], need)) if need > 0 else ("CHECK", 0.0)

                acted.add(p_idx)
                progressed = True

                if act == "FOLD" and need > 1e-6:
                    folded[p_idx] = True
                elif act in ("CHECK", "FOLD"):
                    pass
                elif act == "CALL":
                    put = round(min(stacks[p_idx], need), 2)
                    stacks[p_idx] -= put
                    invested[p_idx] += put
                    street_put[p_idx] += put
                    pot += put
                elif act == "RAISE":
                    put = round(min(stacks[p_idx], add_amt), 2)
                    stacks[p_idx] -= put
                    invested[p_idx] += put
                    street_put[p_idx] += put
                    pot += put
                    if street_put[p_idx] > cur_high + 1e-6:
                        cur_high = street_put[p_idx]
                        raises_this_street += 1
                        acted = {p_idx}
                        if p_idx != 0:
                            if street_name == "PREFLOP":
                                hand_history.append("pf_3bet" if raises_this_street >= 2 else "pf_raise")
                            elif raises_this_street >= 2:
                                hand_history.append(f"{street_name.lower()}_raise")

                if sum(1 for k in range(n_players) if not folded[k]) <= 1:
                    break

            # Check street closure: either <=1 player left, or all non-folded players with chips matched cur_high and acted
            alive_now = [k for k in range(n_players) if not folded[k]]
            if len(alive_now) <= 1:
                break
            all_settled = all(
                (stacks[k] <= 1e-6 or (k in acted and abs(street_put[k] - cur_high) <= 0.02))
                for k in alive_now
            )
            if all_settled or not progressed:
                break

    # Resolve pot (including exact main/side-pot all-in caps!)
    survivors = [k for k in range(n_players) if not folded[k]]
    if len(survivors) == 1:
        winner = survivors[0]
        hero_collected = pot if winner == 0 else 0.0
        return round(hero_collected - invested[0], 4), latencies

    evaluator = get_evaluator()
    b_ints = parse_cards(full_board)
    scores: dict[int, int] = {}
    for k in survivors:
        c_list = hero_cards if k == 0 else bot_hands[k - 1]
        scores[k] = evaluator.evaluate(b_ints, parse_cards(c_list))

    # Exact side-pot distribution by distinct investment levels
    levels = sorted({round(inv, 4) for inv in invested if inv > 0})
    prev_lvl = 0.0
    hero_collected = 0.0
    for lvl in levels:
        slice_amt = lvl - prev_lvl
        if slice_amt <= 1e-9:
            continue
        contributors = [k for k in range(n_players) if invested[k] >= lvl - 1e-6]
        slice_pot = slice_amt * len(contributors)
        eligible = [k for k in contributors if not folded[k]]
        if eligible:
            best_sc = min(scores[k] for k in eligible)
            winners = [k for k in eligible if scores[k] == best_sc]
            if 0 in winners:
                hero_collected += slice_pot / len(winners)
        prev_lvl = lvl

    return round(hero_collected - invested[0], 4), latencies


def run_arena_benchmark(
    *,
    hands_per_profile: int = 400,
    mc_iterations: int = 720,
    seed: int = 20261231,
) -> dict[str, Any]:
    """Run duplicate-deck arena matches across all 4 rival profiles (1v1 + multiway mix)."""
    t0 = time.perf_counter()
    profiles = ("recreational", "nit", "maniac", "standard")
    positions = ("BTN", "CO", "BB", "SB", "MP", "UTG")
    by_profile: dict[str, dict[str, Any]] = {}

    total_hands = 0
    total_upg_bb = 0.0
    total_base_bb = 0.0
    all_upg_lat: list[float] = []

    for p_idx, prof in enumerate(profiles):
        upg_bb = 0.0
        base_bb = 0.0
        prof_lat: list[float] = []
        rng = random.Random(seed + p_idx * 10007)

        for h in range(hands_per_profile):
            deck = list(FULL_DECK)
            rng.shuffle(deck)
            pos = positions[h % len(positions)]
            # Mix 65% heads-up / 2-player postflop spots and 35% 3-way/4-way multiway tables
            num_bots = 1 if (h % 3 != 2) else (2 if (h % 2 == 0) else 3)
            # Vary starting stacks (75% 100 BB deep, 25% 28-45 BB short/mid stacks)
            start_bb = 100.0 if (h % 4 != 3) else float(rng.choice((28.0, 35.0, 45.0)))
            h_seed = seed + p_idx * 100000 + h * 17

            net_u, lat_u = _play_single_hand(
                deck=deck,
                hero_seat_pos=pos,
                bot_profile=prof,
                num_bots=num_bots,
                starting_stack_bb=start_bb,
                use_upgraded_engine=True,
                mc_iterations=mc_iterations,
                hand_seed=h_seed,
            )
            net_b, _ = _play_single_hand(
                deck=deck,
                hero_seat_pos=pos,
                bot_profile=prof,
                num_bots=num_bots,
                starting_stack_bb=start_bb,
                use_upgraded_engine=False,
                mc_iterations=mc_iterations,
                hand_seed=h_seed,
            )
            upg_bb += net_u
            base_bb += net_b
            prof_lat.extend(lat_u)

        upg_bb100 = round((upg_bb / max(1, hands_per_profile)) * 100.0, 2)
        base_bb100 = round((base_bb / max(1, hands_per_profile)) * 100.0, 2)
        by_profile[prof] = {
            "hands": hands_per_profile,
            "upgraded_bb_per_100": upg_bb100,
            "baseline_bb_per_100": base_bb100,
            "edge_gain_bb_per_100": round(upg_bb100 - base_bb100, 2),
            "avg_decision_ms": round(sum(prof_lat) / max(1, len(prof_lat)), 2),
        }
        total_hands += hands_per_profile
        total_upg_bb += upg_bb
        total_base_bb += base_bb
        all_upg_lat.extend(prof_lat)

    overall_upg = round((total_upg_bb / max(1, total_hands)) * 100.0, 2)
    overall_base = round((total_base_bb / max(1, total_hands)) * 100.0, 2)
    sorted_lat = sorted(all_upg_lat)
    p95_ms = sorted_lat[min(len(sorted_lat) - 1, int(len(sorted_lat) * 0.95))] if sorted_lat else 0.0

    return {
        "total_duplicate_hands": total_hands,
        "upgraded_bb_per_100": overall_upg,
        "baseline_bb_per_100": overall_base,
        "edge_gain_bb_per_100": round(overall_upg - overall_base, 2),
        "avg_decision_ms": round(sum(all_upg_lat) / max(1, len(all_upg_lat)), 2),
        "p95_decision_ms": round(p95_ms, 2),
        "wall_time_s": round(time.perf_counter() - t0, 2),
        "by_profile": by_profile,
    }


if __name__ == "__main__":
    import json

    report = run_arena_benchmark(hands_per_profile=400, mc_iterations=280)
    print(json.dumps(report, indent=2, ensure_ascii=False))
