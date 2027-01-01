"""Unit, mathematical, performance (<200 ms), and API tests for poker-advisor."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from app import app
from core.advisor import PokerAdvisor, advise, analyze_postflop_hand, calculate_pot_odds
from core.equity import _CANONICAL_COMBOS, calculate_equity, calculate_equity_detailed


client = TestClient(app)


def test_aa_vs_random_preflop_equity_around_85_percent() -> None:
    """AA vs 1 random hand preflop should yield ~85.2% equity in <200 ms."""
    res = calculate_equity_detailed(
        hero_cards=["As", "Ah"],
        board_cards=[],
        num_opponents=1,
        villain_range=None,
        iterations=2000,
        seed=42,
    )
    assert 0.82 <= res.equity <= 0.88, f"Expected ~85% equity for AA, got {res.equity:.3f}"
    assert res.iterations == 2000
    assert res.elapsed_ms < 200.0, f"Equity calculation exceeded 200 ms: {res.elapsed_ms:.2f} ms"


def test_flush_draw_9_outs_on_flop_vs_top_pair_around_35_percent() -> None:
    """A pure 9-out flush draw on the flop vs top pair should have ~35% equity."""
    hero = ["8s", "5s"]
    flop = ["As", "Jd", "2s"]

    analysis = analyze_postflop_hand(hero, flop)
    assert analysis.flush_draw is True
    assert analysis.draw_outs == 9
    assert "9 outs" in analysis.category_es

    equity = calculate_equity(
        hero_cards=hero,
        board_cards=flop,
        num_opponents=1,
        villain_range="AKo",
        iterations=2000,
        seed=123,
    )
    assert 0.31 <= equity <= 0.39, f"Expected ~35% equity for 9-out flush draw vs TP, got {equity:.3f}"


def test_pot_odds_and_fold_when_equity_below_pot_odds_without_implied_odds() -> None:
    """Verify exact pot odds formula and FOLD verdict when equity < pot_odds without implied odds."""
    assert calculate_pot_odds(pot=100.0, bet_to_call=50.0) == pytest.approx(50.0 / 150.0)
    assert calculate_pot_odds(pot=100.0, bet_to_call=100.0) == pytest.approx(0.50)
    assert calculate_pot_odds(pot=60.0, bet_to_call=0.0) == 0.0

    # Case 1: 9-out flush draw (~35% equity) facing a bet requiring 39.4% pot odds, with implied_odds=False
    verdict_no_implied = advise(
        hero_cards=["8s", "5s"],
        board_cards=["As", "Jd", "2s"],
        position="BTN",
        pot=100.0,
        bet_to_call=65.0,  # pot_odds = 65 / 165 = 39.39% > ~35% equity
        table_profile="recreational",
        villain_range="AKo",
        implied_odds=False,
        seed=123,
    )
    assert verdict_no_implied.pot_odds == pytest.approx(65.0 / 165.0)
    assert verdict_no_implied.equity < verdict_no_implied.pot_odds
    assert verdict_no_implied.ev_call < 0.0
    assert verdict_no_implied.ev_call == pytest.approx(
        (verdict_no_implied.equity - verdict_no_implied.pot_odds) * (100.0 + 65.0)
    )
    assert verdict_no_implied.implied_odds_bonus == 0.0
    assert verdict_no_implied.action == "FOLD"
    assert verdict_no_implied.suggested_size is None
    assert len(verdict_no_implied.explanation.splitlines()) == 2
    assert verdict_no_implied.elapsed_ms < 200.0

    # Case 2: River spot (naturally zero implied odds) with weak pair facing half-pot bet vs top pair
    verdict_river = advise(
        hero_cards=["4c", "4d"],
        board_cards=["As", "Kh", "9d", "7s", "2c"],
        position="CO",
        pot=100.0,
        bet_to_call=50.0,  # pot_odds = 33.3%
        table_profile="standard",
        villain_range="AQ",
        seed=7,
    )
    assert verdict_river.equity < verdict_river.pot_odds
    assert verdict_river.implied_odds_bonus == 0.0
    assert verdict_river.action == "FOLD"
    assert len(verdict_river.explanation.splitlines()) == 2


def test_preflop_ranges_structure_and_exploitative_adjustments() -> None:
    """Validate preflop_ranges.json schema and TAG exploitative adjustments across profiles."""
    ranges_file = Path(__file__).resolve().parent.parent / "core" / "preflop_ranges.json"
    data = json.loads(ranges_file.read_text(encoding="utf-8"))

    valid_hands = set(_CANONICAL_COMBOS.keys())
    for fmt in ("6-max", "9-max"):
        assert fmt in data["ranges"]
        for prof in ("standard", "recreational"):
            assert prof in data["ranges"][fmt]
            for pos in ("UTG", "MP", "CO", "BTN", "SB", "BB"):
                pos_entry = data["ranges"][fmt][prof][pos]
                for act in ("rfi", "call", "three_bet"):
                    assert act in pos_entry
                    hand_list = pos_entry[act]
                    assert len(hand_list) > 0
                    invalid = set(hand_list) - valid_hands
                    assert not invalid, f"Invalid canonical hands in {fmt}/{prof}/{pos}/{act}: {invalid}"

    advisor = PokerAdvisor(ranges_file)

    # Exploitative check: A5s in CO vs open raise -> 3-bet bluff in standard, flat CALL vs calling station
    std_a5s = advisor.advise(
        hero_cards=["As", "5s"],
        board_cards=[],
        position="CO",
        pot=4.0,
        bet_to_call=2.5,
        table_profile="standard",
        table_size="6-max",
        seed=10,
    )
    rec_a5s = advisor.advise(
        hero_cards=["As", "5s"],
        board_cards=[],
        position="CO",
        pot=4.0,
        bet_to_call=2.5,
        table_profile="recreational",
        table_size="6-max",
        seed=10,
    )
    assert std_a5s.action == "RAISE"
    assert std_a5s.suggested_size is not None
    assert rec_a5s.action == "CALL"


def test_postflop_exploitative_sizing_and_bluff_suppression() -> None:
    """Verify larger value sizing and zero pure semi-bluffing against calling stations."""
    # Strong set on flop with bet_to_call = 0 -> larger value bet vs recreational than standard
    std_set = advise(
        hero_cards=["7s", "7h"],
        board_cards=["7d", "Kc", "2s"],
        position="BTN",
        pot=20.0,
        bet_to_call=0.0,
        table_profile="standard",
        seed=99,
    )
    rec_set = advise(
        hero_cards=["7s", "7h"],
        board_cards=["7d", "Kc", "2s"],
        position="BTN",
        pot=20.0,
        bet_to_call=0.0,
        table_profile="recreational",
        seed=99,
    )
    assert std_set.action == "RAISE" and rec_set.action == "RAISE"
    assert rec_set.suggested_size > std_set.suggested_size  # type: ignore[operator]

    # Flush draw checked to Hero: standard TAG semi-bluffs (RAISE), recreational profile takes free card (CHECK)
    std_fd = advise(
        hero_cards=["8s", "5s"],
        board_cards=["As", "Jd", "2s"],
        position="BTN",
        pot=20.0,
        bet_to_call=0.0,
        table_profile="standard",
        villain_range="top 30%",
        seed=99,
    )
    rec_fd = advise(
        hero_cards=["8s", "5s"],
        board_cards=["As", "Jd", "2s"],
        position="BTN",
        pot=20.0,
        bet_to_call=0.0,
        table_profile="recreational",
        villain_range="top 30%",
        seed=99,
    )
    assert std_fd.action == "RAISE"
    assert rec_fd.action == "CHECK"


def test_fastapi_endpoints_and_latency_under_200ms() -> None:
    """Verify web UI serving and /api/advise JSON response under 200 ms."""
    html_res = client.get("/")
    assert html_res.status_code == 200
    assert "Poker Advisor" in html_res.text

    api_res = client.post(
        "/api/advise",
        json={
            "hero_cards": ["As", "Ks"],
            "board_cards": ["Qs", "Jd", "4s"],
            "position": "BTN",
            "pot": 24.0,
            "bet_to_call": 8.0,
            "table_profile": "standard",
            "table_size": "6-max",
            "num_opponents": 1,
        },
    )
    assert api_res.status_code == 200
    payload = api_res.json()
    assert payload["action"] in {"CALL", "RAISE"}
    assert payload["elapsed_ms"] < 200.0
    assert len(payload["explanation"].splitlines()) == 2


def test_multiway_9max_latency_under_200ms() -> None:
    """Even against 8 opponents (full 9-max table), 2,000 Monte Carlo sims finish in <200 ms."""
    verdict = advise(
        hero_cards=["As", "Ah"],
        board_cards=["Kh", "9d", "4c"],
        position="UTG",
        pot=30.0,
        bet_to_call=10.0,
        table_profile="recreational",
        table_size="9-max",
        num_opponents=8,
        seed=2026,
    )
    assert verdict.elapsed_ms < 200.0
    assert verdict.action in {"CALL", "RAISE"}


def test_preflop_vs_3bet_and_postflop_facing_raise() -> None:
    """Verify 4-Bet/Call/Fold vs 3-Bet preflop and Baluga discipline when facing a postflop raise."""
    # Preflop vs 3-Bet
    aa_4bet = advise(
        hero_cards=["As", "Ah"],
        board_cards=[],
        position="BTN",
        pot=12.5,
        bet_to_call=6.0,
        preflop_scenario="vs_3bet",
        seed=42,
    )
    aqs_call = advise(
        hero_cards=["As", "Qs"],
        board_cards=[],
        position="BTN",
        pot=12.5,
        bet_to_call=6.0,
        preflop_scenario="vs_3bet",
        seed=42,
    )
    kjo_fold = advise(
        hero_cards=["Ks", "Jd"],
        board_cards=[],
        position="BTN",
        pot=12.5,
        bet_to_call=6.0,
        preflop_scenario="vs_3bet",
        seed=42,
    )
    assert aa_4bet.action == "RAISE" and "4-Bet" in (aa_4bet.suggested_size_label or "")
    assert aqs_call.action == "CALL"
    assert kjo_fold.action == "FOLD"

    # Postflop facing a raise from a recreational player: Top Pair should NOT re-raise (Baluga theorem), Set SHOULD
    tp_vs_raise = advise(
        hero_cards=["As", "Jd"],
        board_cards=["Ah", "8c", "3d"],
        position="BTN",
        pot=17.5,
        bet_to_call=7.5,
        table_profile="recreational",
        facing_raise=True,
        seed=42,
    )
    set_vs_raise = advise(
        hero_cards=["8s", "8d"],
        board_cards=["Ah", "8c", "3d"],
        position="BTN",
        pot=17.5,
        bet_to_call=7.5,
        table_profile="recreational",
        facing_raise=True,
        seed=42,
    )
    assert tp_vs_raise.action in {"CALL", "FOLD"}
    assert set_vs_raise.action == "RAISE"


def test_hand_memory_narrows_range_across_streets() -> None:
    """Prior 3-Bet / flop raise memory should realistically reduce Top Pair equity vs random."""
    no_mem = advise(
        hero_cards=["As", "Jd"],
        board_cards=["Ah", "8c", "3d"],
        position="BTN",
        pot=20.0,
        bet_to_call=0.0,
        table_profile="standard",
        seed=42,
    )
    pf_3bet_mem = advise(
        hero_cards=["As", "Jd"],
        board_cards=["Ah", "8c", "3d"],
        position="BTN",
        pot=20.0,
        bet_to_call=0.0,
        table_profile="standard",
        hand_history=["pf_3bet"],
        seed=42,
    )
    double_agg_mem = advise(
        hero_cards=["As", "Jd"],
        board_cards=["Ah", "8c", "3d", "6c"],
        position="BTN",
        pot=30.0,
        bet_to_call=10.0,
        table_profile="recreational",
        hand_history=["pf_3bet", "flop_raise"],
        seed=42,
    )
    assert no_mem.memory_summary is None
    assert pf_3bet_mem.memory_summary is not None and "3-Bet" in pf_3bet_mem.memory_summary
    assert pf_3bet_mem.equity < no_mem.equity - 0.15
    assert double_agg_mem.memory_summary is not None and "top 8%" in double_agg_mem.memory_summary
    assert double_agg_mem.action != "RAISE"


def test_ggpoker_history_analyzer_endpoint() -> None:
    """Verify GGPoker .txt parsing, net profit math, and /api/analyze-history JSON report."""
    sample_gg = """Poker Hand #HD100101: Hold'em No Limit ($0.5/$1($0.2)) - 2026/01/15 10:00:00
