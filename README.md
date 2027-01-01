# ♠️ Poker Advisor — Local NLHE Study Engine (GTO + Bayes + River CFR+)

[![Live Demo PWA](https://img.shields.io/badge/Live_Demo-iPhone_%26_Web_PWA-10b981?style=for-the-badge)](https://elcanelovzla.github.io/poker-advisor/)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3b82f6?style=for-the-badge)](https://www.python.org/)
[![Tests](https://img.shields.io/badge/Tests-34%2F34_Passing-22c55e?style=for-the-badge)](#running-tests)
[![License: PolyForm Shield 1.0.0](https://img.shields.io/badge/License-PolyForm_Shield_1.0.0-f59e0b?style=for-the-badge)](./LICENSE)

A **100% local, zero-LLM, sub-200 ms** Texas Hold'em No-Limit (NLHE) study engine, offline iPhone PWA, and post-session hand-history auditor. Built for rapid decision training, leak detection, and mathematical calibration — with **zero external APIs** and **zero screen scraping**.

> **Study & Training Tool Only (No RTA):** This project is strictly an offline calculator, training simulator, and post-session `.txt` hand-history analyzer. It contains **no** screen capture, OCR, memory reading, or real-time table hooks. Never use decision assistance tools during live real-money games.

---

## ✨ Key Capabilities

### 1. Three-Layer Decision Architecture & 4-Profile GGPoker Recalibration (`< 50 ms`)
- **GGPoker 5%-Rake Ranges (`6-max` & `9-max`) across 4 Rival Profiles:** Calibrated for high-rake cash tables (5% rake, 3 BB cap, 3-Bet raked) across **Normal (`standard`)**, **Pagador (`recreational`)**, **Cerrado (`nit`)**, and **Maníaco (`maniac`)**, with **Trust-the-Read confidence scaling** (`50% / 75% / 100%`) and a 3-question **`¿Cómo es?` rival classifier** on both PC and iPhone.
- **Layer 1 · Game Theory Baseline:** Computes exact bluff breakeven threshold $\alpha = \frac{s}{1 + s}$, Minimum Defense Frequency $\text{MDF} = 1 - \alpha$, **Board-Aware Monte Carlo** (2,000 iterations conditioning villain ranges to the actual board), equity realization, implied odds, and **card-removal blockers** (nut-flush blockers, straight blockers, top-set blockers, unblocking missed draws).
- **Layer 2 · Beta-Binomial Bayesian Pool Model:** Tracks 8 real opponent tendencies (`VPIP`, `PFR`, `Fold-to-3Bet`, `Fold-to-CBet Flop/Turn/River`, `Turn/River Aggression`, `WTSD`) from imported `.txt` hand histories:
  $$\hat{p} = \frac{k + m \cdot b}{n + m}, \qquad z = \frac{\hat{p} - p^*}{\sigma}$$
  Exploits stay **disarmed (GTO)** until sample size and $|z|$ clear statistical noise.
- **Layer 3 · Calibrated Exploit Line:** Applies a bounded, sample-damped deviation away from equilibrium:
  $$\Delta = \operatorname{clamp}\!\big(\kappa(\hat{p} - p^*),\; -\text{cap},\; +\text{cap}\big) \cdot \frac{n}{n + 15}$$
  Displays **both** the GTO equilibrium line and the Bayesian exploit line side-by-side.

### 2. Real-Time Depth-Limited Turn & Exact River `CFR+` Subgame Solver (`< 80 ms` PC & Light iPhone JS)
- Pluribus-inspired **real-time subgame refinement** (`core/subgame_solver.py` + `core/river_solver.py` + lightweight JS port in `docs/engine.js`) wired directly into live 1v1 Turn and River verdicts.
- Compares candidate bet sizes (`33% / 66% / 100% / Overbet & All-in`) by `$` EV against **Villain Node Locking** (`none`, `nit`, `recreational`, `maniac`), enforcing smart rival risk (maximizing value/overbets vs Pagadores, enabling blocker-backed bluffs strictly vs Normal/Nit, and **zero bluffs vs Pagadores**).
- Includes a **Multiway Shield** (`2` vs `3+` active opponents), **Board-Danger & Scare-Card Engine**, **Tactical Next-Street Plan (`🔭 Plan adelantado`)** on Flop/Turn, **automatic street-by-street remaining-stack deduction** (plus voice stack dictation `"tiene 2.50"` / `"stack 30 ciegas"` and PC `Espacio` quick-type card bar), and an offline **Duplicate-Deck Bot Arena Benchmark** (`core/arena_benchmark.py`).
- Uses an exact **$O(N)$ inclusion-exclusion 52-card-removal showdown evaluator** (verified against naive $O(N^2)$ pair evaluation to `< 1e-11` error).
- Converges to **`~0.05%–0.40%` pot exploitability** in **`~35–110 ms`** with zero NumPy/C++ dependencies.
- **Optional Local GTOpen CPU Bridge (`core/gtopen_bridge.py`):** connects on demand to a locally running GTOpen server (`127.0.0.1:3737`) for exact Flop/Turn/River studies and exports compact JSON summaries to review offline on iPhone.

### 3. Post-Session Hand History Auditor, Rival Radar & Bankroll X-Ray (PC + SQLite)
- Imports exported PokerCraft / GGPoker `.txt` files locally into SQLite (`data/poker_history.db`, never uploaded).
- Penny-exact accounting including **EV Cashout Risk / Receives Cashout**, **missed blinds**, **time bank cards**, **rake**, and **jackpot drops**.
- **Rival Radar (`build_rival_radar`):** classifies repeat opponents from `.txt` histories into `Nit`, `Pagador`, `Maníaco`, or `Normal` with per-profile win/loss breakdown (also available 100% offline on iPhone).
- Generates **Loss X-Ray** diagnostics (fees paid, performance by stack depth `<25 BB / 25–50 BB / 50+ BB`, short-handed vs full-ring ROI, postflop aggression & fold-to-bet vs MDF) and **Live Coach** cues.

### 4. Offline Training Gym & Real-Leak Drills (`🎮 Entrenar`)
- Zero-risk interactive poker gym built directly into both the PC app (`core/trainer.py` + SQLite mastery tracking) and the standalone offline iPhone PWA (`docs/index.html`).
- **6 targeted drill modes:** **My Real Leaks** (replays your exact Turn/River/Flop mistakes from SQLite!), **Lectura de Rivales** (trains spotting `Nit / Pagador / Maníaco` from 3 live table cues), **Flop / Turn / River**, **Call vs Fold**, **Bet vs Check**, and **Preflop** (including short-stack `16 BB` spots).
- Tracks live streak, per-situation mastery bars, and belt progression (*White → Yellow → Blue → Purple → Black*).

### 5. Real-Time Coherence Auditor, Exact Outs & Modo Claro (`core/auditor.py`)
- **7-point coherence watchdog** runs on every verdict (`< 0.05 ms`), guaranteeing zero logical contradictions (never folds when checking is free, never raises with 0 chips behind, exact pot-odds validation).
- **Human-friendly exact outs explainer:** enumerates the exact cards that complete your flush or straight on Flop/Turn and flags *"dirty"* outs that simultaneously open a rival flush danger.
- **Modo Claro UX:** displays one unambiguous action order in plain everyday Spanish on the main screen, while keeping advanced GTO/Bayes formulas (`α`, `MDF`, `Δ`, `z`) neatly tucked inside a collapsible drawer.

### 6. Auto-Saved Hands & Dollar / Opportunity Evaluation (`💰 Mi Evaluación` — `core/contrast.py` + `docs/engine.js`)
- **Zero-friction auto-recording:** every hand entered in the calculator (by voice, buttons, or mixed) is saved automatically by default on PC (SQLite) and iPhone/Web (browser storage, with 1-tap JSON export/import and clipboard sync). Saying `"mano"` or tapping `Nueva Mano` closes that multi-street hand (`Preflop → Flop → Turn → River`) and begins a fresh one.
- **4 Dollar & Opportunity Cards (`$`):** grades your hands in plain Spanish across **`💰 Ganado bien jugado (+$)`**, **`🩸 Perdido por errores míos (-$)`** (strictly separated from bad luck / blinds on well-played hands), **`🛡️ Ahorrado por retirarme a tiempo (+$)`**, and **`💸 Oportunidades que dejé sin cobrar (~$)`**, with a 1-click toggle between **`Mis manos en la app`** and **`Toda la sesión GGPoker`**, plus 1-click `~/Downloads` PokerCraft `.zip`/`.txt` matching (`⚡ Emparejar GGPoker`) and a collapsed technical drawer at the bottom.

### 7. Two-Stage Live Flow, 1:1 Button Orders, Plan B & Hands-Free Spanish Voice (`docs/` & `static/`)
- **2-Stage Chronological Order (`v25`):** Preflop shows only **Seat (`4j / 5j / 6j` + `Auto D`) + 2 Cards + Action** (zero opponent/pot clutter); Postflop automatically locks Hero's cards & seat (`🔒`), unlocks **Table Cards + Active Opponents (`1 / 2 / 3+`) + GGPoker `%` Action Buttons** (`Nadie $0 · 25% · 50% · 75% · 100%` + `⚡ Me resubieron` + `🔥 All-in rival`), and tracks a **Smart Auto-Pot** across streets.
- **1:1 Button Orders + Pre-Computed `Plan B` (`< 0.05 ms`):** Verdict headlines match on-screen table buttons directly (`PULSA 2.5 BB`, `SUBE 3x`, `PULSA 25% / 50% / 75% / 100%`, `VE ALL-IN`, `PAGA`, `PASA GRATIS`, `RETÍRATE`) and pre-display **`↪ Si te resuben → [FOLD / SOLO PAGA / RESUBE]`** before you bet.
- **Anti-Misclick Rank→Suit Picker, Zero-Click PC Voice Modes, `📌 Fijar arriba` & Natural Spanish Table Narration (`🎙️ Voz`):** Big `7×2` Rank pad → 4 oversized colored Suit keys (`♠ ♥ ♦ ♣`) + `⌫` undo. On PC, choose between 3 offline Windows `System.Speech` modes (strictly inside the Poker Advisor window, zero OS-wide hooks, safe around nearby phone calls and voice notes): **Hover-to-Talk (`🖱️ Pasar ratón`)** with live crimson edge glow and 25 s motionless auto-mute, **Hands-Free (`🎙️ Manos libres`)** with stricter confidence gating (`0.50`) and instant voice pause (`"silencio"` / `"pausa micro"`), or classic **`⌨️ Mantén 0`** Push-to-Talk — paired with a thread-safe **`📌 Fijar arriba`** (`TopMost`) desktop button. Supports natural multi-step table narration (`"tengo a de corazones y reina de picas"`, `"hay dos rivales"`, `"uno subió 0.14"`, `"otro pagó"`, `"otro subió 50 por ciento"`, `"era as"`, `"borra eso"`, `"mano"`), acoustic `"A"` vs `"Ka"` disambiguation, live step-chip strip (`✕` per-step undo), and post-action 2-word `🔊` spoken replies.
- Full JavaScript port of the evaluator, Board-Aware Monte Carlo, 4-profile GGPoker ranges, 3-Layer Bayesian engine, **River CFR+ Node Locking solver**, Stack/SPR logic, Coherence Auditor, Exact Outs, Offline Training Gym (with *Lectura de Rivales*), **Manual Session Recorder**, **`.txt` Contrast Engine & Rival Radar**, and dynamic **2–9 player Dealer rotation** (`2j` to `9j`).
- **Obsidian Champagne Liquid Glass UI (`v26`):** dark smoked glass panels, warm champagne membership accents, thin `Satoshi` typography (`SF Pro` offline fallback), tabular numerals, and preserved 4-color deck + semantic action colors across both PC and iPhone.
- **100% client-side cumulative offline `.txt` analyzer (`📂 .txt`):** upload GGPoker / PokerCraft `.txt` files directly on iPhone without a server; new files merge and deduplicate automatically by `hand_id` with previous sessions, showing net USD, `BB/100`, **Errors vs. Clean Variance**, fees, street accuracy, top leaks, Rival Radar, side-by-side contrast, and **1-tap Bayesian pool calibration** directly on the phone.
- **Session / Date Period Filter (PC):** switch the Financial X-Ray & KPIs between **All-Time Cumulative**, **Latest Session**, or any specific session date, with **Errors vs. Clean Variance** decomposition.
- Works 100% offline in Airplane Mode via Service Worker (`v35`).
- Try it live: **[elcanelovzla.github.io/poker-advisor](https://elcanelovzla.github.io/poker-advisor/)**

---

## 📁 Project Structure

```text
poker-advisor/
├── app.py                     # FastAPI backend (advise, trainer, history, recorded spots, contrast, River CFR+, GTOpen bridge)
├── desktop.py                 # Native Windows desktop launcher (pywebview + uvicorn + TopMost pin)
├── core/
│   ├── preflop_ranges.json    # 6-max & 9-max GGPoker 5%-rake ranges (Standard, Recreational, Nit, Maniac)
│   ├── equity.py              # Board-Aware Monte Carlo (2,000 sims with treys)
│   ├── advisor.py             # 4-profile + Trust-the-Read + Stack/SPR + Multi-street hand memory engine
│   ├── auditor.py             # 7-point verdict coherence watchdog & exact-outs explainer
│   ├── contrast.py            # Recorded study-spot vs. .txt hand-history contrast engine
│   ├── trainer.py             # Offline training gym (6 modes incl. Lectura de Rivales) & SQLite real-leak drills
│   ├── bayesian_exploit.py    # 3-Layer GTO (alpha/MDF/blockers) + Beta-Binomial + individual rival classifier
│   ├── river_solver.py        # Pure-Python O(N) exact card-removal River CFR+ Nash solver + Node Locking
│   ├── subgame_solver.py      # Real-time Turn lookahead, River multi-size CFR+, Board-Danger & Multiway Shield
│   ├── arena_benchmark.py     # Duplicate-deck NLHE Bot Arena simulator (BB/100 across 4 rival archetypes)
│   ├── gtopen_bridge.py       # Optional local HTTP bridge to GTOpen CPU solver (127.0.0.1:3737)
│   ├── history_analyzer.py    # GGPoker / PokerCraft .txt parser, Rival Radar & leak/strength coach
│   ├── history_store.py       # Local SQLite persistence, recorded sessions, rival stats, bankroll sync & Loss X-Ray
│   └── voice_listener.py      # Offline Windows Spanish System.Speech voice input & TTS bridge
├── static/
│   └── index.html             # PC single-file UI (Obsidian Champagne Liquid Glass, zero-click voice & pin-on-top)
├── docs/                      # Standalone offline iPhone PWA (GitHub Pages)
│   ├── index.html             # Mobile UI (Obsidian Champagne Liquid Glass + X/OG card metadata)
│   ├── engine.js              # Full client-side JS engine + River CFR+ + .txt parser + Rival Radar + contrast
│   ├── ranges.js              # Synced 4-profile GGPoker preflop ranges
│   ├── sw.js                  # Offline Service Worker cache (v35)
│   ├── icons/og-preview.png   # 1200x630 Open Graph / X large-card preview image
│   └── manifest.webmanifest
└── tests/
    ├── test_engine.py         # Core unit, voice, CFR+, Bayes, money evaluation & integration tests
    └── test_pluribus_edge.py  # Subgame solver, multiway shield, remaining stack, voice parity & bot arena tests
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
- 4-profile GGPoker 5%-rake range sync (`preflop_ranges.json` ↔ `docs/ranges.js`), Trust-the-Read confidence scaling, River `CFR+` Villain Node Locking & EV size comparison, Rival Radar, `Lectura de Rivales` trainer drills, and GTOpen local bridge endpoints.
- Manual session recording, SQLite deduplication, `.txt` vs. recorded-spot contrast (adherence, input diffs, verdict-change alerts), and REST API endpoints.

---

## 🤝 Source-Available & Contributing

100% of this codebase is publicly visible and auditable under the **[PolyForm Shield License 1.0.0](./LICENSE)** — inspect the math, run it locally for personal study, or open a PR for non-competing improvements.

- Read [CONTRIBUTING.md](./CONTRIBUTING.md) before opening a Pull Request.
- Ideas, bug reports, and mathematical improvements are welcome in **Issues**.

---

## 🛡️ Protección Legal y Desarrollo Limpio / Legal Shield & Clean-Room Notice

- **ES — Protección Anti-Competencia ([PolyForm Shield 1.0.0](./LICENSE) + [NOTICE](./NOTICE)):** El código y las fórmulas son públicos y gratuitos para estudiar, auditar y usar de forma personal o no competidora. **Queda estrictamente prohibido copiar, publicar o extraer sus rangos, archivos, solver `CFR+`, parámetros o datos para construir, ofrecer (incluso gratis) o entrenar un producto, servicio o modelo competidor.**
- **ES — Autoría 100% Limpia (*Clean-Room*):** Desarrollado de forma 100% independiente. Por respeto estricto a las licencias internas (EULA) de programas comerciales cerrados de terceros —que prohíben copiar sus rangos o usarlos para entrenar productos competidores—, este repositorio **jamás copia, incluye ni redistribuye rangos, tablas ni archivos de software cerrado externo**.
- **EN — Anti-Competitor Protection ([PolyForm Shield 1.0.0](./LICENSE) + [NOTICE](./NOTICE)):** Source code and formulas are publicly visible and free for personal study, auditing, and non-competing use. **Copying, publishing, or extracting its ranges, files, `CFR+` solver, calibration data, or code to build, distribute (even free of charge), or train a competing poker product, service, or AI/ML model is strictly prohibited.**
- **EN — 100% Clean-Room Engineering:** Independently engineered with zero proprietary binaries, range tables, or restricted files copied from closed-EULA commercial solvers.

---

## 📄 License

**PolyForm Shield License 1.0.0** — see [LICENSE](./LICENSE) and [NOTICE](./NOTICE).
