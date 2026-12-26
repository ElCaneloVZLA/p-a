"""Fast local Monte Carlo Texas Hold'em equity calculator powered by treys."""

from __future__ import annotations

from dataclasses import dataclass
import random
import re
import time
from typing import Iterable, Sequence

from treys import Card, Deck, Evaluator

RANKS = "23456789TJQKA"
RANK_TO_IDX = {r: i for i, r in enumerate(RANKS)}
SUITS = "shdc"

# Module-level singletons avoid ~200ms LookupTable rebuild per call.
_EVALUATOR = Evaluator()
_FULL_DECK: tuple[int, ...] = tuple(Deck.GetFullDeck())
_STRAIGHT_MASKS: tuple[int, ...] = tuple(
    [0b1_0000_0000_1111] + [0b11111 << shift for shift in range(9)]
)


def _weight_combos_for_board(
    combos: list[tuple[int, int]],
    board: Sequence[int],
    board_filter: dict[str, float],
) -> list[tuple[int, int]]:
    """
    Condition a preflop villain range against the actual community cards (Board-Aware Monte Carlo).

    Connected hands (pairs hitting the board, strong pocket pairs, sets, straights, flushes) keep
    weight 1.0; draws and underpairs get intermediate weights; unconnected air is scaled down to a
    realistic street- and bet-size-dependent bluff frequency using integer replication for O(1) sampling.
    """
    if len(board) < 3 or not combos:
        return combos

    air_w = float(board_filter.get("air_weight", 0.25))
    draw_w = float(board_filter.get("draw_weight", 0.85))
    underpair_w = float(board_filter.get("underpair_weight", 0.35))
    is_river = len(board) == 5

    b_ranks = [Card.get_rank_int(c) for c in board]
    b_suits = [Card.get_suit_int(c) for c in board]
    b_rank_set = set(b_ranks)
    b_rank_mask = 0
    for r in b_ranks:
        b_rank_mask |= 1 << r

    sorted_uniq = sorted(b_rank_set, reverse=True)
    b_second = sorted_uniq[1] if len(sorted_uniq) > 1 else sorted_uniq[0]

    b_suit_counts: dict[int, int] = {1: 0, 2: 0, 4: 0, 8: 0}
    for s in b_suits:
        b_suit_counts[s] = b_suit_counts.get(s, 0) + 1

    weighted: list[tuple[int, int]] = []
    for c1, c2 in combos:
        r1 = Card.get_rank_int(c1)
        r2 = Card.get_rank_int(c2)
        s1 = Card.get_suit_int(c1)
        s2 = Card.get_suit_int(c2)

        full_mask = b_rank_mask | (1 << r1) | (1 << r2)

        hits_board = (r1 in b_rank_set) or (r2 in b_rank_set)
        strong_pp = (r1 == r2) and (r1 >= b_second)
        made_flush = (
            (s1 == s2 and b_suit_counts.get(s1, 0) >= 3)
            or b_suit_counts.get(s1, 0) >= 4
            or b_suit_counts.get(s2, 0) >= 4
        )
        made_straight = any(
            (full_mask & sm) == sm and (b_rank_mask & sm) != sm for sm in _STRAIGHT_MASKS
        )

        if hits_board or strong_pp or made_flush or made_straight:
            w = 1.0
        elif r1 == r2:
            w = underpair_w
        elif not is_river:
            flush_draw = (
                (s1 == s2 and b_suit_counts.get(s1, 0) == 2)
                or (b_suit_counts.get(s1, 0) == 3 and r1 >= 8)
                or (b_suit_counts.get(s2, 0) == 3 and r2 >= 8)
            )
            if flush_draw:
                w = draw_w
            else:
                completers = 0
                for sm in _STRAIGHT_MASKS:
                    missing = sm & ~full_mask
                    if missing and (missing & (missing - 1)) == 0:
                        if (b_rank_mask & sm) != (sm & ~missing):
                            completers |= missing
                comp_cnt = completers.bit_count()
                if comp_cnt >= 2:
                    w = draw_w * 0.9
                elif comp_cnt == 1:
                    w = max(air_w * 1.5, 0.32)
                elif r1 == 12 or r2 == 12:
                    w = min(0.50, air_w * 1.35)
                else:
                    w = air_w
        else:
            w = air_w

        copies = max(1, round(w * 10))
        weighted.extend(((c1, c2),) * copies)

    return weighted if weighted else combos

