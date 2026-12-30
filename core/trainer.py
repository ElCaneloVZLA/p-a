"""Offline poker training gym & leak-focused drill generator/grader (PolyForm Shield 1.0.0)."""

from __future__ import annotations

import random
from typing import Any, Sequence
import uuid

from .advisor import POSITION_LABELS_ES, PokerAdvisor, _DEFAULT_ADVISOR
from .equity import RANKS, SUITS

TRAINER_MODES: dict[str, str] = {
    "my_leaks": "Mis Fugas Reales (Historial)",
    "rival_reads": "Lectura de Rivales (Nit / Pagador / Maníaco)",
    "flop_turn_river": "Flop / Turn / River",
    "facing_bet": "Pagar o Retirarse",
    "value_or_check": "Apostar o Pasar",
    "preflop": "Preflop Rápido",
}

CATEGORY_LABELS_ES: dict[str, str] = {
    "preflop_open": "Abrir preflop",
    "preflop_vs_raise": "Ante subida preflop",
    "flop_free": "Flop (nadie apostó)",
    "flop_vs_bet": "Flop (ante apuesta)",
    "turn_free": "Turn (nadie apostó)",
    "turn_vs_bet": "Turn (ante apuesta)",
    "river_free": "River (nadie apostó)",
    "river_vs_bet": "River (ante apuesta)",
    "rival_nit": "Lectura: Rival Cerrado (Nit)",
    "rival_recreational": "Lectura: Rival Pagador",
    "rival_maniac": "Lectura: Rival Maníaco",
}

