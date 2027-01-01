"""FastAPI backend serving the local Texas Hold'em TAG Poker Advisor."""

from __future__ import annotations

import base64
import io
from pathlib import Path
import re
import threading
from typing import Callable, Literal
import zipfile

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from core.advisor import _DEFAULT_ADVISOR, advise
from core.equity import calculate_equity_detailed
from core.gtopen_bridge import check_gtopen_status, solve_spot_with_gtopen, stop_gtopen_solve
from core.history_analyzer import analyze_hand_histories, split_raw_hands
from core.history_store import HistoryStore
from core.river_solver import solve_river_cfr
from core.trainer import TRAINER_MODES, generate_trainer_spot, grade_trainer_decision
from core.voice_listener import VOICE_LISTENER

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
DOCS_DIR = BASE_DIR / "docs"
_HISTORY_STORE = HistoryStore()

app = FastAPI(
    title="Poker Advisor — Exploitative TAG NLHE",
    description="Motor local <200 ms para decisiones Tight-Aggressive en Texas Hold'em No-Limit.",
    version="1.0.0",
)

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
if DOCS_DIR.exists():
    app.mount("/mobile", StaticFiles(directory=str(DOCS_DIR), html=True), name="mobile")


class EquityRequest(BaseModel):
    hero_cards: list[str] = Field(..., min_length=2, max_length=2)
    board_cards: list[str] = Field(default_factory=list, max_length=5)
    num_opponents: int = Field(default=1, ge=1, le=8)
    villain_range: str | None = Field(default=None)
    iterations: int = Field(default=2000, ge=100, le=10000)


class AdviseRequest(BaseModel):
    hero_cards: list[str] = Field(..., min_length=2, max_length=2)
    board_cards: list[str] = Field(default_factory=list, max_length=5)
    position: Literal["UTG", "MP", "CO", "BTN", "SB", "BB"] = "BTN"
    pot: float = Field(default=1.5, ge=0.0)
    bet_to_call: float = Field(default=0.0, ge=0.0)
    table_profile: str = Field(default="standard")
    table_size: Literal["6-max", "9-max"] = "6-max"
    num_opponents: int = Field(default=1, ge=1, le=8)
    villain_range: str | None = Field(default=None)
    big_blind: float = Field(default=1.0, gt=0.0)
    preflop_scenario: Literal["auto", "rfi", "vs_raise", "vs_3bet", "vs_5bet"] = "auto"
    facing_raise: bool = False
    raise_level: int = Field(default=0, ge=0, le=2)
    hand_history: list[str] = Field(default_factory=list)
    implied_odds: bool | None = Field(default=None)
    use_bayesian_pool: bool = Field(default=True)
    stack_bb: float = Field(default=100.0, ge=1.0, le=500.0)
    remaining_stack_bb: float | None = Field(default=None, gt=0.0, le=500.0)
    auto_stack_deduct: bool = Field(default=True)
    use_subgame_solver: bool = Field(default=True)
    read_confidence: float = Field(default=1.0, ge=0.25, le=1.0)


class RiverSolverRequest(BaseModel):
    hero_cards: list[str] = Field(..., min_length=2, max_length=2)
    board_cards: list[str] = Field(..., min_length=5, max_length=5)
    pot: float = Field(..., gt=0.0)
    bet_size: float | None = Field(default=None, gt=0.0)
    effective_stack: float | None = Field(default=None, gt=0.0)
    hero_is_ip: bool = Field(default=True)
    spot: Literal["root_oop", "ip_after_check", "facing_bet", "facing_raise", "bet_or_check"] = "facing_bet"
    oop_range: str = Field(default="top 30%")
    ip_range: str = Field(default="top 28%")
    iterations: int = Field(default=180, ge=40, le=500)
    villain_lock: Literal["none", "nit", "recreational", "maniac"] = "none"
    lock_trust: float = Field(default=1.0, ge=0.0, le=1.0)
    compare_sizes: bool = Field(default=False)