# Precompute all 1,326 two-card combos indexed by canonical class (e.g. "AKs", "AA", "72o").
_CANONICAL_COMBOS: dict[str, list[tuple[int, int]]] = {}

# Standard 169 hand strength ordering (strongest -> weakest) for "top X%" range queries.
_HAND_ORDER_169: tuple[str, ...] = (
    "AA", "KK", "QQ", "AKs", "JJ", "AQs", "KQs", "AJs", "KJs", "TT",
    "AKo", "ATs", "QJs", "KTs", "QTs", "JTs", "99", "AQo", "A9s", "KQo",
    "88", "K9s", "T9s", "A8s", "Q9s", "J9s", "AJo", "A5s", "77", "A7s",
    "KJo", "A4s", "A3s", "A6s", "QJo", "66", "K8s", "T8s", "A2s", "98s",
    "J8s", "ATo", "Q8s", "K7s", "KTo", "55", "JTo", "87s", "QTo", "44",
    "33", "22", "K6s", "97s", "K5s", "76s", "T7s", "K4s", "K3s", "K2s",
    "Q7s", "86s", "65s", "J7s", "54s", "Q6s", "75s", "96s", "Q5s", "64s",
    "Q4s", "Q3s", "T9o", "T6s", "Q2s", "A9o", "53s", "85s", "J6s", "J9o",
    "K9o", "J5s", "Q9o", "43s", "74s", "J4s", "J3s", "95s", "J2s", "63s",
    "A8o", "52s", "T5s", "84s", "T4s", "T3s", "42s", "T2s", "98o", "T8o",
    "A5o", "A7o", "73s", "A4o", "32s", "94s", "93s", "J8o", "A3o", "62s",
    "92s", "K8o", "A6o", "87o", "Q8o", "83s", "A2o", "82s", "97o", "72s",
    "76o", "K7o", "65o", "T7o", "K6o", "86o", "54o", "K5o", "J7o", "75o",
    "Q7o", "K4o", "K3o", "96o", "K2o", "64o", "Q6o", "53o", "85o", "T6o",
    "Q5o", "43o", "Q4o", "Q3o", "74o", "Q2o", "J6o", "63o", "J5o", "95o",
    "52o", "J4o", "J3o", "42o", "J2o", "84o", "T5o", "T4o", "32o", "T3o",
    "73o", "T2o", "62o", "94o", "93o", "92o", "83o", "82o", "72o",
)


def _init_canonical_combos() -> None:
    cards = [(r, s, Card.new(f"{r}{s}")) for r in RANKS for s in SUITS]
    n = len(cards)
    for i in range(n):
        r1, s1, c1 = cards[i]
        for j in range(i + 1, n):
            r2, s2, c2 = cards[j]
            idx1, idx2 = RANK_TO_IDX[r1], RANK_TO_IDX[r2]
            if idx1 == idx2:
                key = f"{r1}{r2}"
            else:
                hi, lo = (r1, r2) if idx1 > idx2 else (r2, r1)
                suited = "s" if s1 == s2 else "o"
                key = f"{hi}{lo}{suited}"
            pair = (c1, c2) if c1 < c2 else (c2, c1)
            _CANONICAL_COMBOS.setdefault(key, []).append(pair)


_init_canonical_combos()


@dataclass(frozen=True)
class EquityResult:
    equity: float
    win_rate: float
    tie_rate: float
    iterations: int
    elapsed_ms: float


