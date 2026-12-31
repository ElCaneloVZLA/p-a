"""Parser and TAG leak analyzer for GGPoker / PokerCraft .txt hand histories."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import re
from typing import Any, Sequence

from .advisor import _DEFAULT_ADVISOR, PokerAdvisor, normalize_profile
from .bayesian_exploit import build_bayesian_pool_profile, classify_individual_player
from .equity import normalize_card

_HAND_HEADER_RE = re.compile(
    r"^Poker Hand #(?P<hand_id>[^:]+):\s+Hold'em No Limit\s+\(\$(?P<sb>[\d.]+)/\$(?P<bb>[\d.]+)(?:\(\$(?P<ante>[\d.]+)\))?\)\s*-\s*(?P<ts>.+)$"
)
_TABLE_RE = re.compile(
    r"^Table '(?P<table>[^']+)'\s+(?P<max_seats>\d+)-max\s+Seat #(?P<btn>\d+) is the button"
)
_SEAT_RE = re.compile(r"^Seat (?P<seat>\d+):\s+(?P<player>.+?)\s+\(\$(?P<stack>[\d.]+) in chips\)")
_DEALT_HERO_RE = re.compile(r"^Dealt to Hero \[(?P<c1>\S+)\s+(?P<c2>\S+)\]")
_CARDS_BRACKET_RE = re.compile(r"\[([^\]]+)\]")
_POST_RE = re.compile(
    r"^(?P<player>.+?): posts (?:the )?(?P<kind>ante|missed blind|small blind|big blind|straddle|small & big blinds) \$(?P<amt>[\d.]+)"
)
_ACTION_RE = re.compile(
    r"^(?P<player>.+?): (?P<verb>folds|checks|calls|bets|raises)(?: \$(?P<amt1>[\d.]+))?(?: to \$(?P<amt2>[\d.]+))?"
)
_UNCALLED_RE = re.compile(r"^Uncalled bet \(\$(?P<amt>[\d.]+)\) returned to (?P<player>.+)$")
_COLLECTED_RE = re.compile(r"^(?P<player>.+?) collected \$(?P<amt>[\d.]+) from (?:[\w-]+ )*pot")
_CASHOUT_PAY_RE = re.compile(r"^(?P<player>.+?): Pays Cashout Risk \(\$(?P<amt>[\d.]+)\)")
_CASHOUT_RCV_RE = re.compile(r"^(?P<player>.+?): Receives Cashout \(\$(?P<amt>[\d.]+)\)")
_TIMEBANK_RCV_RE = re.compile(
    r"^Seat \d+:\s+(?P<player>.+?)(?:\s+\([^)]*\))?\s+received \(\$(?P<amt>[\d.]+)\) from time bank card"
)
_TIMEBANK_BUY_RE = re.compile(
    r"^Seat \d+:\s+(?P<player>.+?)(?:\s+\([^)]*\))?\s+bought time bank card \(\$(?P<amt>[\d.]+)\)"
)
_SUMMARY_POT_RE = re.compile(
    r"^Total pot \$(?P<pot>[\d.]+)\s*\|\s*Rake \$(?P<rake>[\d.]+)(?:\s*\|\s*Jackpot \$(?P<jp>[\d.]+))?"
)


@dataclass(frozen=True)
class DecisionReview:
    hand_id: str
    timestamp: str
    table_name: str
    table_size: str
    stakes: str
    big_blind: float
    street: str
    position: str
    hero_cards: list[str]
    board_cards: list[str]
    pot: float
    bet_to_call: float
    num_opponents: int
    hero_action: str
    hero_amount: float | None
    recommended_action: str
    recommended_size: float | None
    recommended_size_label: str | None
    equity: float
    pot_odds: float
    ev_call: float
    hand_category: str
    status: str  # "ok", "sizing", "minor", "leak"
    severity_score: float
    note: str
    explanation: str
    hand_history: list[str]
    facing_raise: bool
    preflop_scenario: str


@dataclass(frozen=True)
class HandSummary:
    hand_id: str
    timestamp: str
    table_name: str
    table_size: str
    stakes: str
    big_blind: float
    position: str
    hero_cards: list[str]
    board_cards: list[str]
    hero_net_usd: float
    hero_net_bb: float
    saw_flop: bool
    decisions_count: int
    leaks_count: int
    hero_vpip: bool
    hero_pfr: bool
    hero_3bet_opp: bool
    hero_3bet: bool
    rival_samples: int
    rival_vpip_count: int
    rival_pfr_count: int
    decisions: list[DecisionReview]
    pool_counts: dict[str, dict[str, int]] = field(default_factory=dict)
    hero_stack_bb: float = 100.0
    players_seated: int = 6
    rake_paid_usd: float = 0.0
    jackpot_paid_usd: float = 0.0
    cashout_fee_usd: float = 0.0
    rivals_detail: list[dict[str, Any]] = field(default_factory=list)


def _assign_positions(seats_sorted: list[tuple[int, str]], btn_seat: int) -> dict[str, str]:
    """Map each seated player to canonical TAG position ('UTG','MP','CO','BTN','SB','BB')."""
    if not seats_sorted:
        return {}
    seat_nums = [s for s, _ in seats_sorted]
    if btn_seat in seat_nums:
        btn_idx = seat_nums.index(btn_seat)
    else:
        # Nearest seat <= btn_seat clockwise
        lower = [i for i, s in enumerate(seat_nums) if s <= btn_seat]
        btn_idx = lower[-1] if lower else len(seat_nums) - 1

    ordered = seats_sorted[btn_idx:] + seats_sorted[:btn_idx]
    n = len(ordered)

    if n == 2:
        labels = ["BTN", "BB"]
    elif n == 3:
        labels = ["BTN", "SB", "BB"]
    elif n == 4:
        labels = ["BTN", "SB", "BB", "CO"]
    elif n == 5:
        labels = ["BTN", "SB", "BB", "UTG", "CO"]
    elif n == 6:
        labels = ["BTN", "SB", "BB", "UTG", "MP", "CO"]
    elif n == 7:
        labels = ["BTN", "SB", "BB", "UTG", "UTG", "MP", "CO"]
    elif n == 8:
        labels = ["BTN", "SB", "BB", "UTG", "UTG", "MP", "MP", "CO"]
    else:
        labels = ["BTN", "SB", "BB"] + ["UTG"] * max(1, n - 6) + ["MP", "MP", "CO"]
        labels = labels[:n]

    return {player: labels[i] for i, (_, player) in enumerate(ordered)}


def split_raw_hands(raw_texts: Sequence[str]) -> list[str]:
    """Split one or more PokerCraft / GGPoker .txt contents into individual hand blocks."""
    blocks: list[str] = []
    for text in raw_texts:
        cleaned = text.lstrip("\ufeff")
        parts = re.split(r"\r?\n\s*\r?\n+", cleaned)
        for part in parts:
            stripped = part.strip()
            if stripped.startswith("Poker Hand #"):
                blocks.append(stripped)
    return blocks


def _extract_pool_stats(hand_blocks: Sequence[str]) -> dict[str, Any]:
    """Compute Hero and rival VPIP/PFR across all hands to calibrate table profile."""
    hero_hands = 0
    hero_vpip = 0
    hero_pfr = 0
    hero_3bet_opps = 0
    hero_3bets = 0

    rival_hands = 0
    rival_vpip = 0
    rival_pfr = 0

    for block in hand_blocks:
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        players: list[str] = []
        in_preflop = False
        vpip_set: set[str] = set()
        pfr_set: set[str] = set()
        raises_seen = 0
        hero_saw_open = False
        hero_did_3bet = False

        for ln in lines:
            sm = _SEAT_RE.match(ln)
            if sm:
                players.append(sm.group("player"))
                continue
            if ln.startswith("*** HOLE CARDS ***"):
                in_preflop = True
                continue
            if ln.startswith("*** ") and in_preflop:
                break
            if not in_preflop:
                continue

            am = _ACTION_RE.match(ln)
            if not am:
                continue
            player = am.group("player")
            verb = am.group("verb")

            if player == "Hero" and raises_seen == 1 and not hero_saw_open:
                hero_saw_open = True
                if verb == "raises":
                    hero_did_3bet = True

            if verb in {"calls", "raises", "bets"}:
                vpip_set.add(player)
            if verb == "raises":
                pfr_set.add(player)
                raises_seen += 1

        for p in players:
            if p == "Hero":
                hero_hands += 1
                if p in vpip_set:
                    hero_vpip += 1
                if p in pfr_set:
                    hero_pfr += 1
            else:
                rival_hands += 1
                if p in vpip_set:
                    rival_vpip += 1
                if p in pfr_set:
                    rival_pfr += 1

        if hero_saw_open:
            hero_3bet_opps += 1
            if hero_did_3bet:
                hero_3bets += 1

    r_vpip_pct = (rival_vpip / rival_hands * 100.0) if rival_hands else 0.0
    r_pfr_pct = (rival_pfr / rival_hands * 100.0) if rival_hands else 0.0
    h_vpip_pct = (hero_vpip / hero_hands * 100.0) if hero_hands else 0.0
    h_pfr_pct = (hero_pfr / hero_hands * 100.0) if hero_hands else 0.0
    h_3bet_pct = (hero_3bets / hero_3bet_opps * 100.0) if hero_3bet_opps else 0.0

    # Calling-station / recreational pool signature: genuinely loose-passive pool
    # (VPIP >= 36% with passive gap >= 12%, OR wide passive gap VPIP - PFR >= 16% with VPIP >= 30%)
    detected_profile = (
        "recreational"
        if (
            (r_vpip_pct >= 36.0 and (r_vpip_pct - r_pfr_pct) >= 12.0)
            or (r_vpip_pct >= 30.0 and (r_vpip_pct - r_pfr_pct) >= 16.0)
        )
        else "standard"
    )

    return {
        "hero_hands": hero_hands,
        "hero_vpip_pct": round(h_vpip_pct, 1),
        "hero_pfr_pct": round(h_pfr_pct, 1),
        "hero_3bet_pct": round(h_3bet_pct, 1),
        "rival_samples": rival_hands,
        "rival_vpip_pct": round(r_vpip_pct, 1),
        "rival_pfr_pct": round(r_pfr_pct, 1),
        "detected_profile": detected_profile,
        "detected_profile_label": (
            "Recreativa / Pagadora (Calling Station)"
            if detected_profile == "recreational"
            else "Estándar (Regular / TAG)"
        ),
    }


def _evaluate_deviation(
    *,
    street: str,
    preflop_scenario: str,
    hero_action: str,
    hero_amount: float | None,
    pot: float,
    bet_to_call: float,
    bb: float,
    rec_action: str,
    rec_size: float | None,
    equity: float,
    pot_odds: float,
    ev_call: float,
) -> tuple[str, float, str]:
    """Compare Hero's real action vs TAG advisor and classify severity + concise Spanish note."""
    if hero_action == rec_action:
        # Check severe sizing leaks when both Hero and TAG chose RAISE/BET
        if hero_action == "RAISE" and hero_amount is not None and rec_size is not None and rec_size > 0:
            ratio = hero_amount / rec_size
            if street != "PREFLOP" and bet_to_call == 0 and pot > 0 and hero_amount <= 0.18 * pot:
                pct = (hero_amount / pot) * 100.0
                return (
                    "sizing",
                    2.5,
                    f"Mini-apuesta muy pequeña ({pct:.0f}% del bote): regala precio barato a proyectos; mejor ~{rec_size:.2f}.",
                )
            if ratio < 0.55:
                return (
                    "sizing",
                    2.0,
                    f"Subida demasiado corta (${hero_amount:.2f} vs sugerido ${rec_size:.2f}): da demasiadas pot odds a los rivales.",
                )
            if ratio > 2.2 and hero_amount > bb * 6:
                return (
                    "sizing",
                    1.5,
                    f"Apuesta muy grande (${hero_amount:.2f} vs sugerido ${rec_size:.2f}): arriesga de más cuando basta menos.",
                )
        return "ok", 0.0, "Coincide con la estrategia TAG."

    # Free preflop CHECK (e.g., posted missed blind in CO/MP with bet_to_call == 0): never penalize vs FOLD
    if street == "PREFLOP" and hero_action == "CHECK" and bet_to_call == 0 and rec_action == "FOLD":
        return "ok", 0.0, "Opción gratis en ciega publicada: pasar (CHECK) es correcto."

    # Hero called when TAG recommends FOLD
    if hero_action == "CALL" and rec_action == "FOLD":
        if street == "PREFLOP":
            if preflop_scenario == "rfi":
                return (
                    "leak",
                    3.2,
                    f"Open-limp preflop (${bet_to_call:.2f}): evita igualar la ciega con mano fuera de rango; en TAG se abre subiendo o se hace FOLD.",
                )
            return (
                "leak",
                3.5 + (bet_to_call / max(bb, 0.01)) * 0.4,
                f"Pago preflop fuera de rango (${bet_to_call:.2f}): mano dominada frente a subida rival.",
            )
        loss_bb = abs(min(0.0, ev_call)) / max(bb, 0.01)
        return (
            "leak",
            4.0 + loss_bb,
            f"Pago con EV negativo ({equity * 100:.0f}% prob. vs {pot_odds * 100:.0f}% mínimo; EV {ev_call:+.2f}).",
        )

    # Hero raised when TAG recommends FOLD (spew / bad bluff)
    if hero_action == "RAISE" and rec_action == "FOLD":
        amt = hero_amount or bet_to_call
        return (
            "leak",
            4.5 + (amt / max(bb, 0.01)) * 0.35,
            f"Agresión con mano fuera de rango / baja equity ({equity * 100:.0f}%): convenía FOLD.",
        )

    # Hero folded when TAG recommends RAISE or CALL
    if hero_action == "FOLD" and rec_action in {"RAISE", "CALL"}:
        edge = max(0.0, equity - pot_odds) * 100.0
        sev = 3.2 if rec_action == "RAISE" else 2.6
        return (
            "leak" if edge >= 10 or (street == "PREFLOP" and rec_action == "RAISE") else "minor",
            sev + edge * 0.05,
            f"Fold demasiado tight: la mano daba para {rec_action} ({equity * 100:.0f}% prob. vs {pot_odds * 100:.0f}% mínimo).",
        )

    # Hero checked when TAG recommends RAISE (missed value or c-bet)
    if hero_action == "CHECK" and rec_action == "RAISE":
        return (
            "minor",
            1.8 + max(0.0, equity - 0.55) * 4.0,
            f"Valor perdido: pasaste con {equity * 100:.0f}% de probabilidad; convenía apostar ~${rec_size or 0:.2f}.",
        )

    # Hero bet/raised when TAG recommends CHECK (bluffing calling station / thin overplay)
    if hero_action == "RAISE" and rec_action == "CHECK":
        return (
            "minor",
            2.2,
            f"Apuesta innecesaria ({equity * 100:.0f}% prob.): mejor CHECK para controlar el bote.",
        )

    # CALL vs RAISE (passive call with strong hand or aggressive raise when call preferred)
    if hero_action == "CALL" and rec_action == "RAISE":
        return (
            "minor",
            1.8,
            f"Juego pasivo: solo igualaste con {equity * 100:.0f}% de probabilidad; convenía subir a ~${rec_size or 0:.2f}.",
        )
    if hero_action == "RAISE" and rec_action == "CALL":
        return (
            "minor",
            2.0,
            f"Resubida arriesgada ({equity * 100:.0f}% prob.): mejor solo CALL para controlar el bote.",
        )

    return "minor", 1.5, f"Jugaste {hero_action} frente a recomendación TAG {rec_action}."