Table 'SampleTable1' 9-max Seat #4 is the button
Seat 1: p1 ($200 in chips)
Seat 2: p2 ($200 in chips)
Seat 4: p3 ($431.37 in chips)
Seat 5: p4 ($281.51 in chips)
Seat 6: Hero ($98 in chips)
Seat 7: p5 ($202.1 in chips)
Seat 8: p6 ($111.64 in chips)
Seat 9: p7 ($235.46 in chips)
p1: posts the ante $0.2
p5: posts the ante $0.2
p2: posts the ante $0.2
p6: posts the ante $0.2
p7: posts the ante $0.2
p4: posts the ante $0.2
p3: posts the ante $0.2
Hero: posts the ante $0.2
p4: posts small blind $0.5
Hero: posts big blind $1
*** HOLE CARDS ***
Dealt to Hero [Ad Qc]
p5: folds
p6: raises $2 to $3
p7: folds
p1: folds
p2: calls $3
p3: folds
p4: folds
Hero: raises $2 to $5
p6: calls $2
p2: calls $2
*** FLOP *** [Qh 3d Jh]
Hero: bets $1
p6: calls $1
p2: calls $1
*** TURN *** [Qh 3d Jh] [4d]
Hero: bets $10.05
p6: folds
p2: calls $10.05
*** RIVER *** [Qh 3d Jh 4d] [7h]
Hero: bets $1
p2: raises $34 to $35
Hero: calls $34
*** SHOWDOWN ***
Hero collected $104.4 from pot
*** SUMMARY ***
Total pot $110.2 | Rake $5 | Jackpot $0.8 | Bingo $0 | Fortune $0 | Tax $0
"""
    res = client.post(
        "/api/analyze-history",
        json={"files": [{"name": "sample.txt", "content": sample_gg}], "table_profile": "auto", "save_to_db": False},
    )
    assert res.status_code == 200
    report = res.json()
    assert report["hands_count"] == 1
    assert report["hero_net_usd"] == pytest.approx(53.15)
    assert report["decisions_count"] == 5
    # Should flag the tiny $1 flop mini-bet into $17+ pot as a sizing issue
    assert any(d["street"] == "FLOP" and d["status"] == "sizing" for d in report["top_findings"])


def test_5bet_preflop_and_4bet_allin_postflop() -> None:
    """Verify disciplined FOLD/All-in logic against extreme 5-Bet preflop and 4-Bet/All-in postflop."""
    aa_5b = advise(
        hero_cards=["As", "Ah"],
        board_cards=[],
        position="BTN",
        pot=45.0,
        bet_to_call=30.0,
        preflop_scenario="vs_5bet",
        seed=42,
    )
    jj_5b = advise(
        hero_cards=["Js", "Jh"],
        board_cards=[],
        position="BTN",
        pot=45.0,
        bet_to_call=30.0,
        preflop_scenario="vs_5bet",
        seed=42,
    )
    assert aa_5b.action == "RAISE" and "All-in" in (aa_5b.suggested_size_label or "")
    assert jj_5b.action == "FOLD"

    # Postflop 4-Bet / All-in (raise_level=2) from recreational player -> Top Pair folds, Set stays strong
    tp_4b = advise(
        hero_cards=["As", "Jd"],
        board_cards=["Ah", "8c", "3d"],
        position="BTN",
        pot=30.0,
        bet_to_call=20.0,
        table_profile="recreational",
        raise_level=2,
        seed=42,
    )
    set_4b = advise(
        hero_cards=["8s", "8d"],
        board_cards=["Ah", "8c", "3d"],
        position="BTN",
        pot=30.0,
        bet_to_call=20.0,
        table_profile="recreational",
        raise_level=2,
        seed=42,
    )
    assert tp_4b.action == "FOLD"
    assert set_4b.action in {"CALL", "RAISE"}


def test_sqlite_history_store_dedup_and_weekly_evolution(tmp_path: Path) -> None:
    """Verify SQLite persistence, hand_id deduplication, and multi-week evolution aggregation."""
    from core.history_analyzer import analyze_hand_histories
    from core.history_store import HistoryStore

    hand_w1 = """Poker Hand #HD100001: Hold'em No Limit ($0.5/$1) - 2026/12/18 20:00:00
Table 'T1' 6-max Seat #1 is the button
Seat 1: Hero ($100 in chips)
Seat 2: v1 ($100 in chips)
Seat 3: v2 ($100 in chips)
v1: posts small blind $0.5
v2: posts big blind $1
*** HOLE CARDS ***
Dealt to Hero [As Ks]
Hero: raises $2 to $3
v1: folds
v2: folds
Uncalled bet ($2) returned to Hero
*** SHOWDOWN ***
Hero collected $2.5 from pot
*** SUMMARY ***
Total pot $2.5 | Rake $0
"""
    hand_w2 = """Poker Hand #HD100002: Hold'em No Limit ($0.5/$1) - 2026/12/25 10:00:00
Table 'T2' 6-max Seat #1 is the button
Seat 1: Hero ($100 in chips)
Seat 2: v1 ($100 in chips)
Seat 3: v2 ($100 in chips)
v1: posts small blind $0.5
v2: posts big blind $1
*** HOLE CARDS ***
Dealt to Hero [7s 2d]
Hero: folds
v1: calls $0.5
v2: checks
*** SUMMARY ***
Total pot $2 | Rake $0
"""

    store = HistoryStore(tmp_path / "test_history.db")
    rep = analyze_hand_histories([hand_w1 + "\n\n" + hand_w2], table_profile="standard", iterations=200)

    first_save = store.save_report(rep)
    assert first_save == {"saved_new_hands": 2, "skipped_duplicates": 0}

    # Re-importing the exact same hands must deduplicate cleanly
    second_save = store.save_report(rep)
    assert second_save == {"saved_new_hands": 0, "skipped_duplicates": 2}

    summary = store.get_summary()
    assert summary["hands_count"] == 2
    assert len(summary["weekly_evolution"]) == 2
    assert summary["weekly_evolution"][0]["period"] == "2026-W51"
    assert summary["weekly_evolution"][1]["period"] == "2026-W52"
    assert summary["hero_net_usd"] == pytest.approx(1.5)
    assert summary["bankroll"]["starting_usd"] == pytest.approx(100.0)
    assert summary["bankroll"]["current_usd"] == pytest.approx(101.5)
    assert summary["bankroll"]["status"] == "WIN_NET"
    assert summary["bankroll"]["roi_pct"] == pytest.approx(1.5)
    assert summary["weekly_evolution"][-1]["ending_bankroll_usd"] == pytest.approx(101.5)

    store.set_starting_bankroll(250.0)
    summary_250 = store.get_summary()
    assert summary_250["bankroll"]["starting_usd"] == pytest.approx(250.0)
    assert summary_250["bankroll"]["current_usd"] == pytest.approx(251.5)

    deleted = store.clear()
    assert deleted == 2
    assert store.get_summary()["hands_count"] == 0


def test_pure_air_postflop_fold_and_coach_insights(tmp_path: Path) -> None:
    """Verify pure unimproved Turn/River air folds vs real bets, while strong pairs still call,
    and verify strength_cards, street_stats, and coach_profile are produced."""
    from core.history_analyzer import analyze_hand_histories
    from core.history_store import HistoryStore

    # 9h 3d (9-high pure air, no pair, no draw) on 5s 5h As 2c Turn facing 50% pot bet -> MUST FOLD
    air_verdict = advise(
        hero_cards=["9h", "3d"],
        board_cards=["5s", "5h", "As", "2c"],
        position="BB",
        pot=3.75,
        bet_to_call=1.25,
        table_profile="standard",
        seed=42,
    )
    assert air_verdict.action == "FOLD"
    assert len(air_verdict.explanation.splitlines()) == 2

    # Qd As (2nd pair top kicker) on Qc 6c Kc Flop facing 25% pot bet -> MUST CALL
    pair_verdict = advise(
        hero_cards=["Qd", "As"],
        board_cards=["Qc", "6c", "Kc"],
        position="MP",
        pot=11.60,
        bet_to_call=2.31,
        table_profile="standard",
        num_opponents=2,
        seed=42,
    )
    assert pair_verdict.action == "CALL"

    # Build a synthetic multi-hand report to verify coach_profile, street_stats, and strength_cards
    hands = []
    for i in range(10):
        hands.append(
            f"""Poker Hand #HD2000{i:02d}: Hold'em No Limit ($0.5/$1) - 2026/12/25 11:{i:02d}:00
Table 'TCoach' 6-max Seat #1 is the button
Seat 1: Hero ($100 in chips)
Seat 2: v1 ($100 in chips)
Seat 3: v2 ($100 in chips)
v1: posts small blind $0.5
v2: posts big blind $1
*** HOLE CARDS ***
Dealt to Hero [7s 2d]
Hero: folds
v1: calls $0.5
v2: checks
*** SUMMARY ***
Total pot $2 | Rake $0
"""
        )
    for i in range(5):
        hands.append(
            f"""Poker Hand #HD2001{i:02d}: Hold'em No Limit ($0.5/$1) - 2026/12/25 12:{i:02d}:00
Table 'TCoach' 6-max Seat #1 is the button
Seat 1: Hero ($100 in chips)
Seat 2: v1 ($100 in chips)
Seat 3: v2 ($100 in chips)
v1: posts small blind $0.5
v2: posts big blind $1
*** HOLE CARDS ***
Dealt to Hero [As Ks]
Hero: raises $2 to $3
v1: folds
v2: folds
Uncalled bet ($2) returned to Hero
*** SHOWDOWN ***
Hero collected $2.5 from pot
*** SUMMARY ***
Total pot $2.5 | Rake $0
"""
        )

    rep = analyze_hand_histories(["\n\n".join(hands)], table_profile="standard", iterations=200)
    assert len(rep["street_stats"]) == 4
    assert rep["street_stats"][0]["street"] == "PREFLOP"
    assert rep["street_stats"][0]["pct"] == 100.0
    assert len(rep["strength_cards"]) >= 2
    assert rep["coach_profile"]["strengths"]["pf_fold_discipline"] == 100.0
    assert rep["coach_profile"]["strengths"]["pf_raise_select"] == 100.0

    store = HistoryStore(tmp_path / "coach_test.db")
    store.save_report(rep)
    summary = store.get_summary()
    assert len(summary["strength_cards"]) >= 2
    assert len(summary["street_stats"]) == 4
    assert summary["coach_profile"]["hands_count"] == 15

    # Verify Board-Aware Monte Carlo + recompute_all on SQLite
    recomp = store.recompute_all(iterations=200)
    assert recomp["recomputed_hands"] == 15
    assert recomp["recomputed_decisions"] >= 15

    # Monotone 3-spade Turn with Ac Kc (no spade, no pair) facing bet -> Board-Aware MC folds!
    monotone_turn = advise(
        hero_cards=["Ac", "Kc"],
        board_cards=["9s", "5h", "Qs", "6s"],
        position="BB",
        pot=19.88,
        bet_to_call=4.94,
        table_profile="standard",
        seed=42,
    )
    assert monotone_turn.action == "FOLD"
    assert monotone_turn.elapsed_ms < 200.0

    # River Top Pair mediocre kicker (Ks 9s) facing 75% River bet -> Board-Aware MC recommends CALL (not RAISE)
    river_tp = advise(
        hero_cards=["Ks", "9s"],
        board_cards=["2c", "7s", "Kc", "6h", "Ts"],
        position="BTN",
        pot=11.38,
        bet_to_call=4.88,
        table_profile="standard",
        seed=42,
    )
    assert river_tp.action == "CALL"
    assert river_tp.elapsed_ms < 200.0

    # Bottom pair (2s As on 3c 2d Kc) with no bet -> realistic pot-control CHECK
    bottom_pair_free = advise(
        hero_cards=["2s", "As"],
        board_cards=["3c", "2d", "Kc"],
        position="CO",
        pot=5.5,
        bet_to_call=0.0,
        table_profile="standard",
        seed=42,
    )
    assert bottom_pair_free.action == "CHECK"

    # Royal Flush (treys rank_class == 0) + monster 15-out combo draw vs recreational must work cleanly
    rf = advise(
        hero_cards=["As", "Ks"],
        board_cards=["Qs", "Js", "Ts"],
        position="BTN",
        pot=6.0,
        bet_to_call=0.0,
        table_profile="standard",
        seed=42,
    )
    assert rf.action == "RAISE" and rf.equity == pytest.approx(1.0)

    combo_rec = advise(
        hero_cards=["7s", "8s"],
        board_cards=["Js", "9s", "5h"],
        position="BB",
        pot=2.5,
        bet_to_call=0.0,
        table_profile="recreational",
        seed=42,
    )
    assert combo_rec.action == "RAISE"


def test_ggpoker_cashout_missed_blind_and_timebank_accounting(tmp_path) -> None:
    """Verify exact penny accounting for EV Cashout Risk, Receives Cashout, missed blinds, and time bank cards."""
    from core.history_analyzer import analyze_hand_histories
    from core.history_store import HistoryStore

    hands_txt = """Poker Hand #HD100201: Hold'em No Limit ($1/$2) - 2026/01/15 15:00:00
Table 'SampleTable2' 6-max Seat #5 is the button
Seat 1: p1 ($200 in chips)
Seat 2: p2 ($180 in chips)
Seat 3: Hero ($44.09 in chips)
Seat 4: p4 ($211.55 in chips)
Seat 5: p5 ($41.98 in chips)
Seat 6: p6 ($195.05 in chips)
p6: posts small blind $1
p1: posts big blind $2
Hero: posts missed blind $1
Hero: posts big blind $2
*** HOLE CARDS ***
Dealt to Hero [Ad As]
p2: folds
Hero: raises $3 to $5
p4: folds
p5: folds
p6: folds
p1: raises $105 to $110
Hero: calls $38.09 and is all-in
Uncalled bet ($66.91) returned to p1
*** FLOP *** [2c 8c 7d]
Hero: Chooses to EV Cashout
*** TURN *** [2c 8c 7d] [4s]
*** RIVER *** [2c 8c 7d 4s] [Js]
Hero: Pays Cashout Risk ($11.22)
*** SHOWDOWN ***
Hero collected $81.88 from pot
*** SUMMARY ***
Total pot $88.18 | Rake $4.3 | Jackpot $2 | Bingo $0 | Fortune $0 | Tax $0
Seat 3: Hero showed [Ad As] and won ($81.88) with a pair of Aces, Cashout Risk ($11.22)


Poker Hand #HD100202: Hold'em No Limit ($0.5/$1) - 2026/01/15 16:10:00
Table 'SampleTable3' 6-max Seat #2 is the button
Seat 2: p1 ($100 in chips)
Seat 3: Hero ($50 in chips)
Seat 4: p2 ($100 in chips)
Hero: posts small blind $0.5
p2: posts big blind $1
*** HOLE CARDS ***
Dealt to Hero [7c 2d]
p1: raises $2 to $3
Hero: folds
p2: folds
Uncalled bet ($2) returned to p1
*** SHOWDOWN ***
p1 collected $2.5 from pot
*** SUMMARY ***
Seat 3: Hero (small blind) received ($0.25) from time bank card, folded before Flop


