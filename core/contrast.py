"""Contrast and plain-Spanish Dollar & Opportunity Evaluation engine (PC & Mobile parity)."""

from __future__ import annotations

import re
from typing import Any, Sequence

from .equity import normalize_card

_ACTION_ES = {
    "FOLD": "Retirarse (Fold)",
    "CHECK": "Pasar gratis (Check)",
    "CALL": "Igualar (Call)",
    "RAISE": "Subir / Apostar",
}

_ACTION_SHORT_ES = {
    "FOLD": "te retiraste",
    "CHECK": "pasaste gratis",
    "CALL": "pagaste",
    "RAISE": "subiste / apostaste",
}

_STREET_ORDER = {"PREFLOP": 0, "FLOP": 1, "TURN": 2, "RIVER": 3}
_STREET_SUFFIX_RE = re.compile(r"^(?P<uid>.+)_(?:PREFLOP|FLOP|TURN|RIVER)$", re.IGNORECASE)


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


def derive_hand_uid(spot: dict[str, Any]) -> str:
    """Extract stable hand_uid grouping Preflop/Flop/Turn/River of a single calculator hand."""
    explicit = str(spot.get("hand_uid") or "").strip()
    if explicit:
        return explicit
    sid = str(spot.get("id") or spot.get("spot_id") or "").strip()
    m = _STREET_SUFFIX_RE.match(sid)
    if m:
        return m.group("uid")
    return sid


def _fmt_usd(val: float, signed: bool = False) -> str:
    clean = round(float(val or 0.0), 2)
    if signed:
        if clean < -0.004:
            return f"-${abs(clean):.2f}"
        return f"+${abs(clean):.2f}"
    return f"${abs(clean):.2f}"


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


