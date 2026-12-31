"""Local SQLite persistence for cumulative GGPoker / PokerCraft hand histories (PC only)."""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from typing import Any
import uuid

from .advisor import PokerAdvisor
from .bayesian_exploit import build_bayesian_pool_profile
from .contrast import contrast_recorded_spots, derive_hand_uid
from .history_analyzer import (
    DecisionReview,
    _build_coach_insights,
    _build_pattern_cards,
    _evaluate_deviation,
    build_rival_radar,
)

DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "poker_history.db"


def _parse_played_dates(raw_ts: str) -> tuple[str, str, str]:
    """Convert PokerCraft timestamp ('2026/12/25 10:06:04') into (iso_ts, yyyy-mm-dd, yyyy-Www)."""
    cleaned = raw_ts.strip().replace("/", "-")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(cleaned, fmt)
            iso_year, iso_week, _ = dt.isocalendar()
            return dt.strftime("%Y-%m-%d %H:%M:%S"), dt.strftime("%Y-%m-%d"), f"{iso_year}-W{iso_week:02d}"
        except ValueError:
            continue
    now = datetime.now(timezone.utc)
    iso_year, iso_week, _ = now.isocalendar()
    return now.strftime("%Y-%m-%d %H:%M:%S"), now.strftime("%Y-%m-%d"), f"{iso_year}-W{iso_week:02d}"