Poker Hand #HD100203: Hold'em No Limit ($0.5/$1) - 2026/01/15 16:15:00
Table 'SampleTable3' 6-max Seat #3 is the button
Seat 2: p1 ($100 in chips)
Seat 3: Hero ($50 in chips)
Seat 4: p2 ($100 in chips)
p2: posts small blind $0.5
p1: posts big blind $1
*** HOLE CARDS ***
Dealt to Hero [Ks Kd]
Hero: raises $19 to $20 and is all-in
p2: folds
p1: calls $19
*** FLOP *** [7s 4d 2c]
Hero: Chooses to EV Cashout
*** TURN *** [7s 4d 2c] [Ah]
*** RIVER *** [7s 4d 2c Ah] [9s]
Hero: Receives Cashout ($30.50)
*** SHOWDOWN ***
p1 collected $38.50 from pot
*** SUMMARY ***
Seat 3: Hero (button) showed [Ks Kd] and lost with a pair of Kings, EV Cashout ($30.50)
"""
    report = analyze_hand_histories([hands_txt], table_profile="standard", iterations=200)
    by_id = {h["hand_id"]: h for h in report["hands"]}

    # Hand 1: $81.88 collected - ($1 missed + $2 bb + $3 raise + $38.09 call + $11.22 cashout risk) = +$26.57
    assert by_id["HD100201"]["hero_net_usd"] == pytest.approx(26.57)
    # Hand 2: -$0.50 SB + $0.25 time bank card = -$0.25
    assert by_id["HD100202"]["hero_net_usd"] == pytest.approx(-0.25)
    # Hand 3: -$20.00 all-in + $30.50 EV Cashout received = +$10.50
    assert by_id["HD100203"]["hero_net_usd"] == pytest.approx(10.50)
    assert report["hero_net_usd"] == pytest.approx(36.82)

    # Verify cashier sync (bankroll_adjustment) persists and tracks future hands accurately
    store = HistoryStore(db_path=tmp_path / "cashier_sync.db")
    store.set_starting_bankroll(100.0)
    store.save_report(report)
    # Suppose real cashier is $93.66 despite +$36.82 in imported hands -> adjustment = -43.16
    cal = store.sync_actual_bankroll(93.66)
    assert cal["current_usd"] == pytest.approx(93.66)
    assert cal["adjustment_usd"] == pytest.approx(-43.16)

    summary = store.get_summary()
    br = summary["bankroll"]
    assert br["starting_usd"] == pytest.approx(100.0)
    assert br["hands_net_usd"] == pytest.approx(36.82)
    assert br["adjustment_usd"] == pytest.approx(-43.16)
    assert br["current_usd"] == pytest.approx(93.66)
    assert br["net_usd"] == pytest.approx(-6.34)
    assert br["roi_pct"] == pytest.approx(-6.3)
    assert br["status"] == "LOSS_NET"
    assert summary["daily_evolution"][-1]["ending_bankroll_usd"] == pytest.approx(93.66)


def test_three_layer_bayesian_engine_and_blockers() -> None:
    """Verify exact Layer 1 (alpha/MDF/blockers), Layer 2 (Beta-Binomial), and Layer 3 (Delta)."""
    from core.bayesian_exploit import (
        METRIC_SPECS,
        analyze_blockers,
        build_bayesian_pool_profile,
        compute_bayesian_estimate,
    )

    # Layer 2 exact Beta-Binomial posterior & noise gate
    spec = METRIC_SPECS["fold_to_river_bet"]  # b=0.45, p*=0.42, m=16
    small_sample = compute_bayesian_estimate(spec, k=3, n=3)
    assert not small_sample.armed  # Below min_n=6 -> stays on GTO!

    overfold = compute_bayesian_estimate(spec, k=29, n=39)
    expected_p_hat = (29 + 16 * 0.45) / (39 + 16)
    assert overfold.p_hat == pytest.approx(expected_p_hat, abs=1e-3)
    assert overfold.armed is True
    assert overfold.z_score > 2.0
    expected_delta = min(spec.cap, spec.kappa * (expected_p_hat - spec.indifference_p)) * (39 / (39 + 15))
    assert overfold.delta == pytest.approx(expected_delta, abs=1e-3)

    # Layer 1 blockers: As5d blocks nut flush on 3-spade board; Ac5d does not
    blk_yes = analyze_blockers(["As", "5d"], ["9s", "7s", "3s", "Kd", "2c"], rank_class=9)
    blk_no = analyze_blockers(["Ac", "5d"], ["9s", "7s", "3s", "Kd", "2c"], rank_class=9)
    assert blk_yes["nut_flush_blocker"] is True and blk_yes["bluff_bonus"] > 0.04
    assert blk_no["nut_flush_blocker"] is False and blk_no["bluff_bonus"] == 0.0

    # End-to-end 3-layer advice with alpha/MDF exact check (bet $5 into $10 total = $5 pot before bet -> s=1.0 -> alpha=0.5, MDF=0.5)
    pool = build_bayesian_pool_profile({"fold_to_river_bet": {"k": 29, "n": 39}})
    res = advise(
        hero_cards=["Ks", "9s"],
        board_cards=["2c", "7s", "Kc", "6h", "Ts"],
        position="BTN",
        pot=10.0,
        bet_to_call=5.0,
        bayesian_pool=pool,
        seed=42,
    )
    assert res.three_layer is not None
    assert res.three_layer["layer1_gto"]["alpha"] == pytest.approx(0.5, abs=1e-3)
    assert res.three_layer["layer1_gto"]["mdf"] == pytest.approx(0.5, abs=1e-3)
    assert res.elapsed_ms < 200.0


def test_river_cfr_solver_exact_card_removal_and_nash_convergence() -> None:
    """Verify O(N) card-removal showdown matches O(N^2), EV(FOLD)==0, Nash convergence, and API."""
    from core.equity import parse_cards
    from core.river_solver import _build_river_range, _eval_showdown_ev, solve_river_cfr

    # 1. Exact O(N) vs naive O(N^2) card-removal showdown check (<1e-12 error)
    board = ["As", "Kd", "7s", "3s", "2c"]
    b_ints = parse_cards(board)
    oop = _build_river_range(board, b_ints, "top 25%", max_combos=55)
    ip = _build_river_range(board, b_ints, "top 25%", max_combos=55)
    w_ip = [c.weight for c in ip]

    fast_ev = _eval_showdown_ev(oop, ip, w_ip, 15.0, -5.0)
    for i, hc in enumerate(oop):
        naive = 0.0
        for oc, w in zip(ip, w_ip):
            if hc.c1 == oc.c1 or hc.c1 == oc.c2 or hc.c2 == oc.c1 or hc.c2 == oc.c2:
                continue
            if oc.treys_rank > hc.treys_rank:
                naive += w * 15.0
            elif oc.treys_rank < hc.treys_rank:
                naive += w * (-5.0)
            else:
                naive += w * 5.0
        assert fast_ev[i] == pytest.approx(naive, abs=1e-11)

    # 2. Blocker EV advantage on 3-spade River & low Nash exploitability
    board_flush = ["9s", "7s", "3s", "Kd", "2c"]
    r_blk = solve_river_cfr(
        hero_cards=["As", "5d"],
        board_cards=board_flush,
        pot=10.0,
        bet_size=7.5,
        hero_is_ip=True,
        spot="ip_after_check",
        iterations=160,
    )
    r_noblk = solve_river_cfr(
        hero_cards=["Ac", "5d"],
        board_cards=board_flush,
        pot=10.0,
        bet_size=7.5,
        hero_is_ip=True,
        spot="ip_after_check",
        iterations=160,
    )
    assert r_blk["convergence"]["exploitability_pct_pot"] < 0.5
    bet_ev_blk = next(a["ev_usd"] for a in r_blk["actions"] if a["action"].startswith("BET"))
    bet_ev_noblk = next(a["ev_usd"] for a in r_noblk["actions"] if a["action"].startswith("BET"))
    assert bet_ev_blk > bet_ev_noblk + 0.10

    # 3. API endpoints (/api/bayesian-pool and /api/river-solver) + EV(FOLD)==0 invariant
    bp_resp = client.get("/api/bayesian-pool")
    assert bp_resp.status_code == 200
    assert "metrics" in bp_resp.json()

    cfr_resp = client.post(
        "/api/river-solver",
        json={
            "hero_cards": ["Ks", "9s"],
            "board_cards": ["2c", "7s", "Kc", "6h", "Ts"],
            "pot": 11.38,
            "bet_size": 4.88,
            "hero_is_ip": True,
            "spot": "facing_bet",
            "iterations": 150,
        },
    )
    assert cfr_resp.status_code == 200
    cfr_data = cfr_resp.json()
    fold_act = next(a for a in cfr_data["actions"] if a["action"] == "FOLD")
    assert fold_act["ev_usd"] == pytest.approx(0.0)
    assert cfr_data["convergence"]["exploitability_pct_pot"] < 0.5


def test_short_stack_spr_protection_and_loss_xray(tmp_path) -> None:
    """Verify short-stack (<20 BB) prevents KQs 3bet/4bet traps and jams AKo cleanly."""
    from core.history_analyzer import analyze_hand_histories
    from core.history_store import HistoryStore

    # 1. With 12 BB, AKo facing CO open shoves All-in directly (no tiny 3-bet / flat trap)
    ak_short = advise(
        hero_cards=["Ac", "Kh"],
        board_cards=[],
        position="BB",
        pot=4.0,
        bet_to_call=1.5,
        preflop_scenario="vs_raise",
        stack_bb=12.0,
        seed=42,
    )
    assert ak_short.action == "RAISE"
    assert "All-in" in (ak_short.suggested_size_label or "")
    assert ak_short.suggested_size == pytest.approx(12.0)

    # 2. With 16 BB, KQs in BB facing BTN open flats cheaply instead of 3-bet/trapping 30% of stack
    kqs_short = advise(
        hero_cards=["Qc", "Kc"],
        board_cards=[],
        position="BB",
        pot=3.5,
        bet_to_call=1.0,
        preflop_scenario="vs_raise",
        stack_bb=16.0,
        seed=42,
    )
    assert kqs_short.action == "CALL"

    # 3. With 16 BB, KQs OOP facing a 4-bet committing >25% of stack makes disciplined FOLD
    kqs_4b = advise(
        hero_cards=["Qc", "Kc"],
        board_cards=[],
        position="BB",
        pot=12.75,
        bet_to_call=3.75,
        preflop_scenario="vs_3bet",
        stack_bb=15.6,
        seed=42,
    )
    assert kqs_4b.action == "FOLD"

    # 4. Loss X-Ray persists rake, jackpot, and stack depth cleanly in SQLite
    sample = """Poker Hand #HD999001: Hold'em No Limit ($0.5/$1) - 2026/12/26 14:00:00
Table 'NLHBronze38' 6-max Seat #2 is the button
Seat 1: Hero ($15 in chips)
Seat 2: vil1 ($100 in chips)
Seat 3: vil2 ($100 in chips)
vil2: posts small blind $0.5
Hero: posts big blind $1
*** HOLE CARDS ***
Dealt to Hero [Ah Ad]
vil1: raises $2 to $3
vil2: folds
Hero: raises $12 to $15 and is all-in
vil1: calls $12
*** FLOP *** [2c 7d 9s]
*** TURN *** [2c 7d 9s] [3h]
*** RIVER *** [2c 7d 9s 3h] [Kc]
*** SHOWDOWN ***
Hero collected $28.5 from pot
*** SUMMARY ***
Total pot $30.5 | Rake $1.5 | Jackpot $0.5 | Bingo $0 | Fortune $0 | Tax $0
"""
    rep = analyze_hand_histories([sample], table_profile="standard", iterations=200)
    store = HistoryStore(db_path=tmp_path / "xray.db")
    store.save_report(rep)
    summary = store.get_summary()
    xray = summary["loss_xray"]
    assert xray["rake_usd"] == pytest.approx(1.5)
    assert xray["jackpot_usd"] == pytest.approx(0.5)
    assert xray["total_fees_usd"] == pytest.approx(2.0)
    assert xray["by_stack"][0]["hands"] == 1  # <25 BB bucket


def test_dec26_audit_bugfixes_flop_air_3bet_allin_and_pool_profile() -> None:
    """Lock down all 6 engine/parser fixes uncovered in the 2026-12-26 forensic audit."""
    from core.history_analyzer import analyze_hand_histories

    # 1. Pure unpaired K-high / Q-high air with 0 draws MUST FOLD vs half-pot Flop bet
    kj_flop = advise(
        hero_cards=["Kc", "Jh"],
        board_cards=["Td", "6h", "4h"],
        position="MP",
        pot=9.90,
        bet_to_call=3.40,
        table_profile="standard",
        seed=42,
    )
    assert kj_flop.action == "FOLD"
    qj_flop = advise(
        hero_cards=["Jc", "Qc"],
        board_cards=["Kd", "3d", "2c"],
        position="BB",
        pot=6.75,
        bet_to_call=2.25,
        table_profile="standard",
        seed=42,
    )
    assert qj_flop.action == "FOLD"

    # 2. BB 3-Bet sizing must multiply villain's total open (not incremental $1 call!) + squeeze callers
    ak_bb_3bet = advise(
        hero_cards=["Ks", "As"],
        board_cards=[],
        position="BB",
        pot=5.0,
        bet_to_call=1.0,
        table_profile="standard",
        preflop_scenario="vs_raise",
        open_raise_to=2.0,
        seed=42,
    )
    assert ak_bb_3bet.action == "RAISE"
    assert ak_bb_3bet.suggested_size is not None and ak_bb_3bet.suggested_size >= 7.5

    # 3. Oversized 6.5 BB preflop open OOP with 44 in SB MUST FOLD (even under recreational profile)
    fours_sb = advise(
        hero_cards=["4s", "4d"],
        board_cards=[],
        position="SB",
        pot=9.0,
        bet_to_call=6.0,
        table_profile="recreational",
        preflop_scenario="vs_raise",
        open_raise_to=6.5,
        stack_bb=54.5,
        seed=42,
    )
    assert fours_sb.action == "FOLD"

    # 4. Posted missed blind in CO (pot=$3, 0 limpers) must NOT invent 2 phantom limpers ($5.50 open)
    sixes_co = advise(
        hero_cards=["6c", "6s"],
        board_cards=[],
        position="CO",
        pot=3.0,
        bet_to_call=0.0,
        table_profile="standard",
        preflop_scenario="rfi",
        limpers=0,
        seed=42,
    )
    assert sixes_co.action == "RAISE"
    assert sixes_co.suggested_size == pytest.approx(2.5)

    # 5. Calling an all-in shove (remaining stack <= bet_to_call) must NEVER be flagged as passive CALL vs RAISE
    aa_allin_hand = """Poker Hand #HD100301: Hold'em No Limit ($0.5/$1) - 2026/01/15 17:00:00
