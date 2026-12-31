"""Offline Post-Session River Nash Equilibrium Solver (CFR+) with Exact 52-Card Removal.

Solves a 2-player heads-up River subgame to approximate Nash Equilibrium in pure Python
using O(N) inclusion-exclusion card-removal showdown evaluation (no external libraries).

Game tree (pot P at River root, bet size B, optional raise size R <= effective_stack):
  Root (OOP):
    - CHECK -> IP:
        - CHECK -> Showdown (pot P)
        - BET B -> OOP:
            - FOLD  -> IP wins P (OOP EV = 0, IP EV = P)
            - CALL  -> Showdown (pot P + 2B; win = P+B, lose = -B)
            - RAISE R (if R > B) -> IP:
                - FOLD -> OOP wins P + B (OOP EV = P+B, IP EV = -B)
                - CALL -> Showdown (win = P+R, lose = -R)
    - BET B -> IP:
        - FOLD -> OOP wins P (OOP EV = P, IP EV = 0)
        - CALL -> Showdown (win = P+B, lose = -B)
        - RAISE R (if R > B) -> OOP:
            - FOLD -> IP wins P + B (OOP EV = -B, IP EV = P+B)
            - CALL -> Showdown (win = P+R, lose = -R)

Constant-sum invariant at every terminal leaf: payoff_OOP + payoff_IP == P.
Exploitability = (BR_OOP + BR_IP - P) / 2 >= 0 -> approaches 0 as CFR+ converges.
"""

from __future__ import annotations

from dataclasses import dataclass
import time
from typing import Any, Sequence

from treys import Card

from .bayesian_exploit import SUIT_SYMBOLS, analyze_blockers
from .equity import (
    RANKS,
    RANK_TO_IDX,
    SUITS,
    _weight_combos_for_board,
    expand_villain_range,
    get_evaluator,
    normalize_card,
    parse_cards,
)

SUIT_TO_IDX = {s: idx for idx, s in enumerate(SUITS)}


def _card_to_id(card: str) -> int:
    c = normalize_card(card)
    return RANK_TO_IDX[c[0]] * 4 + SUIT_TO_IDX[c[1]]


def _canonical_pair(c1: int, c2: int) -> tuple[int, int]:
    return (c1, c2) if c1 < c2 else (c2, c1)


@dataclass(frozen=True)
class RiverCombo:
    c1_str: str
    c2_str: str
    c1: int
    c2: int
    key: tuple[int, int]
    treys_rank: int
    weight: float


def _build_river_range(
    board_norm: list[str],
    board_ints: list[int],
    range_spec: str,
    *,
    must_include: tuple[str, str] | None = None,
    max_combos: int = 96,
) -> list[RiverCombo]:
    """Build board-conditioned River range of distinct weighted combos sorted by treys_rank ascending."""
    evaluator = get_evaluator()
    dead_strs = set(board_norm)
    dead_ints = set(board_ints)
    raw_combos = expand_villain_range(range_spec, dead_cards=dead_ints) or []

    # Apply realistic River board weighting (connected hands 1.0, missed draws/air scaled down)
    river_filter = {"air_weight": 0.25, "draw_weight": 0.35, "underpair_weight": 0.30}
    replicated = _weight_combos_for_board(raw_combos, board_ints, river_filter)
    counts: dict[tuple[int, int], int] = {}
    for c1_int, c2_int in replicated:
        pair = (c1_int, c2_int) if c1_int < c2_int else (c2_int, c1_int)
        counts[pair] = counts.get(pair, 0) + 1

    max_cnt = max(counts.values(), default=1)
    weighted_map: dict[tuple[int, int], tuple[str, str, int, int, float]] = {}
    for (c1_int, c2_int), cnt in counts.items():
        s1 = normalize_card(Card.int_to_str(c1_int))
        s2 = normalize_card(Card.int_to_str(c2_int))
        id1, id2 = _card_to_id(s1), _card_to_id(s2)
        key = _canonical_pair(id1, id2)
        weighted_map[key] = (s1, s2, c1_int, c2_int, cnt / max_cnt)

    # Guarantee Hero's exact combo is present with full weight
    must_key: tuple[int, int] | None = None
    if must_include is not None:
        h1, h2 = normalize_card(must_include[0]), normalize_card(must_include[1])
        if h1 in dead_strs or h2 in dead_strs or h1 == h2:
            raise ValueError("Las cartas del Hero colisionan con el board del River.")
        h_ints = parse_cards([h1, h2])
        id1, id2 = _card_to_id(h1), _card_to_id(h2)
        must_key = _canonical_pair(id1, id2)
        weighted_map[must_key] = (h1, h2, h_ints[0], h_ints[1], 1.0)

    # Evaluate exact 7-card river rank once per combo
    evaluated: list[RiverCombo] = []
    for key, (s1, s2, c1_int, c2_int, w) in weighted_map.items():
        r = evaluator.evaluate(board_ints, [c1_int, c2_int])
        id1, id2 = _card_to_id(s1), _card_to_id(s2)
        evaluated.append(RiverCombo(s1, s2, id1, id2, key, r, w))

    # Sort strongest -> weakest (ascending treys score, deterministic tie-break on key)
    evaluated.sort(key=lambda c: (c.treys_rank, c.key))

    # Stratified downsampling if range exceeds max_combos, preserving full strength distribution & Hero's combo
    if len(evaluated) > max_combos:
        step = len(evaluated) / max_combos
        picked_indices = {int(i * step) for i in range(max_combos)}
        if must_key is not None:
            for idx, cb in enumerate(evaluated):
                if cb.key == must_key:
                    picked_indices.add(idx)
                    break
        evaluated = [evaluated[i] for i in sorted(picked_indices)]

    # Normalize total initial weight to 1.0
    total_w = sum(c.weight for c in evaluated)
    if total_w <= 0:
        raise ValueError("El rango del River quedó vacío tras filtrar cartas muertas.")
    return [
        RiverCombo(c.c1_str, c.c2_str, c.c1, c.c2, c.key, c.treys_rank, c.weight / total_w)
        for c in evaluated
    ]