def _evaluate_single_decision_money(d: dict[str, Any]) -> dict[str, Any]:
    """
    Classify one street decision into concrete dollar impact:
      - saved_usd: opponent bet/raised and Hero folded disciplinedly
      - mistake_usd: Hero put money in poorly (bad call / bad bluff / overplay)
      - missed_usd: Hero left value on table (checked strong value, flat-called value raise, tiny sizing, or overfolded +EV)
    """
    street = str(d.get("street") or "PREFLOP").upper()
    hero_act = str(d.get("hero_action") or "").upper()
    rec_act = str(d.get("recommended_action") or "").upper()
    pot = max(0.0, float(d.get("pot") or 0.0))
    bet = max(0.0, float(d.get("bet_to_call") or 0.0))
    bb = max(0.01, float(d.get("big_blind") or 1.0))
    hero_amt = float(d["hero_amount"]) if d.get("hero_amount") is not None else None
    rec_size = float(d["recommended_size"]) if d.get("recommended_size") is not None else None
    eq = max(0.0, min(1.0, float(d.get("equity") or 0.0)))
    po = max(0.0, min(1.0, float(d.get("pot_odds") or 0.0)))
    ev_call = float(d.get("ev_call") or 0.0)
    status = str(d.get("status") or "ok").lower()
    pf_scen = str(d.get("preflop_scenario") or "auto").lower()

    saved_usd = 0.0
    mistake_usd = 0.0
    missed_usd = 0.0
    mistake_reason = ""
    missed_reason = ""
    save_reason = ""

    if not hero_act or not rec_act:
        return {
            "saved_usd": 0.0,
            "mistake_usd": 0.0,
            "missed_usd": 0.0,
            "mistake_reason": "",
            "missed_reason": "",
            "save_reason": "",
        }

    # 1. Disciplined fold against a real opponent bet/raise (excludes unopened routine preflop RFI folds)
    is_routine_unopened_pf = (
        street == "PREFLOP"
        and (pf_scen == "rfi" or (bet <= bb * 1.05 and pot <= bb * 2.6))
    )
    if hero_act == "FOLD" and rec_act == "FOLD" and bet > 1e-6 and not is_routine_unopened_pf:
        cap = max(pot, 4.0 * bb)
        saved_usd = round(min(bet, cap), 2)
        save_reason = f"en {street} evitaste pagar {_fmt_usd(bet)} con baja probabilidad ({round(eq * 100)}%)"

    # 2. Costly money-in mistakes (putting chips into the pot against the math)
    if hero_act == "CALL" and rec_act == "FOLD":
        cost = bet if bet > 0 else max(abs(min(0.0, ev_call)), bb)
        mistake_usd = round(max(0.01, cost), 2)
        if street == "PREFLOP":
            mistake_reason = f"en Preflop pagaste {_fmt_usd(cost)} con una mano dominada que convenía retirar"
        else:
            mistake_reason = (
                f"en {street} pagaste {_fmt_usd(cost)} teniendo solo {round(eq * 100)}% de chance "
                f"(necesitabas {round(po * 100)}%)"
            )
    elif hero_act == "RAISE" and rec_act == "FOLD":
        put_in = hero_amt if (hero_amt is not None and hero_amt > 0) else max(bet * 2.2, bb * 2.5)
        mistake_usd = round(max(0.01, min(put_in, max(pot * 1.5, bb * 6.0))), 2)
        mistake_reason = f"en {street} subiste {_fmt_usd(put_in)} sin respaldo ({round(eq * 100)}% de chance) cuando tocaba retirarse"
    elif hero_act == "RAISE" and rec_act in {"CHECK", "CALL"}:
        extra_risk = max(bb, (hero_amt or (bet * 2.0 + bb)) - bet)
        mistake_usd = round(max(0.01, min(extra_risk * 0.65, max(pot, bb * 4.0))), 2)
        verb_rec = "pasar gratis" if rec_act == "CHECK" else "solo igualar"
        mistake_reason = f"en {street} arriesgaste fichas de más subiendo cuando convenía {verb_rec}"

    # 3. Missed value / uncollected opportunities
    if hero_act == "CHECK" and rec_act == "RAISE":
        target = rec_size if (rec_size is not None and rec_size > 0) else max(bb, pot * 0.55)
        est = target * max(0.28, min(0.75, eq * 0.72))
        missed_usd = round(max(0.01, est), 2)
        missed_reason = f"en {street} pasaste gratis con {round(eq * 100)}% de ventaja en vez de apostar ~{_fmt_usd(target)}"
    elif hero_act == "CALL" and rec_act == "RAISE":
        target = rec_size if (rec_size is not None and rec_size > bet) else max(bet * 2.5, bet + 2.0 * bb)
        extra = max(bb * 0.5, target - bet)
        est = extra * max(0.25, min(0.70, max(0.15, eq - 0.35)))
        missed_usd = round(max(0.01, est), 2)
        missed_reason = f"en {street} solo igualaste con mano fuerte ({round(eq * 100)}%) en vez de subir a ~{_fmt_usd(target)}"
    elif hero_act == "FOLD" and rec_act in {"CALL", "RAISE"}:
        pos_ev = ev_call if ev_call > 0 else max(pot, bb * 2.0) * max(0.12, eq - po)
        missed_usd = round(max(0.01, min(pos_ev, max(pot, bb * 4.0))), 2)
        act_word = "subir" if rec_act == "RAISE" else "pagar"
        missed_reason = f"en {street} te retiraste teniendo mano rentable para {act_word} ({round(eq * 100)}% de chance)"
    elif hero_act == "RAISE" and rec_act == "RAISE" and status == "sizing" and hero_amt is not None and rec_size is not None and hero_amt < rec_size * 0.6:
        gap = max(0.0, rec_size - hero_amt)
        est = gap * max(0.25, eq * 0.55)
        if est >= 0.01:
            missed_usd = round(est, 2)
            missed_reason = f"en {street} apostaste muy pequeño ({_fmt_usd(hero_amt)} en vez de ~{_fmt_usd(rec_size)}) cobrando de menos"

    return {
        "saved_usd": saved_usd,
        "mistake_usd": mistake_usd,
        "missed_usd": missed_usd,
        "mistake_reason": mistake_reason,
        "missed_reason": missed_reason,
        "save_reason": save_reason,
    }