Table 'SampleTable4' 6-max Seat #4 is the button
Seat 1: p1 ($250 in chips)
Seat 2: p2 ($120 in chips)
Seat 3: p3 ($140 in chips)
Seat 4: p4 ($180 in chips)
Seat 5: vil ($80 in chips)
Seat 6: Hero ($50.71 in chips)
vil: posts small blind $0.5
Hero: posts big blind $1
*** HOLE CARDS ***
Dealt to Hero [As Ac]
p1: folds
p2: folds
p3: folds
p4: folds
vil: raises $2.5 to $3
Hero: raises $6 to $9
vil: calls $6
*** FLOP *** [5d 2s 9h]
vil: checks
Hero: bets $9
vil: calls $9
*** TURN *** [5d 2s 9h] [5h]
vil: checks
Hero: bets $11.88
vil: raises $53.4 to $65.28 and is all-in
Hero: calls $20.83 and is all-in
Uncalled bet ($32.57) returned to vil
*** RIVER *** [5d 2s 9h 5h] [Ad]
*** SHOWDOWN ***
Hero collected $95.42 from pot
*** SUMMARY ***
Total pot $101.42 | Rake $5 | Jackpot $1 | Bingo $0 | Fortune $0 | Tax $0
"""
    rep = analyze_hand_histories([aa_allin_hand], table_profile="standard", iterations=200)
    turn_call = rep["hands"][0]["decisions"][-1]
    assert turn_call["hero_action"] == "CALL"
    assert turn_call["bet_to_call"] == pytest.approx(20.83)
    assert turn_call["recommended_action"] == "CALL"
    assert turn_call["status"] == "ok"


def test_auditor_exact_outs_and_offline_trainer(tmp_path: Path) -> None:
    """Verify exact outs explainer, 7-point verdict coherence watchdog, and offline trainer drills."""
    from core.auditor import audit_verdict, explain_exact_outs
    from core.history_store import HistoryStore
    from core.trainer import generate_trainer_spot, grade_trainer_decision

    # 1. Exact outs: 9-out flush draw on Flop
    fd = explain_exact_outs(["8s", "5s"], ["As", "Jd", "2s"])
    assert fd is not None
    assert fd["total_outs"] == 9
    assert fd["flush_outs"] == 9
    assert fd["flush_suit"] == "s"
    assert 34.0 <= fd["by_river_pct"] <= 36.0
    assert "picas" in fd["summary_es"]

    # 2. Exact outs: OESD with dirty flush-completing cards flagged
    oesd = explain_exact_outs(["Ts", "9s"], ["8d", "7d", "2h"])
    assert oesd is not None
    assert oesd["straight_outs"] == 8
    assert sorted(oesd["dirty_cards"]) == ["6♦", "J♦"]
    assert "peligro de color" in oesd["summary_es"]

    # 3. Coherence auditor catches contradictions cleanly and passes live advise()
    bad_audit = audit_verdict(
        street="FLOP",
        action="FOLD",
        suggested_size=None,
        pot=10.0,
        bet_to_call=0.0,
        equity=0.35,
        pot_odds=0.0,
        ev_call=3.5,
        implied_odds_bonus=0.0,
        stack_bb=100.0,
        big_blind=1.0,
        explanation="Line 1\nLine 2",
    )
    assert bad_audit["ok"] is False
    assert any("CHECK" in msg for msg in bad_audit["issues"])

    live = advise(
        hero_cards=["Kc", "Jc"],
        board_cards=["6d", "Ah", "9c", "8c"],
        position="SB",
        pot=7.92,
        bet_to_call=1.92,
        seed=42,
    )
    assert live.audit is not None and live.audit["ok"] is True
    assert live.audit["checks_passed"] == 7
    assert live.outs_detail is not None and live.outs_detail["flush_outs"] == 9

    # 4. Offline trainer spot generation, grading, and SQLite mastery stats
    for mode in ("flop_turn_river", "facing_bet", "value_or_check", "preflop"):
        spot = generate_trainer_spot(mode=mode, big_blind=1.0, seed=7)
        assert len(spot["hero_cards"]) == 2
        assert len(spot["available_actions"]) >= 2
        graded = grade_trainer_decision(
            spot=spot,
            user_action=spot["available_actions"][0]["action"],
            iterations=400,
        )
        assert graded["audit"]["ok"] is True
        assert graded["best_action"] in {"FOLD", "CHECK", "CALL", "RAISE"}

    store = HistoryStore(db_path=tmp_path / "trainer_test.db")
    store.record_trainer_attempt(
        mode="facing_bet",
        category="turn_vs_bet",
        street="TURN",
        position="SB",
        hero_cards=["Kc", "Jc"],
        board_cards=["6d", "Ah", "9c", "8c"],
        pot=7.92,
        bet_to_call=1.92,
        user_action="CALL",
        best_action="CALL",
        is_correct=True,
    )
    st = store.get_trainer_stats()
    assert st["total_attempts"] == 1
    assert st["accuracy_pct"] == pytest.approx(100.0)
    assert st["current_streak"] == 1

    # 5. FastAPI /api/trainer/next smoke test (read-only, no DB writes)
    resp = client.get("/api/trainer/next?mode=value_or_check&big_blind=1.0")
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["spot"]["bet_to_call"] == 0.0
    assert "story_es" in payload["spot"]


def test_recorded_spots_sqlite_contrast_and_api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify manual session recording, deduplication, exact/deviation/input-diff contrast, and API endpoints."""
    import app as app_module
    from core.contrast import contrast_recorded_spots
    from core.history_analyzer import analyze_hand_histories
    from core.history_store import HistoryStore

    sample_txt = """Poker Hand #RC99001122: Hold'em No Limit ($0.50/$1.00) - 2026/12/27 19:00:00
Table 'StudyTable' 6-max Seat #1 is the button
Seat 1: Hero ($100.00 in chips)
Seat 2: Villain1 ($100.00 in chips)
Seat 3: Villain2 ($100.00 in chips)
Villain1: posts small blind $0.50
Villain2: posts big blind $1.00
*** HOLE CARDS ***
Dealt to Hero [As Ks]
Hero: raises $2.50 to $2.50
Villain1: folds
Villain2: calls $1.50
*** FLOP *** [Ad 9c 4s]
Villain2: bets $3.00
Hero: folds
Uncalled bet ($3.00) returned to Villain2
Villain2 collected $5.25 from pot
*** SUMMARY ***
Total pot $5.50 | Rake $0.25
"""

    report = analyze_hand_histories([sample_txt], table_profile="standard", iterations=300)
    store = HistoryStore(db_path=tmp_path / "contrast_test.db")
    store.save_report(report)

    spots_in = [
        # 1. Exact preflop match (reversed hero card order!) -> Hero followed RAISE
        {
            "id": "mob_1_PREFLOP",
            "recorded_at": "2026-12-27 19:00:05",
            "source": "mobile",
            "street": "PREFLOP",
            "position": "BTN",
            "big_blind": 1.0,
            "hero_cards": ["Ks", "As"],
            "board_cards": [],
            "pot": 1.5,
            "bet_to_call": 1.0,
            "recommended_action": "RAISE",
            "recommended_size": 2.5,
            "equity": 0.67,
            "pot_odds": 0.4,
            "note": "Apertura estándar",
        },
        # 2. Exact flop match with slightly wrong pot/pos entered -> Hero deviated (FOLD vs RAISE)
        {
            "id": "mob_1_FLOP",
            "recorded_at": "2026-12-27 19:00:25",
            "source": "mobile",
            "street": "FLOP",
            "position": "CO",  # wrong position recorded (real is BTN)
            "big_blind": 1.0,
            "hero_cards": ["As", "Ks"],
            "board_cards": ["4s", "Ad", "9c"],  # shuffled board order
            "pot": 20.0,  # wrong pot recorded (real is $8.50)
            "bet_to_call": 3.0,
            "recommended_action": "RAISE",
            "recommended_size": 9.0,
            "equity": 0.85,
            "pot_odds": 0.13,
            "note": "Me dio miedo un set",
        },
        # 3. Unmatched live/other-session hand
        {
            "id": "mob_2_PREFLOP",
            "recorded_at": "2026-12-27 19:10:00",
            "source": "mobile",
            "street": "PREFLOP",
            "position": "UTG",
            "big_blind": 1.0,
            "hero_cards": ["Qh", "Qd"],
            "board_cards": [],
            "pot": 1.5,
            "bet_to_call": 1.0,
            "recommended_action": "RAISE",
            "recommended_size": 2.5,
            "equity": 0.8,
            "pot_odds": 0.4,
            "note": "Partida en vivo",
        },
    ]

    saved = store.save_recorded_spots(spots_in)
    assert saved["saved_new"] == 3
    assert saved["total_recorded"] == 3

    # Deduplication/update check
    updated = store.save_recorded_spots([{**spots_in[0], "note": "Nota actualizada"}])
    assert updated["saved_new"] == 0
    assert updated["updated"] == 1
    assert updated["total_recorded"] == 3

    contrast = store.contrast_recorded_with_history()
    summary = contrast["summary"]
    assert summary["total_recorded"] == 3
    assert summary["matched_exact"] == 2
    assert summary["unmatched"] == 1
    assert summary["followed_count"] == 1
    assert summary["deviated_count"] == 1
    assert summary["adherence_pct"] == pytest.approx(50.0)
    assert summary["input_mismatch_count"] >= 1

    by_id = {it["spot_id"]: it for it in contrast["items"]}
    assert by_id["mob_1_PREFLOP"]["adherence"] == "followed"
    assert by_id["mob_1_FLOP"]["adherence"] == "deviated"
    assert any("Posición distinta" in d for d in by_id["mob_1_FLOP"]["input_diffs"])
    assert any("Bote distinto" in d for d in by_id["mob_1_FLOP"]["input_diffs"])
    assert by_id["mob_2_PREFLOP"]["match_type"] == "unmatched"

    # Direct verdict-change test
    direct = contrast_recorded_spots(
        [
            {
                "id": "vc_1",
                "street": "RIVER",
                "position": "BTN",
                "hero_cards": ["Ah", "Qd"],
                "board_cards": ["As", "Kd", "9c", "4h", "2s"],
                "pot": 10.0,
                "bet_to_call": 2.0,
                "big_blind": 1.0,
                "recommended_action": "CALL",
            }
        ],
        [
            {
                "hand_id": "H1",
                "street": "RIVER",
                "position": "BTN",
                "hero_cards": ["Qd", "Ah"],
                "board_cards": ["2s", "4h", "9c", "Kd", "As"],
                "pot": 10.0,
                "bet_to_call": 15.0,
                "big_blind": 1.0,
                "hero_action": "CALL",
                "recommended_action": "FOLD",
                "status": "leak",
            }
        ],
    )
    assert direct["summary"]["verdict_changed_count"] == 1
    assert direct["items"][0]["verdict_changed"] is True

    # API tests using isolated temp SQLite store (never touches user's data/poker_history.db)
    monkeypatch.setattr(app_module, "_HISTORY_STORE", store)
    r_get = client.get("/api/recorded")
    assert r_get.status_code == 200
    assert r_get.json()["total"] == 3

    r_ct = client.get("/api/contrast")
    assert r_ct.status_code == 200
    assert r_ct.json()["contrast"]["summary"]["matched_exact"] == 2

    r_del = client.delete("/api/recorded/mob_2_PREFLOP")
    assert r_del.status_code == 200
    assert r_del.json()["deleted"] is True
    assert r_del.json()["total"] == 2

    # Postflop opponents mismatch detection + preflop unopened-pot ($0 vs 1 BB) noise suppression
    v21_ct = contrast_recorded_spots(
        [
            {
                "id": "pf_clean",
                "street": "PREFLOP",
                "position": "BTN",
                "big_blind": 0.05,
                "num_opponents": 5,
                "hero_cards": ["As", "Ts"],
                "board_cards": [],
                "pot": 0.075,
                "bet_to_call": 0.0,
                "recommended_action": "RAISE",
            },
            {
                "id": "flop_opp_bug",
                "street": "FLOP",
                "position": "SB",
                "big_blind": 0.05,
                "num_opponents": 5,
                "hero_cards": ["Ks", "Qs"],
                "board_cards": ["5h", "Qc", "7c"],
                "pot": 1.0,
                "bet_to_call": 0.0,
                "recommended_action": "CHECK",
            },
        ],
        [
            {
                "hand_id": "H_PF",
                "street": "PREFLOP",
                "position": "BTN",
                "big_blind": 0.05,
                "num_opponents": 2,
                "hero_cards": ["Ts", "As"],
                "board_cards": [],
                "pot": 0.07,
                "bet_to_call": 0.05,
                "hero_action": "RAISE",
                "recommended_action": "RAISE",
                "status": "ok",
            },
            {
                "hand_id": "H_FLOP",
                "street": "FLOP",
                "position": "SB",
                "big_blind": 0.05,
                "num_opponents": 1,
                "hero_cards": ["Qs", "Ks"],
                "board_cards": ["7c", "Qc", "5h"],
                "pot": 1.0,
                "bet_to_call": 0.0,
                "hero_action": "CHECK",
                "recommended_action": "RAISE",
                "status": "minor",
            },
        ],
    )
    v21_by_id = {it["spot_id"]: it for it in v21_ct["items"]}
    assert v21_by_id["pf_clean"]["input_diffs"] == []  # No false $0 vs $0.05 noise!
    assert v21_ct["summary"]["opponents_mismatch_count"] == 1
    assert any("Rivales distintos" in d for d in v21_by_id["flop_opp_bug"]["input_diffs"])
    assert v21_by_id["flop_opp_bug"]["verdict_changed"] is True

    # Period filtering ("latest" / exact date) + loss_breakdown (errors vs clean variance)
    earlier_txt = sample_txt.replace("RC99001122", "RC88001100").replace("2026/12/27 19:00:00", "2026/12/26 15:00:00")
    store.save_report(analyze_hand_histories([earlier_txt], table_profile="standard", iterations=200))
    sum_all = store.get_summary("all")
    sum_latest = store.get_summary("latest")
    assert sum_all["hands_count"] == 2
    assert sum_latest["hands_count"] == 1
    assert sum_latest["period_active"] == "2026-12-27"
    assert len(sum_latest["available_dates"]) == 2
    assert "loss_breakdown" in sum_latest["loss_xray"]
    assert sum_latest["loss_xray"]["loss_breakdown"]["errors_hands"] + sum_latest["loss_xray"]["loss_breakdown"]["clean_hands"] == 1

    r_period = client.get("/api/history/summary?period=latest")
    assert r_period.status_code == 200
    assert r_period.json()["hands_count"] == 1
    assert r_period.json()["period_active"] == "2026-12-27"


