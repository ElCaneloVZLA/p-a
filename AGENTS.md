# Poker Advisor (`poker-advisor`)

## Stack & Architecture
- **Backend / Study Engine:** Python 3.11+ (`.venv`), FastAPI (`app.py`), desktop wrapper (`desktop.py` via `pywebview`), offline zero-LLM NLHE calculator (< 200 ms).
- **Core modules (`core/`):** `advisor.py`, `equity.py` (Board-Aware Monte Carlo), `bayesian_exploit.py`, `river_solver.py` (CFR+ with Node Locking), `gtopen_bridge.py` (optional local GTOpen CPU bridge), `voice_listener.py` (offline Windows `System.Speech` worker via temp `.ps1`), `auditor.py`, `contrast.py`, `history_analyzer.py`, `history_store.py`, `trainer.py`, `preflop_ranges.json` (4 profiles: `standard`, `recreational`, `nit`, `maniac`).
- **Frontend:** `static/index.html` (local desktop/web UI) and `docs/` (standalone offline iPhone/web PWA: `index.html`, `engine.js`, `ranges.js`, `sw.js`, `manifest.webmanifest`).

## Official Commands
- **Run local web server:** `.venv\Scripts\python.exe -m uvicorn app:app --reload`
- **Run desktop app:** `.venv\Scripts\python.exe desktop.py`
- **Run test suite:** `.venv\Scripts\python.exe -m pytest -v`

## Verification & Local Rules
- **Study tool only (No RTA):** never add screen capture, OCR, memory reading, or live-table hooks.
- **Legal Shield & Clean-Room (`artgto.exe` / Closed EULAs + PolyForm Shield 1.0.0):** NEVER copy, extract, publish, or commit ranges, binaries (`*.exe`, `*.dll`), or files from `artgto.exe` (whose EULA Section 4 prohibits copying/publishing its ranges or using the program to build or train a competing product) or any other closed-EULA commercial software. Keep `LICENSE` (`PolyForm Shield License 1.0.0`) and `NOTICE` intact so third parties are likewise prohibited from copying this project's files/ranges/code to build or train a competing product.
- **Privacy:** `data/`, `*.db`, and real `GG*.txt` hand histories are strictly local — NEVER commit or publish them.
- **UI, `$` Bets & Voice Parity:** keep primary decision output in plain Spanish (1 direct action + sizing + 1-line human reason) and put advanced math (`α`, `MDF`, `z`, `Δ`) inside a collapsed `<details>` block. On Flop/Turn/River, show opponent bets in live `$` amounts plus direct `Bote $` / `CALL $` inputs (never force mental `%` conversion for opponent bets or show cryptic `(6j)` street tags), and keep the bottom meter 100% aligned with `action` (never show `GRATIS` on non-`BB` preflop spots or green `Conviene igualar` under a `FOLD`). Keep `core/voice_listener.py`, `static/index.html` (`parsePcVoiceCommand`), and `docs/engine.js` (`parseVoiceCommand`) 1:1 aligned on `"mano"` (new hand, preserving `"mano a mano"` = 1 rival), `"bote <num>"`, `"call/col/cal/pagar <num>"` (integers & decimals), and remaining rivals.
- **Visual & iPhone PWA invariants (`docs/`):** keep the dark-only **Obsidian Champagne Liquid Glass** theme (`#08080a` canvas, warm champagne `#d6b986` accents, thin Satoshi `300/400/500` typography + `SF Pro` offline fallback) while preserving familiar poker action colors and 4-color deck suits. On iPhone (`docs/index.html`), enforce design by subtraction: 1-row header (do not re-add `?` Glossary, `Vista 52`, or `Entrenar`), place `Ver fórmulas técnicas (GTO / Bayes)` and `Opciones exactas` at the **very bottom** below quick controls so the usable calculator fits on the first screen, and keep **0px horizontal overflow** at `390×844`.
- **Definition of Done:** before reporting any change as complete, run `.venv\Scripts\python.exe -m pytest -v` and verify the UI (cards visible, controls responsive, zero console errors) in the browser. Keep `static/` and `docs/` PWA behavior aligned when changing core logic.