# Curated high-EV rival-reading scenarios (grounded in GTOpen cross-exploit loss matrix)
_RIVAL_READ_SCENARIOS: tuple[dict[str, Any], ...] = (
    {
        "profile": "nit",
        "profile_label_es": "Cerrado (Nit)",
        "category": "rival_nit",
        "cues_es": [
            "Lleva 35 manos sentado y solo jugó 3 veces (~9%)",
            "Nunca entra igualando la ciega sin subir (0 limps)",
            "Cuando sube preflop suele mostrar parejas altas o As-Rey",
        ],
        "ev_warning_es": "Pagarle subidas a un Nit con cartas dominadas es el error más caro del póker (sangra 80–200 BB/100).",
        "street": "PREFLOP",
        "position": "CO",
        "hero_cards": ["Ad", "Jc"],
        "board_cards": [],
        "pot_bb": 4.0,
        "bet_bb": 2.5,
        "open_bb": 2.5,
        "preflop_scenario": "vs_raise",
        "facing_raise": False,
        "hand_history": [],
    },
    {
        "profile": "nit",
        "profile_label_es": "Cerrado (Nit)",
        "category": "rival_nit",
        "cues_es": [
            "Las ciegas llevan 3 vueltas tirándose casi a cada subida tuya",
            "Casi nunca defienden ni hacen 3-Bet fuera de posición",
            "Solo ponen fichas con manos muy fuertes",
        ],
        "ev_warning_es": "Contra Nits en las ciegas, robar barato desde el Botón imprime dinero fácil cada vuelta.",
        "street": "PREFLOP",
        "position": "BTN",
        "hero_cards": ["Kh", "7d"],
        "board_cards": [],
        "pot_bb": 1.5,
        "bet_bb": 1.0,
        "open_bb": None,
        "preflop_scenario": "rfi",
        "facing_raise": False,
        "hand_history": [],
    },
    {
        "profile": "nit",
        "profile_label_es": "Cerrado (Nit)",
        "category": "rival_nit",
        "cues_es": [
            "En 40 manos solo jugó 4 veces y nunca faroleó un Turn",
            "Pasó en el Flop, tú apostaste y ahora te RESUBE fuerte en el Turn",
            "Se tira a casi todo cuando no liga, pero con monstruos mete fichas",
        ],
        "ev_warning_es": "Una resubida en Turn de un jugador ultra-cerrado casi siempre es Doble pareja o Trío: foldea una pareja.",
        "street": "TURN",
        "position": "BTN",
        "hero_cards": ["Jh", "Js"],
        "board_cards": ["Qs", "9c", "4d", "6s"],
        "pot_bb": 32.0,
        "bet_bb": 16.0,
        "open_bb": None,
        "preflop_scenario": "auto",
        "facing_raise": True,
        "hand_history": ["pf_raise"],
    },
    {
        "profile": "recreational",
        "profile_label_es": "Pagador (Calling Station)",
        "category": "rival_recreational",
        "cues_es": [
            "Entra en casi la mitad de las manos pagando la ciega sin subir",
            "Lleva 4 limps seguidos en las últimas 2 vueltas",
            "En el Flop casi nunca se tira a la primera apuesta (paga hasta con pareja baja)",
        ],
        "ev_warning_es": "Contra un Pagador, tus faroles pierden dinero: guarda las fichas con proyectos débiles y cobra más grande cuando ligues.",
        "street": "FLOP",
        "position": "BTN",
        "hero_cards": ["8s", "5s"],
        "board_cards": ["As", "Jd", "2s"],
        "pot_bb": 12.0,
        "bet_bb": 0.0,
        "open_bb": None,
        "preflop_scenario": "auto",
        "facing_raise": False,
        "hand_history": ["pf_raise"],
    },
    {
        "profile": "recreational",
        "profile_label_es": "Pagador (Calling Station)",
        "category": "rival_recreational",
        "cues_es": [
            "Paga casi cualquier subida preflop y odia retirarse",
            "Muy rara vez hace 3-Bet o farolea el River",
            "Te pagó Flop y Turn rápido con mesa coordinada",
        ],
        "ev_warning_es": "Contra un Calling Station, con mano fuerte apuesta más grande (75–80% del bote) porque te paga con manos mucho peores.",
        "street": "RIVER",
        "position": "BTN",
        "hero_cards": ["Kh", "Kd"],
        "board_cards": ["Ks", "9d", "4c", "2h", "7s"],
        "pot_bb": 24.0,
        "bet_bb": 0.0,
        "open_bb": None,
        "preflop_scenario": "auto",
        "facing_raise": False,
        "hand_history": ["pf_raise"],
    },
    {
        "profile": "maniac",
        "profile_label_es": "Maníaco (Hiper-Agresivo)",
        "category": "rival_maniac",
        "cues_es": [
            "Entra en más de la mitad de las manos y casi siempre sube",
            "Ya resubió preflop 3 veces en los últimos 10 minutos con basura",
            "Apuesta casi todos los Flops y Turns aunque no haya ligado nada",
        ],
        "ev_warning_es": "Contra un Maníaco, tus parejas medias y Ases fuertes dominan su rango: resube por valor y no te asustes.",
        "street": "PREFLOP",
        "position": "BTN",
        "hero_cards": ["Ad", "Ts"],
        "board_cards": [],
        "pot_bb": 4.0,
        "bet_bb": 2.5,
        "open_bb": 2.5,
        "preflop_scenario": "vs_raise",
        "facing_raise": False,
        "hand_history": [],
    },
    {
        "profile": "maniac",
        "profile_label_es": "Maníaco (Hiper-Agresivo)",
        "category": "rival_maniac",
        "cues_es": [
            "Ha apostado grande en 4 de los últimos 5 Turns seguidos",
            "Mostró farol total con carta alta en un bote anterior",
            "Sube y mete presión en cuanto detecta un Check",
        ],
        "ev_warning_es": "Contra un Maníaco que sobre-farolea, tu pareja media o alta aguanta bien el pago: no regales el bote tirándote fácil.",
        "street": "TURN",
        "position": "BB",
        "hero_cards": ["Ks", "Jd"],
        "board_cards": ["Kh", "8c", "4d", "2s"],
        "pot_bb": 24.0,
        "bet_bb": 10.0,
        "open_bb": None,
        "preflop_scenario": "auto",
        "facing_raise": False,
        "hand_history": ["pf_raise"],
    },
)

_FULL_CARDS: tuple[str, ...] = tuple(f"{r}{s}" for r in RANKS for s in SUITS)