def test_v22_four_profiles_ggpoker_ranges_confidence_and_js_sync() -> None:
    """Verify GGPoker 5%-rake recalibration, 4 profiles (standard/recreational/nit/maniac),
    Trust-the-Read read_confidence interpolation, and 1:1 parity with docs/ranges.js."""
    root = Path(__file__).resolve().parent.parent
    py_ranges = json.loads((root / "core" / "preflop_ranges.json").read_text(encoding="utf-8"))
    js_raw = (root / "docs" / "ranges.js").read_text(encoding="utf-8")
    js_json_str = js_raw.split("window.PREFLOP_RANGES = ", 1)[1].rstrip().rstrip(";")
    js_ranges = json.loads(js_json_str)
    assert py_ranges == js_ranges, "core/preflop_ranges.json and docs/ranges.js must match 1:1"

    valid_hands = set(_CANONICAL_COMBOS.keys())
    for fmt in ("6-max", "9-max"):
        for prof in ("standard", "recreational", "nit", "maniac"):
            assert prof in py_ranges["ranges"][fmt]
            for pos in ("UTG", "MP", "CO", "BTN", "SB", "BB"):
                slot = py_ranges["ranges"][fmt][prof][pos]
                for act in ("rfi", "call", "three_bet"):
                    assert len(slot[act]) > 0
                    assert set(slot[act]) <= valid_hands

    # Nit exploit: steal blinds wider from BTN (K7o opens vs Nit at 100% conf, folds at 50% low conf)
    btn_k7o_nit_full = advise(
        hero_cards=["Kh", "7d"], board_cards=[], position="BTN",
        pot=1.5, bet_to_call=1.0, table_profile="nit", read_confidence=1.0,
        preflop_scenario="rfi", seed=42,
    )
    btn_k7o_nit_low = advise(
        hero_cards=["Kh", "7d"], board_cards=[], position="BTN",
        pot=1.5, bet_to_call=1.0, table_profile="nit", read_confidence=0.5,
        preflop_scenario="rfi", seed=42,
    )
    assert btn_k7o_nit_full.action == "RAISE"
    assert btn_k7o_nit_low.action == "FOLD"
    assert btn_k7o_nit_low.read_confidence == pytest.approx(0.5)

    # Nit exploit: fold dominated offsuit AJo in CO facing Nit open (avoiding -80..-200 bb/100 bleed)
    co_ajo_nit = advise(
        hero_cards=["Ad", "Jc"], board_cards=[], position="CO",
        pot=4.0, bet_to_call=2.5, table_profile="nit", read_confidence=1.0,
        preflop_scenario="vs_raise", open_raise_to=2.5, seed=42,
    )
    assert co_ajo_nit.action == "FOLD"

    # Maniac exploit: BTN linear 3-Bet with ATo facing Maniac open
    btn_ato_maniac = advise(
        hero_cards=["Ad", "Ts"], board_cards=[], position="BTN",
        pot=4.0, bet_to_call=2.5, table_profile="maniac", read_confidence=1.0,
        preflop_scenario="vs_raise", open_raise_to=2.5, seed=42,
    )
    assert btn_ato_maniac.action == "RAISE"

    # Turn facing raise with second pair (JJ on Q946): folds cleanly vs Nit
    turn_nit = advise(
        hero_cards=["Jh", "Js"], board_cards=["Qs", "9c", "4d", "6s"], position="BTN",
        pot=32.0, bet_to_call=16.0, table_profile="nit", read_confidence=1.0,
        facing_raise=True, hand_history=["pf_raise"], seed=42,
    )
    assert turn_nit.action == "FOLD"

    # API accepts nit/maniac + read_confidence
    api_r = client.post(
        "/api/advise",
        json={
            "hero_cards": ["Ad", "Jc"], "board_cards": [], "position": "CO",
            "pot": 4.0, "bet_to_call": 2.5, "table_profile": "nit",
            "preflop_scenario": "vs_raise", "read_confidence": 0.75,
        },
    )
    assert api_r.status_code == 200
    assert api_r.json()["action"] == "FOLD"
    assert api_r.json()["read_confidence"] == pytest.approx(0.75)


def test_v22_river_cfr_node_locking_and_size_comparison() -> None:
    """Verify River CFR+ Node Locking shifts Hero strategy rationally across Nit/Maniac/Pagador + size compare."""
    from core.river_solver import solve_river_cfr

    # Medium bluff-catcher (second pair Kd Td on Ah Ks 8c 4d 2s) facing River bet:
    # vs Nit (almost zero bluffs) -> folds much more than vs Maniac (heavy over-bluffing)!
    res_nit = solve_river_cfr(
        hero_cards=["Kd", "Td"],
        board_cards=["Ah", "Ks", "8c", "4d", "2s"],
        pot=20.0, bet_size=14.0, hero_is_ip=True, spot="facing_bet",
        oop_range="top 30%", ip_range="top 28%",
        villain_lock="nit", lock_trust=1.0, iterations=120,
    )
    res_man = solve_river_cfr(
        hero_cards=["Kd", "Td"],
        board_cards=["Ah", "Ks", "8c", "4d", "2s"],
        pot=20.0, bet_size=14.0, hero_is_ip=True, spot="facing_bet",
        oop_range="top 30%", ip_range="top 28%",
        villain_lock="maniac", lock_trust=1.0, iterations=120,
    )
    nit_call_act = next(a for a in res_nit["actions"] if a["action"].startswith("CALL"))
    man_call_act = next(a for a in res_man["actions"] if a["action"].startswith("CALL"))
    assert res_nit["villain_lock"] == "nit"
    assert nit_call_act["freq"] < 0.05 and nit_call_act["ev_usd"] < -5.0, f"Expected unprofitable call vs Nit, got {nit_call_act}"
    assert man_call_act["freq"] > 0.70 and man_call_act["ev_usd"] > 0.0, f"Expected profitable call vs Maniac, got {man_call_act}"

    # Multi-size comparison when Hero can bet (strong top set in IP after OOP check)
    res_cmp = solve_river_cfr(
        hero_cards=["As", "Ad"],
        board_cards=["Ah", "9c", "5d", "2s", "7h"],
        pot=20.0, bet_size=13.2, effective_stack=40.0, hero_is_ip=True,
        spot="ip_after_check", villain_lock="recreational", lock_trust=1.0,
        compare_sizes=True, iterations=100,
    )
    assert res_cmp["size_comparison"] is not None
    assert len(res_cmp["size_comparison"]) >= 3
    # Sorted descending by bet_ev_usd
    evs = [row["bet_ev_usd"] for row in res_cmp["size_comparison"]]
    assert evs == sorted(evs, reverse=True)


def test_v22_rival_radar_trainer_reads_and_gtopen_bridge(tmp_path: Path) -> None:
    """Verify individual rival classification, Rival Radar in SQLite, rival_reads trainer mode,
    and optional local GTOpen bridge (offline + mock live server + SQLite study persistence)."""
    from http.server import BaseHTTPRequestHandler, HTTPServer
    import threading
    from core.bayesian_exploit import classify_individual_player
    from core.gtopen_bridge import check_gtopen_status, solve_spot_with_gtopen
    from core.history_analyzer import build_rival_radar
    from core.history_store import HistoryStore
    from core.trainer import generate_trainer_spot, grade_trainer_decision

    # 1. Individual player classification
    nit_cls = classify_individual_player(hands=30, vpip_k=3, pfr_k=3, limp_k=0)
    fish_cls = classify_individual_player(hands=30, vpip_k=14, pfr_k=4, limp_k=8, fold_flop_k=2, fold_flop_n=6)
    man_cls = classify_individual_player(hands=30, vpip_k=16, pfr_k=11, limp_k=1)
    assert nit_cls["profile"] == "nit"
    assert fish_cls["profile"] == "recreational"
    assert fish_cls["postflop_tag"] == "No se tira en Flop"
    assert man_cls["profile"] == "maniac"

    radar = build_rival_radar(
        [{"rival_id": "nit_9991", "hands": 1, "vpip": 1 if i < 2 else 0, "pfr": 1 if i < 2 else 0, "contested_net_usd": -2.0} for i in range(20)]
        + [{"rival_id": "fish_8882", "hands": 1, "vpip": 1 if i < 10 else 0, "pfr": 1 if i < 2 else 0, "limp": 1 if i < 6 else 0, "contested_net_usd": 3.0} for i in range(20)]
    )
    assert radar["classified_count"] == 2
    assert radar["by_profile"]["nit"]["rivals"] == 1
    assert radar["by_profile"]["recreational"]["rivals"] == 1

    # 2. Rival-reads trainer mode
    spot = generate_trainer_spot(mode="rival_reads", big_blind=1.0, seed=7)
    assert spot["mode"] == "rival_reads"
    assert len(spot["rival_cues_es"]) == 3
    graded = grade_trainer_decision(spot=spot, user_action="FOLD", iterations=400)
    assert "Era un rival" in (graded["real_history_note"] or "")

    # 3. GTOpen bridge offline resilience
    off = check_gtopen_status(base_url="http://127.0.0.1:19999", timeout=0.25)
    assert off["online"] is False
    assert "GTOpen no está encendido" in off["message_es"]

    # 4. GTOpen bridge end-to-end against mock local HTTP server
    captured: dict = {}

    class MockGTOpen(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args) -> None:  # noqa: A002
            return

        def _send(self, obj: dict, code: int = 200) -> None:
            raw = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            if self.path == "/api/version":
                self._send({"version": "1.90.0", "date": "2026-12-28"})
            elif self.path == "/api/status":
                self._send({"running": False, "iterations": 120, "exploitability": 0.28})
            else:
                self._send({}, 404)

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            if self.path == "/api/spot":
                captured["spot"] = body
                self._send({"ok": True})
            elif self.path == "/api/solve":
                captured["solve"] = body
                self._send({"ok": True})
            elif self.path == "/api/node":
                self._send({
                    "actions": ["Check", "Bet 33%", "Bet 75%"],
                    "hands": [
                        {"hand": "AsKs", "strategy": [0.15, 0.25, 0.60], "evs": [4.20, 4.55, 5.10], "ev": 4.95}
                    ],
                })
            else:
                self._send({"ok": True})

    srv = HTTPServer(("127.0.0.1", 0), MockGTOpen)
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        base = f"http://127.0.0.1:{port}"
        st = check_gtopen_status(base_url=base)
        assert st["online"] is True
        assert st["version"] == "1.90.0"

        study = solve_spot_with_gtopen(
            hero_cards=["As", "Ks"],
            board_cards=["Qs", "Jd", "4s"],
            pot=12.0,
            effective_stack=94.0,
            big_blind=1.0,
            position="BTN",
            hero_is_ip=True,
            villain_profile="nit",
            trust=0.75,
            hero_real_action="CHECK",
            base_url=base,
        )
        assert captured["spot"]["rake_pct"] == 5.0
        assert captured["spot"]["rake_cap"] == 3.0
        assert study["recommended_action"] == "Bet 75%"
        assert study["hero_ev"] == pytest.approx(4.95)
        assert "APOSTAR" in study["recommended_es"]

        store = HistoryStore(tmp_path / "gtopen_test.db")
        store.save_gtopen_study(study)
        saved = store.list_gtopen_studies(limit=10)
        assert len(saved) == 1
        assert saved[0]["recommended_action"] == "Bet 75%"
    finally:
        srv.shutdown()
        srv.server_close()

    # FastAPI bridge status endpoint returns cleanly even when offline
    g_st = client.get("/api/gtopen/status")
    assert g_st.status_code == 200
    assert "online" in g_st.json()