class GTOpenSolveRequest(BaseModel):
    hero_cards: list[str] = Field(..., min_length=2, max_length=2)
    board_cards: list[str] = Field(..., min_length=3, max_length=5)
    pot: float = Field(..., gt=0.0)
    effective_stack: float = Field(default=100.0, gt=0.0)
    big_blind: float = Field(default=1.0, gt=0.0)
    position: str = Field(default="BTN")
    hero_is_ip: bool = Field(default=True)
    villain_profile: str = Field(default="standard")
    trust: float = Field(default=1.0, ge=0.0, le=1.0)
    is_3bet_pot: bool = Field(default=False)
    hero_real_action: str | None = Field(default=None)
    hand_id: str | None = Field(default=None)
    max_wait_s: float = Field(default=90.0, ge=5.0, le=240.0)
    save_study: bool = Field(default=True)


@app.get("/", include_in_schema=False)
def serve_index() -> FileResponse:
    return FileResponse(
        STATIC_DIR / "index.html",
        headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
    )


@app.get("/api/health")
def health_check() -> dict[str, str]:
    return {"status": "ok", "strategy": "Tight-Aggressive Exploitative"}


@app.get("/api/ranges")
def get_preflop_ranges_summary() -> dict:
    return {
        "metadata": _DEFAULT_ADVISOR.metadata,
        "range_percentages": _DEFAULT_ADVISOR.range_pcts,
    }


@app.post("/api/equity")
def compute_equity(payload: EquityRequest) -> dict:
    try:
        res = calculate_equity_detailed(
            hero_cards=payload.hero_cards,
            board_cards=payload.board_cards,
            num_opponents=payload.num_opponents,
            villain_range=payload.villain_range,
            iterations=payload.iterations,
        )
        return {
            "equity": res.equity,
            "win_rate": res.win_rate,
            "tie_rate": res.tie_rate,
            "iterations": res.iterations,
            "elapsed_ms": round(res.elapsed_ms, 2),
        }
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


_QUICK_HAND_ID_RE = re.compile(r"Poker Hand #([^:\s]+):")


class HistoryFileItem(BaseModel):
    name: str = "historial.txt"
    content: str = Field(..., min_length=1)


class ZipHistoryFileItem(BaseModel):
    name: str = "pokercraft.zip"
    content_b64: str = Field(..., min_length=4)


class AnalyzeHistoryRequest(BaseModel):
    files: list[HistoryFileItem] = Field(default_factory=list)
    zips: list[ZipHistoryFileItem] = Field(default_factory=list)
    table_profile: str = Field(default="auto")
    save_to_db: bool = Field(default=True)
    contrast_date: str = Field(default="all")


class AutoImportDownloadsRequest(BaseModel):
    table_profile: str = Field(default="auto")
    contrast_date: str = Field(default="latest")


def _extract_gg_texts_from_zip_bytes(raw_bytes: bytes) -> list[str]:
    """Extract all GGPoker / PokerCraft .txt hand histories inside a .zip archive in memory."""
    texts: list[str] = []
    try:
        with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
            for info in zf.infolist():
                if info.is_dir() or "__MACOSX" in info.filename:
                    continue
                if not info.filename.lower().endswith(".txt") or info.file_size > 20 * 1024 * 1024:
                    continue
                txt = zf.read(info.filename).decode("utf-8", errors="replace")
                if "Poker Hand #" in txt:
                    texts.append(txt)
    except (zipfile.BadZipFile, OSError):
        return []
    return texts


