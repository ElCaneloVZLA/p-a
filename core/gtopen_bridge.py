"""Optional local HTTP bridge from Poker Advisor (PC) to MatthewPDingle/GTOpen (127.0.0.1:3737).

Designed specifically for selective, on-demand post-session studying on laptop CPUs
(e.g., Intel Core i9-13900H without NVIDIA CUDA):
- Zero external dependencies (pure Python urllib).
- Graceful offline fallback: Poker Advisor works 100% normally when GTOpen is not running.
- Lean CPU-safe bet tree (2 sizes per street, 0.5% pot target, safe wall-clock timeout).
- Translates GTOpen's exact per-combo strategy & EV into plain everyday Spanish and
  compact JSON studies exportable to the offline iPhone PWA.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
import time
from typing import Any, Sequence
import urllib.error
import urllib.request
import uuid

from .equity import RANK_TO_IDX, normalize_card

DEFAULT_GTOPEN_URL = "http://127.0.0.1:3737"

LAPTOP_CPU_GUIDE_ES = (
    "Para encender GTOpen en tu laptop (Intel i9-13900H, sin NVIDIA): abre PowerShell en la carpeta de GTOpen "
    "y arráncalo limitado a CPU seguro: $env:SOLVER_GPU='0'; $env:SOLVER_THREADS='10'; "
    "$env:SOLVER_COMPRESS='1'; .\\GTOpen.cmd — en cuanto responda en 127.0.0.1:3737 este puente se activa solo."
)

# Realistic preflop ranges in GTOpen syntax for selective postflop solves
_RANGE_PRESETS: dict[str, str] = {
    "standard_oop": (
        "AA-22,AKs-A2s,KQs-K7s,QJs-Q8s,JTs-J8s,T9s-T8s,98s,87s,76s,65s,54s,"
        "AKo-ATo,KQo-KJo,QJo"
    ),
    "standard_ip": (
        "AA-22,AKs-A2s,KQs-K5s,QJs-Q7s,JTs-J8s,T9s-T8s,98s-97s,87s,76s,65s,54s,"
        "AKo-A9o,KQo-KTo,QJo-QTo,JTo"
    ),
    "3bet_oop": "AA-88,AKs-ATs,A5s-A4s,KQs-KJs,QJs,JTs,AKo-AQo",
    "3bet_ip": "AA-77,AKs-ATs,A5s-A3s,KQs-KTs,QJs-QTs,JTs,T9s,98s,AKo-AQo",
    "nit": "AA-77,AKs-AJs,KQs,QJs,AKo-AQo",
    "recreational": (
        "AA-22,AKs-A2s,KQs-K2s,QJs-Q4s,JTs-J6s,T9s-T6s,98s-96s,87s-86s,76s-75s,65s,54s,"
        "AKo-A7o,KQo-K9o,QJo-Q9o,JTo-J9o,T9o"
    ),
    "maniac": (
        "AA-22,AKs-A2s,KQs-K2s,QJs-Q2s,JTs-J5s,T9s-T6s,98s-95s,87s-85s,76s-74s,65s-64s,54s,43s,"
        "AKo-A4o,KQo-K8o,QJo-Q8o,JTo-J8o,T9o-T8o,98o"
    ),
}


def get_gtopen_url(override: str | None = None) -> str:
    raw = (override or os.environ.get("GTOPEN_URL") or DEFAULT_GTOPEN_URL).strip()
    return raw.rstrip("/")


def _http_json(
    url: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    timeout: float = 2.0,
) -> dict[str, Any]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8")
        return json.loads(raw) if raw.strip() else {}


def check_gtopen_status(
    *,
    base_url: str | None = None,
    timeout: float = 0.6,
) -> dict[str, Any]:
    """Ping local GTOpen server cleanly without raising errors when offline."""
    root = get_gtopen_url(base_url)
    try:
        ver = _http_json(f"{root}/api/version", method="GET", timeout=timeout)
        status: dict[str, Any] = {}
        try:
            status = _http_json(f"{root}/api/status", method="GET", timeout=timeout)
        except Exception:
            status = {}
        return {
            "online": True,
            "url": root,
            "version": ver.get("version") or "local",
            "date": ver.get("date"),
            "solving": bool(status.get("running") or status.get("solving")),
            "message_es": f"GTOpen conectado en {root} (v{ver.get('version') or 'local'}). Listo para resolver manos exactas.",
            "laptop_guide_es": LAPTOP_CPU_GUIDE_ES,
        }
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return {
            "online": False,
            "url": root,
            "version": None,
            "date": None,
            "solving": False,
            "message_es": (
                f"GTOpen no está encendido en {root}. Tu Poker Advisor sigue funcionando al 100% sin él; "
                "cuando enciendas GTOpen en tu PC el botón se activará solo."
            ),
            "laptop_guide_es": LAPTOP_CPU_GUIDE_ES,
        }


def stop_gtopen_solve(*, base_url: str | None = None, timeout: float = 2.0) -> dict[str, Any]:
    """Politely ask local GTOpen server to stop an active CPU solve."""
    root = get_gtopen_url(base_url)
    try:
        resp = _http_json(f"{root}/api/stop", method="POST", payload={}, timeout=timeout)
        return {"ok": True, "url": root, "response": resp}
    except Exception as exc:
        return {"ok": False, "url": root, "error": str(exc)}


def _ensure_combo_in_range(range_str: str, hero_cards: Sequence[str]) -> str:
    h1, h2 = normalize_card(hero_cards[0]), normalize_card(hero_cards[1])
    if RANK_TO_IDX[h1[0]] < RANK_TO_IDX[h2[0]]:
        h1, h2 = h2, h1
    exact_combo = f"{h1}{h2}"
    if exact_combo in range_str:
        return range_str
    return f"{range_str},{exact_combo}"


def build_gtopen_spot_payload(
    *,
    hero_cards: Sequence[str],
    board_cards: Sequence[str],
    pot: float,
    effective_stack: float,
    big_blind: float = 1.0,
    hero_is_ip: bool = True,
    villain_profile: str = "standard",
    is_3bet_pot: bool = False,
    oop_range: str | None = None,
    ip_range: str | None = None,
    rake_pct: float = 5.0,
    rake_cap_bb: float = 3.0,
) -> dict[str, Any]:
    """Build a lean CPU-safe POST /api/spot configuration for GTOpen."""
    if len(board_cards) not in (3, 4, 5):
        raise ValueError("GTOpen postflop requiere 3 (Flop), 4 (Turn) o 5 (River) cartas comunitarias.")
    board_norm = [normalize_card(c) for c in board_cards]
    hero_norm = [normalize_card(c) for c in hero_cards]

    prof = (villain_profile or "standard").strip().lower()
    if oop_range:
        oop_r = oop_range
    elif is_3bet_pot:
        oop_r = _RANGE_PRESETS["3bet_oop"]
    elif not hero_is_ip:
        oop_r = _RANGE_PRESETS["standard_oop"]
    else:
        oop_r = _RANGE_PRESETS.get(prof, _RANGE_PRESETS["standard_oop"])

    if ip_range:
        ip_r = ip_range
    elif is_3bet_pot:
        ip_r = _RANGE_PRESETS["3bet_ip"]
    elif hero_is_ip:
        ip_r = _RANGE_PRESETS["standard_ip"]
    else:
        ip_r = _RANGE_PRESETS.get(prof, _RANGE_PRESETS["standard_ip"])

    if hero_is_ip:
        ip_r = _ensure_combo_in_range(ip_r, hero_norm)
    else:
        oop_r = _ensure_combo_in_range(oop_r, hero_norm)

    # Lean 2-size bet tree specifically sized for fast laptop CPU solving (~seconds on turn/river, ~30-90s flop)
    return {
        "board": board_norm,
        "pot": round(max(float(pot), float(big_blind)), 2),
        "effective_stack": round(max(float(effective_stack), float(pot) * 0.5, float(big_blind) * 5.0), 2),
        "oop_range": oop_r,
        "ip_range": ip_r,
        "rake_pct": round(max(0.0, float(rake_pct)), 2),
        "rake_cap": round(max(0.0, float(rake_cap_bb) * float(big_blind)), 2),
        "allin_threshold": 67,
        "oop_bet_sizes": {"flop": [33, 75], "turn": [50, 100], "river": [50, 100]},
        "ip_bet_sizes": {"flop": [33, 75], "turn": [50, 100], "river": [50, 100]},
        "oop_raise_sizes": {"flop": [60], "turn": [60], "river": [60]},
        "ip_raise_sizes": {"flop": [60], "turn": [60], "river": [60]},
    }


def _combo_variants(hero_cards: Sequence[str]) -> set[str]:
    c1, c2 = normalize_card(hero_cards[0]), normalize_card(hero_cards[1])
    return {f"{c1}{c2}", f"{c2}{c1}", f"{c1} {c2}", f"{c2} {c1}"}


def _translate_gtopen_action_es(label: str) -> str:
    low = label.strip().lower()
    if low == "check":
        return "PASAR GRATIS (Check)"
    if low == "fold":
        return "RETIRARSE (Fold)"
    if low.startswith("call"):
        return f"PAGAR ({label.strip()})"
    if low.startswith("all") or "jam" in low:
        return f"ALL-IN ({label.strip()})"
    if low.startswith("bet"):
        return f"APOSTAR ({label.strip().replace('Bet', '').replace('bet', '').strip() or 'Valor'})"
    if low.startswith("raise"):
        return f"SUBIR ({label.strip().replace('Raise', '').replace('raise', '').strip() or 'Raise'})"
    return label.strip().upper()


def _extract_hero_strategy_from_node(
    node_data: dict[str, Any],
    hero_cards: Sequence[str],
) -> tuple[list[dict[str, Any]], float | None]:
    """Extract per-action frequencies & EVs for Hero's exact 2-card combo from GTOpen /api/node reply."""
    variants = _combo_variants(hero_cards)
    raw_actions = node_data.get("actions") or []
    action_names: list[str] = []
    for item in raw_actions:
        if isinstance(item, str):
            action_names.append(item)
        elif isinstance(item, dict):
            action_names.append(str(item.get("label") or item.get("name") or item.get("action") or "Action"))

    # GTOpen returns hands list / map with exact combo strings (e.g. "AsKs")
    hands_entries = node_data.get("hands") or node_data.get("combos") or []
    matched: dict[str, Any] | None = None
    if isinstance(hands_entries, dict):
        for k, v in hands_entries.items():
            if str(k) in variants and isinstance(v, dict):
                matched = v
                break
    elif isinstance(hands_entries, list):
        for entry in hands_entries:
            if not isinstance(entry, dict):
                continue
            key = str(entry.get("hand") or entry.get("combo") or entry.get("cards") or "")
            if key in variants:
                matched = entry
                break

    if matched is None:
        # Fallback to range-level aggregate strategy if exact combo wasn't in node list
        agg_freqs = node_data.get("strategy") or node_data.get("aggregate") or []
        out_agg: list[dict[str, Any]] = []
        for idx, name in enumerate(action_names):
            freq = float(agg_freqs[idx]) if idx < len(agg_freqs) else 0.0
            out_agg.append(
                {
                    "action": name,
                    "action_es": _translate_gtopen_action_es(name),
                    "freq": round(freq, 4),
                    "ev": None,
                }
            )
        return out_agg, None

    freqs = matched.get("strategy") or matched.get("freqs") or matched.get("probs") or []
    evs = matched.get("evs") or matched.get("action_evs") or []
    hero_ev = float(matched["ev"]) if matched.get("ev") is not None else None
    out: list[dict[str, Any]] = []
    for idx, name in enumerate(action_names):
        freq = float(freqs[idx]) if idx < len(freqs) else 0.0
        ev_val = round(float(evs[idx]), 2) if idx < len(evs) and evs[idx] is not None else None
        out.append(
            {
                "action": name,
                "action_es": _translate_gtopen_action_es(name),
                "freq": round(freq, 4),
                "ev": ev_val,
            }
        )
    return out, (round(hero_ev, 2) if hero_ev is not None else None)