# Playable realistic hero hands for postflop drills (so drills feel like real 6-max spots, not 72o)
_REALISTIC_HAND_SHAPES: tuple[tuple[str, str, bool], ...] = (
    ("A", "A", False), ("K", "K", False), ("Q", "Q", False), ("J", "J", False),
    ("T", "T", False), ("9", "9", False), ("8", "8", False), ("7", "7", False),
    ("A", "K", True), ("A", "K", False), ("A", "Q", True), ("A", "Q", False),
    ("A", "J", True), ("A", "J", False), ("A", "T", True), ("A", "9", True),
    ("A", "5", True), ("K", "Q", True), ("K", "Q", False), ("K", "J", True),
    ("K", "J", False), ("K", "T", True), ("Q", "J", True), ("Q", "T", True),
    ("Q", "T", False), ("J", "T", True), ("T", "9", True), ("9", "8", True),
    ("8", "7", True), ("7", "6", True), ("6", "6", False),
)


def classify_spot_category(street: str, bet_to_call: float, preflop_scenario: str = "auto") -> str:
    st = street.upper()
    if st == "PREFLOP":
        return "preflop_open" if (bet_to_call <= 0 or preflop_scenario == "rfi") else "preflop_vs_raise"
    if st == "FLOP":
        return "flop_free" if bet_to_call <= 0 else "flop_vs_bet"
    if st == "TURN":
        return "turn_free" if bet_to_call <= 0 else "turn_vs_bet"
    return "river_free" if bet_to_call <= 0 else "river_vs_bet"


def _fmt_usd(val: float) -> str:
    if val <= 0:
        return "$0"
    if val < 1:
        return f"${val:.2f}"
    if val < 10:
        return f"${round(val)}" if abs(val - round(val)) < 0.01 else f"${val:.2f}"
    return f"${round(val)}" if abs(val - round(val)) < 0.05 else f"${val:.1f}"


def _build_story_es(
    *,
    street: str,
    position: str,
    pot: float,
    bet_to_call: float,
    num_opponents: int,
    preflop_scenario: str,
    facing_raise: bool,
    stack_bb: float,
    big_blind: float,
) -> str:
    pos_txt = POSITION_LABELS_ES.get(position, position)
    opp_txt = "1 rival" if num_opponents == 1 else f"{num_opponents} rivales"
    stack_txt = f"Tienes {round(stack_bb)} BB ({_fmt_usd(stack_bb * big_blind)})."

    if street == "PREFLOP":
        if preflop_scenario == "vs_3bet":
            return f"Estás en {pos_txt}. Abriste y un rival te resubió fuerte ({_fmt_usd(bet_to_call)} por pagar en bote de {_fmt_usd(pot)}). {stack_txt}"
        if bet_to_call <= 0 or preflop_scenario == "rfi":
            if position == "BB" and bet_to_call <= 0:
                return f"Estás en {pos_txt}. Nadie subió antes que tú: puedes pasar gratis ($0) o subir. {stack_txt}"
            return f"Estás en {pos_txt}. Nadie ha subido todavía antes que tú (bote {_fmt_usd(pot)}). {stack_txt}"
        return f"Estás en {pos_txt}. Un rival subió antes que tú: te cuesta {_fmt_usd(bet_to_call)} pagar en un bote de {_fmt_usd(pot)}. {stack_txt}"

    st_name = {"FLOP": "el Flop", "TURN": "el Turn", "RIVER": "el River"}.get(street, street)
    if bet_to_call <= 0:
        return (
            f"En {st_name} contra {opp_txt} desde {pos_txt}. "
            f"Nadie ha apostado todavía ($0) en un bote de {_fmt_usd(pot)}. ¿Pasas gratis o apuestas tú?"
        )
    if facing_raise:
        return (
            f"En {st_name} contra {opp_txt} desde {pos_txt}. "
            f"Tú apostaste y el rival te RESUBIÓ fuerte: te pide {_fmt_usd(bet_to_call)} en bote total de {_fmt_usd(pot)}."
        )
    return (
        f"En {st_name} contra {opp_txt} desde {pos_txt}. "
        f"El rival apostó {_fmt_usd(bet_to_call)} (bote total {_fmt_usd(pot)}). ¿Te retiras, pagas o subes?"
    )