def scan_ggpoker_downloads(downloads_dir: Path | None = None) -> tuple[list[str], list[str]]:
    """
    Find the most recent GGPoker / PokerCraft .zip or .txt download in ~/Downloads.

    Returns (source_descriptions, extracted_raw_texts).
    """
    dl_dir = downloads_dir if downloads_dir is not None else (Path.home() / "Downloads")
    if not dl_dir.exists() or not dl_dir.is_dir():
        return [], []

    candidates: list[tuple[float, Path]] = []
    for entry in dl_dir.iterdir():
        if not entry.is_file():
            continue
        low = entry.name.lower()
        if not (low.endswith(".zip") or low.endswith(".txt")):
            continue
        try:
            st = entry.stat()
        except OSError:
            continue
        # Skip huge unrelated archives (> 35 MB) so scanning takes < 15 ms
        if st.st_size <= 0 or st.st_size > 35 * 1024 * 1024:
            continue
        candidates.append((st.st_mtime, entry))

    candidates.sort(key=lambda x: x[0], reverse=True)

    sources: list[str] = []
    raw_texts: list[str] = []
    newest_gg_mtime: float | None = None

    for mtime, path in candidates[:30]:
        if newest_gg_mtime is not None and (newest_gg_mtime - mtime) > 1200.0:
            # Stop once files are > 20 minutes older than the latest PokerCraft batch
            break
        low = path.name.lower()
        if low.endswith(".zip"):
            try:
                z_texts = _extract_gg_texts_from_zip_bytes(path.read_bytes())
            except OSError:
                continue
            if z_texts:
                if newest_gg_mtime is None:
                    newest_gg_mtime = mtime
                sources.append(f"{path.name} ({len(z_texts)} .txt)")
                raw_texts.extend(z_texts)
        elif low.endswith(".txt"):
            try:
                with path.open("rb") as fh:
                    head = fh.read(2048).decode("utf-8", errors="replace")
                if "Poker Hand #" not in head:
                    continue
                full_txt = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if newest_gg_mtime is None:
                newest_gg_mtime = mtime
            sources.append(path.name)
            raw_texts.append(full_txt)

    return sources, raw_texts


@app.post("/api/analyze-history")
def analyze_history(payload: AnalyzeHistoryRequest) -> dict:
    try:
        raw_texts = [f.content for f in payload.files if f.content.strip()]
        for zf_item in payload.zips:
            try:
                z_bytes = base64.b64decode(zf_item.content_b64)
            except Exception as exc:
                raise ValueError(f"Archivo .zip inválido ({zf_item.name}).") from exc
            extracted = _extract_gg_texts_from_zip_bytes(z_bytes)
            raw_texts.extend(extracted)

        if not raw_texts:
            raise ValueError("No se encontraron manos de GGPoker / PokerCraft en los archivos seleccionados.")

        report = analyze_hand_histories(
            raw_texts=raw_texts,
            table_profile=payload.table_profile,
        )
        if payload.save_to_db:
            sync_info = _HISTORY_STORE.save_report(report)
            report["db_sync"] = sync_info
            report["cumulative"] = _HISTORY_STORE.get_summary()
            report["contrast"] = _HISTORY_STORE.contrast_recorded_with_history(
                recorded_date=payload.contrast_date,
            )
        return report
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/history/auto-import-downloads")
def auto_import_latest_ggpoker_download(payload: AutoImportDownloadsRequest | None = None) -> dict:
    prof = payload.table_profile if payload else "auto"
    c_date = payload.contrast_date if payload else "latest"
    sources, raw_texts = scan_ggpoker_downloads()
    if not raw_texts:
        raise HTTPException(
            status_code=404,
            detail=(
                "No encontré ninguna descarga .zip o .txt de GGPoker en tu carpeta Descargas. "
                "En GGPoker abre PokerCraft → Hold'em → Download y vuelve a pulsar este botón."
            ),
        )

    all_blocks = split_raw_hands(raw_texts)
    existing_ids = _HISTORY_STORE.get_existing_hand_ids()
    new_blocks: list[str] = []
    already_in_db = 0
    for blk in all_blocks:
        m = _QUICK_HAND_ID_RE.search(blk)
        if m and m.group(1) in existing_ids:
            already_in_db += 1
        else:
            new_blocks.append(blk)

    saved_new = 0
    if new_blocks:
        try:
            fresh_report = analyze_hand_histories(
                raw_texts=["\n\n".join(new_blocks)],
                table_profile=prof,
            )
            sync_info = _HISTORY_STORE.save_report(fresh_report)
            saved_new = int(sync_info.get("saved_new_hands", 0))
            already_in_db += int(sync_info.get("skipped_duplicates", 0))
        except ValueError as exc:
            if already_in_db == 0:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

    cumulative = _HISTORY_STORE.get_summary()
    contrast = _HISTORY_STORE.contrast_recorded_with_history(recorded_date=c_date)
    spots = _HISTORY_STORE.list_recorded_spots(limit=500)
    return {
        "ok": True,
        "matched_sources": sources,
        "total_hands_in_download": len(all_blocks),
        "saved_new_hands": saved_new,
        "skipped_duplicates": already_in_db,
        "db_sync": {
            "saved_new_hands": saved_new,
            "skipped_duplicates": already_in_db,
            "total_hands_in_db": cumulative.get("hands_count", 0),
        },
        "cumulative": cumulative,
        "spots": spots,
        "contrast": contrast,
    }