def _eval_fold_ev(
    hero_combos: list[RiverCombo],
    opp_combos: list[RiverCombo],
    opp_reach: list[float],
    payoff: float,
) -> list[float]:
    """O(N) exact card-removal EV when opponent folds (or Hero folds with payoff=0)."""
    if payoff == 0.0:
        return [0.0] * len(hero_combos)
    total = 0.0
    by_card = [0.0] * 52
    by_pair: dict[tuple[int, int], float] = {}
    for cb, w in zip(opp_combos, opp_reach):
        if w == 0.0:
            continue
        total += w
        by_card[cb.c1] += w
        by_card[cb.c2] += w
        by_pair[cb.key] = by_pair.get(cb.key, 0.0) + w

    out = [0.0] * len(hero_combos)
    for i, cb in enumerate(hero_combos):
        valid_w = total - by_card[cb.c1] - by_card[cb.c2] + by_pair.get(cb.key, 0.0)
        out[i] = valid_w * payoff
    return out


def _eval_showdown_ev(
    hero_combos: list[RiverCombo],
    opp_combos: list[RiverCombo],
    opp_reach: list[float],
    win_payoff: float,
    lose_payoff: float,
) -> list[float]:
    """O(N) exact 52-card-removal showdown EV (inclusion-exclusion on rank-sorted combos).

    Both hero_combos and opp_combos MUST be sorted by ascending treys_rank (strongest first).
    """
    tie_payoff = 0.5 * (win_payoff + lose_payoff)

    total_sum = 0.0
    total_card = [0.0] * 52
    for cb, w in zip(opp_combos, opp_reach):
        if w == 0.0:
            continue
        total_sum += w
        total_card[cb.c1] += w
        total_card[cb.c2] += w

    stronger_sum = 0.0
    stronger_card = [0.0] * 52

    n_h = len(hero_combos)
    n_o = len(opp_combos)
    out = [0.0] * n_h

    hi = 0
    oi = 0
    while hi < n_h:
        r = hero_combos[hi].treys_rank

        # Advance all opponent combos strictly stronger than r (treys_rank < r)
        while oi < n_o and opp_combos[oi].treys_rank < r:
            w = opp_reach[oi]
            if w != 0.0:
                oc = opp_combos[oi]
                stronger_sum += w
                stronger_card[oc.c1] += w
                stronger_card[oc.c2] += w
            oi += 1

        # Collect opponent combos tied at rank r (treys_rank == r)
        tie_sum = 0.0
        tie_card: dict[int, float] = {}
        tie_pair: dict[tuple[int, int], float] = {}
        while oi < n_o and opp_combos[oi].treys_rank == r:
            w = opp_reach[oi]
            if w != 0.0:
                oc = opp_combos[oi]
                tie_sum += w
                tie_card[oc.c1] = tie_card.get(oc.c1, 0.0) + w
                tie_card[oc.c2] = tie_card.get(oc.c2, 0.0) + w
                tie_pair[oc.key] = tie_pair.get(oc.key, 0.0) + w
            oi += 1

        weaker_sum = total_sum - stronger_sum - tie_sum

        # Score every Hero combo at rank r
        while hi < n_h and hero_combos[hi].treys_rank == r:
            hc = hero_combos[hi]
            c1, c2 = hc.c1, hc.c2

            # No combo with treys_rank < r can equal (c1, c2) since (c1, c2) has rank r!
            lose_w = stronger_sum - stronger_card[c1] - stronger_card[c2]
            tc1 = tie_card.get(c1, 0.0)
            tc2 = tie_card.get(c2, 0.0)
            tie_w = tie_sum - tc1 - tc2 + tie_pair.get(hc.key, 0.0)
            wc1 = total_card[c1] - stronger_card[c1] - tc1
            wc2 = total_card[c2] - stronger_card[c2] - tc2
            win_w = weaker_sum - wc1 - wc2

            out[hi] = win_w * win_payoff + lose_w * lose_payoff + tie_w * tie_payoff
            hi += 1

        # Merge tied bucket into stronger before moving to next weaker rank
        if tie_sum != 0.0:
            stronger_sum += tie_sum
            for c_idx, cw in tie_card.items():
                stronger_card[c_idx] += cw

    return out


def _regret_matching_plus(regrets: list[list[float]], n_actions: int) -> list[list[float]]:
    """Compute current strategy for each combo from non-negative regrets."""
    n = len(regrets)
    uniform = 1.0 / n_actions
    strat: list[list[float]] = []
    for i in range(n):
        r = regrets[i]
        s = sum(r)
        if s > 1e-12:
            inv = 1.0 / s
            strat.append([x * inv for x in r])
        else:
            strat.append([uniform] * n_actions)
    return strat


def _avg_strategy(strat_sum: list[list[float]], n_actions: int) -> list[list[float]]:
    uniform = 1.0 / n_actions
    avg: list[list[float]] = []
    for row in strat_sum:
        s = sum(row)
        if s > 1e-12:
            inv = 1.0 / s
            avg.append([x * inv for x in row])
        else:
            avg.append([uniform] * n_actions)
    return avg


def _valid_reach_mass(
    hero_combos: list[RiverCombo],
    opp_combos: list[RiverCombo],
    opp_reach: list[float],
) -> list[float]:
    """Total non-conflicting opponent reach probability for each Hero combo."""
    return _eval_fold_ev(hero_combos, opp_combos, opp_reach, 1.0)


LOCK_LABELS_ES: dict[str, str] = {
    "none": "Equilibrio GTO puro (sin bloqueo)",
    "nit": "Bloqueo Rival Nit (casi sin faroles en River)",
    "recreational": "Bloqueo Rival Pagador (paga de más en River)",
    "maniac": "Bloqueo Rival Maníaco (sobre-farolea el River)",
}