def test_v25_live_button_orders_plan_b_voice_and_mobile_pwa() -> None:
    """Verify 1:1 GGPoker button orders, pre-computed Plan B vs re-raises, /mobile/ PWA mount,
    and Node.js parity for docs/engine.js (including Spanish voice command parsing)."""
    import shutil
    import subprocess

    # 1. Preflop RFI open -> PULSA 2.5 BB + Plan B vs 3-Bet
    aa_rfi = advise(
        hero_cards=["As", "Ah"],
        board_cards=[],
        position="BTN",
        pot=0.15,
        bet_to_call=0.10,
        big_blind=0.10,
        preflop_scenario="rfi",
        seed=42,
    )
    assert aa_rfi.action == "RAISE"
    assert aa_rfi.button_order["headline_es"] == "PULSA 2.5 BB"
    assert aa_rfi.plan_b is not None
    assert aa_rfi.plan_b["normal_action"] == "RAISE"
    assert aa_rfi.plan_b["allin_action"] == "RAISE"
    assert "RESUBE" in aa_rfi.plan_b["summary_es"]

    aqs_rfi = advise(
        hero_cards=["As", "Qs"],
        board_cards=[],
        position="BTN",
        pot=0.15,
        bet_to_call=0.10,
        big_blind=0.10,
        preflop_scenario="rfi",
        seed=42,
    )
    assert aqs_rfi.action == "RAISE"
    assert aqs_rfi.plan_b is not None
    assert aqs_rfi.plan_b["normal_action"] == "CALL"
    assert aqs_rfi.plan_b["allin_action"] == "FOLD"
    assert "SOLO PAGA" in aqs_rfi.plan_b["summary_es"]

    # Preflop 3-Bet -> SUBE 3x
    aks_3bet = advise(
        hero_cards=["As", "Ks"],
        board_cards=[],
        position="BTN",
        pot=0.40,
        bet_to_call=0.25,
        big_blind=0.10,
        preflop_scenario="vs_raise",
        seed=42,
    )
    assert aks_3bet.action == "RAISE"
    assert aks_3bet.button_order["headline_es"] == "SUBE 3x"
    assert aks_3bet.plan_b is not None

    # 2. Postflop c-bet button buckets (25% / 50% / 75% / 100%) + Plan B discipline (Baluga)
    overpair_flop = advise(
        hero_cards=["Ks", "Kh"],
        board_cards=["9c", "5d", "2s"],
        position="BTN",
        pot=0.65,
        bet_to_call=0.0,
        big_blind=0.10,
        seed=42,
    )
    assert overpair_flop.action == "RAISE"
    assert overpair_flop.button_order["headline_es"] in {"PULSA 50%", "PULSA 75%"}
    assert overpair_flop.button_order["pot_pct_bucket"] in {50, 75}
    assert overpair_flop.plan_b is not None
    assert overpair_flop.plan_b["normal_action"] == "CALL"
    assert overpair_flop.plan_b["allin_action"] == "FOLD"

    set_flop = advise(
        hero_cards=["9s", "9h"],
        board_cards=["9c", "5d", "2s"],
        position="BTN",
        pot=0.65,
        bet_to_call=0.0,
        big_blind=0.10,
        seed=42,
    )
    assert set_flop.action == "RAISE"
    assert set_flop.plan_b is not None
    assert set_flop.plan_b["normal_action"] == "RAISE"
    assert set_flop.plan_b["allin_action"] == "CALL"

    # 3. FastAPI /api/advise includes button_order & plan_b, and /mobile/ serves docs/index.html
    api_res = client.post(
        "/api/advise",
        json={
            "hero_cards": ["As", "Qs"],
            "board_cards": ["Ac", "8c", "8s"],
            "position": "BTN",
            "pot": 0.55,
            "bet_to_call": 0.0,
            "big_blind": 0.10,
            "num_opponents": 1,
        },
    )
    assert api_res.status_code == 200
    body = api_res.json()
    assert body["button_order"]["headline_es"].startswith("PULSA ")
    assert body["plan_b"] is not None
    assert body["elapsed_ms"] < 200.0

    mob_res = client.get("/mobile/")
    assert mob_res.status_code == 200
    assert "planBBox" in mob_res.text
    assert "btnVoiceToggle" in mob_res.text

    # 4. Full JS engine parity (button_order, plan_b, parseVoiceCommand)
    node_bin = shutil.which("node")
    if node_bin:
        repo_dir = Path(__file__).resolve().parent.parent
        js_check = (
            "global.window = global;"
            "require('./docs/ranges.js');"
            "const PE = require('./docs/engine.js');"
            "const adv = PE.createAdvisor(global.PREFLOP_RANGES);"
            "const r1 = adv.advise({hero_cards:['As','Qs'],board_cards:[],position:'BTN',pot:0.15,bet_to_call:0.10,big_blind:0.10,preflop_scenario:'rfi',seed:42});"
            "const r2 = adv.advise({hero_cards:['Ks','Kh'],board_cards:['9c','5d','2s'],position:'BTN',pot:0.65,bet_to_call:0,big_blind:0.10,seed:42});"
            "const v1 = PE.parseVoiceCommand('nueva cinco jugadores boton diez ocho de diamantes subieron');"
            "const v2 = PE.parseVoiceCommand('dos rivales par de reyes pica diamante setenta y cinco por ciento');"
            "const v3 = PE.parseVoiceCommand('me resubieron borrar ultima rival pagador');"
            "console.log(JSON.stringify({r1_bo:r1.button_order,r1_pb:r1.plan_b,r2_bo:r2.button_order,r2_pb:r2.plan_b,v1,v2,v3}));"
        )
        proc = subprocess.run(
            [node_bin, "-e", js_check],
            cwd=str(repo_dir),
            capture_output=True,
            text=True,
            check=True,
        )
        js_out = json.loads(proc.stdout.strip())
        assert js_out["r1_bo"]["headline_es"] == "PULSA 2.5 BB"
        assert js_out["r1_pb"]["normal_action"] == "CALL"
        assert js_out["r2_bo"]["pot_pct_bucket"] in {50, 75}
        assert js_out["r2_pb"]["normal_action"] == "CALL" and js_out["r2_pb"]["allin_action"] == "FOLD"
        assert js_out["v1"]["resetHand"] is True
        assert js_out["v1"]["seats"] == 5
        assert js_out["v1"]["position"] == "BTN"
        assert js_out["v1"]["cards"] == ["Td", "8d"]
        assert js_out["v1"]["actionIntent"] == "raise"
        assert js_out["v2"]["opponents"] == 2
        assert js_out["v2"]["cards"] == ["Ks", "Kd"]
        assert js_out["v2"]["actionIntent"] == "p75"
        assert js_out["v3"]["actionIntent"] == "reraise"
        assert js_out["v3"]["undoCard"] is True
        assert js_out["v3"]["profile"] == "recreational"


def test_v26_native_windows_voice_and_plain_spanish_odds_meter() -> None:
    """Verify offline Windows System.Speech voice endpoints, suitless pair/combo voice parsing, and plain-Spanish odds meter UI."""
    import json
    import shutil
    import subprocess
    import sys

    from fastapi.testclient import TestClient
    from app import app

    client = TestClient(app)

    # 1. Verify plain-Spanish visual comparison meter in PC & Mobile UI
    pc_html = client.get("/").text
    mob_html = client.get("/mobile/").text
    assert "Chance que te Exige" in pc_html
    assert "potOddsFlag" in pc_html
    assert "shortfallBar" in pc_html
    assert "/api/voice/start" in pc_html
    assert "Tu chance" in mob_html
    assert "Te exige" in mob_html
    assert "potOddsFlag" in mob_html

    # 2. Verify suitless pocket pair & suited/offsuit combo voice parsing in engine.js
    node_bin = shutil.which("node")
    if node_bin:
        repo_dir = Path(__file__).resolve().parent.parent
        js_check = (
            "const PE = require('./docs/engine.js');"
            "const p1 = PE.parseVoiceCommand('par de ochos');"
            "const p2 = PE.parseVoiceCommand('as dama mismo palo');"
            "const p3 = PE.parseVoiceCommand('as rey distinto palo');"
            "const p4 = PE.parseVoiceCommand('borrar');"
            "const p5 = PE.parseVoiceCommand('borrar mesa');"
            "console.log(JSON.stringify({p1,p2,p3,p4,p5}));"
        )
        proc = subprocess.run(
            [node_bin, "-e", js_check],
            cwd=str(repo_dir),
            capture_output=True,
            text=True,
            check=True,
        )
        parsed = json.loads(proc.stdout.strip())
        assert parsed["p1"]["autoPairRank"] == "8"
        assert parsed["p2"]["autoCombo"] == {"r1": "A", "r2": "Q", "suited": True}
        assert parsed["p3"]["autoCombo"] == {"r1": "A", "r2": "K", "suited": False}
        assert parsed["p4"]["undoCard"] is True and parsed["p4"]["clearBoard"] is False
        assert parsed["p5"]["clearBoard"] is True and parsed["p5"]["undoCard"] is False

    # 3. Verify offline Windows SpeechRecognitionEngine grammar pipeline via FastAPI endpoints
    if sys.platform == "win32":
        st_res = client.post("/api/voice/start", json={"use_mic": False})
        assert st_res.status_code == 200
        st = st_res.json()
        try:
            if st.get("ok"):
                e1 = client.post("/api/voice/emulate", json={"phrase": "as de picas dama de corazones"}).json()
                assert e1["ok"] is True and e1["matched"] is True
                assert e1["event"]["text"] == "as de picas dama de corazones"

                e2 = client.post("/api/voice/emulate", json={"phrase": "par de ochos"}).json()
                assert e2["ok"] is True and e2["matched"] is True
                assert e2["event"]["text"] == "par de ochos"

                e3 = client.post("/api/voice/emulate", json={"phrase": "as trebol ocho trebol dos picas"}).json()
                assert e3["ok"] is True and e3["matched"] is True
                assert e3["event"]["text"] == "as trebol ocho trebol dos picas"

                polled = client.get("/api/voice/events?after=0").json()
                assert len(polled["events"]) >= 3
        finally:
            stop_res = client.post("/api/voice/stop")
            assert stop_res.status_code == 200
            assert stop_res.json()["running"] is False