def _available_actions(street: str, bet_to_call: float, stack_chips: float) -> list[dict[str, str]]:
    if street == "PREFLOP":
        if bet_to_call <= 0:
            return [
                {"action": "CHECK", "label": "Pasar gratis (Check)", "style": "check"},
                {"action": "RAISE", "label": "Subir (Raise)", "style": "raise"},
            ]
        if bet_to_call >= stack_chips - 1e-6:
            return [
                {"action": "FOLD", "label": "Retirarse (Fold)", "style": "fold"},
                {"action": "CALL", "label": "Pagar All-in (Call)", "style": "call"},
            ]
        return [
            {"action": "FOLD", "label": "Retirarse (Fold)", "style": "fold"},
            {"action": "CALL", "label": "Pagar (Call)", "style": "call"},
            {"action": "RAISE", "label": "Subir (Raise)", "style": "raise"},
        ]

    if bet_to_call <= 0:
        return [
            {"action": "CHECK", "label": "Pasar gratis (Check)", "style": "check"},
            {"action": "RAISE", "label": "Apostar (Bet)", "style": "raise"},
        ]
    if bet_to_call >= stack_chips - 1e-6:
        return [
            {"action": "FOLD", "label": "Retirarse (Fold)", "style": "fold"},
            {"action": "CALL", "label": "Pagar All-in (Call)", "style": "call"},
        ]
    return [
        {"action": "FOLD", "label": "Retirarse (Fold)", "style": "fold"},
        {"action": "CALL", "label": "Pagar (Call)", "style": "call"},
        {"action": "RAISE", "label": "Subir (Raise)", "style": "raise"},
    ]


def _deal_realistic_hero(rng: random.Random) -> list[str]:
    r1, r2, suited = rng.choice(_REALISTIC_HAND_SHAPES)
    if r1 == r2:
        s1, s2 = rng.sample(SUITS, 2)
        return [f"{r1}{s1}", f"{r2}{s2}"]
    if suited:
        s = rng.choice(SUITS)
        return [f"{r1}{s}", f"{r2}{s}"]
    s1, s2 = rng.sample(SUITS, 2)
    return [f"{r1}{s1}", f"{r2}{s2}"]


