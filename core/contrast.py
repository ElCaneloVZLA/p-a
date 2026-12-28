"""Contrast engine matching manually recorded study spots against real GGPoker .txt histories."""

from __future__ import annotations

from typing import Any, Sequence

from .equity import normalize_card

_ACTION_ES = {
    "FOLD": "Retirarse (Fold)",
    "CHECK": "Pasar gratis (Check)",
    "CALL": "Igualar (Call)",
    "RAISE": "Subir / Apostar",
}


def _norm_cards(cards: Sequence[str] | None) -> list[str]:
    out: list[str] = []
    for raw in cards or []:
        try:
            out.append(normalize_card(str(raw)))
        except ValueError:
            continue
    return out


def _cards_key(cards: Sequence[str]) -> tuple[str, ...]:
    return tuple(sorted(cards))


def _street_from_board(board: Sequence[str], fallback: str = "PREFLOP") -> str:
    n = len(board)
    if n == 0:
        return "PREFLOP"
    if n == 3:
        return "FLOP"
    if n == 4:
        return "TURN"
    if n == 5:
        return "RIVER"
    return (fallback or "PREFLOP").upper()


def _fmt_action_es(action: str | None) -> str:
    if not action:
        return "—"
    return _ACTION_ES.get(action.upper(), action.upper())


def _match_score(rec: dict[str, Any], dec: dict[str, Any]) -> tuple[int, float]:
    """Higher tuple is a better tie-break match when multiple decisions share cards."""
    score = 0
    if str(rec.get("position", "")).upper() == str(dec.get("position", "")).upper():
        score += 30
    rec_bb = float(rec.get("big_blind") or 1.0)
    dec_bb = float(dec.get("big_blind") or 1.0)
    if rec_bb > 0 and dec_bb > 0 and abs(rec_bb - dec_bb) / max(rec_bb, dec_bb) <= 0.15:
        score += 20

    rec_pot = float(rec.get("pot") or 0.0)
    dec_pot = float(dec.get("pot") or 0.0)
    pot_diff = abs(rec_pot - dec_pot)
    rec_bet = float(rec.get("bet_to_call") or 0.0)
    dec_bet = float(dec.get("bet_to_call") or 0.0)
    bet_diff = abs(rec_bet - dec_bet)
    closeness = -(pot_diff + bet_diff * 1.5)
    return score, closeness


