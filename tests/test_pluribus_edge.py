"""Tests for Pluribus-Edge real-time subgame solver, multiway shield, remaining stack, voice & JS parity."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys

from fastapi.testclient import TestClient
import pytest

from app import app
from core.advisor import advise
from core.arena_benchmark import run_arena_benchmark
from core.subgame_solver import analyze_board_texture, compute_remaining_stack_bb

client = TestClient(app)
REPO_DIR = Path(__file__).resolve().parent.parent


def test_board_texture_and_scare_card_detection() -> None:
    """Verify dry vs wet Flop classification and Turn/River flush & straight completion detection."""
    dry = analyze_board_texture(["Ks", "7d", "2c"])
    wet = analyze_board_texture(["Js", "Ts", "9h"])
    assert dry["wetness"] < 0.25
    assert dry["label_es"] == "Mesa seca"
    assert wet["wetness"] >= 0.55
    assert wet["is_two_tone"] is True and wet["connected_draws"] is True

    scare_flush = analyze_board_texture(["Js", "Ts", "4h", "2s"])
    assert scare_flush["scare_completed_flush"] is True
    assert "♠" in (scare_flush["scare_arrival"] or "")

    scare_str = analyze_board_texture(["Jc", "Td", "9h", "8s"])
    assert scare_str["scare_completed_straight"] is True
    assert scare_str["four_to_straight"] is True


def test_realtime_turn_and_river_subgame_solver_speed_and_risk_rules() -> None:
    """Verify <250 ms PC latency, multi-size $ EV comparison, and zero bluffs vs Pagadores."""
    # 1. River monster value vs Pagador -> subgame_solver populated with size comparison in <250 ms
    val_river = advise(
        hero_cards=["As", "Ad"],
        board_cards=["Ah", "9c", "5d", "2s", "7h"],
        position="BTN",
        pot=20.0,
        bet_to_call=0.0,
        table_profile="recreational",
        num_opponents=1,
        stack_bb=60.0,
        auto_stack_deduct=True,
        seed=42,
    )
    assert val_river.action == "RAISE"
    assert val_river.elapsed_ms < 250.0
    assert val_river.subgame_solver is not None
    assert val_river.subgame_solver["engine"] == "river_cfr_plus_v2"
    rows = val_river.subgame_solver["size_comparison"]
    assert rows is not None and len(rows) >= 3
    assert val_river.audit["ok"] is True
    assert len(val_river.explanation.splitlines()) == 2

    # 2. River missed draw WITH nut-flush blocker (As on 3-spade river):
    # Strictly ZERO bluffs against Pagador (recreational), whereas allowed vs Nit/Standard when +EV!
    rec_missed_blk = advise(
        hero_cards=["As", "4d"],
        board_cards=["Ks", "Ts", "6c", "2h", "9s"],
        position="BTN",
        pot=18.0,
        bet_to_call=0.0,
        table_profile="recreational",
        num_opponents=1,
        seed=11,
    )
    assert rec_missed_blk.action == "CHECK", "Must NEVER recommend a River bluff against a Pagador!"

    nit_missed_blk = advise(
        hero_cards=["As", "4d"],
        board_cards=["Ks", "Ts", "6c", "2h", "9s"],
        position="BTN",
        pot=18.0,
        bet_to_call=0.0,
        table_profile="nit",
        num_opponents=1,
        seed=11,
    )
    assert nit_missed_blk.action == "RAISE", "Expected profitable nut-flush-blocker bluff vs Nit on 3-spade River"
    assert nit_missed_blk.elapsed_ms < 250.0

    # 3. Turn depth-limited subgame lookahead + next_street_plan foresight
    turn_res = advise(
        hero_cards=["As", "Kh"],
        board_cards=["Ac", "9s", "8s", "3d"],
        position="BTN",
        pot=12.0,
        bet_to_call=0.0,
        table_profile="standard",
        num_opponents=1,
        stack_bb=100.0,
        auto_stack_deduct=True,
        seed=77,
    )
    assert turn_res.action == "RAISE"
    assert turn_res.elapsed_ms < 220.0
    assert turn_res.subgame_solver is not None
    assert turn_res.subgame_solver["engine"] == "turn_depth_limited_v1"
    assert turn_res.next_street_plan is not None
    assert "Plan en River" in turn_res.next_street_plan["summary_es"]
    assert "♠" in turn_res.next_street_plan["summary_es"]
    assert turn_res.remaining_stack_bb is not None and turn_res.remaining_stack_bb < 100.0


def test_multiway_shield_suppresses_bluffs_and_protects_wet_hands() -> None:
    """Verify Pluribus multiway discipline: cut weak semi-bluffs vs 3+ rivals and size up protection on wet boards."""
    # 9-out flush draw checked to Hero: bets 1v1, checks into 3+ rivals (4-way pot)
    hu_draw = advise(
        hero_cards=["8s", "5s"],
        board_cards=["Kd", "Js", "2s"],
        position="BTN",
        pot=10.0,
        bet_to_call=0.0,
        table_profile="standard",
        num_opponents=1,
        seed=55,
    )
    crowd_draw = advise(
        hero_cards=["8s", "5s"],
        board_cards=["Kd", "Js", "2s"],
        position="BTN",
        pot=10.0,
        bet_to_call=0.0,
        table_profile="standard",
        num_opponents=3,
        seed=55,
    )
    assert hu_draw.action == "RAISE"
    assert crowd_draw.action == "CHECK"

    # Vulnerable overpair on wet two-tone connected flop sizes larger than on bone-dry rainbow flop
    dry_op = advise(
        hero_cards=["As", "Ah"],
        board_cards=["Kc", "7d", "2s"],
        position="BTN",
        pot=10.0,
        bet_to_call=0.0,
        table_profile="standard",
        num_opponents=2,
        seed=33,
    )
    wet_op = advise(
        hero_cards=["As", "Ah"],
        board_cards=["Jc", "Tc", "8d"],
        position="BTN",
        pot=10.0,
        bet_to_call=0.0,
        table_profile="standard",
        num_opponents=2,
        seed=33,
    )
    assert dry_op.action == "RAISE" and wet_op.action == "RAISE"
    assert wet_op.suggested_size > dry_op.suggested_size  # type: ignore[operator]


def test_remaining_stack_deduction_and_three_way_voice_stack_parity() -> None:
    """Verify automatic street-by-street stack deduction and 1:1 voice parity (Windows SRGS + PC JS + Mobile JS)."""
    rem = compute_remaining_stack_bb(
        starting_stack_bb=100.0,
        pot=40.5,
        bet_to_call=0.0,
        big_blind=1.0,
        street="RIVER",
        num_opponents=1,
        auto_deduct=True,
    )
    assert rem == pytest.approx(80.0, abs=0.6)

    # FastAPI /api/advise auto-deducts remaining stack by default
    api_r = client.post(
        "/api/advise",
        json={
            "hero_cards": ["As", "Ks"],
            "board_cards": ["Ah", "Kd", "7c", "2s"],
            "position": "BTN",
            "pot": 40.5,
            "bet_to_call": 0.0,
            "big_blind": 1.0,
            "stack_bb": 100.0,
        },
    )
    assert api_r.status_code == 200
    body = api_r.json()
    assert body["remaining_stack_bb"] < 85.0
    assert body["next_street_plan"] is not None
    assert body["subgame_solver"] is not None

    # Node.js parity: docs/engine.js subgame solver + parseVoiceCommand vs static/index.html parsePcVoiceCommand
    node_bin = shutil.which("node")
    assert node_bin is not None, "Node.js is required to verify offline PWA engine.js parity"

    pc_src = (REPO_DIR / "static" / "index.html").read_text(encoding="utf-8")
    s_idx = pc_src.index("const _PC_VOICE_RANK =")
    e_idx = pc_src.index("const btnVoiceToggle =", s_idx)
    pc_voice_js = pc_src[s_idx:e_idx] + "\nmodule.exports = { parsePcVoiceCommand };"

    js_script = f"""