def analyze_hand_histories(
    raw_texts: Sequence[str],
    table_profile: str = "auto",
    advisor: PokerAdvisor | None = None,
    iterations: int = 800,
) -> dict[str, Any]:
    """
    Parse one or more GGPoker/PokerCraft .txt hand histories and audit every Hero decision.

    Uses `iterations=800` by default for fast multi-hand batch auditing (~5-12 ms/decision).
    """
    adv = advisor or _DEFAULT_ADVISOR
    blocks = split_raw_hands(raw_texts)
    if not blocks:
        raise ValueError("No se encontraron manos válidas de GGPoker / PokerCraft en el texto suministrado.")

    pool_stats = _extract_pool_stats(blocks)
    if table_profile.strip().lower() == "auto":
        active_profile = pool_stats["detected_profile"]
    else:
        active_profile = normalize_profile(table_profile)

    hand_summaries: list[HandSummary] = []
    all_decisions: list[DecisionReview] = []
    total_net_usd = 0.0
    total_net_bb = 0.0

    for block in blocks:
        summary = _analyze_single_hand(block, active_profile, adv, iterations)
        if summary is not None:
            hand_summaries.append(summary)
            all_decisions.extend(summary.decisions)
            total_net_usd += summary.hero_net_usd
            total_net_bb += summary.hero_net_bb

    total_decisions = len(all_decisions)
    ok_count = sum(1 for d in all_decisions if d.status == "ok")
    leaks = [d for d in all_decisions if d.status in {"leak", "sizing"}]
    minor_devs = [d for d in all_decisions if d.status == "minor"]
    agreement_pct = (ok_count / total_decisions * 100.0) if total_decisions else 100.0
    bb_per_100 = (total_net_bb / len(hand_summaries) * 100.0) if hand_summaries else 0.0

    # Aggregate recurring coaching patterns, strengths, street accuracy, and live coach profile
    pattern_cards = _build_pattern_cards(all_decisions, pool_stats)
    patterns = [f"{c['title']} ({c['count_label']}): {c['what']} {c['tip']}" for c in pattern_cards]
    coach_insights = _build_coach_insights(
        all_decisions,
        pool_stats,
        hands_count=len(hand_summaries),
        agreement_pct=round(agreement_pct, 1),
        hero_net_usd=round(total_net_usd, 2),
        hero_bb_per_100=round(bb_per_100, 1),
    )

    # Sort top findings by severity descending
    top_findings = sorted(
        [d for d in all_decisions if d.status != "ok"],
        key=lambda d: d.severity_score,
        reverse=True,
    )

    # Aggregate Layer-2 Bayesian Pool counts across all parsed hands
    agg_pool_counts: dict[str, dict[str, int]] = {
        "vpip": {
            "k": sum(h.rival_vpip_count for h in hand_summaries),
            "n": sum(h.rival_samples for h in hand_summaries),
        },
        "pfr": {
            "k": sum(h.rival_pfr_count for h in hand_summaries),
            "n": sum(h.rival_samples for h in hand_summaries),
        },
    }
    for key in ("fold_to_3bet", "fold_to_flop_cbet", "fold_to_turn_bet", "fold_to_river_bet", "postflop_agg", "wtsd"):
        agg_pool_counts[key] = {
            "k": sum(h.pool_counts.get(key, {}).get("k", 0) for h in hand_summaries),
            "n": sum(h.pool_counts.get(key, {}).get("n", 0) for h in hand_summaries),
        }
    bayesian_pool = build_bayesian_pool_profile(agg_pool_counts)
    rival_radar = build_rival_radar([r for h in hand_summaries for r in h.rivals_detail])

    profile_labels = {
        "recreational": "Pagador (Calling Station)",
        "nit": "Cerrado (Nit)",
        "maniac": "Maníaco (Hiper-Agresivo)",
        "standard": "Normal (GGPoker)",
    }

    return {
        "hands_count": len(hand_summaries),
        "decisions_count": total_decisions,
        "ok_count": ok_count,
        "leaks_count": len(leaks),
        "minor_count": len(minor_devs),
        "agreement_pct": round(agreement_pct, 1),
        "hero_net_usd": round(total_net_usd, 2),
        "hero_net_bb": round(total_net_bb, 2),
        "hero_bb_per_100": round(bb_per_100, 1),
        "active_profile": active_profile,
        "active_profile_label": profile_labels.get(active_profile, "Normal (GGPoker)"),
        "pool_stats": pool_stats,
        "bayesian_pool": bayesian_pool,
        "rival_radar": rival_radar,
        "patterns": patterns,
        "pattern_cards": pattern_cards,
        "strength_cards": coach_insights["strength_cards"],
        "street_stats": coach_insights["street_stats"],
        "coach_profile": coach_insights["coach_profile"],
        "top_findings": [asdict(d) for d in top_findings[:25]],
        "hands": [
            {
                **{k: v for k, v in asdict(h).items() if k != "decisions"},
                "decisions": [asdict(d) for d in h.decisions],
            }
            for h in hand_summaries
        ],
    }