def normalize_card(card: str) -> str:
    """Normalize a card representation (e.g. 'as', '10H', 'Kd') into treys format ('As', 'Th', 'Kd')."""
    raw = card.strip()
    if raw.startswith("10") and len(raw) == 3:
        raw = "T" + raw[2]
    if len(raw) != 2:
        raise ValueError(f"Formato de carta inválido: {card!r}. Usa formato como 'As', 'Kh', 'Td'.")
    rank, suit = raw[0].upper(), raw[1].lower()
    if rank not in RANK_TO_IDX or suit not in SUITS:
        raise ValueError(f"Carta inválida: {card!r}. Rango en {RANKS}, palo en {SUITS}.")
    return f"{rank}{suit}"


def parse_cards(cards: Sequence[str]) -> list[int]:
    """Convert and validate a sequence of card strings into unique treys card ints."""
    normalized = [normalize_card(c) for c in cards]
    if len(set(normalized)) != len(normalized):
        raise ValueError(f"Cartas duplicadas detectadas: {normalized}")
    return [Card.new(c) for c in normalized]


def canonicalize_starting_hand(hero_cards: Sequence[str]) -> str:
    """Convert two hole cards (e.g. ['Kh', 'As']) into canonical class ('AKo', 'AKs', 'AA')."""
    if len(hero_cards) != 2:
        raise ValueError("Se requieren exactamente 2 cartas de mano.")
    c1, c2 = normalize_card(hero_cards[0]), normalize_card(hero_cards[1])
    if c1 == c2:
        raise ValueError(f"Carta duplicada en la mano: {c1}")
    r1, s1 = c1[0], c1[1]
    r2, s2 = c2[0], c2[1]
    i1, i2 = RANK_TO_IDX[r1], RANK_TO_IDX[r2]
    if i1 == i2:
        return f"{r1}{r2}"
    hi, lo = (r1, r2) if i1 > i2 else (r2, r1)
    return f"{hi}{lo}{'s' if s1 == s2 else 'o'}"


def get_evaluator() -> Evaluator:
    """Return the shared pre-initialized treys Evaluator instance."""
    return _EVALUATOR