def generate_trainer_spot(
    *,
    mode: str = "my_leaks",
    big_blind: float = 1.0,
    leak_pool: Sequence[dict[str, Any]] | None = None,
    last_hand_id: str | None = None,
    seed: int | None = None,
) -> dict[str, Any]:
    """Generate a single interactive training spot (real leak replay or fresh synthetic drill)."""
    rng = random.Random(seed)
    clean_mode = mode if mode in TRAINER_MODES else "flop_turn_river"
    bb = max(0.02, float(big_blind))

    # Mode 1: Real leaks pulled directly from the user's SQLite history
    if clean_mode == "my_leaks" and leak_pool:
        candidates = [row for row in leak_pool if row.get("hand_id") != last_hand_id] or list(leak_pool)
        # Weight postflop (Turn/River/Flop) mistakes heavier because postflop spots carry the highest training leverage
        weights = [
            4.0 if r["street"] in {"TURN", "RIVER"} else (2.5 if r["street"] == "FLOP" else 1.0)
            for r in candidates
        ]
        chosen = rng.choices(candidates, weights=weights, k=1)[0]
        street = str(chosen["street"]).upper()
        pos = str(chosen["position"]).upper()
        pot = round(float(chosen["pot"]), 2)
        bet = round(float(chosen["bet_to_call"]), 2)
        hand_bb = float(chosen.get("big_blind") or bb)
        stack_bb = round(max(2.0, float(chosen.get("hero_stack_bb") or 60.0)), 1)
        pf_scen = str(chosen.get("preflop_scenario") or "auto")
        facing_raise = bool(chosen.get("facing_raise"))
        num_opps = max(1, min(6, int(chosen.get("num_opponents") or 1)))
        profile = str(chosen.get("active_profile") or "standard")
        cat = classify_spot_category(street, bet, pf_scen)

        return {
            "spot_id": str(uuid.uuid4())[:12],
            "mode": clean_mode,
            "source_label": f"Tu historial real • Mano {chosen['hand_id']}",
            "source_hand_id": chosen["hand_id"],
            "real_hero_action": chosen.get("hero_action"),
            "category": cat,
            "category_label_es": CATEGORY_LABELS_ES.get(cat, cat),
            "street": street,
            "position": pos,
            "position_es": POSITION_LABELS_ES.get(pos, pos),
            "hero_cards": list(chosen["hero_cards"]),
            "board_cards": list(chosen["board_cards"]),
            "pot": pot,
            "bet_to_call": bet,
            "big_blind": hand_bb,
            "stack_bb": stack_bb,
            "num_opponents": num_opps,
            "table_profile": profile,
            "table_size": str(chosen.get("table_size") or "6-max"),
            "preflop_scenario": pf_scen,
            "facing_raise": facing_raise,
            "hand_history": list(chosen.get("hand_history") or []),
            "story_es": _build_story_es(
                street=street,
                position=pos,
                pot=pot,
                bet_to_call=bet,
                num_opponents=num_opps,
                preflop_scenario=pf_scen,
                facing_raise=facing_raise,
                stack_bb=stack_bb,
                big_blind=hand_bb,
            ),
            "available_actions": _available_actions(street, bet, stack_bb * hand_bb),
        }

    # Mode 2: Rival-Reading Drills (Nit / Pagador / Maníaco) with observable cues
    if clean_mode == "rival_reads":
        sc = rng.choice(_RIVAL_READ_SCENARIOS)
        pot = round(float(sc["pot_bb"]) * bb, 2)
        bet = round(float(sc["bet_bb"]) * bb, 2)
        open_to = round(float(sc["open_bb"]) * bb, 2) if sc.get("open_bb") is not None else None
        stack_bb = 100.0
        cues = list(sc["cues_es"])
        base_story = _build_story_es(
            street=sc["street"],
            position=sc["position"],
            pot=pot,
            bet_to_call=bet,
            num_opponents=1,
            preflop_scenario=sc["preflop_scenario"],
            facing_raise=bool(sc["facing_raise"]),
            stack_bb=stack_bb,
            big_blind=bb,
        )
        cues_block = " • ".join(cues)
        return {
            "spot_id": str(uuid.uuid4())[:12],
            "mode": clean_mode,
            "source_label": "Entrenamiento • Lectura de Rival (Pistas en Mesa)",
            "source_hand_id": None,
            "real_hero_action": None,
            "category": sc["category"],
            "category_label_es": CATEGORY_LABELS_ES.get(sc["category"], sc["category"]),
            "street": sc["street"],
            "position": sc["position"],
            "position_es": POSITION_LABELS_ES.get(sc["position"], sc["position"]),
            "hero_cards": list(sc["hero_cards"]),
            "board_cards": list(sc["board_cards"]),
            "pot": pot,
            "bet_to_call": bet,
            "big_blind": bb,
            "stack_bb": stack_bb,
            "num_opponents": 1,
            "table_profile": sc["profile"],
            "table_size": "6-max",
            "preflop_scenario": sc["preflop_scenario"],
            "facing_raise": bool(sc["facing_raise"]),
            "hand_history": list(sc["hand_history"]),
            "open_raise_to": open_to,
            "rival_cues_es": cues,
            "hidden_profile_label_es": sc["profile_label_es"],
            "ev_warning_es": sc["ev_warning_es"],
            "story_es": f"👀 Pistas del rival: {cues_block}. — {base_story}",
            "available_actions": _available_actions(sc["street"], bet, stack_bb * bb),
        }

    # Synthetic realistic offline spot generation
    if clean_mode == "preflop":
        deck = list(_FULL_CARDS)
        rng.shuffle(deck)
        # Mix 55% playable/borderline hands + 45% random hands so drills aren't all trivial folds
        hero_cards = _deal_realistic_hero(rng) if rng.random() < 0.55 else deck[:2]
        pos = rng.choice(["UTG", "MP", "CO", "BTN", "SB", "BB"])
        scen_roll = rng.random()
        stack_bb = rng.choice([100.0, 75.0, 50.0, 16.0])
        if scen_roll < 0.42:
            pf_scen = "rfi"
            pot = round(1.5 * bb, 2)
            bet = 0.0 if pos == "BB" else round(1.0 * bb, 2)
            open_to = None
        elif scen_roll < 0.80:
            pf_scen = "vs_raise"
            open_to = round(rng.choice([2.0, 2.5, 3.0]) * bb, 2)
            blind_in = bb if pos == "BB" else (0.5 * bb if pos == "SB" else 0.0)
            bet = round(max(0.5 * bb, open_to - blind_in), 2)
            pot = round(1.5 * bb + open_to, 2)
        else:
            pf_scen = "vs_3bet"
            open_to = round(9.0 * bb, 2)
            bet = round(6.5 * bb, 2)
            pot = round(12.5 * bb, 2)
        cat = classify_spot_category("PREFLOP", 0.0 if pf_scen == "rfi" else bet, pf_scen)
        return {
            "spot_id": str(uuid.uuid4())[:12],
            "mode": clean_mode,
            "source_label": "Simulador Offline • Preflop 6-Max",
            "source_hand_id": None,
            "real_hero_action": None,
            "category": cat,
            "category_label_es": CATEGORY_LABELS_ES.get(cat, cat),
            "street": "PREFLOP",
            "position": pos,
            "position_es": POSITION_LABELS_ES.get(pos, pos),
            "hero_cards": hero_cards,
            "board_cards": [],
            "pot": pot,
            "bet_to_call": 0.0 if (pf_scen == "rfi" and pos == "BB") else bet,
            "big_blind": bb,
            "stack_bb": stack_bb,
            "num_opponents": rng.choice([1, 2]),
            "table_profile": "standard",
            "table_size": "6-max",
            "preflop_scenario": pf_scen,
            "facing_raise": pf_scen == "vs_3bet",
            "hand_history": [],
            "open_raise_to": open_to,
            "story_es": _build_story_es(
                street="PREFLOP",
                position=pos,
                pot=pot,
                bet_to_call=0.0 if (pf_scen == "rfi" and pos == "BB") else bet,
                num_opponents=1,
                preflop_scenario=pf_scen,
                facing_raise=(pf_scen == "vs_3bet"),
                stack_bb=stack_bb,
                big_blind=bb,
            ),
            "available_actions": _available_actions(
                "PREFLOP",
                0.0 if (pf_scen == "rfi" and pos == "BB") else bet,
                stack_bb * bb,
            ),
        }

    # Postflop synthetic modes: flop_turn_river, facing_bet, value_or_check (or fallback from empty my_leaks)
    hero_cards = _deal_realistic_hero(rng)
    rem_deck = [c for c in _FULL_CARDS if c not in set(hero_cards)]
    rng.shuffle(rem_deck)

    street_choice = rng.choices(["FLOP", "TURN", "RIVER"], weights=[0.35, 0.35, 0.30], k=1)[0]
    board_len = {"FLOP": 3, "TURN": 4, "RIVER": 5}[street_choice]
    board_cards = rem_deck[:board_len]
    pos = rng.choice(["CO", "BTN", "SB", "BB", "MP"])
    num_opps = 1 if rng.random() < 0.80 else 2
    stack_bb = round(rng.choice([55.0, 75.0, 95.0]), 1)

    base_pot_bb = {
        "FLOP": rng.choice([5.5, 6.5, 9.0, 18.0]),
        "TURN": rng.choice([6.0, 11.0, 16.0, 22.0]),
        "RIVER": rng.choice([6.0, 12.0, 20.0, 28.0]),
    }[street_choice]

    if clean_mode == "value_or_check":
        is_facing_bet = False
    elif clean_mode == "facing_bet":
        is_facing_bet = True
    else:
        is_facing_bet = rng.random() < 0.55

    if is_facing_bet:
        frac = rng.choice([0.33, 0.50, 0.66, 0.75, 1.0])
        bet = round(base_pot_bb * frac * bb, 2)
        pot = round(base_pot_bb * bb + bet, 2)
    else:
        bet = 0.0
        pot = round(base_pot_bb * bb, 2)

    hand_history = ["pf_raise"] if base_pot_bb < 15 else ["pf_3bet"]
    cat = classify_spot_category(street_choice, bet, "auto")
    return {
        "spot_id": str(uuid.uuid4())[:12],
        "mode": clean_mode,
        "source_label": f"Simulador Offline • {TRAINER_MODES.get(clean_mode, 'Postflop')}",
        "source_hand_id": None,
        "real_hero_action": None,
        "category": cat,
        "category_label_es": CATEGORY_LABELS_ES.get(cat, cat),
        "street": street_choice,
        "position": pos,
        "position_es": POSITION_LABELS_ES.get(pos, pos),
        "hero_cards": hero_cards,
        "board_cards": board_cards,
        "pot": pot,
        "bet_to_call": bet,
        "big_blind": bb,
        "stack_bb": stack_bb,
        "num_opponents": num_opps,
        "table_profile": "standard",
        "table_size": "6-max",
        "preflop_scenario": "auto",
        "facing_raise": False,
        "hand_history": hand_history,
        "story_es": _build_story_es(
            street=street_choice,
            position=pos,
            pot=pot,
            bet_to_call=bet,
            num_opponents=num_opps,
            preflop_scenario="auto",
            facing_raise=False,
            stack_bb=stack_bb,
            big_blind=bb,
        ),
        "available_actions": _available_actions(street_choice, bet, stack_bb * bb),
    }