def _build_locked_strategies(
    combos: list[RiverCombo],
    lock_profile: str,
    allow_raise: bool,
) -> tuple[list[list[float]], list[list[float]], list[list[float]]]:
    """Build deterministic Node-Lock strategies (bet_node, facing_bet_node, facing_raise_node)
    ordered by combo strength percentile (0.0 = nuts, 1.0 = air)."""
    n = len(combos)
    denom = max(1, n - 1)
    bet_strat: list[list[float]] = []
    fbet_strat: list[list[float]] = []
    fra_strat: list[list[float]] = []

    for idx in range(n):
        r = idx / denom  # 0.0 strongest -> 1.0 weakest
        if lock_profile == "nit":
            # Nit: bets strong value, virtually never bluffs; folds bluff-catchers vs bet/raise
            p_bet = 0.90 if r <= 0.28 else (0.25 if r <= 0.42 else 0.03)
            bet_strat.append([1.0 - p_bet, p_bet])
            if allow_raise:
                if r <= 0.14:
                    fbet_strat.append([0.02, 0.48, 0.50])
                elif r <= 0.34:
                    fbet_strat.append([0.12, 0.85, 0.03])
                else:
                    fbet_strat.append([0.92, 0.07, 0.01])
            else:
                p_call = 0.95 if r <= 0.30 else (0.35 if r <= 0.42 else 0.05)
                fbet_strat.append([1.0 - p_call, p_call])
            p_call_r = 0.92 if r <= 0.18 else 0.06
            fra_strat.append([1.0 - p_call_r, p_call_r])
        elif lock_profile == "recreational":
            # Calling Station: rarely bluffs, massively over-calls bets with medium/weak pairs
            p_bet = 0.86 if r <= 0.36 else (0.20 if r <= 0.48 else 0.05)
            bet_strat.append([1.0 - p_bet, p_bet])
            if allow_raise:
                if r <= 0.16:
                    fbet_strat.append([0.02, 0.58, 0.40])
                elif r <= 0.72:
                    fbet_strat.append([0.12, 0.86, 0.02])
                else:
                    fbet_strat.append([0.78, 0.20, 0.02])
            else:
                p_call = 0.94 if r <= 0.68 else (0.55 if r <= 0.80 else 0.18)
                fbet_strat.append([1.0 - p_call, p_call])
            p_call_r = 0.88 if r <= 0.40 else 0.25
            fra_strat.append([1.0 - p_call_r, p_call_r])
        else:  # "maniac"
            # Maniac: bets value AND massively over-bluffs bottom air; raises aggressively
            p_bet = 0.90 if r <= 0.40 else (0.35 if r <= 0.62 else 0.64)
            bet_strat.append([1.0 - p_bet, p_bet])
            if allow_raise:
                if r <= 0.22:
                    fbet_strat.append([0.02, 0.38, 0.60])
                elif r <= 0.62:
                    fbet_strat.append([0.18, 0.72, 0.10])
                else:
                    fbet_strat.append([0.55, 0.15, 0.30])
            else:
                p_call = 0.92 if r <= 0.58 else 0.32
                fbet_strat.append([1.0 - p_call, p_call])
            p_call_r = 0.85 if r <= 0.45 else 0.22
            fra_strat.append([1.0 - p_call_r, p_call_r])

    return bet_strat, fbet_strat, fra_strat


def _blend_strat(free: list[list[float]], locked: list[list[float]], trust: float) -> list[list[float]]:
    if trust >= 0.999:
        return locked
    if trust <= 0.001:
        return free
    one_m = 1.0 - trust
    return [
        [one_m * f_row[k] + trust * l_row[k] for k in range(len(f_row))]
        for f_row, l_row in zip(free, locked)
    ]