def contrast_recorded_spots(
    recorded_spots: Sequence[dict[str, Any]],
    txt_decisions: Sequence[dict[str, Any]],
) -> dict[str, Any]:
    """
    Cross-check recorded calculator spots against parsed .txt decisions.

    Matching hierarchy:
      1. Exact match: same sorted hero_cards + same street + same sorted board_cards.
      2. Hand-level match: same sorted hero_cards + one board is a subset of the other.
      3. Unmatched: recorded spot not found in the loaded .txt decisions.
    """
    normalized_decs: list[dict[str, Any]] = []
    exact_index: dict[tuple[tuple[str, ...], str, tuple[str, ...]], list[int]] = {}
    hero_index: dict[tuple[str, ...], list[int]] = {}

    for idx, d in enumerate(txt_decisions):
        h_cards = _norm_cards(d.get("hero_cards"))
        b_cards = _norm_cards(d.get("board_cards"))
        if len(h_cards) != 2:
            continue
        st = str(d.get("street") or _street_from_board(b_cards)).upper()
        entry = {
            **d,
            "_hero_norm": h_cards,
            "_board_norm": b_cards,
            "_hero_key": _cards_key(h_cards),
            "_board_key": _cards_key(b_cards),
            "_street_norm": st,
        }
        pos_idx = len(normalized_decs)
        normalized_decs.append(entry)
        exact_index.setdefault((entry["_hero_key"], st, entry["_board_key"]), []).append(pos_idx)
        hero_index.setdefault(entry["_hero_key"], []).append(pos_idx)

    used_exact: set[int] = set()
    items: list[dict[str, Any]] = []

    matched_exact = 0
    matched_hand_only = 0
    unmatched = 0
    followed_count = 0
    deviated_count = 0
    input_mismatch_count = 0
    opponents_mismatch_count = 0
    verdict_changed_count = 0
    recorded_mobile_count = 0
    recorded_pc_count = 0

    for spot in recorded_spots:
        src_val = str(spot.get("source") or "pc").lower()
        if src_val == "mobile":
            recorded_mobile_count += 1
        else:
            recorded_pc_count += 1
        rec_hero = _norm_cards(spot.get("hero_cards"))
        rec_board = _norm_cards(spot.get("board_cards"))
        rec_street = str(spot.get("street") or _street_from_board(rec_board)).upper()
        rec_hkey = _cards_key(rec_hero)
        rec_bkey = _cards_key(rec_board)
        rec_action = str(spot.get("recommended_action") or "").upper()
        rec_pos = str(spot.get("position") or "").upper()
        rec_pot = float(spot.get("pot") or 0.0)
        rec_bet = float(spot.get("bet_to_call") or 0.0)
        rec_bb = float(spot.get("big_blind") or 1.0)
        rec_opps = int(spot.get("num_opponents") or 1)

        match_type = "unmatched"
        matched_dec: dict[str, Any] | None = None

        # 1) Exact street + board + hero cards match
        exact_candidates = exact_index.get((rec_hkey, rec_street, rec_bkey), [])
        if exact_candidates:
            unused = [i for i in exact_candidates if i not in used_exact]
            pool = unused if unused else exact_candidates
            best_i = max(pool, key=lambda i: _match_score(spot, normalized_decs[i]))
            used_exact.add(best_i)
            matched_dec = normalized_decs[best_i]
            match_type = "exact"
            matched_exact += 1
        else:
            # 2) Same hero cards + compatible board on another street
            same_hero = hero_index.get(rec_hkey, [])
            rec_bset = set(rec_board)
            compat = [
                i
                for i in same_hero
                if rec_bset.issubset(set(normalized_decs[i]["_board_norm"]))
                or set(normalized_decs[i]["_board_norm"]).issubset(rec_bset)
            ]
            if compat:
                best_i = max(compat, key=lambda i: _match_score(spot, normalized_decs[i]))
                matched_dec = normalized_decs[best_i]
                match_type = "same_hand"
                matched_hand_only += 1
            else:
                unmatched += 1

        if matched_dec is None:
            items.append(
                {
                    "spot_id": spot.get("id", ""),
                    "recorded_at": spot.get("recorded_at", ""),
                    "source": spot.get("source", "pc"),
                    "note": spot.get("note", ""),
                    "match_type": "unmatched",
                    "adherence": "unmatched",
                    "priority": 1,
                    "recorded": {
                        "street": rec_street,
                        "position": rec_pos,
                        "hero_cards": rec_hero,
                        "board_cards": rec_board,
                        "pot": round(rec_pot, 2),
                        "bet_to_call": round(rec_bet, 2),
                        "big_blind": rec_bb,
                        "num_opponents": rec_opps,
                        "recommended_action": rec_action,
                        "recommended_size": spot.get("recommended_size"),
                        "equity": round(float(spot.get("equity") or 0.0), 4),
                        "user_action": spot.get("user_action"),
                        "hand_category": spot.get("hand_category", ""),
                    },
                    "txt": None,
                    "input_diffs": [],
                    "verdict_changed": False,
                    "summary_es": "Esta jugada solo está en tu grabación (aún no aparece en los .txt cargados o fue de otra mesa).",
                }
            )
            continue

        txt_hero_act = str(matched_dec.get("hero_action") or "").upper()
        txt_rec_act = str(matched_dec.get("recommended_action") or "").upper()
        txt_pos = str(matched_dec.get("position") or "").upper()
        txt_pot = float(matched_dec.get("pot") or 0.0)
        txt_bet = float(matched_dec.get("bet_to_call") or 0.0)
        txt_bb = float(matched_dec.get("big_blind") or 1.0)
        txt_opps = int(matched_dec.get("num_opponents") or 1)
        tol_bb = max(txt_bb, rec_bb, 0.02)

        input_diffs: list[str] = []
        opps_mismatch = False
        if match_type == "exact":
            if rec_pos and txt_pos and rec_pos != txt_pos:
                input_diffs.append(f"Posición distinta: grabaste {rec_pos}, pero en el .txt eras {txt_pos}.")
            if rec_street != "PREFLOP" and rec_opps != txt_opps:
                opps_mismatch = True
                input_diffs.append(
                    f"Rivales distintos en el bote: pusiste {rec_opps}, pero en el .txt había {txt_opps}."
                )
            if abs(rec_pot - txt_pot) > max(0.75 * tol_bb, 0.30 * max(txt_pot, 0.01)):
                input_diffs.append(
                    f"Bote distinto: cargaste ${rec_pot:.2f}, pero el bote real en el .txt era ${txt_pot:.2f}."
                )
            # Suppress false noise when unopened preflop ('Nadie subió') records $0 vs 1 BB posted in .txt
            is_pf_unopened_artifact = (
                rec_street == "PREFLOP"
                and rec_bet <= 1e-6
                and abs(txt_bet - txt_bb) <= max(0.01, 0.15 * txt_bb)
                and txt_pot <= (2.5 * txt_bb + 0.02)
            )
            if not is_pf_unopened_artifact and abs(rec_bet - txt_bet) > max(0.50 * tol_bb, 0.30 * max(txt_bet, 0.01)):
                input_diffs.append(
                    f"Apuesta distinta: pusiste ${rec_bet:.2f}, pero en el .txt te apostaron ${txt_bet:.2f}."
                )
        else:
            input_diffs.append(
                f"Misma mano en otra calle: grabaste {rec_street} y en el .txt tu decisión registrada fue en {matched_dec['_street_norm']}."
            )

        verdict_changed = bool(match_type == "exact" and rec_action and txt_rec_act and rec_action != txt_rec_act)
        if input_diffs and match_type == "exact":
            input_mismatch_count += 1
        if opps_mismatch:
            opponents_mismatch_count += 1
        if verdict_changed:
            verdict_changed_count += 1

        if match_type == "exact":
            if txt_hero_act == rec_action:
                adherence = "followed"
                followed_count += 1
            else:
                adherence = "deviated"
                deviated_count += 1
        else:
            adherence = "different_street"

        # Plain-Spanish human summary of the contrast
        if verdict_changed:
            summary_es = (
                f"Al cargar un dato distinto al .txt cambió la recomendación: con tus datos salía "
                f"{_fmt_action_es(rec_action)}, pero con los datos exactos del .txt era {_fmt_action_es(txt_rec_act)} "
                f"(en la mesa hiciste {_fmt_action_es(txt_hero_act)})."
            )
            priority = 5
        elif adherence == "deviated":
            summary_es = (
                f"Te saliste del plan: la app recomendó {_fmt_action_es(rec_action)}, "
                f"pero en el .txt terminaste haciendo {_fmt_action_es(txt_hero_act)}."
            )
            priority = 4
        elif adherence == "followed":
            if input_diffs:
                summary_es = (
                    f"Seguiste la acción ({_fmt_action_es(txt_hero_act)}), aunque algún dato cargado "
                    f"(bote/apuesta/posición) varió frente al .txt."
                )
                priority = 3
            else:
                summary_es = (
                    f"Ejecución limpia: cargaste bien el spot y en el .txt seguiste exactamente "
                    f"el plan ({_fmt_action_es(txt_hero_act)})."
                )
                priority = 2
        else:
            summary_es = (
                f"Encontramos esta misma mano en el .txt (Mano #{matched_dec.get('hand_id', '')}), "
                f"pero en calle {matched_dec['_street_norm']} donde hiciste {_fmt_action_es(txt_hero_act)}."
            )
            priority = 2

        items.append(
            {
                "spot_id": spot.get("id", ""),
                "recorded_at": spot.get("recorded_at", ""),
                "source": spot.get("source", "pc"),
                "note": spot.get("note", ""),
                "match_type": match_type,
                "adherence": adherence,
                "priority": priority,
                "recorded": {
                    "street": rec_street,
                    "position": rec_pos,
                    "hero_cards": rec_hero,
                    "board_cards": rec_board,
                    "pot": round(rec_pot, 2),
                    "bet_to_call": round(rec_bet, 2),
                    "big_blind": rec_bb,
                    "num_opponents": rec_opps,
                    "recommended_action": rec_action,
                    "recommended_size": spot.get("recommended_size"),
                    "equity": round(float(spot.get("equity") or 0.0), 4),
                    "user_action": spot.get("user_action"),
                    "hand_category": spot.get("hand_category", ""),
                },
                "txt": {
                    "hand_id": matched_dec.get("hand_id", ""),
                    "timestamp": matched_dec.get("timestamp", ""),
                    "street": matched_dec["_street_norm"],
                    "position": txt_pos,
                    "hero_cards": matched_dec["_hero_norm"],
                    "board_cards": matched_dec["_board_norm"],
                    "pot": round(txt_pot, 2),
                    "bet_to_call": round(txt_bet, 2),
                    "big_blind": txt_bb,
                    "num_opponents": txt_opps,
                    "hero_action": txt_hero_act,
                    "hero_amount": matched_dec.get("hero_amount"),
                    "recommended_action": txt_rec_act,
                    "recommended_size": matched_dec.get("recommended_size"),
                    "status": matched_dec.get("status", "ok"),
                    "note": matched_dec.get("note", ""),
                },
                "input_diffs": input_diffs,
                "verdict_changed": verdict_changed,
                "summary_es": summary_es,
            }
        )

    # Sort descending by priority and descending by recorded_at
    items.sort(key=lambda x: (int(x["priority"]), str(x["recorded_at"])), reverse=True)

    exact_total = followed_count + deviated_count
    adherence_pct = round((followed_count / exact_total) * 100.0, 1) if exact_total else 0.0

    insights_es: list[str] = []
    if not recorded_spots:
        insights_es.append(
            "Todavía no tienes jugadas grabadas. Activa 'Grabar sesión' en la Calculadora (PC o celular) para contrastarlas aquí contra tus .txt."
        )
    elif matched_exact == 0 and matched_hand_only == 0:
        insights_es.append(
            "Ninguna jugada grabada coincidió con los .txt actuales. Sube el .txt de esa sesión para ver el cruce lado a lado."
        )
    else:
        if exact_total > 0:
            insights_es.append(
                f"En {followed_count} de {exact_total} jugadas exactas ({adherence_pct}%) hiciste en la mesa lo mismo que recomendó tu grabación."
            )
        if deviated_count > 0:
            insights_es.append(
                f"En {deviated_count} jugada(s) te saliste del plan recomendado: revísalas primero arriba para ver si fue duda, miedo o lectura."
            )
        if opponents_mismatch_count > 0:
            insights_es.append(
                f"Alerta de rivales: en {opponents_mismatch_count} jugada(s) postflop pusiste más rivales en el bote de los que había en el .txt (eso baja falsamente tu probabilidad y te hace jugar demasiado pasivo)."
            )
        if verdict_changed_count > 0:
            insights_es.append(
                f"Ojo con la captura: en {verdict_changed_count} jugada(s), la diferencia de rivales/bote/apuesta/posición que cargaste cambió el veredicto respecto al .txt real."
            )
        elif input_mismatch_count > 0:
            insights_es.append(
                f"En {input_mismatch_count} jugada(s) hubo una diferencia menor de bote/apuesta/posición al capturar, pero la acción recomendada no cambió."
            )

    return {
        "summary": {
            "total_recorded": len(recorded_spots),
            "recorded_mobile_count": recorded_mobile_count,
            "recorded_pc_count": recorded_pc_count,
            "total_txt_decisions": len(normalized_decs),
            "matched_exact": matched_exact,
            "matched_hand_only": matched_hand_only,
            "unmatched": unmatched,
            "followed_count": followed_count,
            "deviated_count": deviated_count,
            "adherence_pct": adherence_pct,
            "input_mismatch_count": input_mismatch_count,
            "opponents_mismatch_count": opponents_mismatch_count,
            "verdict_changed_count": verdict_changed_count,
            "insights_es": insights_es,
        },
        "items": items,
    }