class HistoryStore:
    """SQLite-backed cumulative hand history & weekly evolution store."""

    def __init__(self, db_path: Path | str = DEFAULT_DB_PATH) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS hands (
                    hand_id TEXT PRIMARY KEY,
                    played_at TEXT NOT NULL,
                    played_date TEXT NOT NULL,
                    played_week TEXT NOT NULL,
                    table_name TEXT NOT NULL,
                    table_size TEXT NOT NULL,
                    stakes TEXT NOT NULL,
                    big_blind REAL NOT NULL,
                    position TEXT NOT NULL,
                    hero_cards_json TEXT NOT NULL,
                    board_cards_json TEXT NOT NULL,
                    hero_net_usd REAL NOT NULL,
                    hero_net_bb REAL NOT NULL,
                    saw_flop INTEGER NOT NULL,
                    decisions_count INTEGER NOT NULL,
                    leaks_count INTEGER NOT NULL,
                    hero_vpip INTEGER NOT NULL,
                    hero_pfr INTEGER NOT NULL,
                    hero_3bet_opp INTEGER NOT NULL,
                    hero_3bet INTEGER NOT NULL,
                    rival_samples INTEGER NOT NULL,
                    rival_vpip_count INTEGER NOT NULL,
                    rival_pfr_count INTEGER NOT NULL,
                    active_profile TEXT NOT NULL,
                    imported_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS decisions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    hand_id TEXT NOT NULL REFERENCES hands(hand_id) ON DELETE CASCADE,
                    seq_idx INTEGER NOT NULL,
                    street TEXT NOT NULL,
                    position TEXT NOT NULL,
                    table_size TEXT NOT NULL,
                    stakes TEXT NOT NULL,
                    big_blind REAL NOT NULL,
                    hero_cards_json TEXT NOT NULL,
                    board_cards_json TEXT NOT NULL,
                    pot REAL NOT NULL,
                    bet_to_call REAL NOT NULL,
                    num_opponents INTEGER NOT NULL,
                    hero_action TEXT NOT NULL,
                    hero_amount REAL,
                    recommended_action TEXT NOT NULL,
                    recommended_size REAL,
                    recommended_size_label TEXT,
                    equity REAL NOT NULL,
                    pot_odds REAL NOT NULL,
                    ev_call REAL NOT NULL,
                    hand_category TEXT NOT NULL,
                    status TEXT NOT NULL,
                    severity_score REAL NOT NULL,
                    note TEXT NOT NULL,
                    explanation TEXT NOT NULL,
                    hand_history_json TEXT NOT NULL,
                    facing_raise INTEGER NOT NULL,
                    preflop_scenario TEXT NOT NULL,
                    UNIQUE(hand_id, seq_idx)
                );

                CREATE TABLE IF NOT EXISTS app_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS hand_pool_stats (
                    hand_id TEXT PRIMARY KEY REFERENCES hands(hand_id) ON DELETE CASCADE,
                    f3b_k INTEGER NOT NULL DEFAULT 0,
                    f3b_n INTEGER NOT NULL DEFAULT 0,
                    fcb_k INTEGER NOT NULL DEFAULT 0,
                    fcb_n INTEGER NOT NULL DEFAULT 0,
                    ftb_k INTEGER NOT NULL DEFAULT 0,
                    ftb_n INTEGER NOT NULL DEFAULT 0,
                    frb_k INTEGER NOT NULL DEFAULT 0,
                    frb_n INTEGER NOT NULL DEFAULT 0,
                    pagg_k INTEGER NOT NULL DEFAULT 0,
                    pagg_n INTEGER NOT NULL DEFAULT 0,
                    wtsd_k INTEGER NOT NULL DEFAULT 0,
                    wtsd_n INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS hand_xray (
                    hand_id TEXT PRIMARY KEY REFERENCES hands(hand_id) ON DELETE CASCADE,
                    hero_stack_bb REAL NOT NULL DEFAULT 100.0,
                    players_seated INTEGER NOT NULL DEFAULT 6,
                    rake_paid_usd REAL NOT NULL DEFAULT 0.0,
                    jackpot_paid_usd REAL NOT NULL DEFAULT 0.0,
                    cashout_fee_usd REAL NOT NULL DEFAULT 0.0
                );

                CREATE TABLE IF NOT EXISTS trainer_attempts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    category TEXT NOT NULL,
                    street TEXT NOT NULL,
                    position TEXT NOT NULL,
                    hero_cards_json TEXT NOT NULL,
                    board_cards_json TEXT NOT NULL,
                    pot REAL NOT NULL,
                    bet_to_call REAL NOT NULL,
                    user_action TEXT NOT NULL,
                    best_action TEXT NOT NULL,
                    is_correct INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS recorded_spots (
                    id TEXT PRIMARY KEY,
                    recorded_at TEXT NOT NULL,
                    source TEXT NOT NULL,
                    session_label TEXT NOT NULL,
                    street TEXT NOT NULL,
                    position TEXT NOT NULL,
                    table_size TEXT NOT NULL,
                    table_profile TEXT NOT NULL,
                    big_blind REAL NOT NULL,
                    stack_bb REAL NOT NULL,
                    num_opponents INTEGER NOT NULL,
                    hero_cards_json TEXT NOT NULL,
                    board_cards_json TEXT NOT NULL,
                    pot REAL NOT NULL,
                    bet_to_call REAL NOT NULL,
                    recommended_action TEXT NOT NULL,
                    recommended_size REAL,
                    equity REAL NOT NULL,
                    pot_odds REAL NOT NULL,
                    ev_call REAL NOT NULL,
                    hand_category TEXT NOT NULL,
                    user_action TEXT,
                    note TEXT NOT NULL DEFAULT '',
                    hand_uid TEXT NOT NULL DEFAULT '',
                    story_json TEXT NOT NULL DEFAULT '[]'
                );

                CREATE TABLE IF NOT EXISTS hand_rivals (
                    hand_id TEXT NOT NULL REFERENCES hands(hand_id) ON DELETE CASCADE,
                    rival_id TEXT NOT NULL,
                    vpip INTEGER NOT NULL DEFAULT 0,
                    pfr INTEGER NOT NULL DEFAULT 0,
                    limp INTEGER NOT NULL DEFAULT 0,
                    fold_flop_k INTEGER NOT NULL DEFAULT 0,
                    fold_flop_n INTEGER NOT NULL DEFAULT 0,
                    post_agg_k INTEGER NOT NULL DEFAULT 0,
                    post_agg_n INTEGER NOT NULL DEFAULT 0,
                    contested_net_usd REAL NOT NULL DEFAULT 0.0,
                    PRIMARY KEY (hand_id, rival_id)
                );

                CREATE TABLE IF NOT EXISTS gtopen_studies (
                    id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    hand_id TEXT,
                    street TEXT NOT NULL,
                    position TEXT NOT NULL,
                    hero_cards_json TEXT NOT NULL,
                    board_cards_json TEXT NOT NULL,
                    pot REAL NOT NULL,
                    stack_bb REAL NOT NULL,
                    big_blind REAL NOT NULL DEFAULT 1.0,
                    villain_profile TEXT NOT NULL DEFAULT 'standard',
                    trust REAL NOT NULL DEFAULT 1.0,
                    recommended_action TEXT NOT NULL,
                    recommended_es TEXT NOT NULL,
                    hero_ev REAL,
                    summary_es TEXT NOT NULL,
                    why_es TEXT NOT NULL,
                    actions_json TEXT NOT NULL,
                    exploitability_pct REAL,
                    iterations INTEGER NOT NULL DEFAULT 0,
                    elapsed_s REAL NOT NULL DEFAULT 0.0
                );

                INSERT OR IGNORE INTO app_settings (key, value) VALUES ('starting_bankroll', '100.0');
                INSERT OR IGNORE INTO app_settings (key, value) VALUES ('bankroll_adjustment', '0.0');

                CREATE INDEX IF NOT EXISTS idx_hands_week ON hands(played_week);
                CREATE INDEX IF NOT EXISTS idx_hands_date ON hands(played_date);
                CREATE INDEX IF NOT EXISTS idx_decisions_status ON decisions(status);
                CREATE INDEX IF NOT EXISTS idx_recorded_spots_time ON recorded_spots(recorded_at);
                CREATE INDEX IF NOT EXISTS idx_hand_rivals_id ON hand_rivals(rival_id);
                """
            )
            rec_cols = {
                str(r["name"])
                for r in conn.execute("PRAGMA table_info(recorded_spots);").fetchall()
            }
            if "hand_uid" not in rec_cols:
                conn.execute("ALTER TABLE recorded_spots ADD COLUMN hand_uid TEXT NOT NULL DEFAULT '';")
            if "story_json" not in rec_cols:
                conn.execute("ALTER TABLE recorded_spots ADD COLUMN story_json TEXT NOT NULL DEFAULT '[]';")

    def save_report(self, report: dict[str, Any]) -> dict[str, int]:
        """Persist hands and decisions from an analyze_hand_histories() report, deduplicating by hand_id."""
        hands = report.get("hands", [])
        active_profile = report.get("active_profile", "standard")
        imported_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

        inserted = 0
        skipped = 0

        with self._connect() as conn:
            for h in hands:
                played_at, played_date, played_week = _parse_played_dates(h.get("timestamp", ""))
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO hands (
                        hand_id, played_at, played_date, played_week, table_name, table_size, stakes,
                        big_blind, position, hero_cards_json, board_cards_json, hero_net_usd, hero_net_bb,
                        saw_flop, decisions_count, leaks_count, hero_vpip, hero_pfr, hero_3bet_opp,
                        hero_3bet, rival_samples, rival_vpip_count, rival_pfr_count, active_profile, imported_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        h["hand_id"],
                        played_at,
                        played_date,
                        played_week,
                        h.get("table_name", ""),
                        h.get("table_size", "6-max"),
                        h.get("stakes", ""),
                        float(h.get("big_blind", 1.0)),
                        h.get("position", "BTN"),
                        json.dumps(h.get("hero_cards", [])),
                        json.dumps(h.get("board_cards", [])),
                        float(h.get("hero_net_usd", 0.0)),
                        float(h.get("hero_net_bb", 0.0)),
                        1 if h.get("saw_flop") else 0,
                        int(h.get("decisions_count", 0)),
                        int(h.get("leaks_count", 0)),
                        1 if h.get("hero_vpip") else 0,
                        1 if h.get("hero_pfr") else 0,
                        1 if h.get("hero_3bet_opp") else 0,
                        1 if h.get("hero_3bet") else 0,
                        int(h.get("rival_samples", 0)),
                        int(h.get("rival_vpip_count", 0)),
                        int(h.get("rival_pfr_count", 0)),
                        active_profile,
                        imported_at,
                    ),
                )
                if cur.rowcount == 0:
                    skipped += 1
                    continue

                inserted += 1
                pc = h.get("pool_counts") or {}
                conn.execute(
                    """
                    INSERT OR REPLACE INTO hand_pool_stats (
                        hand_id, f3b_k, f3b_n, fcb_k, fcb_n, ftb_k, ftb_n,
                        frb_k, frb_n, pagg_k, pagg_n, wtsd_k, wtsd_n
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        h["hand_id"],
                        int(pc.get("fold_to_3bet", {}).get("k", 0)),
                        int(pc.get("fold_to_3bet", {}).get("n", 0)),
                        int(pc.get("fold_to_flop_cbet", {}).get("k", 0)),
                        int(pc.get("fold_to_flop_cbet", {}).get("n", 0)),
                        int(pc.get("fold_to_turn_bet", {}).get("k", 0)),
                        int(pc.get("fold_to_turn_bet", {}).get("n", 0)),
                        int(pc.get("fold_to_river_bet", {}).get("k", 0)),
                        int(pc.get("fold_to_river_bet", {}).get("n", 0)),
                        int(pc.get("postflop_agg", {}).get("k", 0)),
                        int(pc.get("postflop_agg", {}).get("n", 0)),
                        int(pc.get("wtsd", {}).get("k", 0)),
                        int(pc.get("wtsd", {}).get("n", 0)),
                    ),
                )
                conn.execute(
                    """
                    INSERT OR REPLACE INTO hand_xray (
                        hand_id, hero_stack_bb, players_seated, rake_paid_usd, jackpot_paid_usd, cashout_fee_usd
                    ) VALUES (?, ?, ?, ?, ?, ?);
                    """,
                    (
                        h["hand_id"],
                        float(h.get("hero_stack_bb", 100.0)),
                        int(h.get("players_seated", 6)),
                        float(h.get("rake_paid_usd", 0.0)),
                        float(h.get("jackpot_paid_usd", 0.0)),
                        float(h.get("cashout_fee_usd", 0.0)),
                    ),
                )
                for rv in h.get("rivals_detail") or []:
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO hand_rivals (
                            hand_id, rival_id, vpip, pfr, limp, fold_flop_k, fold_flop_n,
                            post_agg_k, post_agg_n, contested_net_usd
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                        """,
                        (
                            h["hand_id"],
                            str(rv.get("rival_id") or ""),
                            int(rv.get("vpip", 0)),
                            int(rv.get("pfr", 0)),
                            int(rv.get("limp", 0)),
                            int(rv.get("fold_flop_k", 0)),
                            int(rv.get("fold_flop_n", 0)),
                            int(rv.get("post_agg_k", 0)),
                            int(rv.get("post_agg_n", 0)),
                            float(rv.get("contested_net_usd", 0.0)),
                        ),
                    )
                for idx, d in enumerate(h.get("decisions", [])):
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO decisions (
                            hand_id, seq_idx, street, position, table_size, stakes, big_blind,
                            hero_cards_json, board_cards_json, pot, bet_to_call, num_opponents,
                            hero_action, hero_amount, recommended_action, recommended_size,
                            recommended_size_label, equity, pot_odds, ev_call, hand_category,
                            status, severity_score, note, explanation, hand_history_json,
                            facing_raise, preflop_scenario
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            h["hand_id"],
                            idx,
                            d["street"],
                            d["position"],
                            d["table_size"],
                            d["stakes"],
                            float(d["big_blind"]),
                            json.dumps(d["hero_cards"]),
                            json.dumps(d["board_cards"]),
                            float(d["pot"]),
                            float(d["bet_to_call"]),
                            int(d["num_opponents"]),
                            d["hero_action"],
                            float(d["hero_amount"]) if d.get("hero_amount") is not None else None,
                            d["recommended_action"],
                            float(d["recommended_size"]) if d.get("recommended_size") is not None else None,
                            d.get("recommended_size_label"),
                            float(d["equity"]),
                            float(d["pot_odds"]),
                            float(d["ev_call"]),
                            d["hand_category"],
                            d["status"],
                            float(d["severity_score"]),
                            d["note"],
                            d["explanation"],
                            json.dumps(d.get("hand_history", [])),
                            1 if d.get("facing_raise") else 0,
                            d.get("preflop_scenario", "auto"),
                        ),
                    )

        return {"saved_new_hands": inserted, "skipped_duplicates": skipped}

    def get_starting_bankroll(self) -> float:
        """Return configured starting bankroll in USD (default $100.00)."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT value FROM app_settings WHERE key = 'starting_bankroll';"
            ).fetchone()
            if not row:
                return 100.0
            try:
                val = float(row["value"])
                return val if val >= 0 else 100.0
            except (TypeError, ValueError):
                return 100.0

    def set_starting_bankroll(self, amount: float) -> float:
        """Persist starting bankroll in USD inside SQLite."""
        clean = round(max(0.0, float(amount)), 2)
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO app_settings (key, value) VALUES ('starting_bankroll', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value;",
                (f"{clean:.2f}",),
            )
        return clean

    def get_bankroll_adjustment(self) -> float:
        """Return manual cashier reconciliation offset in USD (default 0.0)."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT value FROM app_settings WHERE key = 'bankroll_adjustment';"
            ).fetchone()
            if not row:
                return 0.0
            try:
                return round(float(row["value"]), 2)
            except (TypeError, ValueError):
                return 0.0

    def set_bankroll_adjustment(self, amount: float) -> float:
        """Persist manual cashier reconciliation offset in USD."""
        clean = round(float(amount), 2)
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO app_settings (key, value) VALUES ('bankroll_adjustment', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value;",
                (f"{clean:.2f}",),
            )
        return clean

    def sync_actual_bankroll(self, actual_current_usd: float) -> dict[str, float]:
        """Calibrate bankroll_adjustment so current_usd matches the user's real cashier balance."""
        target = round(max(0.0, float(actual_current_usd)), 2)
        starting = self.get_starting_bankroll()
        with self._connect() as conn:
            row = conn.execute("SELECT COALESCE(SUM(hero_net_usd), 0.0) AS net_usd FROM hands;").fetchone()
            hands_net = round(float(row["net_usd"]), 2) if row else 0.0
        adj = round(target - (starting + hands_net), 2)
        self.set_bankroll_adjustment(adj)
        return {
            "starting_usd": starting,
            "hands_net_usd": hands_net,
            "adjustment_usd": adj,
            "current_usd": round(starting + hands_net + adj, 2),
        }

    @staticmethod
    def _build_bankroll_summary(
        starting_usd: float,
        hands_net_usd: float,
        adjustment_usd: float = 0.0,
    ) -> dict[str, Any]:
        hands_net = round(float(hands_net_usd), 2)
        adj = round(float(adjustment_usd), 2)
        total_net = round(hands_net + adj, 2)
        current_usd = round(starting_usd + total_net, 2)
        roi_pct = round((total_net / starting_usd) * 100.0, 1) if starting_usd > 0 else 0.0
        if total_net > 0.005:
            status, label = "WIN_NET", "WIN NET"
        elif total_net < -0.005:
            status, label = "LOSS_NET", "LOSS NET"
        else:
            status, label = "EVEN", "BREAKEVEN"
        return {
            "starting_usd": round(starting_usd, 2),
            "current_usd": current_usd,
            "net_usd": total_net,
            "hands_net_usd": hands_net,
            "adjustment_usd": adj,
            "roi_pct": roi_pct,
            "status": status,
            "status_label": label,
        }

    def get_bayesian_pool(self) -> dict[str, Any]:
        """Compute Layer-2 Beta-Binomial Bayesian pool profile across all stored hands (<1 ms)."""
        with self._connect() as conn:
            h_row = conn.execute(
                """
                SELECT
                    COALESCE(SUM(rival_samples), 0) AS r_n,
                    COALESCE(SUM(rival_vpip_count), 0) AS vpip_k,
                    COALESCE(SUM(rival_pfr_count), 0) AS pfr_k
                FROM hands;
                """
            ).fetchone()
            p_row = conn.execute(
                """
                SELECT
                    COALESCE(SUM(f3b_k), 0) AS f3b_k, COALESCE(SUM(f3b_n), 0) AS f3b_n,
                    COALESCE(SUM(fcb_k), 0) AS fcb_k, COALESCE(SUM(fcb_n), 0) AS fcb_n,
                    COALESCE(SUM(ftb_k), 0) AS ftb_k, COALESCE(SUM(ftb_n), 0) AS ftb_n,
                    COALESCE(SUM(frb_k), 0) AS frb_k, COALESCE(SUM(frb_n), 0) AS frb_n,
                    COALESCE(SUM(pagg_k), 0) AS pagg_k, COALESCE(SUM(pagg_n), 0) AS pagg_n,
                    COALESCE(SUM(wtsd_k), 0) AS wtsd_k, COALESCE(SUM(wtsd_n), 0) AS wtsd_n
                FROM hand_pool_stats;
                """
            ).fetchone()
        raw_counts = {
            "vpip": {"k": int(h_row["vpip_k"]), "n": int(h_row["r_n"])},
            "pfr": {"k": int(h_row["pfr_k"]), "n": int(h_row["r_n"])},
            "fold_to_3bet": {"k": int(p_row["f3b_k"]), "n": int(p_row["f3b_n"])},
            "fold_to_flop_cbet": {"k": int(p_row["fcb_k"]), "n": int(p_row["fcb_n"])},
            "fold_to_turn_bet": {"k": int(p_row["ftb_k"]), "n": int(p_row["ftb_n"])},
            "fold_to_river_bet": {"k": int(p_row["frb_k"]), "n": int(p_row["frb_n"])},
            "postflop_agg": {"k": int(p_row["pagg_k"]), "n": int(p_row["pagg_n"])},
            "wtsd": {"k": int(p_row["wtsd_k"]), "n": int(p_row["wtsd_n"])},
        }
        return build_bayesian_pool_profile(raw_counts)

    def get_loss_xray(
        self,
        current_bankroll: float,
        postflop_profile: dict[str, Any] | None = None,
        date_filter: str | None = None,
    ) -> dict[str, Any]:
        """Compute forensic financial X-ray: fees, stack-depth ROI, table size ROI, error vs variance & win plan."""
        where_clause = "WHERE h.played_date = ?" if date_filter else ""
        params: tuple[Any, ...] = (date_filter,) if date_filter else ()
        with self._connect() as conn:
            fee_row = conn.execute(
                f"""
                SELECT
                    COALESCE(SUM(x.rake_paid_usd), 0.0) AS rake_usd,
                    COALESCE(SUM(x.jackpot_paid_usd), 0.0) AS jackpot_usd,
                    COALESCE(SUM(x.cashout_fee_usd), 0.0) AS cashout_fee_usd
                FROM hands h
                LEFT JOIN hand_xray x ON x.hand_id = h.hand_id
                {where_clause};
                """,
                params,
            ).fetchone()
            joined = conn.execute(
                f"""
                SELECT h.hero_net_usd, h.hero_net_bb, h.leaks_count, h.big_blind,
                       COALESCE(x.hero_stack_bb, 100.0) AS stack_bb,
                       COALESCE(x.players_seated, 6) AS players_seated
                FROM hands h
                LEFT JOIN hand_xray x ON x.hand_id = h.hand_id
                {where_clause};
                """,
                params,
            ).fetchall()

        rake_usd = round(float(fee_row["rake_usd"]), 2)
        jp_usd = round(float(fee_row["jackpot_usd"]), 2)
        co_usd = round(float(fee_row["cashout_fee_usd"]), 2)
        total_fees = round(rake_usd + jp_usd + co_usd, 2)

        s_buckets = {"short": [0, 0.0, 0.0], "mid": [0, 0.0, 0.0], "deep": [0, 0.0, 0.0]}
        p_buckets = {"shorthanded": [0, 0.0, 0.0], "sixmax": [0, 0.0, 0.0], "fullring": [0, 0.0, 0.0]}
        err_hands = 0
        err_usd = 0.0
        err_bb = 0.0
        clean_hands = 0
        clean_usd = 0.0
        clean_bb = 0.0
        max_bb_played = 0.0

        for r in joined:
            usd_v = float(r["hero_net_usd"])
            bb_v = float(r["hero_net_bb"])
            max_bb_played = max(max_bb_played, float(r["big_blind"]))
            if int(r["leaks_count"]) > 0:
                err_hands += 1
                err_usd += usd_v
                err_bb += bb_v
            else:
                clean_hands += 1
                clean_usd += usd_v
                clean_bb += bb_v

            sbb = float(r["stack_bb"])
            sk = "short" if sbb < 25 else ("mid" if sbb < 50 else "deep")
            s_buckets[sk][0] += 1
            s_buckets[sk][1] += usd_v
            s_buckets[sk][2] += bb_v

            ps = int(r["players_seated"])
            pk = "shorthanded" if ps <= 4 else ("sixmax" if ps <= 6 else "fullring")
            p_buckets[pk][0] += 1
            p_buckets[pk][1] += usd_v
            p_buckets[pk][2] += bb_v

        def _fmt_bucket(label: str, vals: list[Any]) -> dict[str, Any]:
            n, usd, bb = vals
            return {
                "label": label,
                "hands": n,
                "net_usd": round(usd, 2),
                "net_bb": round(bb, 1),
                "bb_per_100": round((bb / n) * 100.0, 1) if n else 0.0,
            }

        by_stack = [
            _fmt_bucket("<25 BB (Corto)", s_buckets["short"]),
            _fmt_bucket("25–50 BB (Medio)", s_buckets["mid"]),
            _fmt_bucket("50+ BB (Profundo)", s_buckets["deep"]),
        ]
        by_players = [
            _fmt_bucket("2–4 jug. (Short-handed)", p_buckets["shorthanded"]),
            _fmt_bucket("5–6 jug. (6-Max)", p_buckets["sixmax"]),
            _fmt_bucket("7–9 jug. (9-Max)", p_buckets["fullring"]),
        ]
        loss_breakdown = {
            "errors_hands": err_hands,
            "errors_usd": round(err_usd, 2),
            "errors_bb": round(err_bb, 1),
            "clean_hands": clean_hands,
            "clean_usd": round(clean_usd, 2),
            "clean_bb": round(clean_bb, 1),
            "fees_usd": total_fees,
        }

        pf = postflop_profile or {"bet_pct": 0.0, "fold_to_bet_pct": 0.0, "raise_pct": 0.0}
        plan: list[str] = []
        if current_bankroll < 150 and max_bb_played >= 0.25:
            buyins_nl2 = round(current_bankroll / 2.0, 1)
            plan.append(
                f"Baja de $0.50/$1 a $0.01/$0.02 (NL2) con caja completa de $2 (100 BB): con ${current_bankroll:.2f} tienes {buyins_nl2} cajas completas y eliminas el miedo al apostar."
            )
        elif current_bankroll < 100 and max_bb_played >= 0.05:
            buyins_nl5 = round(current_bankroll / 5.0, 1)
            plan.append(
                f"En $0.02/$0.05 tienes {buyins_nl5} cajas (${current_bankroll:.2f}); si quieres menos presión de varianza, $0.01/$0.02 te da {round(current_bankroll / 2.0, 1)} cajas completas."
            )
        if pf.get("fold_to_bet_pct", 0) >= 55.0 or pf.get("bet_pct", 100) <= 35.0:
            plan.append(
                f"Rompe la pasividad postflop: solo apuestas el {pf.get('bet_pct', 0):.0f}% (meta 55%+) y te tiras el {pf.get('fold_to_bet_pct', 0):.0f}% ante apuestas (meta <48%) — verifica siempre que 'Rivales en el bote' sea 1 cuando quedas mano a mano."
            )
        if co_usd > 0:
            plan.append(
                f"Apaga EV Cashout para siempre: te costó ${co_usd:.2f} en comisiones extra (sumado a ${rake_usd:.2f} de Rake + ${jp_usd:.2f} de Jackpot = ${total_fees:.2f} en comisiones)."
            )
        if s_buckets["short"][0] >= 15 and s_buckets["short"][1] < -5:
            sh_usd = f"-${abs(s_buckets['short'][1]):.2f}"
            sh_tbl = f"-${abs(p_buckets['shorthanded'][1]):.2f}" if p_buckets["shorthanded"][1] < 0 else f"+${p_buckets['shorthanded'][1]:.2f}"
            plan.append(
                f"Evita sentarte con <25 BB ({s_buckets['short'][0]} manos, {sh_usd}) y mesas de 2–4 jugadores ({sh_tbl}): las ciegas rápidas y el stack corto te devoran."
            )
        if err_hands > 0 and err_usd < -0.25:
            plan.append(
                f"Manos con error vs. varianza: en {err_hands} manos con fallo te fuiste en {err_usd:+.2f} USD ({err_bb:+.1f} BB), mientras en {clean_hands} manos limpias quedaste en {clean_usd:+.2f} USD ({clean_bb:+.1f} BB)."
            )

        return {
            "rake_usd": rake_usd,
            "jackpot_usd": jp_usd,
            "cashout_fee_usd": co_usd,
            "total_fees_usd": total_fees,
            "by_stack": by_stack,
            "by_players": by_players,
            "loss_breakdown": loss_breakdown,
            "postflop_profile": pf,
            "action_plan_es": plan,
        }

    def clear(self) -> int:
        """Delete all stored hands and cascading decisions, resetting cashier adjustment."""
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM hands;")
            conn.execute(
                "INSERT INTO app_settings (key, value) VALUES ('bankroll_adjustment', '0.0') "
                "ON CONFLICT(key) DO UPDATE SET value = '0.0';"
            )
            return cur.rowcount

    def recompute_all(self, advisor: PokerAdvisor | None = None, iterations: int = 800) -> dict[str, Any]:
        """Re-evaluate every stored decision using the latest Board-Aware engine without re-uploading .txt files."""
        adv = advisor or PokerAdvisor()
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT d.*, h.active_profile, COALESCE(x.hero_stack_bb, 100.0) AS hero_stack_bb
                FROM decisions d
                JOIN hands h ON h.hand_id = d.hand_id
                LEFT JOIN hand_xray x ON x.hand_id = h.hand_id
                ORDER BY d.id ASC;
                """
            ).fetchall()

            if not rows:
                return {"recomputed_decisions": 0, "recomputed_hands": 0}

            leaks_by_hand: dict[str, int] = {}
            updates: list[tuple[Any, ...]] = []
            for r in rows:
                hero_cards = json.loads(r["hero_cards_json"])
                board_cards = json.loads(r["board_cards_json"])
                hand_hist = json.loads(r["hand_history_json"])
                profile = r["active_profile"] or "standard"
                rec = adv.advise(
                    hero_cards=hero_cards,
                    board_cards=board_cards,
                    position=r["position"],
                    pot=float(r["pot"]),
                    bet_to_call=float(r["bet_to_call"]),
                    table_profile=profile,
                    table_size=r["table_size"],
                    num_opponents=int(r["num_opponents"]),
                    big_blind=float(r["big_blind"]),
                    preflop_scenario=r["preflop_scenario"],
                    facing_raise=bool(r["facing_raise"]),
                    hand_history=hand_hist or None,
                    stack_bb=float(r["hero_stack_bb"]),
                    iterations=iterations,
                    seed=42,
                )
                status, sev, note = _evaluate_deviation(
                    street=r["street"],
                    preflop_scenario=r["preflop_scenario"],
                    hero_action=r["hero_action"],
                    hero_amount=float(r["hero_amount"]) if r["hero_amount"] is not None else None,
                    pot=float(r["pot"]),
                    bet_to_call=float(r["bet_to_call"]),
                    bb=float(r["big_blind"]),
                    rec_action=rec.action,
                    rec_size=rec.suggested_size,
                    equity=rec.equity,
                    pot_odds=rec.pot_odds,
                    ev_call=rec.ev_call,
                )
                hid = r["hand_id"]
                if hid not in leaks_by_hand:
                    leaks_by_hand[hid] = 0
                if status in {"leak", "sizing"}:
                    leaks_by_hand[hid] += 1

                updates.append(
                    (
                        rec.action,
                        rec.suggested_size,
                        rec.suggested_size_label,
                        round(rec.equity, 4),
                        round(rec.pot_odds, 4),
                        round(rec.ev_call, 2),
                        rec.hand_category,
                        status,
                        round(sev, 2),
                        note,
                        rec.explanation,
                        int(r["id"]),
                    )
                )

            conn.executemany(
                """
                UPDATE decisions
                SET recommended_action = ?,
                    recommended_size = ?,
                    recommended_size_label = ?,
                    equity = ?,
                    pot_odds = ?,
                    ev_call = ?,
                    hand_category = ?,
                    status = ?,
                    severity_score = ?,
                    note = ?,
                    explanation = ?
                WHERE id = ?;
                """,
                updates,
            )
            conn.executemany(
                "UPDATE hands SET leaks_count = ? WHERE hand_id = ?;",
                [(cnt, hid) for hid, cnt in leaks_by_hand.items()],
            )

        return {"recomputed_decisions": len(updates), "recomputed_hands": len(leaks_by_hand)}

    def get_summary(self, period: str = "all") -> dict[str, Any]:
        """Return cumulative or date-filtered stats, weekly/daily evolution, coaching cards, and top findings."""
        with self._connect() as conn:
            date_rows = conn.execute(
                """
                SELECT played_date, COUNT(*) AS hands_count,
                       ROUND(SUM(hero_net_usd), 2) AS net_usd,
                       GROUP_CONCAT(DISTINCT stakes) AS stakes_list
                FROM hands
                GROUP BY played_date
                ORDER BY played_date DESC;
                """
            ).fetchall()
            available_dates = [
                {
                    "date": r["played_date"],
                    "hands_count": int(r["hands_count"]),
                    "net_usd": float(r["net_usd"]),
                    "stakes": str(r["stakes_list"] or ""),
                }
                for r in date_rows
            ]

            req_period = (period or "all").strip()
            active_date: str | None = None
            if req_period == "latest" and available_dates:
                active_date = available_dates[0]["date"]
            elif req_period not in ("all", "latest", ""):
                active_date = req_period

            total_net_row = conn.execute("SELECT COALESCE(SUM(hero_net_usd), 0.0) AS net_usd FROM hands;").fetchone()
            all_time_net_usd = round(float(total_net_row["net_usd"]), 2) if total_net_row else 0.0

            where_h = "WHERE played_date = ?" if active_date else ""
            params_h: tuple[Any, ...] = (active_date,) if active_date else ()

            agg = conn.execute(
                f"""
                SELECT
                    COUNT(*) AS hands_count,
                    COALESCE(SUM(hero_net_usd), 0.0) AS net_usd,
                    COALESCE(SUM(hero_net_bb), 0.0) AS net_bb,
                    COALESCE(SUM(hero_vpip), 0) AS h_vpip,
                    COALESCE(SUM(hero_pfr), 0) AS h_pfr,
                    COALESCE(SUM(hero_3bet_opp), 0) AS h_3b_opp,
                    COALESCE(SUM(hero_3bet), 0) AS h_3b,
                    COALESCE(SUM(rival_samples), 0) AS r_samples,
                    COALESCE(SUM(rival_vpip_count), 0) AS r_vpip,
                    COALESCE(SUM(rival_pfr_count), 0) AS r_pfr
                FROM hands
                {where_h};
                """,
                params_h,
            ).fetchone()

            hands_count = int(agg["hands_count"])
            starting_bankroll = self.get_starting_bankroll()
            bankroll_adjustment = self.get_bankroll_adjustment()
            bayesian_pool = self.get_bayesian_pool()
            if hands_count == 0:
                return {
                    "hands_count": 0,
                    "decisions_count": 0,
                    "ok_count": 0,
                    "leaks_count": 0,
                    "minor_count": 0,
                    "agreement_pct": 0.0,
                    "hero_net_usd": 0.0,
                    "hero_net_bb": 0.0,
                    "hero_bb_per_100": 0.0,
                    "period_active": active_date or "all",
                    "period_label": f"Sesión {active_date}" if active_date else "Acumulado total",
                    "available_dates": available_dates,
                    "bankroll": self._build_bankroll_summary(starting_bankroll, all_time_net_usd, bankroll_adjustment),
                    "bayesian_pool": bayesian_pool,
                    "rival_radar": build_rival_radar([]),
                    "active_profile": "standard",
                    "active_profile_label": "Sin datos aún",
                    "pool_stats": {
                        "hero_hands": 0,
                        "hero_vpip_pct": 0.0,
                        "hero_pfr_pct": 0.0,
                        "hero_3bet_pct": 0.0,
                        "rival_samples": 0,
                        "rival_vpip_pct": 0.0,
                        "rival_pfr_pct": 0.0,
                        "detected_profile": "standard",
                        "detected_profile_label": "Sin datos aún",
                    },
                    "patterns": [],
                    "pattern_cards": [],
                    "strength_cards": [],
                    "street_stats": [],
                    "coach_profile": None,
                    "weekly_evolution": [],
                    "daily_evolution": [],
                    "top_findings": [],
                    "hands": [],
                }

            h_vpip_pct = round((agg["h_vpip"] / hands_count) * 100.0, 1)
            h_pfr_pct = round((agg["h_pfr"] / hands_count) * 100.0, 1)
            h_3b_pct = round((agg["h_3b"] / agg["h_3b_opp"]) * 100.0, 1) if agg["h_3b_opp"] else 0.0
            r_samples = int(agg["r_samples"])
            r_vpip_pct = round((agg["r_vpip"] / r_samples) * 100.0, 1) if r_samples else 0.0
            r_pfr_pct = round((agg["r_pfr"] / r_samples) * 100.0, 1) if r_samples else 0.0
            detected_profile = (
                "recreational"
                if (
                    (r_vpip_pct >= 36.0 and (r_vpip_pct - r_pfr_pct) >= 12.0)
                    or (r_vpip_pct >= 30.0 and (r_vpip_pct - r_pfr_pct) >= 16.0)
                )
                else "standard"
            )
            detected_label = (
                "Recreativa / Pagadora (Calling Station)"
                if detected_profile == "recreational"
                else "Estándar (Regular / TAG)"
            )

            pool_stats = {
                "hero_hands": hands_count,
                "hero_vpip_pct": h_vpip_pct,
                "hero_pfr_pct": h_pfr_pct,
                "hero_3bet_pct": h_3b_pct,
                "rival_samples": r_samples,
                "rival_vpip_pct": r_vpip_pct,
                "rival_pfr_pct": r_pfr_pct,
                "detected_profile": detected_profile,
                "detected_profile_label": detected_label,
            }

            where_d = "WHERE h.played_date = ?" if active_date else ""
            dec_rows = conn.execute(
                f"""
                SELECT d.*, h.played_at, h.table_name
                FROM decisions d
                JOIN hands h ON h.hand_id = d.hand_id
                {where_d}
                ORDER BY h.played_at DESC, d.seq_idx ASC;
                """,
                params_h,
            ).fetchall()

            all_decisions: list[DecisionReview] = [
                DecisionReview(
                    hand_id=r["hand_id"],
                    timestamp=r["played_at"],
                    table_name=r["table_name"],
                    table_size=r["table_size"],
                    stakes=r["stakes"],
                    big_blind=float(r["big_blind"]),
                    street=r["street"],
                    position=r["position"],
                    hero_cards=json.loads(r["hero_cards_json"]),
                    board_cards=json.loads(r["board_cards_json"]),
                    pot=float(r["pot"]),
                    bet_to_call=float(r["bet_to_call"]),
                    num_opponents=int(r["num_opponents"]),
                    hero_action=r["hero_action"],
                    hero_amount=float(r["hero_amount"]) if r["hero_amount"] is not None else None,
                    recommended_action=r["recommended_action"],
                    recommended_size=float(r["recommended_size"]) if r["recommended_size"] is not None else None,
                    recommended_size_label=r["recommended_size_label"],
                    equity=float(r["equity"]),
                    pot_odds=float(r["pot_odds"]),
                    ev_call=float(r["ev_call"]),
                    hand_category=r["hand_category"],
                    status=r["status"],
                    severity_score=float(r["severity_score"]),
                    note=r["note"],
                    explanation=r["explanation"],
                    hand_history=json.loads(r["hand_history_json"]),
                    facing_raise=bool(r["facing_raise"]),
                    preflop_scenario=r["preflop_scenario"],
                )
                for r in dec_rows
            ]

            total_decisions = len(all_decisions)
            ok_count = sum(1 for d in all_decisions if d.status == "ok")
            leaks_count = sum(1 for d in all_decisions if d.status in {"leak", "sizing"})
            minor_count = sum(1 for d in all_decisions if d.status == "minor")
            agreement_pct = round((ok_count / total_decisions) * 100.0, 1) if total_decisions else 100.0

            pattern_cards = _build_pattern_cards(all_decisions, pool_stats)
            patterns = [f"{c['title']} ({c['count_label']}): {c['what']} {c['tip']}" for c in pattern_cards]
            net_usd_early = round(float(agg["net_usd"]), 2)
            net_bb_early = round(float(agg["net_bb"]), 2)
            bb100_early = round((net_bb_early / hands_count) * 100.0, 1) if hands_count else 0.0
            coach_insights = _build_coach_insights(
                all_decisions,
                pool_stats,
                hands_count=hands_count,
                agreement_pct=agreement_pct,
                hero_net_usd=net_usd_early,
                hero_bb_per_100=bb100_early,
            )

            top_findings = sorted(
                [d for d in all_decisions if d.status != "ok"],
                key=lambda d: d.severity_score,
                reverse=True,
            )[:40]

            # Weekly evolution (chronological)
            weekly_rows = conn.execute(
                """
                SELECT
                    h.played_week AS period,
                    MIN(h.played_date) AS start_date,
                    MAX(h.played_date) AS end_date,
                    COUNT(*) AS hands_count,
                    ROUND(SUM(h.hero_net_usd), 2) AS net_usd,
                    ROUND(SUM(h.hero_net_bb), 2) AS net_bb,
                    SUM(h.hero_vpip) AS h_vpip,
                    SUM(h.hero_pfr) AS h_pfr,
                    SUM(h.leaks_count) AS leaks_count,
                    SUM(h.decisions_count) AS decisions_count,
                    (
                        SELECT COUNT(*)
                        FROM decisions d
                        JOIN hands h2 ON h2.hand_id = d.hand_id
                        WHERE h2.played_week = h.played_week AND d.status = 'ok'
                    ) AS ok_decisions
                FROM hands h
                GROUP BY h.played_week
                ORDER BY h.played_week ASC;
                """
            ).fetchall()

            weekly_evolution = []
            running_week_br = round(starting_bankroll + bankroll_adjustment, 2)
            for wr in weekly_rows:
                hc = int(wr["hands_count"])
                dc = int(wr["decisions_count"])
                w_net = float(wr["net_usd"])
                running_week_br = round(running_week_br + w_net, 2)
                weekly_evolution.append(
                    {
                        "period": wr["period"],
                        "start_date": wr["start_date"],
                        "end_date": wr["end_date"],
                        "hands_count": hc,
                        "net_usd": w_net,
                        "net_bb": float(wr["net_bb"]),
                        "ending_bankroll_usd": running_week_br,
                        "bb_per_100": round((float(wr["net_bb"]) / hc) * 100.0, 1) if hc else 0.0,
                        "hero_vpip_pct": round((int(wr["h_vpip"]) / hc) * 100.0, 1) if hc else 0.0,
                        "hero_pfr_pct": round((int(wr["h_pfr"]) / hc) * 100.0, 1) if hc else 0.0,
                        "leaks_count": int(wr["leaks_count"]),
                        "decisions_count": dc,
                        "agreement_pct": round((int(wr["ok_decisions"]) / dc) * 100.0, 1) if dc else 100.0,
                    }
                )

            # Daily evolution (chronological)
            daily_rows = conn.execute(
                """
                SELECT
                    h.played_date AS period,
                    COUNT(*) AS hands_count,
                    ROUND(SUM(h.hero_net_usd), 2) AS net_usd,
                    ROUND(SUM(h.hero_net_bb), 2) AS net_bb,
                    SUM(h.leaks_count) AS leaks_count,
                    SUM(h.decisions_count) AS decisions_count,
                    (
                        SELECT COUNT(*)
                        FROM decisions d
                        JOIN hands h2 ON h2.hand_id = d.hand_id
                        WHERE h2.played_date = h.played_date AND d.status = 'ok'
                    ) AS ok_decisions
                FROM hands h
                GROUP BY h.played_date
                ORDER BY h.played_date ASC;
                """
            ).fetchall()

            daily_evolution = []
            running_day_br = round(starting_bankroll + bankroll_adjustment, 2)
            for dr in daily_rows:
                hc = int(dr["hands_count"])
                dc = int(dr["decisions_count"])
                d_net = float(dr["net_usd"])
                running_day_br = round(running_day_br + d_net, 2)
                daily_evolution.append(
                    {
                        "period": dr["period"],
                        "hands_count": hc,
                        "net_usd": d_net,
                        "net_bb": float(dr["net_bb"]),
                        "ending_bankroll_usd": running_day_br,
                        "bb_per_100": round((float(dr["net_bb"]) / hc) * 100.0, 1) if hc else 0.0,
                        "leaks_count": int(dr["leaks_count"]),
                        "decisions_count": dc,
                        "agreement_pct": round((int(dr["ok_decisions"]) / dc) * 100.0, 1) if dc else 100.0,
                    }
                )

            # Recent hands list for "Todas las decisiones" filter (cap 200 most recent decisions for snappy UI)
            hands_grouped: list[dict[str, Any]] = []
            by_hand: dict[str, list[dict[str, Any]]] = {}
            for d in all_decisions[:250]:
                by_hand.setdefault(d.hand_id, []).append(asdict(d))
            for hid, dlist in by_hand.items():
                hands_grouped.append({"hand_id": hid, "decisions": dlist})

            net_usd = round(float(agg["net_usd"]), 2)
            net_bb = round(float(agg["net_bb"]), 2)
            rival_rows = conn.execute(
                f"""
                SELECT r.*
                FROM hand_rivals r
                JOIN hands h ON h.hand_id = r.hand_id
                {where_d};
                """,
                params_h,
            ).fetchall()
            rival_radar = build_rival_radar(
                [
                    {
                        "rival_id": rr["rival_id"],
                        "hands": 1,
                        "vpip": int(rr["vpip"]),
                        "pfr": int(rr["pfr"]),
                        "limp": int(rr["limp"]),
                        "fold_flop_k": int(rr["fold_flop_k"]),
                        "fold_flop_n": int(rr["fold_flop_n"]),
                        "post_agg_k": int(rr["post_agg_k"]),
                        "post_agg_n": int(rr["post_agg_n"]),
                        "contested_net_usd": float(rr["contested_net_usd"]),
                    }
                    for rr in rival_rows
                ]
            )

            return {
                "hands_count": hands_count,
                "decisions_count": total_decisions,
                "ok_count": ok_count,
                "leaks_count": leaks_count,
                "minor_count": minor_count,
                "agreement_pct": agreement_pct,
                "hero_net_usd": net_usd,
                "hero_net_bb": net_bb,
                "hero_bb_per_100": round((net_bb / hands_count) * 100.0, 1),
                "period_active": active_date or "all",
                "period_label": f"Sesión {active_date}" if active_date else "Acumulado total",
                "available_dates": available_dates,
                "bankroll": self._build_bankroll_summary(starting_bankroll, all_time_net_usd, bankroll_adjustment),
                "bayesian_pool": bayesian_pool,
                "rival_radar": rival_radar,
                "loss_xray": self.get_loss_xray(
                    round(starting_bankroll + all_time_net_usd + bankroll_adjustment, 2),
                    coach_insights["coach_profile"].get("postflop_profile"),
                    date_filter=active_date,
                ),
                "active_profile": detected_profile,
                "active_profile_label": detected_label,
                "pool_stats": pool_stats,
                "patterns": patterns,
                "pattern_cards": pattern_cards,
                "strength_cards": coach_insights["strength_cards"],
                "street_stats": coach_insights["street_stats"],
                "coach_profile": coach_insights["coach_profile"],
                "weekly_evolution": weekly_evolution,
                "daily_evolution": daily_evolution,
                "top_findings": [asdict(d) for d in top_findings],
                "hands": hands_grouped,
            }

    def get_leak_spots(self, limit: int = 80) -> list[dict[str, Any]]:
        """Fetch real mistake/opportunity spots from SQLite for targeted leak-drill training."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT d.hand_id, d.street, d.position, d.table_size, d.big_blind,
                       d.hero_cards_json, d.board_cards_json, d.pot, d.bet_to_call,
                       d.num_opponents, d.hero_action, d.recommended_action,
                       d.hand_history_json, d.facing_raise, d.preflop_scenario,
                       d.severity_score, h.active_profile,
                       COALESCE(x.hero_stack_bb, 60.0) AS hero_stack_bb
                FROM decisions d
                JOIN hands h ON h.hand_id = d.hand_id
                LEFT JOIN hand_xray x ON x.hand_id = h.hand_id
                WHERE d.status != 'ok'
                ORDER BY
                    CASE WHEN d.street IN ('TURN', 'RIVER') THEN 0 WHEN d.street = 'FLOP' THEN 1 ELSE 2 END,
                    d.severity_score DESC
                LIMIT ?;
                """,
                (int(limit),),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            out.append(
                {
                    "hand_id": r["hand_id"],
                    "street": r["street"],
                    "position": r["position"],
                    "table_size": r["table_size"],
                    "big_blind": float(r["big_blind"]),
                    "hero_cards": json.loads(r["hero_cards_json"]),
                    "board_cards": json.loads(r["board_cards_json"]),
                    "pot": float(r["pot"]),
                    "bet_to_call": float(r["bet_to_call"]),
                    "num_opponents": int(r["num_opponents"]),
                    "hero_action": r["hero_action"],
                    "recommended_action": r["recommended_action"],
                    "hand_history": json.loads(r["hand_history_json"]),
                    "facing_raise": bool(r["facing_raise"]),
                    "preflop_scenario": r["preflop_scenario"],
                    "active_profile": r["active_profile"] or "standard",
                    "hero_stack_bb": float(r["hero_stack_bb"]),
                }
            )
        return out

    def record_trainer_attempt(
        self,
        *,
        mode: str,
        category: str,
        street: str,
        position: str,
        hero_cards: list[str],
        board_cards: list[str],
        pot: float,
        bet_to_call: float,
        user_action: str,
        best_action: str,
        is_correct: bool,
    ) -> None:
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO trainer_attempts (
                    ts, mode, category, street, position, hero_cards_json, board_cards_json,
                    pot, bet_to_call, user_action, best_action, is_correct
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    ts,
                    mode,
                    category,
                    street,
                    position,
                    json.dumps(hero_cards),
                    json.dumps(board_cards),
                    float(pot),
                    float(bet_to_call),
                    user_action,
                    best_action,
                    1 if is_correct else 0,
                ),
            )

    def get_trainer_stats(self) -> dict[str, Any]:
        """Return mastery belt, current streak, accuracy, and per-category progress."""
        from .trainer import CATEGORY_LABELS_ES

        with self._connect() as conn:
            rows = conn.execute(
                "SELECT category, is_correct FROM trainer_attempts ORDER BY id ASC;"
            ).fetchall()

        total = len(rows)
        correct = sum(int(r["is_correct"]) for r in rows)
        accuracy = round((correct / total) * 100.0, 1) if total else 0.0

        cur_streak = 0
        best_streak = 0
        for r in rows:
            if int(r["is_correct"]) == 1:
                cur_streak += 1
                if cur_streak > best_streak:
                    best_streak = cur_streak
            else:
                cur_streak = 0

        if total < 10:
            belt = "Cinturón Blanco (Inicio)"
        elif accuracy >= 88.0 and total >= 50:
            belt = "Cinturón Negro (Maestro TAG)"
        elif accuracy >= 82.0 and total >= 30:
            belt = "Cinturón Morado (Avanzado)"
        elif accuracy >= 74.0 and total >= 20:
            belt = "Cinturón Azul (Sólido)"
        elif accuracy >= 62.0:
            belt = "Cinturón Amarillo (En progreso)"
        else:
            belt = "Cinturón Blanco (En entrenamiento)"

        cat_counts: dict[str, list[int]] = {}
        for r in rows:
            c = str(r["category"])
            pair = cat_counts.setdefault(c, [0, 0])
            pair[0] += int(r["is_correct"])
            pair[1] += 1

        categories = []
        for key, label in CATEGORY_LABELS_ES.items():
            ok_c, tot_c = cat_counts.get(key, [0, 0])
            if tot_c > 0:
                categories.append(
                    {
                        "category": key,
                        "label_es": label,
                        "correct": ok_c,
                        "total": tot_c,
                        "pct": round((ok_c / tot_c) * 100.0, 1),
                    }
                )
        categories.sort(key=lambda x: x["pct"])

        return {
            "total_attempts": total,
            "correct_attempts": correct,
            "accuracy_pct": accuracy,
            "current_streak": cur_streak,
            "best_streak": best_streak,
            "belt_es": belt,
            "categories": categories,
        }

    def clear_trainer_stats(self) -> int:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM trainer_attempts;")
            return cur.rowcount

    def save_recorded_spots(self, spots: list[dict[str, Any]]) -> dict[str, int]:
        """Persist manually recorded study spots (PC or imported mobile JSON), deduplicating by id."""
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        saved_new = 0
        updated = 0

        with self._connect() as conn:
            for raw in spots:
                hero_cards = list(raw.get("hero_cards") or [])
                if len(hero_cards) != 2:
                    continue
                board_cards = list(raw.get("board_cards") or [])
                spot_id = str(raw.get("id") or "").strip() or f"rec_{uuid.uuid4().hex[:12]}"
                recorded_at = str(raw.get("recorded_at") or "").strip() or now_iso
                source = str(raw.get("source") or "pc").strip().lower()
                if source not in {"pc", "mobile", "web"}:
                    source = "pc"
                session_label = str(raw.get("session_label") or f"Sesión {recorded_at[:10]}").strip()
                street = str(raw.get("street") or "").strip().upper()
                if street not in {"PREFLOP", "FLOP", "TURN", "RIVER"}:
                    b_len = len(board_cards)
                    street = "PREFLOP" if b_len == 0 else ("FLOP" if b_len == 3 else ("TURN" if b_len == 4 else "RIVER"))

                exists = conn.execute("SELECT 1 FROM recorded_spots WHERE id = ?;", (spot_id,)).fetchone()
                rec_size = raw.get("recommended_size")
                user_act = str(raw.get("user_action")).upper() if raw.get("user_action") else None
                hand_uid = derive_hand_uid({"hand_uid": raw.get("hand_uid"), "id": spot_id})
                story_steps = [str(x).strip()[:120] for x in (raw.get("story_steps") or []) if str(x).strip()][:12]
                story_json = json.dumps(story_steps, ensure_ascii=False)
                conn.execute(
                    """
                    INSERT INTO recorded_spots (
                        id, recorded_at, source, session_label, street, position, table_size,
                        table_profile, big_blind, stack_bb, num_opponents, hero_cards_json,
                        board_cards_json, pot, bet_to_call, recommended_action, recommended_size,
                        equity, pot_odds, ev_call, hand_category, user_action, note, hand_uid, story_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        pot = excluded.pot,
                        bet_to_call = excluded.bet_to_call,
                        num_opponents = excluded.num_opponents,
                        recommended_action = excluded.recommended_action,
                        recommended_size = excluded.recommended_size,
                        equity = excluded.equity,
                        pot_odds = excluded.pot_odds,
                        ev_call = excluded.ev_call,
                        hand_category = excluded.hand_category,
                        user_action = COALESCE(excluded.user_action, recorded_spots.user_action),
                        note = CASE WHEN excluded.note != '' THEN excluded.note ELSE recorded_spots.note END,
                        hand_uid = CASE WHEN excluded.hand_uid != '' THEN excluded.hand_uid ELSE recorded_spots.hand_uid END,
                        story_json = CASE WHEN excluded.story_json != '[]' THEN excluded.story_json ELSE recorded_spots.story_json END;
                    """,
                    (
                        spot_id,
                        recorded_at,
                        source,
                        session_label,
                        street,
                        str(raw.get("position") or "BTN").upper(),
                        str(raw.get("table_size") or "6-max"),
                        str(raw.get("table_profile") or "standard"),
                        float(raw.get("big_blind") or 1.0),
                        float(raw.get("stack_bb") or 100.0),
                        int(raw.get("num_opponents") or 1),
                        json.dumps(hero_cards),
                        json.dumps(board_cards),
                        float(raw.get("pot") or 0.0),
                        float(raw.get("bet_to_call") or 0.0),
                        str(raw.get("recommended_action") or "CHECK").upper(),
                        float(rec_size) if rec_size is not None else None,
                        float(raw.get("equity") or 0.0),
                        float(raw.get("pot_odds") or 0.0),
                        float(raw.get("ev_call") or 0.0),
                        str(raw.get("hand_category") or ""),
                        user_act,
                        str(raw.get("note") or "")[:240],
                        hand_uid,
                        story_json,
                    ),
                )
                if exists:
                    updated += 1
                else:
                    saved_new += 1

            total_row = conn.execute("SELECT COUNT(*) AS c FROM recorded_spots;").fetchone()
            total = int(total_row["c"]) if total_row else 0

        return {"saved_new": saved_new, "updated": updated, "total_recorded": total}

    def get_existing_hand_ids(self) -> set[str]:
        """Return all hand_ids already persisted in SQLite (<1 ms) to skip redundant Monte Carlo runs."""
        with self._connect() as conn:
            rows = conn.execute("SELECT hand_id FROM hands;").fetchall()
        return {str(r["hand_id"]) for r in rows}

    def list_recorded_dates(self) -> list[dict[str, Any]]:
        """Return distinct YYYY-MM-DD dates in recorded_spots ordered newest first."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT substr(recorded_at, 1, 10) AS rec_date, COUNT(*) AS cnt
                FROM recorded_spots
                WHERE length(recorded_at) >= 10
                GROUP BY rec_date
                ORDER BY rec_date DESC;
                """
            ).fetchall()
        return [{"date": str(r["rec_date"]), "count": int(r["cnt"])} for r in rows if r["rec_date"]]

    def list_recorded_spots(self, limit: int = 300, recorded_date: str | None = None) -> list[dict[str, Any]]:
        date_filter: str | None = None
        if recorded_date and recorded_date not in ("all", "*"):
            if recorded_date == "latest":
                dates = self.list_recorded_dates()
                date_filter = dates[0]["date"] if dates else None
            else:
                date_filter = str(recorded_date)[:10]

        with self._connect() as conn:
            if date_filter:
                rows = conn.execute(
                    """
                    SELECT * FROM recorded_spots
                    WHERE substr(recorded_at, 1, 10) = ?
                    ORDER BY recorded_at DESC, rowid DESC
                    LIMIT ?;
                    """,
                    (date_filter, int(limit)),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM recorded_spots
                    ORDER BY recorded_at DESC, rowid DESC
                    LIMIT ?;
                    """,
                    (int(limit),),
                ).fetchall()

        return [
            {
                "id": r["id"],
                "recorded_at": r["recorded_at"],
                "source": r["source"],
                "session_label": r["session_label"],
                "street": r["street"],
                "position": r["position"],
                "table_size": r["table_size"],
                "table_profile": r["table_profile"],
                "big_blind": float(r["big_blind"]),
                "stack_bb": float(r["stack_bb"]),
                "num_opponents": int(r["num_opponents"]),
                "hero_cards": json.loads(r["hero_cards_json"]),
                "board_cards": json.loads(r["board_cards_json"]),
                "pot": float(r["pot"]),
                "bet_to_call": float(r["bet_to_call"]),
                "recommended_action": r["recommended_action"],
                "recommended_size": float(r["recommended_size"]) if r["recommended_size"] is not None else None,
                "equity": float(r["equity"]),
                "pot_odds": float(r["pot_odds"]),
                "ev_call": float(r["ev_call"]),
                "hand_category": r["hand_category"],
                "user_action": r["user_action"],
                "note": r["note"],
                "hand_uid": r["hand_uid"] if "hand_uid" in r.keys() and r["hand_uid"] else derive_hand_uid({"id": r["id"]}),
                "story_steps": json.loads(r["story_json"]) if ("story_json" in r.keys() and r["story_json"]) else [],
            }
            for r in rows
        ]

    def delete_recorded_spot(self, spot_id: str) -> bool:
        with self._connect() as conn:
            if spot_id.startswith("hand:"):
                uid = spot_id[5:].strip()
                if not uid:
                    return False
                cur = conn.execute(
                    "DELETE FROM recorded_spots WHERE hand_uid = ? OR id LIKE ?;",
                    (uid, f"{uid}_%"),
                )
                return cur.rowcount > 0
            cur = conn.execute("DELETE FROM recorded_spots WHERE id = ?;", (spot_id,))
            return cur.rowcount > 0

    def clear_recorded_spots(self) -> int:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM recorded_spots;")
            return cur.rowcount

    def contrast_recorded_with_history(
        self,
        spots: list[dict[str, Any]] | None = None,
        extra_decisions: list[dict[str, Any]] | None = None,
        recorded_date: str | None = None,
    ) -> dict[str, Any]:
        """Cross-check stored (or supplied) recorded spots against stored SQLite .txt decisions."""
        avail_dates = self.list_recorded_dates()
        active_date = "all"
        if spots is not None:
            rec_list = spots
        else:
            if recorded_date == "latest":
                active_date = avail_dates[0]["date"] if avail_dates else "all"
            elif recorded_date and recorded_date != "all":
                active_date = str(recorded_date)[:10]
            rec_list = self.list_recorded_spots(
                limit=500,
                recorded_date=None if active_date == "all" else active_date,
            )
        txt_decisions: list[dict[str, Any]] = []
        if extra_decisions is not None:
            txt_decisions = list(extra_decisions)
        else:
            with self._connect() as conn:
                rows = conn.execute(
                    """
                    SELECT d.*, h.played_at, h.hero_net_usd, h.hero_net_bb
                    FROM decisions d
                    JOIN hands h ON h.hand_id = d.hand_id
                    ORDER BY h.played_at DESC, d.seq_idx ASC;
                    """
                ).fetchall()
            for r in rows:
                txt_decisions.append(
                    {
                        "hand_id": r["hand_id"],
                        "seq_idx": int(r["seq_idx"]),
                        "timestamp": r["played_at"],
                        "street": r["street"],
                        "position": r["position"],
                        "table_size": r["table_size"],
                        "big_blind": float(r["big_blind"]),
                        "hero_cards": json.loads(r["hero_cards_json"]),
                        "board_cards": json.loads(r["board_cards_json"]),
                        "pot": float(r["pot"]),
                        "bet_to_call": float(r["bet_to_call"]),
                        "num_opponents": int(r["num_opponents"]),
                        "hero_action": r["hero_action"],
                        "hero_amount": float(r["hero_amount"]) if r["hero_amount"] is not None else None,
                        "recommended_action": r["recommended_action"],
                        "recommended_size": float(r["recommended_size"]) if r["recommended_size"] is not None else None,
                        "equity": float(r["equity"]),
                        "pot_odds": float(r["pot_odds"]),
                        "ev_call": float(r["ev_call"]),
                        "hero_net_usd": float(r["hero_net_usd"]),
                        "hero_net_bb": float(r["hero_net_bb"]),
                        "facing_raise": bool(r["facing_raise"]),
                        "preflop_scenario": r["preflop_scenario"],
                        "hand_history": json.loads(r["hand_history_json"]),
                        "status": r["status"],
                        "note": r["note"],
                    }
                )
        res = contrast_recorded_spots(rec_list, txt_decisions, active_date=active_date)
        res["active_date"] = active_date
        res["available_dates"] = avail_dates
        return res

    def save_gtopen_study(self, study: dict[str, Any]) -> None:
        """Persist a solved GTOpen study card in local SQLite for review & iPhone export."""
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO gtopen_studies (
                    id, created_at, hand_id, street, position, hero_cards_json, board_cards_json,
                    pot, stack_bb, big_blind, villain_profile, trust, recommended_action,
                    recommended_es, hero_ev, summary_es, why_es, actions_json,
                    exploitability_pct, iterations, elapsed_s
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    str(study.get("id") or f"gto_{uuid.uuid4().hex[:10]}"),
                    str(study.get("created_at") or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")),
                    study.get("hand_id"),
                    str(study.get("street") or "FLOP"),
                    str(study.get("position") or "BTN"),
                    json.dumps(study.get("hero_cards") or []),
                    json.dumps(study.get("board_cards") or []),
                    float(study.get("pot") or 0.0),
                    float(study.get("stack_bb") or 100.0),
                    float(study.get("big_blind") or 1.0),
                    str(study.get("villain_profile") or "standard"),
                    float(study.get("trust") or 1.0),
                    str(study.get("recommended_action") or "CHECK"),
                    str(study.get("recommended_es") or "PASAR GRATIS"),
                    float(study["hero_ev"]) if study.get("hero_ev") is not None else None,
                    str(study.get("summary_es") or ""),
                    str(study.get("why_es") or ""),
                    json.dumps(study.get("actions") or []),
                    float(study["exploitability_pct"]) if study.get("exploitability_pct") is not None else None,
                    int(study.get("iterations") or 0),
                    float(study.get("elapsed_s") or 0.0),
                ),
            )

    def list_gtopen_studies(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM gtopen_studies ORDER BY created_at DESC, rowid DESC LIMIT ?;",
                (int(limit),),
            ).fetchall()
        return [
            {
                "id": r["id"],
                "created_at": r["created_at"],
                "hand_id": r["hand_id"],
                "street": r["street"],
                "position": r["position"],
                "hero_cards": json.loads(r["hero_cards_json"]),
                "board_cards": json.loads(r["board_cards_json"]),
                "pot": float(r["pot"]),
                "stack_bb": float(r["stack_bb"]),
                "big_blind": float(r["big_blind"]),
                "villain_profile": r["villain_profile"],
                "trust": float(r["trust"]),
                "recommended_action": r["recommended_action"],
                "recommended_es": r["recommended_es"],
                "hero_ev": float(r["hero_ev"]) if r["hero_ev"] is not None else None,
                "summary_es": r["summary_es"],
                "why_es": r["why_es"],
                "actions": json.loads(r["actions_json"]),
                "exploitability_pct": float(r["exploitability_pct"]) if r["exploitability_pct"] is not None else None,
                "iterations": int(r["iterations"]),
                "elapsed_s": float(r["elapsed_s"]),
            }
            for r in rows
        ]

    def delete_gtopen_study(self, study_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM gtopen_studies WHERE id = ?;", (study_id,))
            return cur.rowcount > 0