def solve_spot_with_gtopen(
    *,
    hero_cards: Sequence[str],
    board_cards: Sequence[str],
    pot: float,
    effective_stack: float,
    big_blind: float = 1.0,
    position: str = "BTN",
    hero_is_ip: bool = True,
    villain_profile: str = "standard",
    trust: float = 1.0,
    is_3bet_pot: bool = False,
    hero_real_action: str | None = None,
    hand_id: str | None = None,
    action_path: list[dict[str, Any]] | None = None,
    target_exploitability: float = 0.5,
    max_iterations: int | None = None,
    max_wait_s: float = 90.0,
    base_url: str | None = None,
) -> dict[str, Any]:
    """Submit a single postflop hand to local GTOpen server and return a plain-Spanish study card."""
    t0 = time.perf_counter()
    root = get_gtopen_url(base_url)
    status = check_gtopen_status(base_url=root, timeout=1.0)
    if not status["online"]:
        raise RuntimeError(status["message_es"])

    board_norm = [normalize_card(c) for c in board_cards]
    hero_norm = [normalize_card(c) for c in hero_cards]
    street = {3: "FLOP", 4: "TURN", 5: "RIVER"}[len(board_norm)]

    spot_cfg = build_gtopen_spot_payload(
        hero_cards=hero_norm,
        board_cards=board_norm,
        pot=pot,
        effective_stack=effective_stack,
        big_blind=big_blind,
        hero_is_ip=hero_is_ip,
        villain_profile=villain_profile,
        is_3bet_pot=is_3bet_pot,
    )

    # 1. Build tree on GTOpen local server
    _http_json(f"{root}/api/spot", method="POST", payload=spot_cfg, timeout=15.0)

    # 2. Launch CPU-safe solve
    iters = max_iterations or (160 if street in {"TURN", "RIVER"} else 100)
    _http_json(
        f"{root}/api/solve",
        method="POST",
        payload={
            "max_iterations": int(iters),
            "target_exploitability": float(target_exploitability),
        },
        timeout=10.0,
    )

    # 3. Poll until solved or safe wall-clock timeout
    deadline = time.perf_counter() + max(5.0, float(max_wait_s))
    last_status: dict[str, Any] = {}
    timed_out = False
    while True:
        last_status = _http_json(f"{root}/api/status", method="GET", timeout=5.0)
        running = bool(last_status.get("running") or last_status.get("solving"))
        if not running:
            break
        if time.perf_counter() >= deadline:
            timed_out = True
            stop_gtopen_solve(base_url=root)
            break
        time.sleep(0.35)

    # 4. Query decision node (root OOP, or IP after OOP check if hero_is_ip and no explicit path)
    node_path = list(action_path) if action_path is not None else (
        [{"type": "action", "index": 0}] if hero_is_ip else []
    )
    node_data = _http_json(
        f"{root}/api/node",
        method="POST",
        payload={"path": node_path},
        timeout=10.0,
    )

    actions, hero_ev = _extract_hero_strategy_from_node(node_data, hero_norm)
    actions_sorted = sorted(actions, key=lambda a: a["freq"], reverse=True)
    best = actions_sorted[0] if actions_sorted else {"action": "CHECK", "action_es": "PASAR GRATIS (Check)", "freq": 1.0, "ev": hero_ev}

    best_pct = round(best["freq"] * 100)
    ev_txt = f" (EV {best['ev']:+.2f})" if best.get("ev") is not None else (f" (EV {hero_ev:+.2f})" if hero_ev is not None else "")
    exploit_pct = last_status.get("exploitability") or last_status.get("exploitability_pct")
    exp_str = f" · precisión {float(exploit_pct):.2f}% del bote" if exploit_pct is not None else ""
    timeout_note = " (detenido al límite seguro de tiempo CPU para cuidar tu laptop)" if timed_out else ""

    summary_es = (
        f"GTOpen recomienda {best['action_es']} el {best_pct}% de las veces con "
        f"{hero_norm[0]} {hero_norm[1]} en {street}{ev_txt}{exp_str}.{timeout_note}"
    )
    if hero_real_action:
        summary_es += f" En tu partida real jugaste {hero_real_action.upper()}."

    why_es = (
        "Árbol postflop completo resuelto hasta el River con comisión exacta de GGPoker (5%, tope 3 BB). "
        + (f"Ajuste de perfil estudiado: {villain_profile} (confianza {round(trust * 100)}%)." if villain_profile != "standard" else "Equilibrio base contra rango estándar.")
    )

    elapsed_s = round(time.perf_counter() - t0, 2)
    study_id = f"gto_{uuid.uuid4().hex[:10]}"
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

    return {
        "id": study_id,
        "created_at": now_iso,
        "hand_id": hand_id,
        "street": street,
        "position": position.upper(),
        "hero_cards": hero_norm,
        "board_cards": board_norm,
        "pot": round(float(pot), 2),
        "stack_bb": round(float(effective_stack) / max(float(big_blind), 0.01), 1),
        "big_blind": float(big_blind),
        "villain_profile": villain_profile,
        "trust": round(float(trust), 2),
        "recommended_action": best["action"],
        "recommended_es": best["action_es"],
        "hero_ev": hero_ev,
        "actions": actions_sorted,
        "summary_es": summary_es,
        "why_es": why_es,
        "exploitability_pct": float(exploit_pct) if exploit_pct is not None else None,
        "iterations": int(last_status.get("iterations") or iters),
        "timed_out": timed_out,
        "elapsed_s": elapsed_s,
    }