def _classify_hand_money_outcome(
    *,
    hand_key: str,
    spot_ids: list[str],
    txt_hand_id: str | None,
    timestamp: str,
    source: str,
    position: str,
    big_blind: float,
    hero_cards: list[str],
    board_cards: list[str],
    final_street: str,
    streets_played: list[str],
    story_steps: list[str],
    decisions: list[dict[str, Any]],
    net_usd: float | None,
    is_pending: bool,
    note: str,
    load_spot: dict[str, Any],
) -> dict[str, Any]:
    """Turn a grouped hand's street decisions + real net_usd into a 1-line human money card."""
    if is_pending:
        return {
            "hand_key": hand_key,
            "spot_ids": spot_ids,
            "txt_hand_id": None,
            "timestamp": timestamp,
            "source": source,
            "position": position,
            "big_blind": big_blind,
            "hero_cards": hero_cards,
            "board_cards": board_cards,
            "final_street": final_street,
            "streets_played": streets_played,
            "story_steps": story_steps,
            "category": "pending",
            "badge_es": "⏳ Pendiente de GGPoker",
            "tone": "pending",
            "amount_label_es": "Pendiente $",
            "impact_usd": 0.0,
            "net_usd": None,
            "saved_usd": 0.0,
            "missed_usd": 0.0,
            "mistake_usd": 0.0,
            "unlucky_usd": 0.0,
            "won_well_usd": 0.0,
            "lucky_usd": 0.0,
            "coach_line_es": "Guardada automáticamente. Pulsa «⚡ Emparejar GGPoker» para completar qué pasó y cuántos $ ganaste o perdiste.",
            "note": note,
            "load_spot": load_spot,
        }

    total_saved = 0.0
    total_missed = 0.0
    total_est_mistake = 0.0
    best_mistake_reason = ""
    best_mistake_val = 0.0
    best_missed_reason = ""
    best_missed_val = 0.0
    best_save_reason = ""
    best_save_val = 0.0

    for d in decisions:
        ev = _evaluate_single_decision_money(d)
        total_saved += ev["saved_usd"]
        total_missed += ev["missed_usd"]
        total_est_mistake += ev["mistake_usd"]
        if ev["mistake_usd"] > best_mistake_val:
            best_mistake_val = ev["mistake_usd"]
            best_mistake_reason = ev["mistake_reason"]
        if ev["missed_usd"] > best_missed_val:
            best_missed_val = ev["missed_usd"]
            best_missed_reason = ev["missed_reason"]
        if ev["saved_usd"] > best_save_val:
            best_save_val = ev["saved_usd"]
            best_save_reason = ev["save_reason"]

    total_saved = round(total_saved, 2)
    total_missed = round(total_missed, 2)
    total_est_mistake = round(total_est_mistake, 2)
    has_mistake = total_est_mistake > 0.004
    has_missed = total_missed > 0.004
    has_save = total_saved > 0.004

    won_well_usd = 0.0
    lost_mistake_usd = 0.0
    unlucky_usd = 0.0
    lucky_usd = 0.0

    if net_usd is not None:
        real_net = round(float(net_usd), 2)
        if has_mistake:
            if real_net < -0.004:
                lost_mistake_usd = round(abs(real_net), 2)
                category = "mistake_loss"
                badge_es = "🔴 Error evitable"
                tone = "bad"
                amount_label_es = f"-${lost_mistake_usd:.2f}"
                impact_usd = lost_mistake_usd
                coach_line_es = f"Perdiste -${lost_mistake_usd:.2f} evitables: {best_mistake_reason}."
            elif real_net > 0.004:
                lucky_usd = real_net
                category = "lucky_mistake"
                badge_es = "🍀 Ganada con suerte"
                tone = "warn"
                amount_label_es = f"+${real_net:.2f} (riesgosa)"
                impact_usd = total_est_mistake
                coach_line_es = f"Cobraste +${real_net:.2f}, pero ojo: {best_mistake_reason} (a la larga ese movimiento pierde dinero)."
            else:
                lost_mistake_usd = 0.0
                category = "mistake_loss"
                badge_es = "🔴 Riesgo innecesario"
                tone = "bad"
                amount_label_es = f"~-${total_est_mistake:.2f} riesgo"
                impact_usd = total_est_mistake
                coach_line_es = f"Saliste tablas ($0.00), pero {best_mistake_reason}."
        else:
            if real_net > 0.004:
                won_well_usd = real_net
                if has_missed and total_missed >= max(0.02, real_net * 0.25):
                    category = "missed_opportunity"
                    badge_es = "🟡 Ganada + oportunidad dejada"
                    tone = "warn"
                    amount_label_es = f"+${real_net:.2f} (~${total_missed:.2f} sin cobrar)"
                    impact_usd = total_missed + real_net * 0.5
                    coach_line_es = f"Cobraste +${real_net:.2f}, aunque pudiste sacar ~${total_missed:.2f} extra: {best_missed_reason}."
                else:
                    category = "won_well"
                    badge_es = "🟢 Bien aprovechada"
                    tone = "good"
                    amount_label_es = f"+${real_net:.2f}"
                    impact_usd = real_net
                    coach_line_es = f"¡Bien jugada y cobrada! Ganaste +${real_net:.2f} tomando las decisiones correctas."
            elif has_missed:
                if real_net < -0.004:
                    unlucky_usd = round(abs(real_net), 2)
                category = "missed_opportunity"
                badge_es = "🟡 Oportunidad sin cobrar"
                tone = "warn"
                amount_label_es = f"~${total_missed:.2f} dejados"
                impact_usd = total_missed
                net_note = f" (balance en mano {_fmt_usd(real_net, signed=True)})" if abs(real_net) > 0.004 else ""
                coach_line_es = f"Dejaste ir ~${total_missed:.2f} de valor{net_note}: {best_missed_reason}."
            elif has_save:
                if real_net < -0.004:
                    unlucky_usd = round(abs(real_net), 2)
                category = "good_save"
                badge_es = "🛡️ Buen retiro a tiempo"
                tone = "save"
                amount_label_es = f"+${total_saved:.2f} ahorrados"
                impact_usd = total_saved
                coach_line_es = f"Buen freno: te ahorraste ${total_saved:.2f} porque {best_save_reason}."
            elif real_net < -0.004:
                unlucky_usd = round(abs(real_net), 2)
                category = "unlucky_good"
                badge_es = "🔵 Jugada bien (varianza / ciega)"
                tone = "luck"
                amount_label_es = f"-${unlucky_usd:.2f}"
                impact_usd = unlucky_usd * 0.4
                if unlucky_usd <= big_blind * 1.05:
                    coach_line_es = f"Solo pagaste la ciega obligatoria (-${unlucky_usd:.2f}) y te retiraste bien sin regalar más fichas."
                else:
                    coach_line_es = f"Perdiste -${unlucky_usd:.2f} jugando bien: tus decisiones fueron correctas (mala suerte normal del póker)."
            else:
                category = "routine_clean"
                badge_es = "✓ Mano limpia"
                tone = "muted"
                amount_label_es = "$0.00"
                impact_usd = 0.01
                coach_line_es = "Decisión limpia sin perder ni arriesgar fichas de más."
    else:
        # Live practice / user_action provided before .txt sync
        if has_mistake:
            lost_mistake_usd = total_est_mistake
            category = "mistake_loss"
            badge_es = "🔴 Error en ensayo"
            tone = "bad"
            amount_label_es = f"~-${lost_mistake_usd:.2f}"
            impact_usd = lost_mistake_usd
            coach_line_es = f"En tu ensayo {best_mistake_reason} (costo estimado ~${lost_mistake_usd:.2f})."
        elif has_missed:
            category = "missed_opportunity"
            badge_es = "🟡 Oportunidad dejada"
            tone = "warn"
            amount_label_es = f"~${total_missed:.2f} dejados"
            impact_usd = total_missed
            coach_line_es = f"En tu ensayo {best_missed_reason}."
        elif has_save:
            category = "good_save"
            badge_es = "🛡️ Buen retiro"
            tone = "save"
            amount_label_es = f"+${total_saved:.2f} ahorrados"
            impact_usd = total_saved
            coach_line_es = f"En tu ensayo te ahorraste ${total_saved:.2f}: {best_save_reason}."
        else:
            last_d = decisions[-1] if decisions else {}
            est_win = round(max(0.0, float(last_d.get("ev_call") or 0.0)), 2)
            won_well_usd = est_win
            category = "won_well"
            badge_es = "🟢 Bien decidida"
            tone = "good"
            amount_label_es = f"+${est_win:.2f} est." if est_win > 0 else "Bien jugada"
            impact_usd = max(0.05, est_win)
            coach_line_es = "Tomaste la decisión correcta según las probabilidades de la mesa."

    return {
        "hand_key": hand_key,
        "spot_ids": spot_ids,
        "txt_hand_id": txt_hand_id,
        "timestamp": timestamp,
        "source": source,
        "position": position,
        "big_blind": big_blind,
        "hero_cards": hero_cards,
        "board_cards": board_cards,
        "final_street": final_street,
        "streets_played": streets_played,
        "story_steps": story_steps,
        "category": category,
        "badge_es": badge_es,
        "tone": tone,
        "amount_label_es": amount_label_es,
        "impact_usd": round(impact_usd, 2),
        "net_usd": round(float(net_usd), 2) if net_usd is not None else None,
        "saved_usd": total_saved,
        "missed_usd": round(total_missed, 2) if has_missed and not has_mistake else 0.0,
        "mistake_usd": lost_mistake_usd,
        "unlucky_usd": unlucky_usd,
        "won_well_usd": won_well_usd,
        "lucky_usd": lucky_usd,
        "coach_line_es": coach_line_es,
        "note": note,
        "load_spot": load_spot,
    }


