# ♠️ Poker Advisor — Local NLHE Study Engine (GTO + Bayes + River CFR+)

[![Live Demo PWA](https://img.shields.io/badge/Live_Demo-iPhone_%26_Web_PWA-10b981?style=for-the-badge)](https://elcanelovzla.github.io/poker-advisor/)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3b82f6?style=for-the-badge)](https://www.python.org/)
[![Tests](https://img.shields.io/badge/Tests-20%2F20_Passing-22c55e?style=for-the-badge)](#running-tests)
[![License: MIT](https://img.shields.io/badge/License-MIT-f59e0b?style=for-the-badge)](./LICENSE)

A **100% local, zero-LLM, sub-200 ms** Texas Hold'em No-Limit (NLHE) study engine, offline iPhone PWA, and post-session hand-history auditor. Built for rapid decision training, leak detection, and mathematical calibration — with **zero external APIs** and **zero screen scraping**.

> **Study & Training Tool Only (No RTA):** This project is strictly an offline calculator, training simulator, and post-session `.txt` hand-history analyzer. It contains **no** screen capture, OCR, memory reading, or real-time table hooks. Never use decision assistance tools during live real-money games.

---

## ✨ Key Capabilities

### 1. Three-Layer Decision Architecture (`< 50 ms`)
- **Layer 1 · Game Theory Baseline:** Computes exact bluff breakeven threshold $\alpha = \frac{s}{1 + s}$, Minimum Defense Frequency $\text{MDF} = 1 - \alpha$, **Board-Aware Monte Carlo** (2,000 iterations conditioning villain ranges to the actual board), equity realization, implied odds, and **card-removal blockers** (nut-flush blockers, straight blockers, top-set blockers, unblocking missed draws).
- **Layer 2 · Beta-Binomial Bayesian Pool Model:** Tracks 8 real opponent tendencies (`VPIP`, `PFR`, `Fold-to-3Bet`, `Fold-to-CBet Flop/Turn/River`, `Turn/River Aggression`, `WTSD`) from imported `.txt` hand histories:
  $$\hat{p} = \frac{k + m \cdot b}{n + m}, \qquad z = \frac{\hat{p} - p^*}{\sigma}$$
  Exploits stay **disarmed (GTO)** until sample size and $|z|$ clear statistical noise.
- **Layer 3 · Calibrated Exploit Line:** Applies a bounded, sample-damped deviation away from equilibrium:
  $$\Delta = \operatorname{clamp}\!\big(\kappa(\hat{p} - p^*),\; -\text{cap},\; +\text{cap}\big) \cdot \frac{n}{n + 15}$$
  Displays **both** the GTO equilibrium line and the Bayesian exploit line side-by-side.

### 2. Offline River Nash Equilibrium Solver (`CFR+`)
- Pure-Python **Counterfactual Regret Minimization Plus (`CFR+`)** solver (`core/river_solver.py`) for post-session River auditing.
- Uses an exact **$O(N)$ inclusion-exclusion 52-card-removal showdown evaluator** (verified against naive $O(N^2)$ pair evaluation to `< 1e-11` error).
- Converges to **`~0.05%–0.06%` pot exploitability** in **`~150 ms`** with zero NumPy/C++ dependencies.

### 3. Post-Session Hand History Auditor & Bankroll X-Ray (PC + SQLite)
- Imports exported PokerCraft / GGPoker `.txt` files locally into SQLite (`data/poker_history.db`, never uploaded).
- Penny-exact accounting including **EV Cashout Risk / Receives Cashout**, **missed blinds**, **time bank cards**, **rake**, and **jackpot drops**.
- Generates **Loss X-Ray** diagnostics (fees paid, performance by stack depth `<25 BB / 25–50 BB / 50+ BB`, short-handed vs full-ring ROI, postflop aggression & fold-to-bet vs MDF) and **Live Coach** cues.

### 4. Offline Training Gym & Real-Leak Drills (`🎮 Entrenar`)
- Zero-risk interactive poker gym built directly into both the PC app (`core/trainer.py` + SQLite mastery tracking) and the standalone offline iPhone PWA (`docs/index.html`).
- **5 targeted drill modes:** **My Real Leaks** (replays your exact Turn/River/Flop mistakes from SQLite!), **Flop / Turn / River**, **Call vs Fold**, **Bet vs Check**, and **Preflop** (including short-stack `16 BB` spots).
- Tracks live streak, per-situation mastery bars, and belt progression (*White → Yellow → Blue → Purple → Black*).

### 5. Real-Time Coherence Auditor, Exact Outs & Modo Claro (`core/auditor.py`)
- **7-point coherence watchdog** runs on every verdict (`< 0.05 ms`), guaranteeing zero logical contradictions (never folds when checking is free, never raises with 0 chips behind, exact pot-odds validation).
- **Human-friendly exact outs explainer:** enumerates the exact cards that complete your flush or straight on Flop/Turn and flags *"dirty"* outs that simultaneously open a rival flush danger.
- **Modo Claro UX:** displays one unambiguous action order in plain everyday Spanish on the main screen, while keeping advanced GTO/Bayes formulas (`α`, `MDF`, `Δ`, `z`) neatly tucked inside a collapsible drawer.

### 6. Manual Session Recorder & `.txt` Contrast Engine (`core/contrast.py` + `docs/engine.js`)
- **Zero-server manual study recorder (`Grabar sesión`):** toggle recording on PC (saved locally to SQLite) or on iPhone/Web (saved locally in browser memory, with 1-tap JSON export/import and clipboard copy between phone and PC — exported sessions stay saved permanently and automatically re-contrast as new `.txt` histories arrive).
- Auto-captures each street snapshot on street advance or `Nueva Mano`, plus manual quick-save with optional study notes (preserved across auto-saves), always-visible exact `Pot ($)` / `Bet ($)` inputs, and automatic `Rivales en el bote → 1` reset when entering the Flop.
- **Side-by-side `.txt` contrast:** matches recorded spots against real GGPoker / PokerCraft `.txt` histories (order-independent card matching) with filter pills (`Todas` / `Con diferencias` / `Pendientes` / `Limpias`), measuring **plan adherence %**, **postflop opponent mismatches**, **input accuracy** (without false preflop `$0 vs 1 BB` noise), and **verdict-change detection**.

### 7. One-Glance Offline iPhone PWA & Cumulative Mobile `.txt` Analyzer (`docs/`)
- Full JavaScript port of the evaluator, Board-Aware Monte Carlo, 3-Layer Bayesian engine, Stack/SPR logic, Coherence Auditor, Exact Outs, Offline Training Gym, **Manual Session Recorder**, **`.txt` Contrast Engine**, and dynamic **2–9 player Dealer rotation** (`2j` to `9j`).
- **100% client-side cumulative offline `.txt` analyzer (`📂 .txt`):** upload GGPoker / PokerCraft `.txt` files directly on iPhone without a server; new files merge and deduplicate automatically by `hand_id` with previous sessions, showing net USD, `BB/100`, **Errors vs. Clean Variance**, fees, street accuracy, top leaks, side-by-side contrast, and **1-tap Bayesian pool calibration** directly on the phone.
- **Session / Date Period Filter (PC):** switch the Financial X-Ray & KPIs between **All-Time Cumulative**, **Latest Session**, or any specific session date, with **Errors vs. Clean Variance** decomposition.
- Works 100% offline in Airplane Mode via Service Worker (`TAG v21`).
- Try it live: **[elcanelovzla.github.io/poker-advisor](https://elcanelovzla.github.io/poker-advisor/)**

---

## 📁 Project Structure

```text
poker-advisor/
├── app.py                     # FastAPI backend (advise, trainer, history, recorded spots, contrast, River CFR+)
├── desktop.py                 # Native Windows desktop launcher (pywebview + uvicorn)
├── core/
│   ├── preflop_ranges.json    # 6-max & 9-max RFI / Call / 3-Bet ranges (Standard & Recreational)
│   ├── equity.py              # Board-Aware Monte Carlo (2,000 sims with treys)
│   ├── advisor.py             # TAG + Stack/SPR + Multi-street hand memory decision engine
│   ├── auditor.py             # 7-point verdict coherence watchdog & exact-outs explainer
│   ├── contrast.py            # Recorded study-spot vs. .txt hand-history contrast engine
│   ├── trainer.py             # Offline training gym & SQLite real-leak drill engine
│   ├── bayesian_exploit.py    # 3-Layer GTO (alpha/MDF/blockers) + Beta-Binomial + Delta engine
│   ├── river_solver.py        # Pure-Python O(N) exact card-removal River CFR+ Nash solver
│   ├── history_analyzer.py    # GGPoker / PokerCraft .txt parser & leak/strength coach
│   └── history_store.py       # Local SQLite persistence, recorded sessions, bankroll sync, Loss X-Ray & trainer belts
├── static/
│   └── index.html             # PC single-file UI (Calculator + Recorder + Trainer Gym + History/Contrast + CFR+)
├── docs/                      # Standalone offline iPhone PWA (GitHub Pages)
│   ├── index.html             # Mobile UI (Calculator + Recorder + Trainer + Offline .txt Analyzer & Contrast)
│   ├── engine.js              # Full client-side JS engine + .txt parser + contrast engine
│   ├── ranges.js
│   ├── sw.js                  # Offline Service Worker cache (TAG v21)
│   └── manifest.webmanifest
└── tests/
    └── test_engine.py         # 20 unit & integration tests (equity, auditor, trainer, contrast, Bayes, CFR+)
```

---

## 🚀 Quick Start (Local PC)

```bash
# 1. Create & activate virtual environment (Python 3.11+)
python -m venv .venv
.venv\Scripts\activate      # Windows
# source .venv/bin/activate # macOS / Linux

# 2. Install dependencies
pip install -r requirements.txt

# 3. Launch web server
uvicorn app:app --reload
# Open http://127.0.0.1:8000

# Optional: launch native desktop window (Windows)
python desktop.py
```

---

## 🧪 Running Tests

```bash
pytest -v
```

Verifies:
- Preflop equity benchmarks (`AA` ~85% vs random) & Flop draw math (9-out flush draw ~35% vs top pair).
- Pot odds, EV, multiway 9-max latency (`< 200 ms`), 3-Bet/4-Bet/5-Bet, and short-stack SPR traps.
- Penny-exact GGPoker accounting (`EV Cashout Risk`, `missed blinds`, `time bank cards`).
- Exact 3-Layer Beta-Binomial posteriors, noise-gated z-scores, and card-removal blockers.
- River `CFR+` solver: $O(N)$ vs $O(N^2)$ exact card-removal parity (`< 1e-11`), `EV(FOLD) = $0.00`, and Nash exploitability `< 0.5%` of pot.
- 7-point coherence watchdog, exact outs + dirty flush-danger card detection, and offline trainer spot generation/grading.
- Manual session recording, SQLite deduplication, `.txt` vs. recorded-spot contrast (adherence, input diffs, verdict-change alerts), and REST API endpoints.

---

## 🤝 Open Source & Contributing

100% of this codebase is open-source under the **MIT License** — fork it, study the math, adapt it, or open a PR.

- Read [CONTRIBUTING.md](./CONTRIBUTING.md) before opening a Pull Request.
- Ideas, bug reports, and mathematical improvements are welcome in **Issues**.

---

## 📄 License

MIT License — see [LICENSE](./LICENSE).
