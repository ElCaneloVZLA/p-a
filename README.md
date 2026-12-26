# ♠️ Poker Advisor — Local NLHE Study Engine (GTO + Bayes + River CFR+)

[![Live Demo PWA](https://img.shields.io/badge/Live_Demo-iPhone_%26_Web_PWA-10b981?style=for-the-badge)](https://elcanelovzla.github.io/poker-advisor/)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3b82f6?style=for-the-badge)](https://www.python.org/)
[![Tests](https://img.shields.io/badge/Tests-17%2F17_Passing-22c55e?style=for-the-badge)](#running-tests)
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

### 4. One-Glance Offline iPhone PWA (`docs/`)
- Full JavaScript port of the evaluator, Board-Aware Monte Carlo, 3-Layer Bayesian engine, Stack/SPR logic, and dynamic **2–9 player Dealer rotation** (`2j` to `9j`).
- Works 100% offline in Airplane Mode via Service Worker.
- Try it live: **[elcanelovzla.github.io/poker-advisor](https://elcanelovzla.github.io/poker-advisor/)**

---

## 📁 Project Structure

```text
poker-advisor/
├── app.py                     # FastAPI backend (advise, history, Bayesian pool, River CFR+)
├── desktop.py                 # Native Windows desktop launcher (pywebview + uvicorn)
├── core/
│   ├── preflop_ranges.json    # 6-max & 9-max RFI / Call / 3-Bet ranges (Standard & Recreational)
│   ├── equity.py              # Board-Aware Monte Carlo (2,000 sims with treys)
│   ├── advisor.py             # TAG + Stack/SPR + Multi-street hand memory decision engine
│   ├── bayesian_exploit.py    # 3-Layer GTO (alpha/MDF/blockers) + Beta-Binomial + Delta engine
│   ├── river_solver.py        # Pure-Python O(N) exact card-removal River CFR+ Nash solver
│   ├── history_analyzer.py    # GGPoker / PokerCraft .txt parser & leak/strength coach
│   └── history_store.py       # Local SQLite persistence, bankroll sync & Loss X-Ray
├── static/
│   └── index.html             # PC single-file UI (Calculator + History + CFR+ modal)
├── docs/                      # Standalone offline iPhone PWA (GitHub Pages)
│   ├── index.html
│   ├── engine.js
│   ├── ranges.js
│   ├── sw.js
│   └── manifest.webmanifest
└── tests/
    └── test_engine.py         # 17 unit & integration tests (equity, Bayes, CFR+, accounting)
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

---

## 🤝 Open Source & Contributing

100% of this codebase is open-source under the **MIT License** — fork it, study the math, adapt it, or open a PR.

- Read [CONTRIBUTING.md](./CONTRIBUTING.md) before opening a Pull Request.
- Ideas, bug reports, and mathematical improvements are welcome in **Issues**.

---

## 📄 License

MIT License — see [LICENSE](./LICENSE).