def _aggregate_evaluated_hands(scope: str, hand_cards: list[dict[str, Any]]) -> dict[str, Any]:
    """Sum the 4 human dollar buckets across grouped hands and sort hands by importance."""
    won_well_usd = 0.0
    won_well_count = 0
    lost_mistakes_usd = 0.0
    lost_mistakes_count = 0
    unlucky_clean_usd = 0.0
    unlucky_clean_count = 0
    lucky_mistake_usd = 0.0
    lucky_mistake_count = 0
    saved_folds_usd = 0.0
    saved_folds_count = 0
    missed_value_usd = 0.0
    missed_value_count = 0
    net_real_usd = 0.0
    evaluated_hands = 0
    pending_hands = 0

    for h in hand_cards:
        if h["category"] == "pending":
            pending_hands += 1
            continue
        evaluated_hands += 1
        if h["net_usd"] is not None:
            net_real_usd += float(h["net_usd"])
        if h["won_well_usd"] > 0.004:
            won_well_usd += h["won_well_usd"]
            won_well_count += 1
        elif h["category"] == "won_well":
            won_well_count += 1
        if h["mistake_usd"] > 0.004 or h["category"] == "mistake_loss":
            lost_mistakes_usd += h["mistake_usd"]
            lost_mistakes_count += 1
        if h["unlucky_usd"] > 0.004:
            unlucky_clean_usd += h["unlucky_usd"]
            unlucky_clean_count += 1
        if h["lucky_usd"] > 0.004:
            lucky_mistake_usd += h["lucky_usd"]
            lucky_mistake_count += 1
        if h["saved_usd"] > 0.004:
            saved_folds_usd += h["saved_usd"]
            saved_folds_count += 1
        if h["missed_usd"] > 0.004:
            missed_value_usd += h["missed_usd"]
            missed_value_count += 1

    cat_priority = {
        "mistake_loss": 6,
        "missed_opportunity": 5,
        "lucky_mistake": 4,
        "won_well": 3,
        "good_save": 3,
        "unlucky_good": 2,
        "pending": 1,
        "routine_clean": 0,
    }
    sorted_hands = sorted(
        hand_cards,
        key=lambda x: (cat_priority.get(x["category"], 0), float(x["impact_usd"]), str(x["timestamp"])),
        reverse=True,
    )

    won_well_usd = round(won_well_usd, 2)
    lost_mistakes_usd = round(lost_mistakes_usd, 2)
    unlucky_clean_usd = round(unlucky_clean_usd, 2)
    lucky_mistake_usd = round(lucky_mistake_usd, 2)
    saved_folds_usd = round(saved_folds_usd, 2)
    missed_value_usd = round(missed_value_usd, 2)
    net_real_usd = round(net_real_usd, 2)

    if len(hand_cards) == 0:
        headline_es = "Todavía no hay manos en esta vista. Usa la calculadora (con voz o botones) y cada mano se guardará sola aquí."
    elif evaluated_hands == 0 and pending_hands > 0:
        headline_es = (
            f"Tienes {pending_hands} mano(s) guardadas automáticamente. "
            "Pulsa «⚡ Emparejar GGPoker» arriba para calificarlas con tus dólares reales."
        )
    else:
        parts: list[str] = []
        if won_well_usd > 0:
            parts.append(f"cobraste +${won_well_usd:.2f} jugando bien")
        if saved_folds_usd > 0:
            parts.append(f"te ahorraste +${saved_folds_usd:.2f} retirándote a tiempo")
        if lost_mistakes_usd > 0:
            parts.append(f"se escaparon -${lost_mistakes_usd:.2f} en errores evitables")
        else:
            parts.append("0 errores costosos con tu dinero")
        if missed_value_usd > 0:
            parts.append(f"quedaron ~${missed_value_usd:.2f} en oportunidades por cobrar más")
        pend_tail = f" ({pending_hands} pendiente(s) de emparejar con GGPoker)." if pending_hands > 0 else "."
        headline_es = f"En {evaluated_hands} mano(s) evaluadas: " + ", ".join(parts) + pend_tail

    return {
        "scope": scope,
        "total_hands": len(hand_cards),
        "evaluated_hands": evaluated_hands,
        "pending_hands": pending_hands,
        "cards": {
            "won_well_usd": won_well_usd,
            "won_well_count": won_well_count,
            "lost_mistakes_usd": lost_mistakes_usd,
            "lost_mistakes_count": lost_mistakes_count,
            "unlucky_clean_usd": unlucky_clean_usd,
            "unlucky_clean_count": unlucky_clean_count,
            "lucky_mistake_usd": lucky_mistake_usd,
            "lucky_mistake_count": lucky_mistake_count,
            "saved_folds_usd": saved_folds_usd,
            "saved_folds_count": saved_folds_count,
            "missed_value_usd": missed_value_usd,
            "missed_value_count": missed_value_count,
            "net_real_usd": net_real_usd,
        },
        "headline_es": headline_es,
        "hands": sorted_hands,
    }