global.window = global;
require('./docs/ranges.js');
const PE = require('./docs/engine.js');
const vm = require('vm');
const m = {{ exports: {{}} }};
vm.runInNewContext({json.dumps(pc_voice_js)}, {{ module: m, exports: m.exports }});

const phrases = [
  'stack treinta ciegas',
  'tiene dos cincuenta',
  'caja veinte bb',
  'le quedan tres dolares',
  'quedan veinticinco ciegas',
  'quedan dos',
  'quedan tres',
  'mano as de picas rey de corazones'
];
for (const ph of phrases) {{
  const a = PE.parseVoiceCommand(ph);
  const b = m.exports.parsePcVoiceCommand(ph);
  if (JSON.stringify(a) !== JSON.stringify(b)) {{
    throw new Error('Voice parity mismatch on ' + ph + ': ' + JSON.stringify(a) + ' vs ' + JSON.stringify(b));
  }}
}}

const s1 = PE.parseVoiceCommand('stack treinta ciegas');
const s2 = PE.parseVoiceCommand('tiene dos cincuenta');
const s3 = PE.parseVoiceCommand('quedan veinticinco ciegas');
const s4 = PE.parseVoiceCommand('quedan dos');

const adv = PE.createAdvisor(global.PREFLOP_RANGES);
const turnLight = adv.advise({{
  hero_cards: ['As', 'Kh'],
  board_cards: ['Ac', '9s', '8s', '3d'],
  position: 'BTN',
  pot: 1.2,
  bet_to_call: 0,
  big_blind: 0.1,
  stack_bb: 100,
  auto_stack_deduct: true,
  seed: 77
}});
const riverLight = adv.advise({{
  hero_cards: ['As', '4d'],
  board_cards: ['Ks', 'Ts', '6c', '2h', '9s'],
  position: 'BTN',
  pot: 1.8,
  bet_to_call: 0,
  big_blind: 0.1,
  table_profile: 'recreational',
  stack_bb: 100,
  auto_stack_deduct: true,
  seed: 11
}});
console.log(JSON.stringify({{ s1, s2, s3, s4, turnLight, riverLight }}));
"""
    proc = subprocess.run(
        [node_bin, "-"],
        input=js_script,
        cwd=str(REPO_DIR),
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc.stdout.strip())
    assert out["s1"]["stackBB"] == 30 and out["s1"]["stackAmount"] is None
    assert out["s2"]["stackAmount"] == 2.5 and out["s2"]["stackBB"] is None
    assert out["s3"]["stackBB"] == 25 and out["s3"]["opponents"] is None
    assert out["s4"]["opponents"] == 2 and out["s4"]["stackBB"] is None
    assert out["turnLight"]["elapsed_ms"] < 150.0
    assert out["turnLight"]["next_street_plan"] is not None
    assert out["turnLight"]["remaining_stack_bb"] < 100.0
    assert out["riverLight"]["action"] == "CHECK"
    assert out["riverLight"]["elapsed_ms"] < 150.0

    # Windows offline System.Speech SRGS worker launch & grammar verification (must NEVER silently skip WinError!)
    if sys.platform == "win32":
        st = client.post("/api/voice/start", json={"use_mic": False}).json()
        try:
            err_msg = str(st.get("error") or "")
            assert "WinError" not in err_msg and "Error cargando gramática" not in err_msg, f"SRGS error: {st}"
            if not st.get("ok"):
                assert "Instala el idioma Español" in err_msg, f"Unexpected voice worker startup failure: {st}"
            else:
                for ph in ("stack treinta ciegas", "tiene dos cincuenta", "quedan veinte ciegas", "le quedan tres dolares"):
                    em = client.post("/api/voice/emulate", json={"phrase": ph}).json()
                    assert em["ok"] is True and em["matched"] is True, f"Windows SRGS failed on {ph!r}: {em}"
        finally:
            client.post("/api/voice/stop")


def test_duplicate_bot_arena_positive_winrate_and_edge_gain() -> None:
    """Verify upgraded Pluribus-Edge engine achieves positive winrate and beats legacy baseline in duplicate arena."""
    report = run_arena_benchmark(hands_per_profile=120, mc_iterations=320, seed=20261231)
    assert report["total_duplicate_hands"] == 480
    assert report["upgraded_bb_per_100"] > 0.0
    assert report["upgraded_bb_per_100"] >= report["baseline_bb_per_100"]