def test_v27_voice_mano_pot_call_decimals_and_remaining_rivals() -> None:
    """Verify 'mano' -> resetHand, spoken whole/decimal 'bote' & 'call', and remaining rivals voice commands."""
    import json
    import shutil
    import subprocess
    import sys

    from fastapi.testclient import TestClient
    from app import app

    client = TestClient(app)

    # 1. Node.js voice parser parity across integers, decimals, implicit cents, mano vs mano a mano, and remaining rivals
    node_bin = shutil.which("node")
    if node_bin:
        repo_dir = Path(__file__).resolve().parent.parent
        js_check = (
            "const PE = require('./docs/engine.js');"
            "const out = {"
            "  mano: PE.parseVoiceCommand('mano'),"
            "  manoCards: PE.parseVoiceCommand('mano as de picas rey de corazones'),"
            "  headsUp: PE.parseVoiceCommand('mano a mano'),"
            "  potInt: PE.parseVoiceCommand('bote doce'),"
            "  potHundreds: PE.parseVoiceCommand('bote doscientos cincuenta'),"
            "  potDotWords: PE.parseVoiceCommand('bote dos punto cinco'),"
            "  potCommaWords: PE.parseVoiceCommand('bote dos coma cuarenta y cinco'),"
            "  potDigitFrac: PE.parseVoiceCommand('bote uno punto cero cinco'),"
            "  potConCents: PE.parseVoiceCommand('bote dos con cincuenta'),"
            "  potImplicitCents: PE.parseVoiceCommand('bote cero cincuenta y cinco'),"
            "  potYMedio: PE.parseVoiceCommand('bote tres y medio'),"
            "  potLiteral: PE.parseVoiceCommand('bote 2,45'),"
            "  callCol: PE.parseVoiceCommand('col uno punto veinte'),"
            "  callDigit: PE.parseVoiceCommand('call 1.25'),"
            "  callImplicit: PE.parseVoiceCommand('pagar uno cincuenta'),"
            "  callFree: PE.parseVoiceCommand('call gratis'),"
            "  bothOneBreath: PE.parseVoiceCommand('bote cuatro y col uno punto cinco'),"
            "  potPlusCard: PE.parseVoiceCommand('bote dos ocho de trebol'),"
            "  riv1: PE.parseVoiceCommand('queda uno'),"
            "  riv2a: PE.parseVoiceCommand('rivales dos'),"
            "  riv2b: PE.parseVoiceCommand('quedan dos rivales'),"
            "  riv2c: PE.parseVoiceCommand('quedamos tres'),"
            "  riv3a: PE.parseVoiceCommand('quedan tres'),"
            "  riv3b: PE.parseVoiceCommand('rivales cuatro')"
            "};"
            "console.log(JSON.stringify(out));"
        )
        proc = subprocess.run(
            [node_bin, "-e", js_check],
            cwd=str(repo_dir),
            capture_output=True,
            text=True,
            check=True,
        )
        p = json.loads(proc.stdout.strip())
        assert p["mano"]["resetHand"] is True and p["mano"]["opponents"] is None
        assert p["manoCards"]["resetHand"] is True and p["manoCards"]["cards"] == ["As", "Kh"]
        assert p["headsUp"]["resetHand"] is False and p["headsUp"]["opponents"] == 1
        assert p["potInt"]["potAmount"] == 12
        assert p["potHundreds"]["potAmount"] == 250
        assert p["potDotWords"]["potAmount"] == 2.5 and p["potDotWords"]["actionIntent"] is None
        assert p["potCommaWords"]["potAmount"] == 2.45
        assert p["potDigitFrac"]["potAmount"] == 1.05
        assert p["potConCents"]["potAmount"] == 2.5 and p["potConCents"]["actionIntent"] is None
        assert p["potImplicitCents"]["potAmount"] == 0.55 and p["potImplicitCents"]["actionIntent"] is None
        assert p["potYMedio"]["potAmount"] == 3.5
        assert p["potLiteral"]["potAmount"] == 2.45
        assert p["callCol"]["callAmount"] == 1.2
        assert p["callDigit"]["callAmount"] == 1.25
        assert p["callImplicit"]["callAmount"] == 1.5 and p["callImplicit"]["actionIntent"] is None
        assert p["callFree"]["callAmount"] == 0
        assert p["bothOneBreath"]["potAmount"] == 4 and p["bothOneBreath"]["callAmount"] == 1.5
        assert p["potPlusCard"]["potAmount"] == 2 and p["potPlusCard"]["cards"] == ["8c"]
        assert p["riv1"]["opponents"] == 1
        assert p["riv2a"]["opponents"] == 2
        assert p["riv2b"]["opponents"] == 2
        assert p["riv2c"]["opponents"] == 2
        assert p["riv3a"]["opponents"] == 3
        assert p["riv3b"]["opponents"] == 3

        # Verify 1:1 parity with parsePcVoiceCommand embedded inside static/index.html
        pc_src = (repo_dir / "static" / "index.html").read_text(encoding="utf-8")
        start_marker = "const _PC_VOICE_RANK ="
        end_marker = "const btnVoiceToggle ="
        s_idx = pc_src.index(start_marker)
        e_idx = pc_src.index(end_marker, s_idx)
        pc_voice_js = pc_src[s_idx:e_idx] + "\nmodule.exports = { parsePcVoiceCommand };"
        parity_js = (
            "const PE = require('./docs/engine.js');"
            "const vm = require('vm');"
            "const m = { exports: {} };"
            f"const code = {json.dumps(pc_voice_js)};"
            "vm.runInNewContext(code, { module: m, exports: m.exports });"
            "const phrases = ['mano','mano a mano','bote doce','bote dos punto cinco','bote dos coma cuarenta y cinco',"
            "'bote uno punto cero cinco','bote dos con cincuenta','bote cero cincuenta y cinco','bote tres y medio',"
            "'col uno punto veinte','call 1.25','pagar uno cincuenta','call gratis','bote cuatro y col uno punto cinco',"
            "'bote dos ocho de trebol','queda uno','rivales dos','quedan tres','quedamos tres'];"
            "for (const ph of phrases) {"
            "  const a = JSON.stringify(PE.parseVoiceCommand(ph));"
            "  const b = JSON.stringify(m.exports.parsePcVoiceCommand(ph));"
            "  if (a !== b) { throw new Error('Mismatch on ' + ph + ': ' + a + ' vs ' + b); }"
            "}"
            "console.log('PARITY_OK');"
        )
        proc2 = subprocess.run(
            [node_bin, "-e", parity_js],
            cwd=str(repo_dir),
            capture_output=True,
            text=True,
            check=True,
        )
        assert proc2.stdout.strip() == "PARITY_OK"

    # 2. Offline Windows SpeechRecognitionEngine grammar emulation for every new spoken command
    if sys.platform == "win32":
        st = client.post("/api/voice/start", json={"use_mic": False}).json()
        try:
            err_msg = str(st.get("error") or "")
            # Must NEVER fail to spawn or parse the PowerShell worker (only skip if OS lacks an es-* recognizer)
            assert "WinError" not in err_msg and "No se pudo iniciar" not in err_msg, f"Voice worker launch failed: {st}"
            if not st.get("ok"):
                assert "Instala el idioma Español" in err_msg, f"Unexpected voice worker error: {st}"
            if st.get("ok"):
                phrases = [
                    "mano",
                    "bote doce",
                    "bote dos punto cinco",
                    "bote dos coma cuarenta y cinco",
                    "bote dos cincuenta",
                    "bote tres y medio",
                    "col uno punto veinte",
                    "call cero cincuenta",
                    "pagar uno veinticinco",
                    "bote cuatro y col uno punto cinco",
                    "rivales dos",
                    "quedan tres",
                    "queda un rival",
                ]
                for ph in phrases:
                    em = client.post("/api/voice/emulate", json={"phrase": ph}).json()
                    assert em["ok"] is True and em["matched"] is True, f"Windows grammar failed on: {ph!r} -> {em}"
        finally:
            client.post("/api/voice/stop")