def _build_default_story_steps(streets_records: list[dict[str, Any]]) -> list[str]:
    """Synthesize clean human story chips when an older recorded hand has no explicit voice/button chips."""
    if not streets_records:
        return []
    first = streets_records[0]
    steps: list[str] = []
    pos = first.get("position") or "BTN"
    steps.append(f"Asiento {pos}")
    for sr in streets_records:
        st = sr.get("street") or "PREFLOP"
        pot = float(sr.get("pot") or 0.0)
        bet = float(sr.get("bet_to_call") or 0.0)
        opps = int(sr.get("num_opponents") or 1)
        if st != "PREFLOP" and opps >= 2:
            steps.append(f"{st}: {opps} rivales")
        if bet > 0:
            steps.append(f"{st}: Apuesta ${bet:.2f} (Bote ${pot:.2f})")
        else:
            steps.append(f"{st}: Gratis $0 (Bote ${pot:.2f})")
    return steps[:8]


def evaluate_app_hands_money(
    contrast_items: Sequence[dict[str, Any]],
    txt_decisions: Sequence[dict[str, Any]],
) -> dict[str, Any]:
    """
    Group recorded calculator spots into complete hands (Preflop -> River) and evaluate
    each hand in dollars won, lost by mistakes, saved by good folds, and missed opportunities.
    """
    txt_by_hand: dict[str, list[dict[str, Any]]] = {}
    txt_net_by_hand: dict[str, float] = {}
    for td in txt_decisions:
        hid = str(td.get("hand_id") or "").strip()
        if not hid:
            continue
        txt_by_hand.setdefault(hid, []).append(td)
        if td.get("hero_net_usd") is not None:
            txt_net_by_hand[hid] = float(td["hero_net_usd"])

    for dlist in txt_by_hand.values():
        dlist.sort(key=lambda x: (_STREET_ORDER.get(str(x.get("street") or "PREFLOP").upper(), 0), int(x.get("seq_idx") or 0)))

    groups: dict[str, list[dict[str, Any]]] = {}
    group_order: list[str] = []

    for idx, item in enumerate(contrast_items):
        rec = item.get("recorded") or {}
        txt = item.get("txt")
        txt_hid = str(txt.get("hand_id") or "").strip() if txt else ""
        uid = derive_hand_uid({"hand_uid": rec.get("hand_uid"), "id": item.get("spot_id")})
        if txt_hid:
            gkey = f"txt_{txt_hid}"
        elif uid:
            gkey = f"uid_{uid}"
        else:
            gkey = f"item_{idx}"
        if gkey not in groups:
            groups[gkey] = []
            group_order.append(gkey)
        groups[gkey].append(item)

    hand_cards: list[dict[str, Any]] = []
    for gkey in group_order:
        g_items = groups[gkey]
        g_items.sort(key=lambda it: _STREET_ORDER.get(str((it.get("recorded") or {}).get("street") or "PREFLOP").upper(), 0))
        first_rec = g_items[0].get("recorded") or {}
        last_rec = g_items[-1].get("recorded") or {}
        spot_ids = [str(it.get("spot_id") or "") for it in g_items if it.get("spot_id")]
        notes = [str(it.get("note") or "").strip() for it in g_items if str(it.get("note") or "").strip()]
        merged_note = " · ".join(dict.fromkeys(notes))

        story_steps: list[str] = []
        for it in g_items:
            for st_chip in (it.get("recorded") or {}).get("story_steps") or []:
                s_clean = str(st_chip).strip()
                if s_clean and s_clean not in story_steps:
                    story_steps.append(s_clean)
        if not story_steps:
            story_steps = _build_default_story_steps([it.get("recorded") or {} for it in g_items])

        matched_hid: str | None = None
        for it in g_items:
            t = it.get("txt")
            if t and t.get("hand_id"):
                matched_hid = str(t["hand_id"])
                break

        hero_cards = list(last_rec.get("hero_cards") or first_rec.get("hero_cards") or [])
        deepest_board: list[str] = []
        for it in g_items:
            bc = list((it.get("recorded") or {}).get("board_cards") or [])
            if len(bc) >= len(deepest_board):
                deepest_board = bc

        streets_played = list(
            dict.fromkeys(str((it.get("recorded") or {}).get("street") or "PREFLOP").upper() for it in g_items)
        )
        final_street = streets_played[-1] if streets_played else "PREFLOP"
        timestamp = str(g_items[-1].get("recorded_at") or "")
        source = str(g_items[-1].get("source") or "pc")
        position = str(first_rec.get("position") or "BTN").upper()
        bb = float(first_rec.get("big_blind") or 1.0)

        load_spot = {
            "hero_cards": hero_cards,
            "board_cards": deepest_board,
            "position": position,
            "table_size": "6-max",
            "num_opponents": int(last_rec.get("num_opponents") or 1),
            "big_blind": bb,
            "street": final_street,
            "preflop_scenario": "auto",
            "facing_raise": False,
            "pot": float(last_rec.get("pot") or 0.0),
            "bet_to_call": float(last_rec.get("bet_to_call") or 0.0),
            "hand_history": [],
        }

        if matched_hid and matched_hid in txt_by_hand:
            real_decs = txt_by_hand[matched_hid]
            real_last = real_decs[-1]
            deepest_txt_board = list(real_last.get("board_cards") or deepest_board)
            real_pos = str(real_decs[0].get("position") or position).upper()
            real_bb = float(real_decs[0].get("big_blind") or bb)
            load_spot.update(
                {
                    "board_cards": deepest_txt_board,
                    "position": real_pos,
                    "big_blind": real_bb,
                    "street": str(real_last.get("street") or final_street).upper(),
                    "num_opponents": int(real_last.get("num_opponents") or 1),
                    "pot": float(real_last.get("pot") or 0.0),
                    "bet_to_call": float(real_last.get("bet_to_call") or 0.0),
                }
            )
            net_usd = txt_net_by_hand.get(matched_hid)
            hand_cards.append(
                _classify_hand_money_outcome(
                    hand_key=gkey,
                    spot_ids=spot_ids,
                    txt_hand_id=matched_hid,
                    timestamp=timestamp or str(real_last.get("timestamp") or ""),
                    source=source,
                    position=real_pos,
                    big_blind=real_bb,
                    hero_cards=hero_cards,
                    board_cards=deepest_txt_board,
                    final_street=str(real_last.get("street") or final_street).upper(),
                    streets_played=list(dict.fromkeys(str(d.get("street") or "PREFLOP").upper() for d in real_decs)),
                    story_steps=story_steps,
                    decisions=real_decs,
                    net_usd=net_usd,
                    is_pending=False,
                    note=merged_note,
                    load_spot=load_spot,
                )
            )
            continue

        # Unmatched with .txt so far: auto-deduce intermediate streets and check final user_action
        synth_decs: list[dict[str, Any]] = []
        final_has_action = False
        for s_i, it in enumerate(g_items):
            r = it.get("recorded") or {}
            is_last = s_i == (len(g_items) - 1)
            u_act = str(r.get("user_action") or "").strip().upper()
            if not u_act and not is_last:
                # Reaching a subsequent street proves Hero did NOT fold on this street
                u_act = "CALL" if float(r.get("bet_to_call") or 0.0) > 1e-6 else (
                    "RAISE" if str(r.get("recommended_action") or "").upper() == "RAISE" else "CHECK"
                )
            if is_last and u_act in {"FOLD", "CHECK", "CALL", "RAISE"}:
                final_has_action = True
            if u_act in {"FOLD", "CHECK", "CALL", "RAISE"}:
                synth_decs.append(
                    {
                        "street": r.get("street") or "PREFLOP",
                        "position": r.get("position") or position,
                        "big_blind": float(r.get("big_blind") or bb),
                        "pot": float(r.get("pot") or 0.0),
                        "bet_to_call": float(r.get("bet_to_call") or 0.0),
                        "hero_action": u_act,
                        "hero_amount": r.get("recommended_size") if u_act == "RAISE" else (r.get("bet_to_call") if u_act == "CALL" else None),
                        "recommended_action": r.get("recommended_action") or "CHECK",
                        "recommended_size": r.get("recommended_size"),
                        "equity": float(r.get("equity") or 0.0),
                        "pot_odds": float(r.get("pot_odds") or 0.0),
                        "ev_call": float(r.get("ev_call") or 0.0),
                        "status": "ok" if u_act == str(r.get("recommended_action") or "").upper() else "leak",
                        "preflop_scenario": "rfi" if (str(r.get("street") or "").upper() == "PREFLOP" and float(r.get("bet_to_call") or 0.0) <= 1e-6) else "auto",
                    }
                )

        hand_cards.append(
            _classify_hand_money_outcome(
                hand_key=gkey,
                spot_ids=spot_ids,
                txt_hand_id=None,
                timestamp=timestamp,
                source=source,
                position=position,
                big_blind=bb,
                hero_cards=hero_cards,
                board_cards=deepest_board,
                final_street=final_street,
                streets_played=streets_played,
                story_steps=story_steps,
                decisions=synth_decs,
                net_usd=None,
                is_pending=not final_has_action,
                note=merged_note,
                load_spot=load_spot,
            )
        )

    return _aggregate_evaluated_hands("app_hands", hand_cards)