def _expand_token(token: str) -> list[tuple[int, int]]:
    """Expand a single range token ('AA', 'TT+', 'ATs+', '99-66', 'AK', 'AdKd', 'top 20%')."""
    tok = token.strip()
    if not tok or tok.lower() in {"random", "aleatorio", "any", "100%", "*"}:
        return [pair for combos in _CANONICAL_COMBOS.values() for pair in combos]

    # Top percentage syntax: "20%", "top 15%", "top25%"
    pct_match = re.fullmatch(r"(?:top\s*)?(\d+(?:\.\d+)?)\s*%", tok, flags=re.IGNORECASE)
    if pct_match:
        pct = max(0.5, min(100.0, float(pct_match.group(1))))
        target_combos = max(1, round(1326 * (pct / 100.0)))
        acc: list[tuple[int, int]] = []
        for hand_name in _HAND_ORDER_169:
            acc.extend(_CANONICAL_COMBOS[hand_name])
            if len(acc) >= target_combos:
                break
        return acc

    # Specific 2-card combo with explicit suits: "AdKd" or "Ad Kd"
    compact = tok.replace(" ", "")
    if len(compact) == 4 and compact[0].upper() in RANK_TO_IDX and compact[1].lower() in SUITS and compact[2].upper() in RANK_TO_IDX and compact[3].lower() in SUITS:
        c1 = Card.new(normalize_card(compact[:2]))
        c2 = Card.new(normalize_card(compact[2:]))
        if c1 == c2:
            raise ValueError(f"Combo rival inválido con carta duplicada: {token!r}")
        return [(c1, c2) if c1 < c2 else (c2, c1)]

    # Dash range notation: "JJ-88", "88-JJ", "A9s-A5s", "KQo-KTo"
    if "-" in compact:
        left, right = compact.split("-", 1)
        left, right = left.strip(), right.strip()
        # Pair dash range
        if len(left) == 2 and len(right) == 2 and left[0].upper() == left[1].upper() and right[0].upper() == right[1].upper():
            i1, i2 = RANK_TO_IDX[left[0].upper()], RANK_TO_IDX[right[0].upper()]
            lo, hi = min(i1, i2), max(i1, i2)
            out: list[tuple[int, int]] = []
            for idx in range(lo, hi + 1):
                r = RANKS[idx]
                out.extend(_CANONICAL_COMBOS[f"{r}{r}"])
            return out
        # Same high-card kicker range: e.g. A9s-A5s or ATo-A8o or AT-A8
        if len(left) in (2, 3) and len(right) == len(left) and left[0].upper() == right[0].upper():
            hi_rank = left[0].upper()
            hi_idx = RANK_TO_IDX[hi_rank]
            i1, i2 = RANK_TO_IDX[left[1].upper()], RANK_TO_IDX[right[1].upper()]
            suffix = left[2].lower() if len(left) == 3 else ""
            if suffix and suffix != right[2].lower():
                raise ValueError(f"Rango incompatible en {token!r}")
            lo, hi = min(i1, i2), min(hi_idx - 1, max(i1, i2))
            out = []
            for idx in range(lo, hi + 1):
                r2 = RANKS[idx]
                if suffix in ("s", "o"):
                    out.extend(_CANONICAL_COMBOS[f"{hi_rank}{r2}{suffix}"])
                else:
                    out.extend(_CANONICAL_COMBOS[f"{hi_rank}{r2}s"])
                    out.extend(_CANONICAL_COMBOS[f"{hi_rank}{r2}o"])
            return out
        raise ValueError(f"Notación de rango con guion inválida: {token!r}")

    # Plus notation: "TT+", "ATs+", "AQo+", "AQ+"
    if compact.endswith("+"):
        base = compact[:-1]
        if len(base) == 2 and base[0].upper() == base[1].upper():
            start_idx = RANK_TO_IDX[base[0].upper()]
            out = []
            for idx in range(start_idx, len(RANKS)):
                r = RANKS[idx]
                out.extend(_CANONICAL_COMBOS[f"{r}{r}"])
            return out
        if len(base) in (2, 3):
            r1, r2 = base[0].upper(), base[1].upper()
            i1, i2 = RANK_TO_IDX[r1], RANK_TO_IDX[r2]
            hi_r, lo_i, hi_i = (r1, i2, i1) if i1 > i2 else (r2, i1, i2)
            suffix = base[2].lower() if len(base) == 3 else ""
            out = []
            for idx in range(lo_i, hi_i):
                kicker = RANKS[idx]
                if suffix in ("s", "o"):
                    out.extend(_CANONICAL_COMBOS[f"{hi_r}{kicker}{suffix}"])
                else:
                    out.extend(_CANONICAL_COMBOS[f"{hi_r}{kicker}s"])
                    out.extend(_CANONICAL_COMBOS[f"{hi_r}{kicker}o"])
            return out
        raise ValueError(f"Notación '+' inválida: {token!r}")

    # Canonical class ("AA", "AKs", "AKo") or unsuited+suited shorthand ("AK")
    if len(compact) == 2:
        r1, r2 = compact[0].upper(), compact[1].upper()
        if r1 not in RANK_TO_IDX or r2 not in RANK_TO_IDX:
            raise ValueError(f"Mano inválida en rango: {token!r}")
        if r1 == r2:
            return list(_CANONICAL_COMBOS[f"{r1}{r2}"])
        hi, lo = (r1, r2) if RANK_TO_IDX[r1] > RANK_TO_IDX[r2] else (r2, r1)
        return list(_CANONICAL_COMBOS[f"{hi}{lo}s"]) + list(_CANONICAL_COMBOS[f"{hi}{lo}o"])

    if len(compact) == 3:
        r1, r2, suited = compact[0].upper(), compact[1].upper(), compact[2].lower()
        if r1 not in RANK_TO_IDX or r2 not in RANK_TO_IDX or r1 == r2 or suited not in ("s", "o"):
            raise ValueError(f"Mano canónica inválida en rango: {token!r}")
        hi, lo = (r1, r2) if RANK_TO_IDX[r1] > RANK_TO_IDX[r2] else (r2, r1)
        return list(_CANONICAL_COMBOS[f"{hi}{lo}{suited}"])

    raise ValueError(f"No se pudo interpretar el token de rango rival: {token!r}")