class BankrollUpdateRequest(BaseModel):
    starting_bankroll: float | None = Field(default=None, ge=0.0, le=1000000.0)
    actual_current_bankroll: float | None = Field(default=None, ge=0.0, le=1000000.0)
    reset_adjustment: bool = Field(default=False)


@app.get("/api/history/summary")
def get_saved_history_summary(period: str = "all") -> dict:
    return _HISTORY_STORE.get_summary(period=period)


@app.get("/api/bayesian-pool")
def get_bayesian_pool() -> dict:
    return _HISTORY_STORE.get_bayesian_pool()


@app.post("/api/river-solver")
def run_river_solver(payload: RiverSolverRequest) -> dict:
    try:
        return solve_river_cfr(
            hero_cards=payload.hero_cards,
            board_cards=payload.board_cards,
            pot=payload.pot,
            bet_size=payload.bet_size,
            effective_stack=payload.effective_stack,
            hero_is_ip=payload.hero_is_ip,
            spot=payload.spot,
            oop_range=payload.oop_range,
            ip_range=payload.ip_range,
            iterations=payload.iterations,
            villain_lock=payload.villain_lock,
            lock_trust=payload.lock_trust,
            compare_sizes=payload.compare_sizes,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/gtopen/status")
def get_gtopen_status() -> dict:
    return check_gtopen_status()


@app.post("/api/gtopen/solve")
def post_gtopen_solve(payload: GTOpenSolveRequest) -> dict:
    try:
        study = solve_spot_with_gtopen(
            hero_cards=payload.hero_cards,
            board_cards=payload.board_cards,
            pot=payload.pot,
            effective_stack=payload.effective_stack,
            big_blind=payload.big_blind,
            position=payload.position,
            hero_is_ip=payload.hero_is_ip,
            villain_profile=payload.villain_profile,
            trust=payload.trust,
            is_3bet_pot=payload.is_3bet_pot,
            hero_real_action=payload.hero_real_action,
            hand_id=payload.hand_id,
            max_wait_s=payload.max_wait_s,
        )
        if payload.save_study:
            _HISTORY_STORE.save_gtopen_study(study)
        return study
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/gtopen/stop")
def post_gtopen_stop() -> dict:
    return stop_gtopen_solve()


@app.get("/api/gtopen/studies")
def get_gtopen_studies(limit: int = 100) -> dict:
    studies = _HISTORY_STORE.list_gtopen_studies(limit=limit)
    return {"studies": studies, "total": len(studies)}


@app.delete("/api/gtopen/studies/{study_id}")
def delete_gtopen_study(study_id: str) -> dict:
    deleted = _HISTORY_STORE.delete_gtopen_study(study_id)
    return {"deleted": deleted, "studies": _HISTORY_STORE.list_gtopen_studies(limit=100)}


@app.put("/api/history/bankroll")
def update_starting_bankroll(payload: BankrollUpdateRequest) -> dict:
    if (
        payload.starting_bankroll is None
        and payload.actual_current_bankroll is None
        and not payload.reset_adjustment
    ):
        raise HTTPException(
            status_code=400,
            detail="Envía starting_bankroll, actual_current_bankroll o reset_adjustment.",
        )
    if payload.starting_bankroll is not None:
        _HISTORY_STORE.set_starting_bankroll(payload.starting_bankroll)
    if payload.reset_adjustment:
        _HISTORY_STORE.set_bankroll_adjustment(0.0)
    if payload.actual_current_bankroll is not None:
        _HISTORY_STORE.sync_actual_bankroll(payload.actual_current_bankroll)
    summary = _HISTORY_STORE.get_summary()
    return {
        "starting_bankroll": summary["bankroll"]["starting_usd"],
        "bankroll": summary["bankroll"],
        "cumulative": summary,
    }


@app.post("/api/history/recompute")
def recompute_saved_history() -> dict:
    stats = _HISTORY_STORE.recompute_all()
    return {
        **stats,
        "cumulative": _HISTORY_STORE.get_summary(),
    }


@app.delete("/api/history")
def clear_saved_history() -> dict:
    deleted = _HISTORY_STORE.clear()
    return {"deleted_hands": deleted}


class TrainerGradeRequest(BaseModel):
    spot: dict
    user_action: Literal["FOLD", "CHECK", "CALL", "RAISE", "BET"]
    use_bayesian_pool: bool = Field(default=False)


@app.get("/api/trainer/next")
def get_next_trainer_spot(
    mode: str = "my_leaks",
    big_blind: float = 1.0,
    last_hand_id: str | None = None,
) -> dict:
    leak_pool = _HISTORY_STORE.get_leak_spots(limit=80) if mode == "my_leaks" else None
    spot = generate_trainer_spot(
        mode=mode,
        big_blind=big_blind,
        leak_pool=leak_pool,
        last_hand_id=last_hand_id,
    )
    return {
        "spot": spot,
        "modes": TRAINER_MODES,
        "leak_pool_count": len(leak_pool) if leak_pool else 0,
        "stats": _HISTORY_STORE.get_trainer_stats(),
    }


@app.post("/api/trainer/grade")
def post_grade_trainer_decision(payload: TrainerGradeRequest) -> dict:
    try:
        pool_model = _HISTORY_STORE.get_bayesian_pool() if payload.use_bayesian_pool else None
        result = grade_trainer_decision(
            spot=payload.spot,
            user_action=payload.user_action,
            bayesian_pool=pool_model,
        )
        _HISTORY_STORE.record_trainer_attempt(
            mode=str(payload.spot.get("mode", "flop_turn_river")),
            category=str(payload.spot.get("category", "flop_free")),
            street=str(payload.spot.get("street", "FLOP")),
            position=str(payload.spot.get("position", "BTN")),
            hero_cards=list(payload.spot.get("hero_cards", [])),
            board_cards=list(payload.spot.get("board_cards", [])),
            pot=float(payload.spot.get("pot", 0.0)),
            bet_to_call=float(payload.spot.get("bet_to_call", 0.0)),
            user_action=result["user_action"],
            best_action=result["best_action"],
            is_correct=result["is_correct"],
        )
        result["stats"] = _HISTORY_STORE.get_trainer_stats()
        return result
    except (ValueError, KeyError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/trainer/stats")
def get_trainer_stats() -> dict:
    return _HISTORY_STORE.get_trainer_stats()


@app.delete("/api/trainer/stats")
def clear_trainer_stats() -> dict:
    deleted = _HISTORY_STORE.clear_trainer_stats()
    return {"deleted_attempts": deleted, "stats": _HISTORY_STORE.get_trainer_stats()}


class RecordedSpotItem(BaseModel):
    id: str | None = None
    recorded_at: str | None = None
    source: str = "pc"
    session_label: str | None = None
    street: str | None = None
    position: str = "BTN"
    table_size: str = "6-max"
    table_profile: str = "standard"
    big_blind: float = Field(default=1.0, gt=0.0)
    stack_bb: float = Field(default=100.0, ge=0.5, le=1000.0)
    num_opponents: int = Field(default=1, ge=1, le=8)
    hero_cards: list[str] = Field(..., min_length=2, max_length=2)
    board_cards: list[str] = Field(default_factory=list, max_length=5)
    pot: float = Field(default=0.0, ge=0.0)
    bet_to_call: float = Field(default=0.0, ge=0.0)
    recommended_action: str = "CHECK"
    recommended_size: float | None = None
    equity: float = Field(default=0.0, ge=0.0, le=1.0)
    pot_odds: float = Field(default=0.0, ge=0.0, le=1.0)
    ev_call: float = 0.0
    hand_category: str = ""
    user_action: str | None = None
    note: str = ""
    hand_uid: str = ""
    story_steps: list[str] = Field(default_factory=list)


class SaveRecordedRequest(BaseModel):
    spots: list[RecordedSpotItem] = Field(..., min_length=1)


class ContrastRequest(BaseModel):
    spots: list[RecordedSpotItem] | None = None
    files: list[HistoryFileItem] | None = None
    table_profile: str = Field(default="auto")


@app.get("/api/recorded")
def get_recorded_spots(date: str = "all") -> dict:
    spots = _HISTORY_STORE.list_recorded_spots(limit=500, recorded_date=date)
    return {
        "spots": spots,
        "total": len(spots),
        "available_dates": _HISTORY_STORE.list_recorded_dates(),
    }


@app.post("/api/recorded")
def save_recorded_spots(payload: SaveRecordedRequest, date: str = "latest") -> dict:
    sync = _HISTORY_STORE.save_recorded_spots([s.model_dump() for s in payload.spots])
    spots = _HISTORY_STORE.list_recorded_spots(limit=500)
    contrast = _HISTORY_STORE.contrast_recorded_with_history(recorded_date=date)
    return {
        **sync,
        "spots": spots,
        "contrast": contrast,
    }


@app.delete("/api/recorded/{spot_id}")
def delete_recorded_spot(spot_id: str, date: str = "latest") -> dict:
    deleted = _HISTORY_STORE.delete_recorded_spot(spot_id)
    spots = _HISTORY_STORE.list_recorded_spots(limit=500)
    return {
        "deleted": deleted,
        "total": len(spots),
        "spots": spots,
        "contrast": _HISTORY_STORE.contrast_recorded_with_history(recorded_date=date),
    }


@app.delete("/api/recorded")
def clear_recorded_spots() -> dict:
    deleted = _HISTORY_STORE.clear_recorded_spots()
    return {
        "deleted_spots": deleted,
        "spots": [],
        "contrast": _HISTORY_STORE.contrast_recorded_with_history(spots=[]),
    }


@app.get("/api/contrast")
def get_contrast_report(date: str = "all") -> dict:
    spots = _HISTORY_STORE.list_recorded_spots(limit=500)
    return {
        "spots": spots,
        "contrast": _HISTORY_STORE.contrast_recorded_with_history(recorded_date=date),
    }


@app.post("/api/contrast")
def post_contrast_report(payload: ContrastRequest) -> dict:
    try:
        spots = [s.model_dump() for s in payload.spots] if payload.spots is not None else None
        extra_decs = None
        if payload.files:
            report = analyze_hand_histories(
                raw_texts=[f.content for f in payload.files],
                table_profile=payload.table_profile,
            )
            extra_decs = []
            for h in report.get("hands", []):
                h_net = h.get("hero_net_usd")
                for dec in h.get("decisions", []):
                    extra_decs.append({**dec, "hero_net_usd": h_net})
        return {
            "contrast": _HISTORY_STORE.contrast_recorded_with_history(
                spots=spots,
                extra_decisions=extra_decs,
            )
        }
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/advise")
def get_advice(payload: AdviseRequest) -> dict:
    try:
        pool_model = _HISTORY_STORE.get_bayesian_pool() if payload.use_bayesian_pool else None
        result = advise(
            hero_cards=payload.hero_cards,
            board_cards=payload.board_cards,
            position=payload.position,
            pot=payload.pot,
            bet_to_call=payload.bet_to_call,
            table_profile=payload.table_profile,
            table_size=payload.table_size,
            num_opponents=payload.num_opponents,
            villain_range=payload.villain_range,
            big_blind=payload.big_blind,
            preflop_scenario=payload.preflop_scenario,
            facing_raise=payload.facing_raise,
            raise_level=payload.raise_level,
            hand_history=payload.hand_history or None,
            implied_odds=payload.implied_odds,
            bayesian_pool=pool_model,
            stack_bb=payload.stack_bb,
            remaining_stack_bb=payload.remaining_stack_bb,
            auto_stack_deduct=payload.auto_stack_deduct,
            use_subgame_solver=payload.use_subgame_solver,
            read_confidence=payload.read_confidence,
        )
        data = result.to_dict()
        data["elapsed_ms"] = round(result.elapsed_ms, 2)
        return data
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


class VoiceStartRequest(BaseModel):
    use_mic: bool = True
    initial_gate_open: bool = True
    min_conf: float | None = Field(default=None, ge=0.2, le=0.85)


class VoiceGateRequest(BaseModel):
    open: bool = False
    tail_ms: int = Field(default=420, ge=0, le=1500)
    min_conf: float | None = Field(default=None, ge=0.2, le=0.85)


class VoiceSpeakRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=240)


class VoiceEmulateRequest(BaseModel):
    phrase: str = Field(..., min_length=1, max_length=240)


class WindowOnTopRequest(BaseModel):
    on_top: bool = False


_WINDOW_CTRL_LOCK = threading.Lock()
_WINDOW_GET_ON_TOP: Callable[[], bool] | None = None
_WINDOW_SET_ON_TOP: Callable[[bool], bool] | None = None


def register_desktop_window_controller(
    get_on_top: Callable[[], bool],
    set_on_top: Callable[[bool], bool],
) -> None:
    """Register thread-safe desktop window controls (called by desktop.py)."""
    global _WINDOW_GET_ON_TOP, _WINDOW_SET_ON_TOP
    with _WINDOW_CTRL_LOCK:
        _WINDOW_GET_ON_TOP = get_on_top
        _WINDOW_SET_ON_TOP = set_on_top


def unregister_desktop_window_controller() -> None:
    """Clear desktop window controls when desktop window closes or in tests."""
    global _WINDOW_GET_ON_TOP, _WINDOW_SET_ON_TOP
    with _WINDOW_CTRL_LOCK:
        _WINDOW_GET_ON_TOP = None
        _WINDOW_SET_ON_TOP = None


@app.get("/api/window/state")
def get_window_state() -> dict:
    with _WINDOW_CTRL_LOCK:
        getter = _WINDOW_GET_ON_TOP
    if getter is None:
        return {"desktop": False, "on_top": False}
    try:
        return {"desktop": True, "on_top": bool(getter())}
    except Exception:
        return {"desktop": True, "on_top": False}


@app.post("/api/window/on_top")
def set_window_on_top(payload: WindowOnTopRequest) -> dict:
    with _WINDOW_CTRL_LOCK:
        setter = _WINDOW_SET_ON_TOP
    if setter is None:
        return {"ok": False, "desktop": False, "on_top": False}
    try:
        applied = bool(setter(bool(payload.on_top)))
        return {"ok": True, "desktop": True, "on_top": applied}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"No se pudo cambiar Fijar arriba: {exc}") from exc


@app.post("/api/voice/start")
def start_local_voice(payload: VoiceStartRequest | None = None) -> dict:
    use_mic = True if payload is None else payload.use_mic
    gate_open = True if payload is None else payload.initial_gate_open
    min_conf = None if payload is None else payload.min_conf
    return VOICE_LISTENER.start(use_mic=use_mic, initial_gate_open=gate_open, min_conf=min_conf)


@app.post("/api/voice/gate")
def set_local_voice_gate(payload: VoiceGateRequest) -> dict:
    return VOICE_LISTENER.set_gate(is_open=payload.open, tail_ms=payload.tail_ms, min_conf=payload.min_conf)


@app.post("/api/voice/stop")
def stop_local_voice() -> dict:
    return VOICE_LISTENER.stop()


@app.get("/api/voice/events")
def get_local_voice_events(after: int = 0) -> dict:
    return VOICE_LISTENER.poll_events(after_seq=after)


@app.post("/api/voice/speak")
def speak_local_voice(payload: VoiceSpeakRequest) -> dict:
    return VOICE_LISTENER.speak(payload.text)


@app.post("/api/voice/emulate")
def emulate_local_voice(payload: VoiceEmulateRequest) -> dict:
    return VOICE_LISTENER.emulate(payload.phrase)