def solve_river_cfr(
    *,
    hero_cards: Sequence[str],
    board_cards: Sequence[str],
    pot: float,
    bet_size: float | None = None,
    effective_stack: float | None = None,
    hero_is_ip: bool = True,
    spot: str = "facing_bet",  # "root_oop", "ip_after_check", "facing_bet", "facing_raise"
    oop_range: str = "top 30%",
    ip_range: str = "top 28%",
    iterations: int = 180,
    max_combos: int = 84,
    villain_lock: str = "none",
    lock_trust: float = 1.0,
    compare_sizes: bool = False,
    _prebuilt_ranges: tuple[list[RiverCombo], list[RiverCombo]] | None = None,
) -> dict[str, Any]:
    """Solve a 2-player River subgame with CFR+ (optional Node Locking + Trust-the-Read + multi-size EV)."""
    t0 = time.perf_counter()
    if len(board_cards) != 5:
        raise ValueError("El solver CFR+ de River requiere exactamente 5 cartas en el board.")
    if len(hero_cards) != 2:
        raise ValueError("Se requieren exactamente 2 cartas del Hero.")
    if pot <= 0:
        raise ValueError("El bote del River debe ser mayor que 0.")

    lock_clean = villain_lock.strip().lower() if villain_lock else "none"
    if lock_clean in {"standard", "gto", ""}:
        lock_clean = "none"
    if lock_clean not in LOCK_LABELS_ES:
        raise ValueError(f"Bloqueo de rival inválido: {villain_lock!r}. Usa 'none', 'nit', 'recreational' o 'maniac'.")
    trust = max(0.0, min(1.0, float(lock_trust))) if lock_clean != "none" else 0.0

    board_norm = [normalize_card(c) for c in board_cards]
    hero_norm = [normalize_card(c) for c in hero_cards]
    board_ints = parse_cards(board_norm)

    P = float(pot)
    eff_stack = float(effective_stack) if (effective_stack and effective_stack > 0) else max(P * 1.8, 10.0)
    B = float(bet_size) if (bet_size and bet_size > 0) else round(P * 0.66, 2)
    B = min(B, eff_stack)
    R = min(round(B * 2.5, 2), eff_stack)
    allow_raise = (R > B + 0.05)

    if _prebuilt_ranges is not None:
        oop_combos, ip_combos = _prebuilt_ranges
    else:
        oop_combos = _build_river_range(
            board_norm,
            board_ints,
            oop_range,
            must_include=None if hero_is_ip else (hero_norm[0], hero_norm[1]),
            max_combos=max_combos,
        )
        ip_combos = _build_river_range(
            board_norm,
            board_ints,
            ip_range,
            must_include=(hero_norm[0], hero_norm[1]) if hero_is_ip else None,
            max_combos=max_combos,
        )

    n_o = len(oop_combos)
    n_i = len(ip_combos)
    w_o = [c.weight for c in oop_combos]
    w_i = [c.weight for c in ip_combos]

    # Action counts per decision node
    n_act_face_bet = 3 if allow_raise else 2  # [FOLD, CALL, (RAISE)]

    # Precompute villain Node-Lock strategies if active (villain = OOP if hero_is_ip else IP)
    lock_oop = lock_clean != "none" and hero_is_ip
    lock_ip = lock_clean != "none" and not hero_is_ip
    if lock_oop:
        lk_o_root, lk_o_fbet, lk_o_fra = _build_locked_strategies(oop_combos, lock_clean, allow_raise)
    else:
        lk_o_root = lk_o_fbet = lk_o_fra = []
    if lock_ip:
        lk_i_chk, lk_i_fbet, lk_i_fra = _build_locked_strategies(ip_combos, lock_clean, allow_raise)
    else:
        lk_i_chk = lk_i_fbet = lk_i_fra = []

    # Regret+ tables and cumulative strategy tables
    reg_o_root = [[0.0, 0.0] for _ in range(n_o)]               # [CHECK, BET]
    sum_o_root = [[0.0, 0.0] for _ in range(n_o)]
    reg_i_chk = [[0.0, 0.0] for _ in range(n_i)]                # after OOP CHECK: [CHECK, BET]
    sum_i_chk = [[0.0, 0.0] for _ in range(n_i)]
    reg_o_fbet = [[0.0] * n_act_face_bet for _ in range(n_o)]   # after OOP CHECK -> IP BET: [FOLD, CALL, RAISE?]
    sum_o_fbet = [[0.0] * n_act_face_bet for _ in range(n_o)]
    reg_i_fra = [[0.0, 0.0] for _ in range(n_i)]                # after OOP CHECK -> IP BET -> OOP RAISE: [FOLD, CALL]
    sum_i_fra = [[0.0, 0.0] for _ in range(n_i)]

    reg_i_fbet = [[0.0] * n_act_face_bet for _ in range(n_i)]   # after OOP BET: [FOLD, CALL, RAISE?]
    sum_i_fbet = [[0.0] * n_act_face_bet for _ in range(n_i)]
    reg_o_fra = [[0.0, 0.0] for _ in range(n_o)]                # after OOP BET -> IP RAISE: [FOLD, CALL]
    sum_o_fra = [[0.0, 0.0] for _ in range(n_o)]

    warmup = max(10, iterations // 6)

    for it in range(1, iterations + 1):
        lin_w = float(max(1, it - warmup)) if it > warmup else 0.0

        # Current strategies from Regret Matching+ (blended with Node Lock for villain when active)
        s_o_root = _regret_matching_plus(reg_o_root, 2)
        s_i_chk = _regret_matching_plus(reg_i_chk, 2)
        s_o_fbet = _regret_matching_plus(reg_o_fbet, n_act_face_bet)
        s_i_fra = _regret_matching_plus(reg_i_fra, 2)
        s_i_fbet = _regret_matching_plus(reg_i_fbet, n_act_face_bet)
        s_o_fra = _regret_matching_plus(reg_o_fra, 2)
        if lock_oop:
            s_o_root = _blend_strat(s_o_root, lk_o_root, trust)
            s_o_fbet = _blend_strat(s_o_fbet, lk_o_fbet, trust)
            s_o_fra = _blend_strat(s_o_fra, lk_o_fra, trust)
        if lock_ip:
            s_i_chk = _blend_strat(s_i_chk, lk_i_chk, trust)
            s_i_fbet = _blend_strat(s_i_fbet, lk_i_fbet, trust)
            s_i_fra = _blend_strat(s_i_fra, lk_i_fra, trust)

        # ----- UPDATE OOP (player 0) given IP strategy -----
        # Opponent (IP) reaches along each branch:
        ip_chk_chk = [w_i[j] * s_i_chk[j][0] for j in range(n_i)]
        ip_chk_bet = [w_i[j] * s_i_chk[j][1] for j in range(n_i)]
        ip_fbet_fold = [w_i[j] * s_i_fbet[j][0] for j in range(n_i)]
        ip_fbet_call = [w_i[j] * s_i_fbet[j][1] for j in range(n_i)]

        # Node: OOP after CHECK -> IP BET
        ev_o_fb_fold = [0.0] * n_o
        ev_o_fb_call = _eval_showdown_ev(oop_combos, ip_combos, ip_chk_bet, P + B, -B)
        if allow_raise:
            ip_fra_fold = [ip_chk_bet[j] * s_i_fra[j][0] for j in range(n_i)]
            ip_fra_call = [ip_chk_bet[j] * s_i_fra[j][1] for j in range(n_i)]
            ev_o_fb_raise_f = _eval_fold_ev(oop_combos, ip_combos, ip_fra_fold, P + B)
            ev_o_fb_raise_c = _eval_showdown_ev(oop_combos, ip_combos, ip_fra_call, P + R, -R)
            ev_o_fb_raise = [ev_o_fb_raise_f[i] + ev_o_fb_raise_c[i] for i in range(n_o)]
            ev_o_fbet = [
                s_o_fbet[i][0] * ev_o_fb_fold[i]
                + s_o_fbet[i][1] * ev_o_fb_call[i]
                + s_o_fbet[i][2] * ev_o_fb_raise[i]
                for i in range(n_o)
            ]
        else:
            ev_o_fb_raise = [0.0] * n_o
            ev_o_fbet = [
                s_o_fbet[i][0] * ev_o_fb_fold[i] + s_o_fbet[i][1] * ev_o_fb_call[i]
                for i in range(n_o)
            ]

        # Node: OOP CHECK value = (IP checks back) + (IP bets -> OOP responds)
        ev_o_chk_sd = _eval_showdown_ev(oop_combos, ip_combos, ip_chk_chk, P, 0.0)
        ev_o_root_chk = [ev_o_chk_sd[i] + ev_o_fbet[i] for i in range(n_o)]

        # Node: OOP after BET -> IP RAISE
        ev_o_bet_fold = _eval_fold_ev(oop_combos, ip_combos, ip_fbet_fold, P)
        ev_o_bet_call = _eval_showdown_ev(oop_combos, ip_combos, ip_fbet_call, P + B, -B)
        if allow_raise:
            ip_fbet_raise = [w_i[j] * s_i_fbet[j][2] for j in range(n_i)]
            ev_o_fra_fold = _eval_fold_ev(oop_combos, ip_combos, ip_fbet_raise, -B)
            ev_o_fra_call = _eval_showdown_ev(oop_combos, ip_combos, ip_fbet_raise, P + R, -R)
            ev_o_fra_node = [
                s_o_fra[i][0] * ev_o_fra_fold[i] + s_o_fra[i][1] * ev_o_fra_call[i]
                for i in range(n_o)
            ]
            ev_o_root_bet = [ev_o_bet_fold[i] + ev_o_bet_call[i] + ev_o_fra_node[i] for i in range(n_o)]
        else:
            ev_o_fra_fold = ev_o_fra_call = ev_o_fra_node = [0.0] * n_o
            ev_o_root_bet = [ev_o_bet_fold[i] + ev_o_bet_call[i] for i in range(n_o)]

        # Update OOP regrets (CFR+ clamps regrets at >= 0) & accumulate strategy sum
        for i in range(n_o):
            # Root OOP
            v_root = s_o_root[i][0] * ev_o_root_chk[i] + s_o_root[i][1] * ev_o_root_bet[i]
            reg_o_root[i][0] = max(0.0, reg_o_root[i][0] + (ev_o_root_chk[i] - v_root))
            reg_o_root[i][1] = max(0.0, reg_o_root[i][1] + (ev_o_root_bet[i] - v_root))

            # Facing IP bet after OOP check
            v_fb = ev_o_fbet[i]
            reg_o_fbet[i][0] = max(0.0, reg_o_fbet[i][0] + (ev_o_fb_fold[i] - v_fb))
            reg_o_fbet[i][1] = max(0.0, reg_o_fbet[i][1] + (ev_o_fb_call[i] - v_fb))
            if allow_raise:
                reg_o_fbet[i][2] = max(0.0, reg_o_fbet[i][2] + (ev_o_fb_raise[i] - v_fb))
                # Facing IP raise after OOP bet
                v_fr = ev_o_fra_node[i]
                reg_o_fra[i][0] = max(0.0, reg_o_fra[i][0] + (ev_o_fra_fold[i] - v_fr))
                reg_o_fra[i][1] = max(0.0, reg_o_fra[i][1] + (ev_o_fra_call[i] - v_fr))

            if lin_w > 0.0:
                reach_o_root = w_o[i] * lin_w
                sum_o_root[i][0] += reach_o_root * s_o_root[i][0]
                sum_o_root[i][1] += reach_o_root * s_o_root[i][1]

                reach_o_chk = reach_o_root * s_o_root[i][0]
                sum_o_fbet[i][0] += reach_o_chk * s_o_fbet[i][0]
                sum_o_fbet[i][1] += reach_o_chk * s_o_fbet[i][1]
                if allow_raise:
                    sum_o_fbet[i][2] += reach_o_chk * s_o_fbet[i][2]
                    reach_o_bet = reach_o_root * s_o_root[i][1]
                    sum_o_fra[i][0] += reach_o_bet * s_o_fra[i][0]
                    sum_o_fra[i][1] += reach_o_bet * s_o_fra[i][1]

        # Recompute updated OOP strategy for alternating CFR+ update on IP
        s_o_root = _regret_matching_plus(reg_o_root, 2)
        s_o_fbet = _regret_matching_plus(reg_o_fbet, n_act_face_bet)
        s_o_fra = _regret_matching_plus(reg_o_fra, 2)
        if lock_oop:
            s_o_root = _blend_strat(s_o_root, lk_o_root, trust)
            s_o_fbet = _blend_strat(s_o_fbet, lk_o_fbet, trust)
            s_o_fra = _blend_strat(s_o_fra, lk_o_fra, trust)

        # ----- UPDATE IP (player 1) given updated OOP strategy -----
        oop_chk = [w_o[i] * s_o_root[i][0] for i in range(n_o)]
        oop_bet = [w_o[i] * s_o_root[i][1] for i in range(n_o)]
        oop_chk_fold = [oop_chk[i] * s_o_fbet[i][0] for i in range(n_o)]
        oop_chk_call = [oop_chk[i] * s_o_fbet[i][1] for i in range(n_o)]

        # Node: IP after OOP CHECK
        ev_i_chk_chk = _eval_showdown_ev(ip_combos, oop_combos, oop_chk, P, 0.0)
        ev_i_chk_bet_f = _eval_fold_ev(ip_combos, oop_combos, oop_chk_fold, P)
        ev_i_chk_bet_c = _eval_showdown_ev(ip_combos, oop_combos, oop_chk_call, P + B, -B)
        if allow_raise:
            oop_chk_raise = [oop_chk[i] * s_o_fbet[i][2] for i in range(n_o)]
            ev_i_fra_fold = _eval_fold_ev(ip_combos, oop_combos, oop_chk_raise, -B)
            ev_i_fra_call = _eval_showdown_ev(ip_combos, oop_combos, oop_chk_raise, P + R, -R)
            ev_i_fra_node = [
                s_i_fra[j][0] * ev_i_fra_fold[j] + s_i_fra[j][1] * ev_i_fra_call[j]
                for j in range(n_i)
            ]
            ev_i_chk_bet = [ev_i_chk_bet_f[j] + ev_i_chk_bet_c[j] + ev_i_fra_node[j] for j in range(n_i)]
        else:
            ev_i_fra_fold = ev_i_fra_call = ev_i_fra_node = [0.0] * n_i
            ev_i_chk_bet = [ev_i_chk_bet_f[j] + ev_i_chk_bet_c[j] for j in range(n_i)]

        # Node: IP after OOP BET
        ev_i_fb_fold = [0.0] * n_i
        ev_i_fb_call = _eval_showdown_ev(ip_combos, oop_combos, oop_bet, P + B, -B)
        if allow_raise:
            oop_bet_fold = [oop_bet[i] * s_o_fra[i][0] for i in range(n_o)]
            oop_bet_call = [oop_bet[i] * s_o_fra[i][1] for i in range(n_o)]
            ev_i_fb_raise_f = _eval_fold_ev(ip_combos, oop_combos, oop_bet_fold, P + B)
            ev_i_fb_raise_c = _eval_showdown_ev(ip_combos, oop_combos, oop_bet_call, P + R, -R)
            ev_i_fb_raise = [ev_i_fb_raise_f[j] + ev_i_fb_raise_c[j] for j in range(n_i)]
            ev_i_fbet = [
                s_i_fbet[j][0] * ev_i_fb_fold[j]
                + s_i_fbet[j][1] * ev_i_fb_call[j]
                + s_i_fbet[j][2] * ev_i_fb_raise[j]
                for j in range(n_i)
            ]
        else:
            ev_i_fb_raise = [0.0] * n_i
            ev_i_fbet = [
                s_i_fbet[j][0] * ev_i_fb_fold[j] + s_i_fbet[j][1] * ev_i_fb_call[j]
                for j in range(n_i)
            ]

        for j in range(n_i):
            v_ic = s_i_chk[j][0] * ev_i_chk_chk[j] + s_i_chk[j][1] * ev_i_chk_bet[j]
            reg_i_chk[j][0] = max(0.0, reg_i_chk[j][0] + (ev_i_chk_chk[j] - v_ic))
            reg_i_chk[j][1] = max(0.0, reg_i_chk[j][1] + (ev_i_chk_bet[j] - v_ic))

            v_ifb = ev_i_fbet[j]
            reg_i_fbet[j][0] = max(0.0, reg_i_fbet[j][0] + (ev_i_fb_fold[j] - v_ifb))
            reg_i_fbet[j][1] = max(0.0, reg_i_fbet[j][1] + (ev_i_fb_call[j] - v_ifb))
            if allow_raise:
                reg_i_fbet[j][2] = max(0.0, reg_i_fbet[j][2] + (ev_i_fb_raise[j] - v_ifb))
                v_ifr = ev_i_fra_node[j]
                reg_i_fra[j][0] = max(0.0, reg_i_fra[j][0] + (ev_i_fra_fold[j] - v_ifr))
                reg_i_fra[j][1] = max(0.0, reg_i_fra[j][1] + (ev_i_fra_call[j] - v_ifr))

            if lin_w > 0.0:
                reach_i = w_i[j] * lin_w
                sum_i_chk[j][0] += reach_i * s_i_chk[j][0]
                sum_i_chk[j][1] += reach_i * s_i_chk[j][1]
                sum_i_fbet[j][0] += reach_i * s_i_fbet[j][0]
                sum_i_fbet[j][1] += reach_i * s_i_fbet[j][1]
                if allow_raise:
                    sum_i_fbet[j][2] += reach_i * s_i_fbet[j][2]
                    reach_i_bet = reach_i * s_i_chk[j][1]
                    sum_i_fra[j][0] += reach_i_bet * s_i_fra[j][0]
                    sum_i_fra[j][1] += reach_i_bet * s_i_fra[j][1]

    # Average Nash Equilibrium strategies (applying exact villain lock mixture when active)
    avg_o_root = _blend_strat(_avg_strategy(sum_o_root, 2), lk_o_root, trust) if lock_oop else _avg_strategy(sum_o_root, 2)
    avg_i_chk = _blend_strat(_avg_strategy(sum_i_chk, 2), lk_i_chk, trust) if lock_ip else _avg_strategy(sum_i_chk, 2)
    avg_o_fbet = _blend_strat(_avg_strategy(sum_o_fbet, n_act_face_bet), lk_o_fbet, trust) if lock_oop else _avg_strategy(sum_o_fbet, n_act_face_bet)
    avg_i_fra = _blend_strat(_avg_strategy(sum_i_fra, 2), lk_i_fra, trust) if lock_ip else _avg_strategy(sum_i_fra, 2)
    avg_i_fbet = _blend_strat(_avg_strategy(sum_i_fbet, n_act_face_bet), lk_i_fbet, trust) if lock_ip else _avg_strategy(sum_i_fbet, n_act_face_bet)
    avg_o_fra = _blend_strat(_avg_strategy(sum_o_fra, 2), lk_o_fra, trust) if lock_oop else _avg_strategy(sum_o_fra, 2)

    # Compute exact Nash Best-Response Exploitability & final per-action EVs under average strategy
    # Total valid pair mass Z = sum_{i,j non-conflicting} w_o[i]*w_i[j]
    z_o = _valid_reach_mass(oop_combos, ip_combos, w_i)
    pair_mass = sum(w_o[i] * z_o[i] for i in range(n_o))
    norm_pair = pair_mass if pair_mass > 1e-12 else 1.0

    # OOP Best Response EV vs IP average strategy
    a_ip_cc = [w_i[j] * avg_i_chk[j][0] for j in range(n_i)]
    a_ip_cb = [w_i[j] * avg_i_chk[j][1] for j in range(n_i)]
    a_ip_fbf = [w_i[j] * avg_i_fbet[j][0] for j in range(n_i)]
    a_ip_fbc = [w_i[j] * avg_i_fbet[j][1] for j in range(n_i)]

    o_fb_c = _eval_showdown_ev(oop_combos, ip_combos, a_ip_cb, P + B, -B)
    if allow_raise:
        a_ip_frf = [a_ip_cb[j] * avg_i_fra[j][0] for j in range(n_i)]
        a_ip_frc = [a_ip_cb[j] * avg_i_fra[j][1] for j in range(n_i)]
        o_fb_r_f = _eval_fold_ev(oop_combos, ip_combos, a_ip_frf, P + B)
        o_fb_r_c = _eval_showdown_ev(oop_combos, ip_combos, a_ip_frc, P + R, -R)
        o_fb_r = [o_fb_r_f[i] + o_fb_r_c[i] for i in range(n_o)]
        br_o_fbet = [max(0.0, o_fb_c[i], o_fb_r[i]) for i in range(n_o)]
        a_ip_fbr = [w_i[j] * avg_i_fbet[j][2] for j in range(n_i)]
        o_fra_f = _eval_fold_ev(oop_combos, ip_combos, a_ip_fbr, -B)
        o_fra_c = _eval_showdown_ev(oop_combos, ip_combos, a_ip_fbr, P + R, -R)
        br_o_fra = [max(o_fra_f[i], o_fra_c[i]) for i in range(n_o)]
    else:
        o_fb_r = [0.0] * n_o
        br_o_fbet = [max(0.0, o_fb_c[i]) for i in range(n_o)]
        o_fra_f = o_fra_c = br_o_fra = [0.0] * n_o

    o_chk_sd = _eval_showdown_ev(oop_combos, ip_combos, a_ip_cc, P, 0.0)
    o_root_chk_ev = [o_chk_sd[i] + (avg_o_fbet[i][1] * o_fb_c[i] + (avg_o_fbet[i][2] * o_fb_r[i] if allow_raise else 0.0)) for i in range(n_o)]
    o_bet_f = _eval_fold_ev(oop_combos, ip_combos, a_ip_fbf, P)
    o_bet_c = _eval_showdown_ev(oop_combos, ip_combos, a_ip_fbc, P + B, -B)
    o_root_bet_ev = [o_bet_f[i] + o_bet_c[i] + (avg_o_fra[i][0] * o_fra_f[i] + avg_o_fra[i][1] * o_fra_c[i] if allow_raise else 0.0) for i in range(n_o)]
    br_o_total = sum(
        w_o[i] * max(o_chk_sd[i] + br_o_fbet[i], o_bet_f[i] + o_bet_c[i] + br_o_fra[i])
        for i in range(n_o)
    ) / norm_pair

    # IP Best Response EV vs OOP average strategy
    a_oop_chk = [w_o[i] * avg_o_root[i][0] for i in range(n_o)]
    a_oop_bet = [w_o[i] * avg_o_root[i][1] for i in range(n_o)]
    a_oop_cf = [a_oop_chk[i] * avg_o_fbet[i][0] for i in range(n_o)]
    a_oop_cc = [a_oop_chk[i] * avg_o_fbet[i][1] for i in range(n_o)]

    i_chk_chk = _eval_showdown_ev(ip_combos, oop_combos, a_oop_chk, P, 0.0)
    i_cb_f = _eval_fold_ev(ip_combos, oop_combos, a_oop_cf, P)
    i_cb_c = _eval_showdown_ev(ip_combos, oop_combos, a_oop_cc, P + B, -B)
    i_fb_c = _eval_showdown_ev(ip_combos, oop_combos, a_oop_bet, P + B, -B)
    if allow_raise:
        a_oop_cr = [a_oop_chk[i] * avg_o_fbet[i][2] for i in range(n_o)]
        i_fra_f = _eval_fold_ev(ip_combos, oop_combos, a_oop_cr, -B)
        i_fra_c = _eval_showdown_ev(ip_combos, oop_combos, a_oop_cr, P + R, -R)
        br_i_fra = [max(i_fra_f[j], i_fra_c[j]) for j in range(n_i)]
        i_chk_bet = [i_cb_f[j] + i_cb_c[j] + avg_i_fra[j][0] * i_fra_f[j] + avg_i_fra[j][1] * i_fra_c[j] for j in range(n_i)]

        a_oop_bf = [a_oop_bet[i] * avg_o_fra[i][0] for i in range(n_o)]
        a_oop_bc = [a_oop_bet[i] * avg_o_fra[i][1] for i in range(n_o)]
        i_fb_rf = _eval_fold_ev(ip_combos, oop_combos, a_oop_bf, P + B)
        i_fb_rc = _eval_showdown_ev(ip_combos, oop_combos, a_oop_bc, P + R, -R)
        i_fb_r = [i_fb_rf[j] + i_fb_rc[j] for j in range(n_i)]
        br_i_fbet = [max(0.0, i_fb_c[j], i_fb_r[j]) for j in range(n_i)]
    else:
        br_i_fra = [0.0] * n_i
        i_chk_bet = [i_cb_f[j] + i_cb_c[j] for j in range(n_i)]
        i_fb_r = [0.0] * n_i
        br_i_fbet = [max(0.0, i_fb_c[j]) for j in range(n_i)]

    br_i_total = sum(
        w_i[j] * (max(i_chk_chk[j], i_cb_f[j] + i_cb_c[j] + br_i_fra[j]) + br_i_fbet[j])
        for j in range(n_i)
    ) / norm_pair

    exploitability_usd = max(0.0, 0.5 * (br_o_total + br_i_total - P))
    exploitability_pct_pot = (exploitability_usd / P) * 100.0

    # Extract Hero's exact combo Nash strategy & conditional EVs at the requested decision spot
    hero_key = _canonical_pair(_card_to_id(hero_norm[0]), _card_to_id(hero_norm[1]))
    hero_list = ip_combos if hero_is_ip else oop_combos
    hero_idx = next(idx for idx, c in enumerate(hero_list) if c.key == hero_key)

    def _cond_ev(raw_ev: float, mass: float) -> float:
        return round(raw_ev / mass, 2) if mass > 1e-12 else 0.0

    actions_out: list[dict[str, Any]] = []
    spot_clean = spot.strip().lower()
    if spot_clean == "root_oop" or (not hero_is_ip and spot_clean == "bet_or_check"):
        mass = z_o[hero_idx]
        actions_out = [
            {"action": "CHECK", "freq": round(avg_o_root[hero_idx][0], 4), "ev_usd": _cond_ev(o_root_chk_ev[hero_idx], mass)},
            {"action": f"BET ${B:g}", "freq": round(avg_o_root[hero_idx][1], 4), "ev_usd": _cond_ev(o_root_bet_ev[hero_idx], mass)},
        ]
        spot_label = "OOP en el River (primero en hablar)"
    elif spot_clean == "ip_after_check" or (hero_is_ip and spot_clean == "bet_or_check"):
        mass = _valid_reach_mass(ip_combos, oop_combos, a_oop_chk)[hero_idx]
        actions_out = [
            {"action": "CHECK", "freq": round(avg_i_chk[hero_idx][0], 4), "ev_usd": _cond_ev(i_chk_chk[hero_idx], mass)},
            {"action": f"BET ${B:g}", "freq": round(avg_i_chk[hero_idx][1], 4), "ev_usd": _cond_ev(i_chk_bet[hero_idx], mass)},
        ]
        spot_label = "IP en el River (tras Check del rival)"
    elif spot_clean == "facing_raise" and allow_raise:
        if hero_is_ip:
            mass = _valid_reach_mass(ip_combos, oop_combos, a_oop_cr)[hero_idx]
            actions_out = [
                {"action": "FOLD", "freq": round(avg_i_fra[hero_idx][0], 4), "ev_usd": _cond_ev(i_fra_f[hero_idx], mass)},
                {"action": f"CALL ${R - B:g}", "freq": round(avg_i_fra[hero_idx][1], 4), "ev_usd": _cond_ev(i_fra_c[hero_idx], mass)},
            ]
        else:
            mass = _valid_reach_mass(oop_combos, ip_combos, a_ip_fbr)[hero_idx]
            actions_out = [
                {"action": "FOLD", "freq": round(avg_o_fra[hero_idx][0], 4), "ev_usd": _cond_ev(o_fra_f[hero_idx], mass)},
                {"action": f"CALL ${R - B:g}", "freq": round(avg_o_fra[hero_idx][1], 4), "ev_usd": _cond_ev(o_fra_c[hero_idx], mass)},
            ]
        spot_label = f"Frente a Resubida en River (${R:g})"
    else:
        # Default: facing River bet B
        if hero_is_ip:
            mass = _valid_reach_mass(ip_combos, oop_combos, a_oop_bet)[hero_idx]
            actions_out = [
                {"action": "FOLD", "freq": round(avg_i_fbet[hero_idx][0], 4), "ev_usd": 0.0},
                {"action": f"CALL ${B:g}", "freq": round(avg_i_fbet[hero_idx][1], 4), "ev_usd": _cond_ev(i_fb_c[hero_idx], mass)},
            ]
            if allow_raise:
                actions_out.append(
                    {"action": f"RAISE ${R:g}", "freq": round(avg_i_fbet[hero_idx][2], 4), "ev_usd": _cond_ev(i_fb_r[hero_idx], mass)}
                )
        else:
            mass = _valid_reach_mass(oop_combos, ip_combos, a_ip_cb)[hero_idx]
            actions_out = [
                {"action": "FOLD", "freq": round(avg_o_fbet[hero_idx][0], 4), "ev_usd": 0.0},
                {"action": f"CALL ${B:g}", "freq": round(avg_o_fbet[hero_idx][1], 4), "ev_usd": _cond_ev(o_fb_c[hero_idx], mass)},
            ]
            if allow_raise:
                actions_out.append(
                    {"action": f"CHECK-RAISE ${R:g}", "freq": round(avg_o_fbet[hero_idx][2], 4), "ev_usd": _cond_ev(o_fb_r[hero_idx], mass)}
                )
        spot_label = f"Frente a apuesta en River (${B:g} en bote ${P:g})"

    # Range-wide equilibrium metrics for study insight
    oop_bet_freq = sum(w_o[i] * avg_o_root[i][1] for i in range(n_o))
    ip_bet_vs_chk_freq = sum(w_i[j] * avg_i_chk[j][1] for j in range(n_i))
    ip_defend_vs_bet = sum(w_i[j] * (1.0 - avg_i_fbet[j][0]) for j in range(n_i))
    oop_defend_vs_bet = sum(w_o[i] * (1.0 - avg_o_fbet[i][0]) for i in range(n_o))
    bet_s = B / P
    alpha = bet_s / (1.0 + bet_s)
    mdf = 1.0 - alpha

    evaluator = get_evaluator()
    rank_cls = evaluator.get_rank_class(hero_list[hero_idx].treys_rank)
    blockers = analyze_blockers(hero_norm, board_norm, rank_cls)

    best_act = max(actions_out, key=lambda a: a["freq"])

    size_comparison: list[dict[str, Any]] | None = None
    if compare_sizes and spot_clean in {"root_oop", "ip_after_check", "bet_or_check"}:
        size_candidates = [
            ("33% bote", round(min(eff_stack, P * 0.33), 2)),
            ("66% bote", round(min(eff_stack, P * 0.66), 2)),
            ("100% bote", round(min(eff_stack, P * 1.00), 2)),
        ]
        if eff_stack > P * 1.15:
            size_candidates.append(("All-in", round(eff_stack, 2)))
        seen_sizes: set[float] = set()
        size_comparison = []
        sub_iters = max(60, min(90, iterations // 2))
        for lbl, cand_b in size_candidates:
            if cand_b <= 0 or cand_b in seen_sizes:
                continue
            seen_sizes.add(cand_b)
            sub = solve_river_cfr(
                hero_cards=hero_norm,
                board_cards=board_norm,
                pot=P,
                bet_size=cand_b,
                effective_stack=eff_stack,
                hero_is_ip=hero_is_ip,
                spot=spot,
                oop_range=oop_range,
                ip_range=ip_range,
                iterations=sub_iters,
                max_combos=min(max_combos, 64),
                villain_lock=lock_clean,
                lock_trust=trust if lock_clean != "none" else 1.0,
                compare_sizes=False,
            )
            chk_ev = next((a["ev_usd"] for a in sub["actions"] if a["action"] == "CHECK"), 0.0)
            bet_act = next((a for a in sub["actions"] if a["action"].startswith("BET")), None)
            bet_ev = bet_act["ev_usd"] if bet_act else chk_ev
            size_comparison.append(
                {
                    "label": lbl,
                    "bet_size_usd": cand_b,
                    "bet_freq": bet_act["freq"] if bet_act else 0.0,
                    "bet_ev_usd": bet_ev,
                    "check_ev_usd": chk_ev,
                    "ev_gain_usd": round(bet_ev - chk_ev, 2),
                }
            )
        size_comparison.sort(key=lambda x: x["bet_ev_usd"], reverse=True)

    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    return {
        "hero_cards": hero_norm,
        "board_cards": board_norm,
        "spot_label": spot_label,
        "pot_usd": round(P, 2),
        "bet_size_usd": round(B, 2),
        "raise_size_usd": round(R, 2) if allow_raise else None,
        "bet_frac_pot": round(bet_s, 3),
        "alpha": round(alpha, 4),
        "mdf": round(mdf, 4),
        "villain_lock": lock_clean,
        "lock_trust": round(trust, 2) if lock_clean != "none" else 0.0,
        "lock_label_es": LOCK_LABELS_ES[lock_clean],
        "recommended_action": best_act["action"],
        "actions": actions_out,
        "size_comparison": size_comparison,
        "blockers": blockers,
        "range_summary": {
            "oop_combos": n_o,
            "ip_combos": n_i,
            "oop_bet_pct": round(oop_bet_freq * 100.0, 1),
            "ip_bet_vs_check_pct": round(ip_bet_vs_chk_freq * 100.0, 1),
            "ip_defend_pct": round(ip_defend_vs_bet * 100.0, 1),
            "oop_defend_pct": round(oop_defend_vs_bet * 100.0, 1),
        },
        "convergence": {
            "iterations": iterations,
            "exploitability_usd": round(exploitability_usd, 4),
            "exploitability_pct_pot": round(exploitability_pct_pot, 2),
        },
        "elapsed_ms": round(elapsed_ms, 2),
    }