def expand_villain_range(
    villain_range: str | Iterable[str] | None,
    dead_cards: set[int],
) -> list[tuple[int, int]] | None:
    """Expand an optional villain range into alive (c1, c2) treys integer tuples, or None if random."""
    if villain_range is None:
        return None

    tokens: list[str]
    if isinstance(villain_range, str):
        stripped = villain_range.strip()
        if not stripped or stripped.lower() in {"random", "aleatorio", "any", "100%", "*"}:
            return None
        tokens = [t for t in stripped.split(",") if t.strip()]
    else:
        raw_items = [str(x).strip() for x in villain_range if str(x).strip()]
        if not raw_items:
            return None
        # Handle passing an explicit 2-card list like ["Ad", "Kd"]
        if len(raw_items) == 2 and all(
            len(item) in (2, 3) and item[-1].lower() in SUITS and item[:-1].upper() in (*RANKS, "10")
            for item in raw_items
        ):
            tokens = [f"{raw_items[0]}{raw_items[1]}"]
        else:
            tokens = []
            for item in raw_items:
                tokens.extend(t for t in item.split(",") if t.strip())

    combo_set: set[tuple[int, int]] = set()
    for tok in tokens:
        for c1, c2 in _expand_token(tok):
            if c1 not in dead_cards and c2 not in dead_cards:
                combo_set.add((c1, c2))

    if not combo_set:
        raise ValueError("El rango rival especificado no tiene combinaciones posibles con las cartas visibles.")

    return sorted(combo_set)