def test_v28_one_click_pokercraft_zip_downloads_and_session_date_contrast(tmp_path: Path) -> None:
    """Verify PokerCraft .zip in-memory extraction, ~/Downloads scanner, and latest-session date contrast filtering."""
    import base64
    import io
    import zipfile

    from fastapi.testclient import TestClient
    from app import app, scan_ggpoker_downloads
    from core.history_analyzer import analyze_hand_histories
    from core.history_store import HistoryStore

    sample_gg = """Poker Hand #HD900001: Hold'em No Limit ($0.02/$0.05) - 2026/12/30 22:15:00
Table 'NLHYellow1' 6-max Seat #1 is the button
Seat 1: Hero ($5.00 in chips)
Seat 2: v1 ($5.00 in chips)
Seat 3: v2 ($5.00 in chips)
v1: posts small blind $0.02
v2: posts big blind $0.05
*** HOLE CARDS ***
Dealt to Hero [As Ks]
Hero: raises $0.10 to $0.15
v1: folds
v2: folds
Uncalled bet ($0.10) returned to Hero
*** SHOWDOWN ***
Hero collected $0.12 from pot
*** SUMMARY ***
Total pot $0.12 | Rake $0
"""

    # 1. Build a simulated Downloads directory with an unrelated .txt/.zip and a PokerCraft .zip
    dl_dir = tmp_path / "Downloads"
    dl_dir.mkdir()
    (dl_dir / "notes.txt").write_text("unrelated file", encoding="utf-8")
    unrelated_zip = dl_dir / "photos.zip"
    with zipfile.ZipFile(unrelated_zip, "w") as zf:
        zf.writestr("readme.txt", "no poker hands here")

    pc_zip = dl_dir / "000001a2-test.zip"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("GG20261230-2215 - NLHYellow1.txt", sample_gg)
    zip_bytes = buf.getvalue()
    pc_zip.write_bytes(zip_bytes)

    sources, raw_texts = scan_ggpoker_downloads(dl_dir)
    assert len(sources) == 1 and "000001a2-test.zip" in sources[0]
    assert len(raw_texts) == 1 and "HD900001" in raw_texts[0]

    # 2. Direct .zip Base64 upload on /api/analyze-history (save_to_db=False so live DB stays untouched)
    client = TestClient(app)
    res = client.post(
        "/api/analyze-history",
        json={
            "files": [],
            "zips": [{"name": "000001a2-test.zip", "content_b64": base64.b64encode(zip_bytes).decode("ascii")}],
            "save_to_db": False,
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["hands_count"] == 1

    # 3. Latest-session date isolation in HistoryStore.contrast_recorded_with_history
    store = HistoryStore(tmp_path / "contrast_dates.db")
    store.save_report(analyze_hand_histories([sample_gg], iterations=150))
    store.save_recorded_spots(
        [
            {
                "id": "old_day",
                "recorded_at": "2026-12-27 20:00:00",
                "source": "mobile",
                "street": "PREFLOP",
                "position": "BTN",
                "big_blind": 0.05,
                "hero_cards": ["7s", "2d"],
                "board_cards": [],
                "pot": 0.07,
                "bet_to_call": 0.0,
                "recommended_action": "FOLD",
            },
            {
                "id": "today_spot",
                "recorded_at": "2026-12-30 22:15:02",
                "source": "pc",
                "street": "PREFLOP",
                "position": "BTN",
                "big_blind": 0.05,
                "hero_cards": ["As", "Ks"],
                "board_cards": [],
                "pot": 0.07,
                "bet_to_call": 0.0,
                "recommended_action": "RAISE",
            },
        ]
    )
    ct_latest = store.contrast_recorded_with_history(recorded_date="latest")
    assert ct_latest["active_date"] == "2026-12-30"
    assert len(ct_latest["available_dates"]) == 2
    assert ct_latest["summary"]["total_recorded"] == 1
    assert ct_latest["summary"]["matched_exact"] == 1
    assert ct_latest["summary"]["followed_count"] == 1

    ct_all = store.contrast_recorded_with_history(recorded_date="all")
    assert ct_all["summary"]["total_recorded"] == 2


def test_v29_money_evaluation_walkie_gate_and_natural_narration(tmp_path: Path) -> None:
    """Verify 4-card $ & opportunity evaluation, JS/PC 1:1 natural narration parity, 'a' vs 'ka', and walkie-talkie gate."""
    import json
    import shutil
    import subprocess
    import sys

    from fastapi.testclient import TestClient
    from app import app
    from core.contrast import contrast_recorded_spots
    from core.history_store import HistoryStore

    # 1. Python 4-card Money & Opportunity Evaluation (including multi-street hand_uid + unlucky_clean separation)
    recorded_spots = [
        # Hand 1: Multi-street (PREFLOP -> FLOP), Hero played well and won +$1.85 in .txt
        {
            "id": "h1_PREFLOP",
            "hand_uid": "h1",
            "recorded_at": "2026-12-31 12:00:00",
            "source": "pc",
            "street": "PREFLOP",
            "position": "BTN",
            "big_blind": 0.10,
            "hero_cards": ["Ah", "Qs"],
            "board_cards": [],
            "pot": 0.15,
            "bet_to_call": 0.0,
            "recommended_action": "RAISE",
            "recommended_size": 0.25,
            "story_steps": ["🃏 A♥ Q♠", "💵 Gratis ($0)"],
            "user_action": None,  # Auto-deduced because FLOP follows in same hand_uid!
        },
        {
            "id": "h1_FLOP",
            "hand_uid": "h1",
            "recorded_at": "2026-12-31 12:00:12",
            "source": "pc",
            "street": "FLOP",
            "position": "BTN",
            "big_blind": 0.10,
            "hero_cards": ["Ah", "Qs"],
            "board_cards": ["Ac", "7d", "2s"],
            "pot": 0.55,
            "bet_to_call": 0.0,
            "recommended_action": "RAISE",
            "recommended_size": 0.30,
            "equity": 0.84,
            "pot_odds": 0.0,
            "story_steps": ["🃏 A♣ 7♦ 2♠", "👥 1 rival"],
            "user_action": None,
        },
        # Hand 2: Costly mistake (called bad spot vs $0.60 bet and lost -$0.85)
        {
            "id": "h2_RIVER",
            "hand_uid": "h2",
            "recorded_at": "2026-12-31 12:02:00",
            "source": "pc",
            "street": "RIVER",
            "position": "CO",
            "big_blind": 0.10,
            "hero_cards": ["Kh", "9h"],
            "board_cards": ["As", "Td", "9c", "4s", "2d"],
            "pot": 1.40,
            "bet_to_call": 0.60,
            "recommended_action": "FOLD",
            "equity": 0.16,
            "pot_odds": 0.30,
            "ev_call": -0.28,
        },
        # Hand 3: Clean play but unlucky variance (AA cracked for -$2.00 -> must NOT count as mistake!)
        {
            "id": "h3_PREFLOP",
            "hand_uid": "h3",
            "recorded_at": "2026-12-31 12:04:00",
            "source": "pc",
            "street": "PREFLOP",
            "position": "BTN",
            "big_blind": 0.10,
            "hero_cards": ["As", "Ad"],
            "board_cards": [],
            "pot": 2.00,
            "bet_to_call": 1.00,
            "recommended_action": "RAISE",
            "recommended_size": 3.00,
            "equity": 0.85,
            "pot_odds": 0.33,
        },
        # Hand 4: Disciplined fold saving $0.45 bet
        {
            "id": "h4_TURN",
            "hand_uid": "h4",
            "recorded_at": "2026-12-31 12:06:00",
            "source": "pc",
            "street": "TURN",
            "position": "BB",
            "big_blind": 0.10,
            "hero_cards": ["Jc", "8c"],
            "board_cards": ["Kd", "Qs", "4h", "2s"],
            "pot": 1.35,
            "bet_to_call": 0.45,
            "recommended_action": "FOLD",
            "equity": 0.14,
            "pot_odds": 0.25,
            "ev_call": -0.20,
        },
        # Hand 5: Missed value opportunity (checked strong hand instead of betting $0.50)
        {
            "id": "h5_RIVER",
            "hand_uid": "h5",
            "recorded_at": "2026-12-31 12:08:00",
            "source": "pc",
            "street": "RIVER",
            "position": "BTN",
            "big_blind": 0.10,
            "hero_cards": ["Qd", "Qh"],
            "board_cards": ["Qc", "8s", "5d", "3c", "2h"],
            "pot": 0.80,
            "bet_to_call": 0.0,
            "recommended_action": "RAISE",
            "recommended_size": 0.50,
            "equity": 0.96,
            "pot_odds": 0.0,
        },
        # Hand 6: Pending hand entered live without stating Hero's action and before .txt upload
        {
            "id": "h6_PREFLOP",
            "hand_uid": "h6",
            "recorded_at": "2026-12-31 12:10:00",
            "source": "pc",
            "street": "PREFLOP",
            "position": "UTG",
            "big_blind": 0.10,
            "hero_cards": ["7c", "2d"],
            "board_cards": [],
            "pot": 0.15,
            "bet_to_call": 0.0,
            "recommended_action": "FOLD",
            "user_action": None,
        },
    ]

    txt_decisions = [
        {
            "hand_id": "GG101",
            "seq_idx": 0,
            "street": "PREFLOP",
            "position": "BTN",
            "big_blind": 0.10,
            "hero_cards": ["Ah", "Qs"],
            "board_cards": [],
            "pot": 0.15,
            "bet_to_call": 0.0,
            "hero_action": "RAISE",
            "recommended_action": "RAISE",
            "status": "good",
            "hero_net_usd": 1.85,
        },
        {
            "hand_id": "GG101",
            "seq_idx": 1,
            "street": "FLOP",
            "position": "BTN",
            "big_blind": 0.10,
            "hero_cards": ["Ah", "Qs"],
            "board_cards": ["Ac", "7d", "2s"],
            "pot": 0.55,
            "bet_to_call": 0.0,
            "hero_action": "RAISE",
            "recommended_action": "RAISE",
            "status": "good",
            "hero_net_usd": 1.85,
        },
        {
            "hand_id": "GG102",
            "seq_idx": 0,
            "street": "RIVER",
            "position": "CO",
            "big_blind": 0.10,
            "hero_cards": ["Kh", "9h"],
            "board_cards": ["As", "Td", "9c", "4s", "2d"],
            "pot": 1.40,
            "bet_to_call": 0.60,
            "hero_action": "CALL",
            "recommended_action": "FOLD",
            "status": "leak",
            "hero_net_usd": -0.85,
            "equity": 0.16,
            "pot_odds": 0.30,
            "ev_call": -0.28,
        },
        {
            "hand_id": "GG103",
            "seq_idx": 0,
            "street": "PREFLOP",
            "position": "BTN",
            "big_blind": 0.10,
            "hero_cards": ["As", "Ad"],
            "board_cards": [],
            "pot": 2.00,
            "bet_to_call": 1.00,
            "hero_action": "RAISE",
            "recommended_action": "RAISE",
            "status": "good",
            "hero_net_usd": -2.00,
        },
        {
            "hand_id": "GG104",
            "seq_idx": 0,
            "street": "TURN",
            "position": "BB",
            "big_blind": 0.10,
            "hero_cards": ["Jc", "8c"],
            "board_cards": ["Kd", "Qs", "4h", "2s"],
            "pot": 1.35,
            "bet_to_call": 0.45,
            "hero_action": "FOLD",
            "recommended_action": "FOLD",
            "status": "good",
            "hero_net_usd": -0.10,
            "equity": 0.14,
            "pot_odds": 0.25,
            "ev_call": -0.20,
        },
        {
            "hand_id": "GG105",
            "seq_idx": 0,
            "street": "RIVER",
            "position": "BTN",
            "big_blind": 0.10,
            "hero_cards": ["Qd", "Qh"],
            "board_cards": ["Qc", "8s", "5d", "3c", "2h"],
            "pot": 0.80,
            "bet_to_call": 0.0,
            "hero_action": "CHECK",
            "recommended_action": "RAISE",
            "recommended_size": 0.50,
            "status": "leak",
            "hero_net_usd": 0.35,
            "equity": 0.96,
            "pot_odds": 0.0,
        },
    ]

    rep = contrast_recorded_spots(recorded_spots, txt_decisions)
    me_app = rep["money_eval"]["app_hands"]
    me_full = rep["money_eval"]["full_session"]

    assert me_app["total_hands"] == 6  # 7 street spots grouped into 6 distinct hands!
    assert me_app["evaluated_hands"] == 5
    assert me_app["pending_hands"] == 1
    c = me_app["cards"]
    assert abs(c["won_well_usd"] - 2.20) < 1e-6 and c["won_well_count"] == 2  # +$1.85 (h1) + +$0.35 won on h5
    assert abs(c["lost_mistakes_usd"] - 0.85) < 1e-6 and c["lost_mistakes_count"] == 1
    assert abs(c["unlucky_clean_usd"] - 2.10) < 1e-6  # -$2.00 AA bad luck + -$0.10 BB folded cleanly
    assert c["saved_folds_usd"] >= 0.44 and c["saved_folds_count"] == 1
    assert c["missed_value_usd"] > 0.10 and c["missed_value_count"] == 1
    assert me_full["total_hands"] == 5

    # Verify HistoryStore persistence of hand_uid & story_steps
    store = HistoryStore(tmp_path / "money_eval.db")
    store.save_recorded_spots(recorded_spots[:2])
    loaded_spots = store.list_recorded_spots()
    assert len(loaded_spots) == 2
    assert all(s["hand_uid"] == "h1" for s in loaded_spots)
    assert any("🃏 A♥ Q♠" in (s.get("story_steps") or []) for s in loaded_spots)
    deleted = store.delete_recorded_spot("hand:h1")
    assert deleted is True and len(store.list_recorded_spots()) == 0

    # 2. Node.js verification: docs/engine.js money_eval parity + 1:1 natural voice narration parity with static/index.html
    node_bin = shutil.which("node")
    if node_bin:
        repo_dir = Path(__file__).resolve().parents[1]
        pc_src = (repo_dir / "static" / "index.html").read_text(encoding="utf-8")
        s_idx = pc_src.index("const _PC_VOICE_RANK =")
        e_idx = pc_src.index("const btnVoiceToggle =", s_idx)
        pc_voice_js = pc_src[s_idx:e_idx] + "\nmodule.exports = { parsePcVoiceCommand };"

        js_payload = {
            "spots": recorded_spots,
            "decs": txt_decisions,
            "pc_code": pc_voice_js,
        }
        payload_file = tmp_path / "v29_payload.json"
        payload_file.write_text(json.dumps(js_payload), encoding="utf-8")

        js_script = tmp_path / "v29_check.js"
        js_script.write_text(
            """
const fs = require('fs');
const vm = require('vm');
const PE = require(process.argv[2]);
const data = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));

const rep = PE.contrastRecordedSpots(data.spots, data.decs);
const appH = rep.money_eval.app_hands;
const fullH = rep.money_eval.full_session;

const m = { exports: {} };
vm.runInNewContext(data.pc_code, { module: m, exports: m.exports });

const phrases = [
  'tengo a de corazones y reina de picas',
  'a de diamantes',
  'ka de picas y rey de treboles',
  'hay dos rivales',
  'somos tres',
  'uno subio cero catorce',
  'otro pago',
  'otro subio cincuenta por ciento',
  'uno subio 0.14 que otro subio 50 por ciento',
  'uno subio medio bote',
  'era as',
  'no era ka',
  'borra eso',
  'quita eso',
  'yo pague',
  'me retire'
];
for (const ph of phrases) {
  const a = JSON.stringify(PE.parseVoiceCommand(ph));
  const b = JSON.stringify(m.exports.parsePcVoiceCommand(ph));
  if (a !== b) {
    throw new Error('Voice parity mismatch on [' + ph + ']: ' + a + ' vs ' + b);
  }
}

console.log(JSON.stringify({
  appTotal: appH.total_hands,
  appPending: appH.pending_hands,
  cards: appH.cards,
  fullTotal: fullH.total_hands,
  aceQueen: PE.parseVoiceCommand('tengo a de corazones y reina de picas'),
  kingPair: PE.parseVoiceCommand('ka de picas y rey de treboles'),
  twoRiv: PE.parseVoiceCommand('hay dos rivales'),
  seqBets: PE.parseVoiceCommand('uno subio 0.14 que otro subio 50 por ciento'),
  otherCall: PE.parseVoiceCommand('otro pago'),
  fixAce: PE.parseVoiceCommand('era as'),
  undoStep: PE.parseVoiceCommand('borra eso'),
  heroPaid: PE.parseVoiceCommand('yo pague')
}));
""",
            encoding="utf-8",
        )

        proc = subprocess.run(
            [node_bin, str(js_script), str(repo_dir / "docs" / "engine.js"), str(payload_file)],
            cwd=str(repo_dir),
            capture_output=True,
            text=True,
            check=True,
        )
        jr = json.loads(proc.stdout.strip())
        assert jr["appTotal"] == 6 and jr["appPending"] == 1
        assert abs(jr["cards"]["won_well_usd"] - 2.20) < 1e-6
        assert abs(jr["cards"]["lost_mistakes_usd"] - 0.85) < 1e-6
        assert abs(jr["cards"]["unlucky_clean_usd"] - 2.10) < 1e-6
        assert jr["cards"]["saved_folds_usd"] >= 0.44
        assert jr["cards"]["missed_value_usd"] > 0.10
        assert jr["fullTotal"] == 5

        assert jr["aceQueen"]["cards"] == ["Ah", "Qs"]
        assert jr["kingPair"]["cards"] == ["Ks", "Kc"]
        assert jr["twoRiv"]["opponents"] == 2
        assert jr["seqBets"]["betEvents"] == [
            {"kind": "bet_amt", "amount": 0.14},
            {"kind": "raise_pct", "pct": 50},
        ]
        assert jr["otherCall"]["betEvents"] == [{"kind": "call", "callers": 1}]
        assert jr["fixAce"]["fixLastRank"] == "A"
        assert jr["undoStep"]["undoStep"] is True
        assert jr["heroPaid"]["heroAction"] == "CALL"

    # 3. Windows System.Speech offline grammar & walkie-talkie gate verification
    client = TestClient(app)
    if sys.platform == "win32":
        st = client.post("/api/voice/start", json={"use_mic": False, "initial_gate_open": False}).json()
        try:
            err_msg = str(st.get("error") or "")
            assert "WinError" not in err_msg and "No se pudo iniciar" not in err_msg, f"Voice worker failed: {st}"
            if st.get("ok"):
                assert st.get("gate_open") is False
                g_open = client.post("/api/voice/gate", json={"open": True}).json()
                assert g_open["gate_open"] is True
                g_close = client.post("/api/voice/gate", json={"open": False, "tail_ms": 0}).json()
                assert g_close["gate_open"] is False

                natural_phrases = [
                    "a de corazones",
                    "tengo a de corazones y reina de picas",
                    "ka de picas",
                    "hay dos rivales",
                    "uno subio cero catorce",
                    "otro pago",
                    "que otro subio cincuenta por ciento",
                    "era as",
                    "borra eso",
                    "yo pague",
                ]
                for ph in natural_phrases:
                    em = client.post("/api/voice/emulate", json={"phrase": ph}).json()
                    assert em["ok"] is True and em["matched"] is True, f"Grammar missed {ph!r}: {em}"
        finally:
            client.post("/api/voice/stop")


def test_v30_hover_handsfree_voice_modes_and_window_on_top() -> None:
    """Verify zero-click Hover-to-Talk, Hands-Free + voice pause, min_conf gate, and Pin-on-Top API."""
    import sys

    from fastapi.testclient import TestClient
    from app import (
        app,
        register_desktop_window_controller,
        unregister_desktop_window_controller,
    )

    client = TestClient(app)

    # 1. Window Always-on-Top API (browser fallback vs registered desktop controller)
    unregister_desktop_window_controller()
    st_browser = client.get("/api/window/state").json()
    assert st_browser == {"desktop": False, "on_top": False}
    post_browser = client.post("/api/window/on_top", json={"on_top": True}).json()
    assert post_browser == {"ok": False, "desktop": False, "on_top": False}

    pin_box = {"val": False}
    register_desktop_window_controller(
        lambda: pin_box["val"],
        lambda v: (pin_box.__setitem__("val", bool(v)) or pin_box["val"]),
    )
    try:
        assert client.get("/api/window/state").json() == {"desktop": True, "on_top": False}
        res_on = client.post("/api/window/on_top", json={"on_top": True}).json()
        assert res_on == {"ok": True, "desktop": True, "on_top": True}
        assert client.get("/api/window/state").json() == {"desktop": True, "on_top": True}
        res_off = client.post("/api/window/on_top", json={"on_top": False}).json()
        assert res_off == {"ok": True, "desktop": True, "on_top": False}
    finally:
        unregister_desktop_window_controller()

    # 2. Frontend HTML invariants (zero-click Hover, Hands-Free, Pause, Pin-on-Top, no OS-wide hooks)
    repo_dir = Path(__file__).resolve().parents[1]
    html = (repo_dir / "static" / "index.html").read_text(encoding="utf-8")
    for token in (
        'id="btnPinTop"',
        'id="voiceModeBar"',
        'id="voiceModeSwitch"',
        'data-vmode="hover"',
        'data-vmode="handsfree"',
        'data-vmode="ptt"',
        'id="btnVoicePauseToggle"',
        "voice-hover-live",
        "voice-handsfree-live",
        "detectPcVoicePauseCommand",
        "onHoverEnterViewport",
        "onHoverLeaveViewport",
        "/api/window/state",
        "/api/window/on_top",
    ):
        assert token in html, f"Missing expected v30 UI token: {token}"

    # 3. Windows native grammar & min_conf verification for pause commands
    if sys.platform == "win32":
        st = client.post(
            "/api/voice/start",
            json={"use_mic": False, "initial_gate_open": False, "min_conf": 0.50},
        ).json()
        try:
            err_msg = str(st.get("error") or "")
            assert "WinError" not in err_msg and "No se pudo iniciar" not in err_msg, f"Voice worker failed: {st}"
            assert st.get("ok") is True, f"Expected native voice worker ok=True: {st}"
            assert abs(float(st.get("min_conf", 0.0)) - 0.50) < 1e-6

            g_open = client.post("/api/voice/gate", json={"open": True, "min_conf": 0.38}).json()
            assert g_open["gate_open"] is True
            assert abs(float(g_open.get("min_conf", 0.0)) - 0.38) < 1e-6

            for pause_phrase in ("pausa micro", "pausar micro", "silencio", "modo silencio"):
                em = client.post("/api/voice/emulate", json={"phrase": pause_phrase}).json()
                assert em["ok"] is True and em["matched"] is True, f"Grammar missed pause command {pause_phrase!r}: {em}"
        finally:
            client.post("/api/voice/stop")






















