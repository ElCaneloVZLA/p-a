# Poker Advisor (`poker-advisor`)

## Stack & Architecture
- **Backend / Study Engine:** Python 3.11+ (`.venv`), FastAPI (`app.py`), desktop wrapper (`desktop.py` via `pywebview`), offline zero-LLM NLHE calculator (< 200 ms).
- **Core modules (`core/`):** `advisor.py`, `equity.py` (Board-Aware Monte Carlo), `bayesian_exploit.py`, `river_solver.py` (CFR+), `auditor.py`, `contrast.py`, `history_analyzer.py`, `history_store.py`, `trainer.py`, `preflop_ranges.json`.
- **Frontend:** `static/index.html` (local desktop/web UI) and `docs/` (standalone offline iPhone/web PWA: `index.html`, `engine.js`, `ranges.js`, `sw.js`).

## Official Commands
- **Run local web server:** `.venv\Scripts\python.exe -m uvicorn app:app --reload`
- **Run desktop app:** `.venv\Scripts\python.exe desktop.py`
- **Run test suite:** `.venv\Scripts\python.exe -m pytest -v`

## Verification & Local Rules
- **Study tool only (No RTA):** never add screen capture, OCR, memory reading, or live-table hooks.
- **Privacy:** `data/`, `*.db`, and real `GG*.txt` hand histories are strictly local — NEVER commit or publish them.
- **UI clarity:** keep primary decision output in plain Spanish (1 direct action + sizing + 1-line human reason); put advanced math (`α`, `MDF`, `z`, `Δ`) inside a collapsed `<details>` block.
- **Definition of Done:** before reporting any change as complete, run `.venv\Scripts\python.exe -m pytest -v` and verify the UI (cards visible, controls responsive, zero console errors) in the browser. Keep `static/` and `docs/` PWA behavior aligned when changing core logic.