def calculate_equity_detailed(
    hero_cards: Sequence[str],
    board_cards: Sequence[str] = (),
    num_opponents: int = 1,
    villain_range: str | Iterable[str] | None = None,
    iterations: int = 2000,
    seed: int | None = None,
    board_filter: dict[str, float] | None = None,
) -> EquityResult:
    """
    Estimate Hero's showdown equity via Monte Carlo simulation using treys (default 2,000 runs).

    Supports 0, 3, 4, or 5 community cards, 1..8 opponents, and optional opponent range strings
    (e.g. 'JJ+, AKs, AQo+', 'AdKd', 'top 20%', or canonical hand lists).
    """
    t0 = time.perf_counter()

    if len(hero_cards) != 2:
        raise ValueError("Debes proporcionar exactamente 2 cartas propias.")
    if len(board_cards) not in (0, 3, 4, 5):
        raise ValueError("Las cartas comunitarias deben ser 0 (preflop), 3 (flop), 4 (turn) o 5 (river).")
    if not (1 <= num_opponents <= 8):
        raise ValueError("El número de rivales debe estar entre 1 y 8.")
    if iterations < 1:
        raise ValueError("El número de simulaciones debe ser positivo.")

    hero = parse_cards(hero_cards)
    board = parse_cards(board_cards)
    dead_set = set(hero) | set(board)
    if len(dead_set) != len(hero) + len(board):
        raise ValueError("Existen cartas duplicadas entre tu mano y las cartas comunitarias.")

    remaining_deck = [c for c in _FULL_DECK if c not in dead_set]
    board_needed = 5 - len(board)
    if len(remaining_deck) < board_needed + 2 * num_opponents:
        raise ValueError("No quedan suficientes cartas en la baraja para el número de rivales.")

    valid_villain_combos = expand_villain_range(villain_range, dead_set)
    if valid_villain_combos is not None and board_filter is not None and len(board) >= 3:
        valid_villain_combos = _weight_combos_for_board(valid_villain_combos, board, board_filter)
    rng = random.Random(seed)
    evaluate = _EVALUATOR.evaluate

    fixed_hero_score = evaluate(board, hero) if board_needed == 0 else None

    total_share = 0.0
    wins = 0
    ties = 0

    if valid_villain_combos is None:
        # Fast path: uniform random opponents + remaining board in a single sample
        draw_count = board_needed + 2 * num_opponents
        sample = rng.sample
        for _ in range(iterations):
            drawn = sample(remaining_deck, draw_count)
            sim_board = board + drawn[:board_needed] if board_needed else board
            hero_score = fixed_hero_score if fixed_hero_score is not None else evaluate(sim_board, hero)

            best_villain_lost = False
            tie_villains = 0
            offset = board_needed
            for _opp in range(num_opponents):
                v_score = evaluate(sim_board, [drawn[offset], drawn[offset + 1]])
                offset += 2
                if v_score < hero_score:
                    best_villain_lost = True
                    break
                if v_score == hero_score:
                    tie_villains += 1

            if not best_villain_lost:
                if tie_villains == 0:
                    wins += 1
                    total_share += 1.0
                else:
                    ties += 1
                    total_share += 1.0 / (tie_villains + 1)
    else:
        # Range-constrained Monte Carlo path
        choice = rng.choice
        sample = rng.sample
        extra_opps = num_opponents - 1
        extra_draw = board_needed + 2 * extra_opps

        for _ in range(iterations):
            v1_c1, v1_c2 = choice(valid_villain_combos)

            if extra_draw == 0:
                sim_board = board
                hero_score = fixed_hero_score  # type: ignore[assignment]
                v1_score = evaluate(sim_board, [v1_c1, v1_c2])
                if hero_score < v1_score:
                    wins += 1
                    total_share += 1.0
                elif hero_score == v1_score:
                    ties += 1
                    total_share += 0.5
                continue

            # Draw extra cards avoiding v1's two cards without rebuilding remaining_deck
            while True:
                drawn = sample(remaining_deck, extra_draw)
                if v1_c1 not in drawn and v1_c2 not in drawn:
                    break

            sim_board = board + drawn[:board_needed] if board_needed else board
            hero_score = fixed_hero_score if fixed_hero_score is not None else evaluate(sim_board, hero)

            v1_score = evaluate(sim_board, [v1_c1, v1_c2])
            if v1_score < hero_score:
                continue
            best_villain_lost = False
            tie_villains = 1 if v1_score == hero_score else 0

            offset = board_needed
            for _opp in range(extra_opps):
                v_score = evaluate(sim_board, [drawn[offset], drawn[offset + 1]])
                offset += 2
                if v_score < hero_score:
                    best_villain_lost = True
                    break
                if v_score == hero_score:
                    tie_villains += 1

            if not best_villain_lost:
                if tie_villains == 0:
                    wins += 1
                    total_share += 1.0
                else:
                    ties += 1
                    total_share += 1.0 / (tie_villains + 1)

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return EquityResult(
        equity=total_share / iterations,
        win_rate=wins / iterations,
        tie_rate=ties / iterations,
        iterations=iterations,
        elapsed_ms=elapsed_ms,
    )


def calculate_equity(
    hero_cards: Sequence[str],
    board_cards: Sequence[str] = (),
    num_opponents: int = 1,
    villain_range: str | Iterable[str] | None = None,
    iterations: int = 2000,
    seed: int | None = None,
) -> float:
    """Return Hero's Monte Carlo equity in [0.0, 1.0] using 2,000 simulations with treys."""
    return calculate_equity_detailed(
        hero_cards=hero_cards,
        board_cards=board_cards,
        num_opponents=num_opponents,
        villain_range=villain_range,
        iterations=iterations,
        seed=seed,
    ).equity