def build_rival_radar(rival_events: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate per-player anonymous observations into a post-session Rival Radar (Nit / Pagador / Maníaco / Normal)."""
    agg: dict[str, dict[str, Any]] = {}
    for ev in rival_events:
        rid = str(ev.get("rival_id") or "").strip()
        if not rid or rid == "Hero":
            continue
        row = agg.setdefault(
            rid,
            {
                "rival_id": rid,
                "hands": 0,
                "vpip_k": 0,
                "pfr_k": 0,
                "limp_k": 0,
                "fold_flop_k": 0,
                "fold_flop_n": 0,
                "post_agg_k": 0,
                "post_agg_n": 0,
                "contested_net_usd": 0.0,
            },
        )
        row["hands"] += int(ev.get("hands", 1))
        row["vpip_k"] += int(ev.get("vpip", 0))
        row["pfr_k"] += int(ev.get("pfr", 0))
        row["limp_k"] += int(ev.get("limp", 0))
        row["fold_flop_k"] += int(ev.get("fold_flop_k", 0))
        row["fold_flop_n"] += int(ev.get("fold_flop_n", 0))
        row["post_agg_k"] += int(ev.get("post_agg_k", 0))
        row["post_agg_n"] += int(ev.get("post_agg_n", 0))
        row["contested_net_usd"] += float(ev.get("contested_net_usd", 0.0))

    by_profile: dict[str, dict[str, Any]] = {
        "nit": {"label_es": "Cerrados (Nit)", "rivals": 0, "hands": 0, "hero_net_usd": 0.0},
        "recreational": {"label_es": "Pagadores", "rivals": 0, "hands": 0, "hero_net_usd": 0.0},
        "maniac": {"label_es": "Maníacos", "rivals": 0, "hands": 0, "hero_net_usd": 0.0},
        "standard": {"label_es": "Normales", "rivals": 0, "hands": 0, "hero_net_usd": 0.0},
    }

    classified: list[dict[str, Any]] = []
    for rid, row in agg.items():
        if row["hands"] < 8:
            continue
        cls = classify_individual_player(
            hands=row["hands"],
            vpip_k=row["vpip_k"],
            pfr_k=row["pfr_k"],
            limp_k=row["limp_k"],
            fold_flop_k=row["fold_flop_k"],
            fold_flop_n=row["fold_flop_n"],
            post_agg_k=row["post_agg_k"],
            post_agg_n=row["post_agg_n"],
        )
        prof = cls["profile"]
        net_val = round(row["contested_net_usd"], 2)
        by_profile[prof]["rivals"] += 1
        by_profile[prof]["hands"] += row["hands"]
        by_profile[prof]["hero_net_usd"] = round(by_profile[prof]["hero_net_usd"] + net_val, 2)
        short_id = rid[-4:] if len(rid) > 4 else rid
        classified.append(
            {
                "rival_tag": f"Rival …{short_id}",
                "hands": row["hands"],
                "profile": prof,
                "label_es": cls["label_es"],
                "postflop_tag": cls["postflop_tag"],
                "confidence": cls["confidence"],
                "vpip_pct": cls["vpip_pct"],
                "pfr_pct": cls["pfr_pct"],
                "limp_pct": cls["limp_pct"],
                "cue_es": cls["cue_es"],
                "hero_net_vs_usd": net_val,
            }
        )

    classified.sort(key=lambda r: (r["hands"], abs(r["hero_net_vs_usd"])), reverse=True)
    return {
        "total_rivals_tracked": len(agg),
        "classified_count": len(classified),
        "by_profile": by_profile,
        "rivals": classified[:20],
    }


def _fmt_card_pretty(c: str) -> str:
    suits = {"s": "♠", "h": "♥", "d": "♦", "c": "♣"}
    rank = "10" if c[0] == "T" else c[0]
    return f"{rank}{suits.get(c[1], c[1])}"


def _sample_examples(items: Sequence[DecisionReview], limit: int = 2) -> str:
    ex = []
    for d in items[:limit]:
        cards = " ".join(_fmt_card_pretty(c) for c in d.hero_cards)
        ex.append(f"{cards} ({d.street.capitalize()} en {d.position})")
    return ", ".join(ex)


def _plural_veces(n: int) -> str:
    return "1 vez" if n == 1 else f"{n} veces"


def _build_pattern_cards(decisions: Sequence[DecisionReview], pool_stats: dict[str, Any]) -> list[dict[str, str]]:
    """Build beginner-friendly, jargon-free coaching cards with clear 'what happened' + 'what to do'."""
    cards: list[dict[str, str]] = []
    if not decisions:
        return [
            {
                "level": "info",
                "badge": "Resumen",
                "title": "Sin decisiones para auditar",
                "count_label": "0 manos",
                "what": "No se encontraron turnos de decisión de Hero en los archivos cargados.",
                "tip": "Sube archivos .txt donde aparezcas como Hero.",
                "example": "",
            }
        ]

    bad_calls_pf = [d for d in decisions if d.status == "leak" and d.street == "PREFLOP" and d.hero_action == "CALL"]
    bad_calls_post = [d for d in decisions if d.status == "leak" and d.street != "PREFLOP" and d.hero_action == "CALL"]
    bad_raises_pf = [d for d in decisions if d.status == "leak" and d.hero_action == "RAISE"]
    mini_bets = [d for d in decisions if d.status == "sizing" and "Mini-apuesta" in d.note]
    short_raises = [d for d in decisions if d.status == "sizing" and "Subida demasiado corta" in d.note]
    tight_folds = [d for d in decisions if d.hero_action == "FOLD" and d.recommended_action in {"RAISE", "CALL"}]
    missed_val = [d for d in decisions if d.hero_action == "CHECK" and d.recommended_action == "RAISE"]
    passive_calls = [
        d for d in decisions
        if d.street != "PREFLOP" and d.hero_action == "CALL" and d.recommended_action == "RAISE"
    ]

    if bad_calls_pf:
        cards.append(
            {
                "level": "high",
                "badge": "Prioridad alta",
                "title": "Entraste pagando con manos flojas antes del flop",
                "count_label": _plural_veces(len(bad_calls_pf)),
                "what": "Pagaste solo la ciega o igualaste subidas con cartas débiles que suelen perder contra parejas o cartas más altas.",
                "tip": "Regla fácil: si tu mano no es buena para subir tú primero, retírate (Fold) y ahorra esas fichas.",
                "example": _sample_examples(bad_calls_pf),
            }
        )

    if bad_calls_post:
        cards.append(
            {
                "level": "high",
                "badge": "Prioridad alta",
                "title": "Pagaste apuestas demasiado caras para tu probabilidad",
                "count_label": _plural_veces(len(bad_calls_post)),
                "what": "Igualaste apuestas cuando el bote exigía más probabilidad de ganar de la que realmente tenías.",
                "tip": "Regla fácil: si tu % de ganar es menor al mínimo que pide el bote (sin proyecto fuerte), haz Fold.",
                "example": _sample_examples(bad_calls_post),
            }
        )

    if bad_raises_pf:
        cards.append(
            {
                "level": "high",
                "badge": "Prioridad alta",
                "title": "Subiste con mano demasiado débil para tu posición",
                "count_label": _plural_veces(len(bad_raises_pf)),
                "what": "Abriste o subiste en una posición temprana con cartas que quedan expuestas ante muchos rivales por hablar.",
                "tip": "Regla fácil: en los primeros asientos (UTG / MP) juega solo tus mejores cartas; guarda las manos medias para el Botón.",
                "example": _sample_examples(bad_raises_pf),
            }
        )

    if mini_bets:
        cards.append(
            {
                "level": "warn",
                "badge": "Tamaño de apuesta",
                "title": "Apostaste muy poquito cuando ya habían salido cartas",
                "count_label": _plural_veces(len(mini_bets)),
                "what": "Pusiste apenas ~5% a 15% del bote (ej. $1 en un bote grande), dejando que el rival vea la siguiente carta casi gratis.",
                "tip": "Regla fácil: cuando apuestes por valor tras el flop, usa entre ½ y ¾ del bote (55%–80%) para cobrar bien y proteger tu mano.",
                "example": _sample_examples(mini_bets),
            }
        )

    if short_raises:
        cards.append(
            {
                "level": "warn",
                "badge": "Tamaño de apuesta",
                "title": "Subiste o resubiste demasiado corto",
                "count_label": _plural_veces(len(short_raises)),
                "what": "Al subir pusiste muy pocas fichas extra y dejaste entrar barato a los rivales para ver la siguiente carta.",
                "tip": "Regla fácil: cuando subas o resubas la apuesta de un rival, hazlo al menos a 3x su apuesta para cobrar valor y aislar.",
                "example": _sample_examples(short_raises),
            }
        )

    if tight_folds:
        cards.append(
            {
                "level": "medium",
                "badge": "Oportunidad",
                "title": "Te retiraste con manos buenas o baratas de ver",
                "count_label": _plural_veces(len(tight_folds)),
                "what": "Tiraste manos con buena probabilidad de ganar o proyectos fuertes cuando el precio del bote era favorable.",
                "tip": "Regla fácil: antes de retirarte, compara si tu % de ganar supera el mínimo que pide el bote; si lo supera, paga.",
                "example": _sample_examples(tight_folds),
            }
        )

    if missed_val:
        cards.append(
            {
                "level": "medium",
                "badge": "Oportunidad",
                "title": "Dejaste de cobrar llevando buena mano",
                "count_label": _plural_veces(len(missed_val)),
                "what": "Pasaste gratis (Check) cuando tenías ventaja clara y podías sacar más fichas del rival.",
                "tip": "Regla fácil: si nadie apostó y tienes buena mano (>55% de ganar), apuesta tú entre ½ y ¾ del bote.",
                "example": _sample_examples(missed_val),
            }
        )

    if passive_calls:
        cards.append(
            {
                "level": "medium",
                "badge": "Oportunidad",
                "title": "Solo igualaste cuando tocaba subir por valor",
                "count_label": _plural_veces(len(passive_calls)),
                "what": "Con manos muy fuertes tras el flop (>70% de ganar) solo pagaste la apuesta rival en vez de resubir.",
                "tip": "Regla fácil: con doble pareja, trío o pareja superior dominante, sube a ~2.8x su apuesta para cobrar el bote grande.",
                "example": _sample_examples(passive_calls),
            }
        )

    rv = pool_stats["rival_vpip_pct"]
    rp = pool_stats["rival_pfr_pct"]
    if pool_stats["detected_profile"] == "recreational":
        cards.append(
            {
                "level": "info",
                "badge": "Tipo de mesa",
                "title": "Tus rivales juegan sueltos y pagan de más",
                "count_label": f"Entran al {rv}%",
                "what": f"Los rivales participan en el {rv}% de las manos (y solo suben el {rp}%), es decir, suelen igualar con muchas cartas débiles.",
                "tip": "Usa el perfil Pagador en la app: no hagas faroles y apuesta grande (70%–80% bote) cuando lleves buena mano.",
                "example": f"{pool_stats['rival_samples']} manos-jugador medidas",
            }
        )
    else:
        cards.append(
            {
                "level": "info",
                "badge": "Tipo de mesa",
                "title": "Tus mesas son ordenadas (Perfil Normal)",
                "count_label": f"Entran al {rv}%",
                "what": f"Los rivales solo juegan el {rv}% de las manos y suben el {rp}%: no regalan fichas con cualquier carta.",
                "tip": "Usa el perfil Normal en la app: mantén disciplina selectiva y respeta cuando alguien te resube fuerte.",
                "example": f"{pool_stats['rival_samples']} manos-jugador medidas",
            }
        )

    return cards


def _build_coach_insights(
    decisions: Sequence[DecisionReview],
    pool_stats: dict[str, Any],
    *,
    hands_count: int = 0,
    agreement_pct: float = 0.0,
    hero_net_usd: float = 0.0,
    hero_bb_per_100: float = 0.0,
) -> dict[str, Any]:
    """Build user strengths ('Lo que haces bien'), street accuracy breakdown, and live coach profile."""
    street_order = ("PREFLOP", "FLOP", "TURN", "RIVER")
    street_labels = {"PREFLOP": "Preflop", "FLOP": "Flop", "TURN": "Turn", "RIVER": "River"}
    street_stats: list[dict[str, Any]] = []
    for st in street_order:
        st_decs = [d for d in decisions if d.street == st]
        tot = len(st_decs)
        ok = sum(1 for d in st_decs if d.status == "ok")
        pct = round((ok / tot) * 100.0, 1) if tot else 0.0
        street_stats.append({"street": st, "label": street_labels[st], "ok": ok, "total": tot, "pct": pct})

    strength_cards: list[dict[str, str]] = []
    strengths_flags: dict[str, Any] = {}

    if decisions:
        pf_folds = [d for d in decisions if d.street == "PREFLOP" and d.hero_action == "FOLD"]
        if len(pf_folds) >= 8:
            ok_pf_f = sum(1 for d in pf_folds if d.status == "ok")
            pct_f = round((ok_pf_f / len(pf_folds)) * 100.0, 1)
            if pct_f >= 88.0:
                strengths_flags["pf_fold_discipline"] = pct_f
                strength_cards.append(
                    {
                        "badge": "Tu mejor virtud",
                        "metric": f"{pct_f}% acierto ({ok_pf_f}/{len(pf_folds)})",
                        "title": "Disciplina élite al retirarte antes del flop",
                        "what": "No regalas fichas abriendo basura y sabes esperar tus buenas manos mejor que la mayoría de la mesa.",
                        "capitalize": "Cómo capitalizarlo: usa esa buena imagen cerrada para robar botes y apostar fuerte cuando SÍ entras.",
                    }
                )

        pf_raises = [d for d in decisions if d.street == "PREFLOP" and d.hero_action == "RAISE"]
        if len(pf_raises) >= 5:
            ok_pf_r = sum(1 for d in pf_raises if d.status == "ok")
            pct_r = round((ok_pf_r / len(pf_raises)) * 100.0, 1)
            if pct_r >= 80.0:
                strengths_flags["pf_raise_select"] = pct_r
                strength_cards.append(
                    {
                        "badge": "Agresión sólida",
                        "metric": f"{pct_r}% acierto ({ok_pf_r}/{len(pf_raises)})",
                        "title": "Muy buena selección cuando subes primero",
                        "what": "Casi siempre que tomas la iniciativa preflop llevas rango ganador para tu asiento.",
                        "capitalize": "Cómo capitalizarlo: cuando ligues en el Flop tras subir, NO frenes con Check — continúa apostando 55%–70% por valor.",
                    }
                )

        pos_scores: list[tuple[float, str, int, int]] = []
        for pos in ("BTN", "CO", "SB", "BB", "UTG", "MP"):
            p_decs = [d for d in decisions if d.position == pos]
            if len(p_decs) >= 5:
                p_ok = sum(1 for d in p_decs if d.status == "ok")
                p_pct = round((p_ok / len(p_decs)) * 100.0, 1)
                if p_pct >= 80.0:
                    pos_scores.append((p_pct, pos, p_ok, len(p_decs)))
        pos_scores.sort(reverse=True)
        if pos_scores:
            top_pos = pos_scores[:2]
            names = " y ".join(f"{p} ({pct}%)" for pct, p, _, _ in top_pos)
            strengths_flags["strong_positions"] = [p for _, p, _, _ in top_pos]
            strength_cards.append(
                {
                    "badge": "Asientos fuertes",
                    "metric": names,
                    "title": f"Juegas muy sólido desde {' y '.join(p for _, p, _, _ in top_pos)}",
                    "what": "En estas posiciones tu toma de decisiones ya sigue la estrategia ganadora casi sin errores.",
                    "capitalize": "Cómo capitalizarlo: mantén esa rutina en tus asientos fuertes y concentra tu atención extra en MP/CO y el Turn.",
                }
            )

        if hero_net_usd > 0 and hands_count >= 10:
            sign = "+" if hero_net_usd >= 0 else ""
            strength_cards.append(
                {
                    "badge": "Rentabilidad",
                    "metric": f"{sign}${hero_net_usd:.2f} ({hero_bb_per_100:+.1f} BB/100)",
                    "title": "Ya estás generando ganancias reales",
                    "what": f"Con {agreement_pct}% de coincidencia TAG ya vas en positivo en {hands_count} manos.",
                    "capitalize": "Cómo capitalizarlo: sin cambiar tu estilo preflop, cobrar valor en Flop/Turn y evitar folds baratos sube mucho tu ganancia.",
                }
            )

    # Structured leak counts & postflop passivity profile for real-time Calculator Coach alerts
    leak_counts = {
        "missed_value": sum(1 for d in decisions if d.hero_action == "CHECK" and d.recommended_action == "RAISE"),
        "tight_fold": sum(1 for d in decisions if d.hero_action == "FOLD" and d.recommended_action in {"RAISE", "CALL"}),
        "pf_bad_call": sum(1 for d in decisions if d.status == "leak" and d.street == "PREFLOP" and d.hero_action == "CALL"),
        "passive_call": sum(1 for d in decisions if d.street != "PREFLOP" and d.hero_action == "CALL" and d.recommended_action == "RAISE"),
        "mini_bet": sum(1 for d in decisions if d.status == "sizing" and "Mini-apuesta" in d.note),
        "pf_bad_raise": sum(1 for d in decisions if d.status == "leak" and d.hero_action == "RAISE"),
        "post_bad_call": sum(1 for d in decisions if d.status == "leak" and d.street != "PREFLOP" and d.hero_action == "CALL"),
    }

    post_free = [d for d in decisions if d.street != "PREFLOP" and d.bet_to_call == 0]
    post_face = [d for d in decisions if d.street != "PREFLOP" and d.bet_to_call > 0]
    post_bet_pct = round(
        (sum(1 for d in post_free if d.hero_action == "RAISE") / len(post_free)) * 100.0, 1
    ) if post_free else 0.0
    post_fold_pct = round(
        (sum(1 for d in post_face if d.hero_action == "FOLD") / len(post_face)) * 100.0, 1
    ) if post_face else 0.0
    post_raise_pct = round(
        (sum(1 for d in post_face if d.hero_action == "RAISE") / len(post_face)) * 100.0, 1
    ) if post_face else 0.0

    coach_profile = {
        "hands_count": hands_count,
        "agreement_pct": agreement_pct,
        "hero_net_usd": hero_net_usd,
        "hero_bb_per_100": hero_bb_per_100,
        "recommended_profile": pool_stats.get("detected_profile", "standard"),
        "leaks": leak_counts,
        "strengths": strengths_flags,
        "postflop_profile": {
            "free_spots": len(post_free),
            "bet_pct": post_bet_pct,
            "facing_spots": len(post_face),
            "fold_to_bet_pct": post_fold_pct,
            "raise_pct": post_raise_pct,
        },
    }

    return {
        "strength_cards": strength_cards,
        "street_stats": street_stats,
        "coach_profile": coach_profile,
    }


def _analyze_single_hand(
    block: str,
    profile: str,
    advisor: PokerAdvisor,
    iterations: int,
) -> HandSummary | None:
    lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
    if not lines:
        return None

    hm = _HAND_HEADER_RE.match(lines[0])
    if not hm:
        return None

    hand_id = hm.group("hand_id").strip()
    sb = float(hm.group("sb"))
    bb = float(hm.group("bb"))
    ante_hdr = hm.group("ante")
    stakes = f"${sb:g}/${bb:g}" + (f" (${ante_hdr})" if ante_hdr else "")
    timestamp = hm.group("ts").strip()

    table_name = ""
    table_size = "6-max"
    btn_seat = 1
    seats: list[tuple[int, str]] = []
    hero_start_stack = 100.0 * bb

    for ln in lines[1:]:
        tm = _TABLE_RE.match(ln)
        if tm:
            table_name = tm.group("table")
            table_size = "9-max" if int(tm.group("max_seats")) >= 7 else "6-max"
            btn_seat = int(tm.group("btn"))
            continue
        sm = _SEAT_RE.match(ln)
        if sm:
            pl_name = sm.group("player")
            seats.append((int(sm.group("seat")), pl_name))
            if pl_name == "Hero":
                hero_start_stack = float(sm.group("stack"))
            continue
        if ln.startswith("*** HOLE CARDS ***"):
            break

    hero_stack_bb = round(hero_start_stack / bb, 2) if bb > 0 else 100.0
    players_seated = len(seats)
    hand_rake = 0.0
    hand_jp = 0.0
    hero_cashout_fee = 0.0
    hero_won_pot = False

    seats.sort(key=lambda x: x[0])
    pos_map = _assign_positions(seats, btn_seat)
    if "Hero" not in pos_map:
        return None
    hero_pos = pos_map["Hero"]

    hero_cards: list[str] = []
    board_cards: list[str] = []
    active_players: set[str] = {p for _, p in seats}
    street = "PREFLOP"
    pot = 0.0
    street_contrib: dict[str, float] = {p: 0.0 for _, p in seats}
    current_max_bet = 0.0

    hero_invested = 0.0
    hero_collected = 0.0
    saw_flop = False

    # Street-level state for accurate preflop scenario, facing_raise, and hand_history
    pf_raises_count = 0
    pf_limpers_count = 0
    hero_acted_agg_this_street = False
    prior_history: list[str] = []
    street_events: dict[str, str | None] = {"PREFLOP": None, "FLOP": None, "TURN": None, "RIVER": None}
    decisions: list[DecisionReview] = []
    pf_vpip_players: set[str] = set()
    pf_pfr_players: set[str] = set()
    hero_3bet_opp = False
    hero_3bet = False

    # Layer-2 Bayesian Pool tendency counters (rivals only) + per-rival radar counters
    pf_faced_3bet: set[str] = set()
    flop_rivals: set[str] = set()
    reached_showdown = False
    first_bet_seen: dict[str, bool] = {"FLOP": False, "TURN": False, "RIVER": False}
    faced_first_bet: dict[str, set[str]] = {"FLOP": set(), "TURN": set(), "RIVER": set()}
    f3b_k = f3b_n = 0
    fcb_k = fcb_n = 0
    ftb_k = ftb_n = 0
    frb_k = frb_n = 0
    pagg_k = pagg_n = 0
    pf_limp_players: set[str] = set()
    rival_ff_k: dict[str, int] = {}
    rival_ff_n: dict[str, int] = {}
    rival_pagg_k: dict[str, int] = {}
    rival_pagg_n: dict[str, int] = {}

    in_summary = False
    for ln in lines[1:]:
        if (
            ln.startswith("*** SUMMARY ***")
            or ln.startswith("*** SHOWDOWN ***")
            or ln.startswith("*** FIRST SHOWDOWN ***")
            or ln.startswith("*** SECOND SHOWDOWN ***")
        ):
            if "SHOWDOWN" in ln and len(active_players) >= 2:
                reached_showdown = True
            in_summary = True
            continue
        if in_summary:
            spm = _SUMMARY_POT_RE.match(ln)
            if spm:
                hand_rake = float(spm.group("rake"))
                hand_jp = float(spm.group("jp")) if spm.group("jp") else 0.0
                continue
            cm = _COLLECTED_RE.match(ln)
            if cm and cm.group("player") == "Hero":
                hero_collected += float(cm.group("amt"))
                hero_won_pot = True
                continue
            cp = _CASHOUT_PAY_RE.match(ln)
            if cp and cp.group("player") == "Hero":
                fee = float(cp.group("amt"))
                hero_invested += fee
                hero_cashout_fee += fee
                continue
            cr = _CASHOUT_RCV_RE.match(ln)
            if cr and cr.group("player") == "Hero":
                hero_collected += float(cr.group("amt"))
                continue
            tbr = _TIMEBANK_RCV_RE.match(ln)
            if tbr and tbr.group("player") == "Hero":
                hero_collected += float(tbr.group("amt"))
                continue
            tbb = _TIMEBANK_BUY_RE.match(ln)
            if tbb and tbb.group("player") == "Hero":
                hero_invested += float(tbb.group("amt"))
                continue
            continue

        # Dealt cards
        dm = _DEALT_HERO_RE.match(ln)
        if dm:
            hero_cards = [normalize_card(dm.group("c1")), normalize_card(dm.group("c2"))]
            continue

        # Uncalled bet returned
        um = _UNCALLED_RE.match(ln)
        if um:
            amt = float(um.group("amt"))
            pl = um.group("player")
            pot = max(0.0, pot - amt)
            if pl == "Hero":
                hero_invested = max(0.0, hero_invested - amt)
            continue

        cm = _COLLECTED_RE.match(ln)
        if cm:
            if cm.group("player") == "Hero":
                hero_collected += float(cm.group("amt"))
                hero_won_pot = True
            continue

        # GGPoker EV Cashout fee / payout (appears after River, before Showdown)
        cp = _CASHOUT_PAY_RE.match(ln)
        if cp:
            if cp.group("player") == "Hero":
                fee = float(cp.group("amt"))
                hero_invested += fee
                hero_cashout_fee += fee
            continue

        cr = _CASHOUT_RCV_RE.match(ln)
        if cr:
            if cr.group("player") == "Hero":
                hero_collected += float(cr.group("amt"))
            continue

        # Street transitions
        if ln.startswith("*** FLOP ***") or ln.startswith("*** FIRST FLOP ***"):
            if street_events["PREFLOP"]:
                prior_history.append(street_events["PREFLOP"])
            street = "FLOP"
            saw_flop = "Hero" in active_players
            flop_rivals = {p for p in active_players if p != "Hero"}
            br = _CARDS_BRACKET_RE.findall(ln)
            if br:
                board_cards = [normalize_card(c) for c in br[0].split()]
            street_contrib = {p: 0.0 for p in active_players}
            current_max_bet = 0.0
            hero_acted_agg_this_street = False
            continue

        if ln.startswith("*** TURN ***") or ln.startswith("*** FIRST TURN ***"):
            if street_events["FLOP"]:
                prior_history.append(street_events["FLOP"])
            street = "TURN"
            br = _CARDS_BRACKET_RE.findall(ln)
            if len(br) >= 2:
                board_cards = [normalize_card(c) for c in br[0].split()] + [normalize_card(br[1].strip())]
            street_contrib = {p: 0.0 for p in active_players}
            current_max_bet = 0.0
            hero_acted_agg_this_street = False
            continue

        if ln.startswith("*** RIVER ***") or ln.startswith("*** FIRST RIVER ***"):
            if street_events["TURN"]:
                prior_history.append(street_events["TURN"])
            street = "RIVER"
            br = _CARDS_BRACKET_RE.findall(ln)
            if len(br) >= 2:
                board_cards = [normalize_card(c) for c in br[0].split()] + [normalize_card(br[1].strip())]
            street_contrib = {p: 0.0 for p in active_players}
            current_max_bet = 0.0
            hero_acted_agg_this_street = False
            continue

        # Blinds / antes / missed blinds / straddles
        pm = _POST_RE.match(ln)
        if pm:
            pl = pm.group("player")
            kind = pm.group("kind")
            amt = float(pm.group("amt"))
            pot += amt
            if pl == "Hero":
                hero_invested += amt
            if kind not in {"ante", "missed blind"}:
                street_contrib[pl] = street_contrib.get(pl, 0.0) + amt
                current_max_bet = max(current_max_bet, street_contrib[pl])
            continue

        # Player actions
        am = _ACTION_RE.match(ln)
        if not am:
            continue
        pl = am.group("player")
        verb = am.group("verb")
        amt1 = float(am.group("amt1")) if am.group("amt1") else 0.0
        amt2 = float(am.group("amt2")) if am.group("amt2") else 0.0

        if pl == "Hero" and len(hero_cards) == 2 and len(board_cards) in (0, 3, 4, 5):
            hero_put_before = street_contrib.get("Hero", 0.0)
            hero_remaining = max(0.0, round(hero_start_stack - hero_invested, 4))
            raw_bet_to_call = max(0.0, round(current_max_bet - hero_put_before, 4))
            uncallable_excess = max(0.0, round(raw_bet_to_call - hero_remaining, 4))
            bet_to_call = min(raw_bet_to_call, hero_remaining)
            eff_pot = max(0.0, round(pot - uncallable_excess, 4))
            eff_stack_bb = max(0.5, hero_remaining / bb) if bb > 0 else hero_stack_bb
            num_opps = max(1, min(8, len(active_players) - 1))

            if street == "PREFLOP":
                if pf_raises_count == 0:
                    pf_scen = "rfi"
                elif pf_raises_count == 1:
                    pf_scen = "vs_raise"
                else:
                    pf_scen = "vs_3bet"
                facing_raise = pf_raises_count >= 2
            else:
                pf_scen = "auto"
                facing_raise = hero_acted_agg_this_street and bet_to_call > 0

            if verb == "folds":
                h_act, h_amt = "FOLD", None
            elif verb == "checks":
                h_act, h_amt = "CHECK", None
            elif verb == "calls":
                h_act, h_amt = "CALL", amt1
            elif verb == "bets":
                h_act, h_amt = "RAISE", amt1
            else:  # raises
                h_act, h_amt = "RAISE", amt2

            rec = advisor.advise(
                hero_cards=hero_cards,
                board_cards=board_cards,
                position=hero_pos,
                pot=eff_pot,
                bet_to_call=bet_to_call,
                table_profile=profile,
                table_size=table_size,
                num_opponents=num_opps,
                big_blind=bb,
                preflop_scenario=pf_scen,
                facing_raise=facing_raise,
                hand_history=list(prior_history),
                stack_bb=eff_stack_bb,
                use_subgame_solver=False,
                open_raise_to=current_max_bet if (street == "PREFLOP" and pf_raises_count >= 1) else None,
                limpers=pf_limpers_count if (street == "PREFLOP" and pf_raises_count == 0) else None,
                iterations=iterations,
                seed=abs(hash((hand_id, street, len(decisions)))) % (2**31),
            )

            status, sev, note = _evaluate_deviation(
                street=street,
                preflop_scenario=pf_scen,
                hero_action=h_act,
                hero_amount=h_amt,
                pot=eff_pot,
                bet_to_call=bet_to_call,
                bb=bb,
                rec_action=rec.action,
                rec_size=rec.suggested_size,
                equity=rec.equity,
                pot_odds=rec.pot_odds,
                ev_call=rec.ev_call,
            )

            decisions.append(
                DecisionReview(
                    hand_id=hand_id,
                    timestamp=timestamp,
                    table_name=table_name,
                    table_size=table_size,
                    stakes=stakes,
                    big_blind=bb,
                    street=street,
                    position=hero_pos,
                    hero_cards=list(hero_cards),
                    board_cards=list(board_cards),
                    pot=round(eff_pot, 2),
                    bet_to_call=round(bet_to_call, 2),
                    num_opponents=num_opps,
                    hero_action=h_act,
                    hero_amount=round(h_amt, 2) if h_amt is not None else None,
                    recommended_action=rec.action,
                    recommended_size=rec.suggested_size,
                    recommended_size_label=rec.suggested_size_label,
                    equity=round(rec.equity, 4),
                    pot_odds=round(rec.pot_odds, 4),
                    ev_call=round(rec.ev_call, 2),
                    hand_category=rec.hand_category,
                    status=status,
                    severity_score=round(sev, 2),
                    note=note,
                    explanation=rec.explanation,
                    hand_history=list(prior_history),
                    facing_raise=facing_raise,
                    preflop_scenario=pf_scen,
                )
            )

        # Track Layer-2 Bayesian rival pool tendencies BEFORE updating table state
        if pl != "Hero":
            if street == "PREFLOP":
                if pf_raises_count == 2 and pl in pf_pfr_players and pl not in pf_faced_3bet:
                    pf_faced_3bet.add(pl)
                    f3b_n += 1
                    if verb == "folds":
                        f3b_k += 1
            else:
                if (
                    first_bet_seen.get(street, False)
                    and pl not in faced_first_bet[street]
                    and current_max_bet > street_contrib.get(pl, 0.0)
                ):
                    faced_first_bet[street].add(pl)
                    if street == "FLOP":
                        fcb_n += 1
                        rival_ff_n[pl] = rival_ff_n.get(pl, 0) + 1
                        if verb == "folds":
                            fcb_k += 1
                            rival_ff_k[pl] = rival_ff_k.get(pl, 0) + 1
                    elif street == "TURN":
                        ftb_n += 1
                        if verb == "folds":
                            ftb_k += 1
                    elif street == "RIVER":
                        frb_n += 1
                        if verb == "folds":
                            frb_k += 1
                if street in {"TURN", "RIVER"}:
                    pagg_n += 1
                    rival_pagg_n[pl] = rival_pagg_n.get(pl, 0) + 1
                    if verb in {"bets", "raises"}:
                        pagg_k += 1
                        rival_pagg_k[pl] = rival_pagg_k.get(pl, 0) + 1

        if street in {"FLOP", "TURN", "RIVER"} and verb == "bets" and not first_bet_seen[street]:
            first_bet_seen[street] = True

        # Track per-hand preflop VPIP / PFR / 3-Bet stats for SQLite persistence
        if street == "PREFLOP":
            if pl == "Hero" and pf_raises_count == 1 and not hero_3bet_opp:
                hero_3bet_opp = True
                if verb == "raises":
                    hero_3bet = True
            if verb in {"calls", "raises", "bets"}:
                pf_vpip_players.add(pl)
            if pl != "Hero" and pf_raises_count == 0 and verb == "calls":
                pf_limpers_count += 1
                pf_limp_players.add(pl)
            if verb == "raises":
                pf_pfr_players.add(pl)

        # Update table state after action
        if verb == "folds":
            active_players.discard(pl)
        elif verb == "calls":
            pot += amt1
            street_contrib[pl] = street_contrib.get(pl, 0.0) + amt1
            if pl == "Hero":
                hero_invested += amt1
        elif verb == "bets":
            prev_pot = pot
            pot += amt1
            street_contrib[pl] = street_contrib.get(pl, 0.0) + amt1
            current_max_bet = max(current_max_bet, street_contrib[pl])
            if pl == "Hero":
                hero_invested += amt1
                hero_acted_agg_this_street = True
            elif street != "PREFLOP" and prev_pot > 0 and amt1 >= 0.7 * prev_pot:
                street_events[street] = street.lower() + "_big_bet"
        elif verb == "raises":
            prev_c = street_contrib.get(pl, 0.0)
            delta = max(0.0, amt2 - prev_c)
            pot += delta
            street_contrib[pl] = amt2
            current_max_bet = max(current_max_bet, amt2)
            if pl == "Hero":
                hero_invested += delta
                hero_acted_agg_this_street = True
            else:
                if street == "PREFLOP":
                    street_events["PREFLOP"] = "pf_3bet" if pf_raises_count >= 1 else "pf_raise"
                else:
                    street_events[street] = street.lower() + "_raise"
            if street == "PREFLOP":
                pf_raises_count += 1

    net_usd = round(hero_collected - hero_invested, 2)
    net_bb = round(net_usd / bb, 2) if bb > 0 else 0.0
    leaks_cnt = sum(1 for d in decisions if d.status in {"leak", "sizing"})
    rivals = [p for _, p in seats if p != "Hero"]

    wtsd_n = len(flop_rivals)
    wtsd_k = sum(1 for r in flop_rivals if reached_showdown and r in active_players)
    pool_counts = {
        "fold_to_3bet": {"k": f3b_k, "n": f3b_n},
        "fold_to_flop_cbet": {"k": fcb_k, "n": fcb_n},
        "fold_to_turn_bet": {"k": ftb_k, "n": ftb_n},
        "fold_to_river_bet": {"k": frb_k, "n": frb_n},
        "postflop_agg": {"k": pagg_k, "n": pagg_n},
        "wtsd": {"k": wtsd_k, "n": wtsd_n},
    }

    contested_rivals = [r for r in rivals if (saw_flop and r in flop_rivals) or (r in pf_vpip_players and "Hero" in pf_vpip_players)]
    net_share_per_rival = round(net_usd / len(contested_rivals), 4) if contested_rivals else 0.0
    rivals_detail = [
        {
            "rival_id": r,
            "hands": 1,
            "vpip": 1 if r in pf_vpip_players else 0,
            "pfr": 1 if r in pf_pfr_players else 0,
            "limp": 1 if r in pf_limp_players else 0,
            "fold_flop_k": rival_ff_k.get(r, 0),
            "fold_flop_n": rival_ff_n.get(r, 0),
            "post_agg_k": rival_pagg_k.get(r, 0),
            "post_agg_n": rival_pagg_n.get(r, 0),
            "contested_net_usd": net_share_per_rival if r in contested_rivals else 0.0,
        }
        for r in rivals
    ]

    return HandSummary(
        hand_id=hand_id,
        timestamp=timestamp,
        table_name=table_name,
        table_size=table_size,
        stakes=stakes,
        big_blind=bb,
        position=hero_pos,
        hero_cards=hero_cards,
        board_cards=board_cards,
        hero_net_usd=net_usd,
        hero_net_bb=net_bb,
        saw_flop=saw_flop,
        decisions_count=len(decisions),
        leaks_count=leaks_cnt,
        hero_vpip="Hero" in pf_vpip_players,
        hero_pfr="Hero" in pf_pfr_players,
        hero_3bet_opp=hero_3bet_opp,
        hero_3bet=hero_3bet,
        rival_samples=len(rivals),
        rival_vpip_count=sum(1 for r in rivals if r in pf_vpip_players),
        rival_pfr_count=sum(1 for r in rivals if r in pf_pfr_players),
        decisions=decisions,
        pool_counts=pool_counts,
        hero_stack_bb=hero_stack_bb,
        players_seated=players_seated,
        rake_paid_usd=round(hand_rake, 2) if hero_won_pot else 0.0,
        jackpot_paid_usd=round(hand_jp, 2) if hero_won_pot else 0.0,
        cashout_fee_usd=round(hero_cashout_fee, 2),
        rivals_detail=rivals_detail,
    )