def evaluate_txt_session_money(
    txt_decisions: Sequence[dict[str, Any]],
    date_filter: str | None = None,
) -> dict[str, Any]:
    """Evaluate all real GGPoker .txt hands in plain dollars & opportunities (full session view)."""
    by_hand: dict[str, list[dict[str, Any]]] = {}
    hand_order: list[str] = []
    for td in txt_decisions:
        ts = str(td.get("timestamp") or "")
        if date_filter and date_filter not in ("all", "*", "latest") and len(ts) >= 10:
            norm_ts = ts[:10].replace("/", "-")
            if norm_ts != date_filter[:10]:
                continue
        hid = str(td.get("hand_id") or "").strip()
        if not hid:
            continue
        if hid not in by_hand:
            by_hand[hid] = []
            hand_order.append(hid)
        by_hand[hid].append(td)

    hand_cards: list[dict[str, Any]] = []
    for hid in hand_order:
        dlist = by_hand[hid]
        dlist.sort(key=lambda x: (_STREET_ORDER.get(str(x.get("street") or "PREFLOP").upper(), 0), int(x.get("seq_idx") or 0)))
        first_d = dlist[0]
        last_d = dlist[-1]
        hero_cards = _norm_cards(first_d.get("hero_cards"))
        board_cards = _norm_cards(last_d.get("board_cards"))
        pos = str(first_d.get("position") or "BTN").upper()
        bb = float(first_d.get("big_blind") or 1.0)
        final_st = str(last_d.get("street") or "PREFLOP").upper()
        streets_played = list(dict.fromkeys(str(d.get("street") or "PREFLOP").upper() for d in dlist))
        net_usd = float(last_d["hero_net_usd"]) if last_d.get("hero_net_usd") is not None else 0.0
        steps = [f"Asiento {pos}"]
        for d in dlist:
            st = str(d.get("street") or "PREFLOP").upper()
            act = str(d.get("hero_action") or "").upper()
            amt = f" ${float(d['hero_amount']):.2f}" if d.get("hero_amount") is not None else ""
            steps.append(f"{st}: {_ACTION_SHORT_ES.get(act, act)}{amt}")

        load_spot = {
            "hero_cards": hero_cards,
            "board_cards": board_cards,
            "position": pos,
            "table_size": str(last_d.get("table_size") or "6-max"),
            "num_opponents": int(last_d.get("num_opponents") or 1),
            "big_blind": bb,
            "street": final_st,
            "preflop_scenario": str(last_d.get("preflop_scenario") or "auto"),
            "facing_raise": bool(last_d.get("facing_raise")),
            "pot": float(last_d.get("pot") or 0.0),
            "bet_to_call": float(last_d.get("bet_to_call") or 0.0),
            "hand_history": list(last_d.get("hand_history") or []),
        }
        hand_cards.append(
            _classify_hand_money_outcome(
                hand_key=f"gg_{hid}",
                spot_ids=[],
                txt_hand_id=hid,
                timestamp=str(first_d.get("timestamp") or ""),
                source="ggpoker",
                position=pos,
                big_blind=bb,
                hero_cards=hero_cards,
                board_cards=board_cards,
                final_street=final_st,
                streets_played=streets_played,
                story_steps=steps[:6],
                decisions=dlist,
                net_usd=net_usd,
                is_pending=False,
                note="",
                load_spot=load_spot,
            )
        )

    return _aggregate_evaluated_hands("full_session", hand_cards)