def _plain_action_es(action: str, street: str, bet_to_call: float, suggested_size: float | None) -> str:
    if action == "FOLD":
        return "RETÍRATE (Fold)"
    if action == "CHECK":
        return "PASA GRATIS (Check)"
    if action == "CALL":
        return f"PAGA ({_fmt_usd(bet_to_call)})" if bet_to_call > 0 else "PAGA (Call)"
    if action == "RAISE":
        if street != "PREFLOP" and bet_to_call <= 0:
            return f"APUESTA {_fmt_usd(suggested_size)}" if suggested_size else "APUESTA (Bet)"
        return f"SUBE a {_fmt_usd(suggested_size)}" if suggested_size else "SUBE (Raise)"
    return action


def grade_trainer_decision(
    *,
    spot: dict[str, Any],
    user_action: str,
    bayesian_pool: dict[str, Any] | None = None,
    advisor: PokerAdvisor | None = None,
    iterations: int = 1200,
) -> dict[str, Any]:
    """Grade Hero's chosen action on a training spot and return a plain-Spanish lesson."""
    adv = advisor or _DEFAULT_ADVISOR
    clean_user = user_action.strip().upper()
    if clean_user == "BET":
        clean_user = "RAISE"

    rec = adv.advise(
        hero_cards=spot["hero_cards"],
        board_cards=spot.get("board_cards", []),
        position=spot.get("position", "BTN"),
        pot=float(spot.get("pot", 1.5)),
        bet_to_call=float(spot.get("bet_to_call", 0.0)),
        table_profile=str(spot.get("table_profile", "standard")),
        table_size=str(spot.get("table_size", "6-max")),
        num_opponents=int(spot.get("num_opponents", 1)),
        big_blind=float(spot.get("big_blind", 1.0)),
        preflop_scenario=str(spot.get("preflop_scenario", "auto")),
        facing_raise=bool(spot.get("facing_raise", False)),
        hand_history=spot.get("hand_history") or None,
        bayesian_pool=bayesian_pool,
        stack_bb=float(spot.get("stack_bb", 100.0)),
        open_raise_to=spot.get("open_raise_to"),
        iterations=iterations,
        seed=42,
    )

    bet = float(spot.get("bet_to_call", 0.0))
    is_correct = clean_user == rec.action
    best_es = _plain_action_es(rec.action, rec.street, bet, rec.suggested_size)
    user_es = _plain_action_es(clean_user, rec.street, bet, None)
    eq_pct = round(rec.equity * 100)
    po_pct = round(rec.pot_odds * 100)

    if is_correct:
        headline = f"✅ ¡Bien jugado! {best_es}"
    else:
        headline = f"❌ Elegiste {user_es} — lo correcto era {best_es}"

    # Plain, jargon-free explanation sentence
    if rec.street == "PREFLOP":
        if rec.action == "FOLD":
            lesson_es = f"Tu mano ({rec.canonical_hand_es}) no compensa desde {rec.position}: retirarte ahorra fichas."
        elif rec.action == "CHECK":
            lesson_es = "Nadie subió antes que tú: pasar gratis te deja ver el Flop sin arriesgar nada."
        elif rec.action == "CALL":
            lesson_es = f"{rec.canonical_hand_es} tiene buena jugabilidad aquí ({eq_pct}% de ganar): paga para ver el Flop."
        else:
            lesson_es = f"{rec.canonical_hand_es} es mano fuerte desde {rec.position} ({eq_pct}%): sube para mandar y cobrar."
    else:
        if rec.action == "FOLD":
            lesson_es = (
                f"Con {rec.hand_category} solo tienes {eq_pct}% de ganar y el bote exige {po_pct}%: "
                "pagar pierde fichas a largo plazo."
            )
        elif rec.action == "CHECK":
            lesson_es = (
                f"Nadie apostó todavía y llevas {rec.hand_category} ({eq_pct}%): "
                "pasa gratis para ver la siguiente carta sin inflar el bote."
            )
        elif rec.action == "CALL":
            lesson_es = (
                f"Llevas {rec.hand_category}: tu {eq_pct}% de ganar supera el {po_pct}% mínimo del bote "
                "— pagar gana dinero, ¡no te tires!"
            )
        elif bet <= 0:
            lesson_es = (
                f"Nadie apostó y llevas {rec.hand_category} ({eq_pct}% de ganar): "
                f"apuesta {_fmt_usd(rec.suggested_size or 0)} ahora para cobrar valor y no regalar cartas gratis."
            )
        else:
            lesson_es = (
                f"Llevas {rec.hand_category} dominante ({eq_pct}% vs {po_pct}% mínimo): "
                f"sube a {_fmt_usd(rec.suggested_size or 0)} para sacar el máximo valor."
            )

    real_note = None
    real_act = spot.get("real_hero_action")
    if real_act and spot.get("source_hand_id"):
        real_act_es = _plain_action_es(str(real_act), rec.street, bet, None)
        if is_correct and str(real_act) != rec.action:
            real_note = f"¡Corregiste tu fuga real! En {spot['source_hand_id']} jugaste {real_act_es} y ahora acertaste."
        else:
            real_note = f"En tu partida real ({spot['source_hand_id']}) habías jugado {real_act_es}."
    elif spot.get("hidden_profile_label_es"):
        ev_warn = spot.get("ev_warning_es") or ""
        real_note = f"🕵️ Era un rival {spot['hidden_profile_label_es']}. {ev_warn}".strip()

    return {
        "is_correct": is_correct,
        "headline_es": headline,
        "user_action": clean_user,
        "user_action_es": user_es,
        "best_action": rec.action,
        "best_action_es": best_es,
        "suggested_size": rec.suggested_size,
        "suggested_size_label": rec.suggested_size_label,
        "lesson_es": lesson_es,
        "real_history_note": real_note,
        "hand_category": rec.hand_category,
        "equity": round(rec.equity, 4),
        "pot_odds": round(rec.pot_odds, 4),
        "ev_call": round(rec.ev_call, 2),
        "outs_detail": rec.outs_detail,
        "audit": rec.audit,
        "elapsed_ms": round(rec.elapsed_ms, 2),
    }