def contrast_recorded_spots(
    recorded_spots: Sequence[dict[str, Any]],
    txt_decisions: Sequence[dict[str, Any]],
    active_date: str | None = None,
) -> dict[str, Any]:
    """
    Cross-check recorded calculator spots against parsed .txt decisions and compute
    plain-Spanish money & opportunity evaluations for both app hands and full session.
    """
    normalized_decs: list[dict[str, Any]] = []
    exact_index: dict[tuple[tuple[str, ...], str, tuple[str, ...]], list[int]] = {}
    hero_index: dict[tuple[str, ...], list[int]] = {}

    for d in txt_decisions:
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
        rec_hand_uid = derive_hand_uid(spot)
        rec_story = list(spot.get("story_steps") or [])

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

        rec_payload = {
            "hand_uid": rec_hand_uid,
            "story_steps": rec_story,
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
            "pot_odds": round(float(spot.get("pot_odds") or 0.0), 4),
            "ev_call": round(float(spot.get("ev_call") or 0.0), 2),
            "user_action": spot.get("user_action"),
            "hand_category": spot.get("hand_category", ""),
        }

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
                    "recorded": rec_payload,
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
                "recorded": rec_payload,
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
                    "equity": round(float(matched_dec.get("equity") or 0.0), 4),
                    "pot_odds": round(float(matched_dec.get("pot_odds") or 0.0), 4),
                    "ev_call": round(float(matched_dec.get("ev_call") or 0.0), 2),
                    "hero_net_usd": matched_dec.get("hero_net_usd"),
                    "status": matched_dec.get("status", "ok"),
                    "note": matched_dec.get("note", ""),
                },
                "input_diffs": input_diffs,
                "verdict_changed": verdict_changed,
                "summary_es": summary_es,
            }
        )

    items.sort(key=lambda x: (int(x["priority"]), str(x["recorded_at"])), reverse=True)

    exact_total = followed_count + deviated_count
    adherence_pct = round((followed_count / exact_total) * 100.0, 1) if exact_total else 0.0

    insights_es: list[str] = []
    if not recorded_spots:
        insights_es.append(
            "Todavía no tienes jugadas grabadas. Coloca tus cartas en la Calculadora (PC o celular) y se guardarán solas."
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

    app_eval = evaluate_app_hands_money(items, normalized_decs)
    session_eval = evaluate_txt_session_money(
        normalized_decs,
        date_filter=None if (not active_date or active_date == "all") else active_date,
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
        "money_eval": {
            "app_hands": app_eval,
            "full_session": session_eval,
        },
    }
