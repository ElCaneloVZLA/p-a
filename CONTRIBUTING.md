# Contributing to Poker Advisor

Thanks for your interest in contributing! This project is **100% source-available under the [PolyForm Shield License 1.0.0](./LICENSE)** (see also **[NOTICE](./NOTICE)**) — bug reports, mathematical improvements, UI refinements, and new offline study tools for non-competing use are welcome.

## Strict Ethical Boundary (No RTA) & Clean-Room IP

1. **No RTA:** Pull requests that add **screen capture, OCR, window hooking, memory reading, or live real-time table scraping** will not be accepted. This repository is strictly for **offline study, decision training, and post-session hand-history analysis**.
2. **100% Clean-Room (Zero Closed-EULA Third-Party Files):** Never copy, import, scrape, or submit preflop/postflop ranges, binaries (`*.exe`, `*.dll`), solver dumps, or files extracted from closed-source commercial software whose EULA prohibits copying/publishing ranges or building/training competing products (e.g., commercial desktop solvers or proprietary range subscriptions).
3. **Anti-Competitor Shield:** Under [PolyForm Shield License 1.0.0](./LICENSE), copying or extracting this repository's files, ranges, formulas, or code to build, distribute, or train a competing product or model is prohibited.

## Development Setup

```bash
git clone https://github.com/ElCaneloVZLA/poker-advisor.git
cd poker-advisor
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
pytest -v
```

## Contribution Guidelines

1. **Keep the engine local & fast:** Core calculations must remain deterministic, zero-LLM, and execute in `< 200 ms`.
2. **Maintain Python ↔ JS parity:** If you modify decision rules in `core/advisor.py` or `core/bayesian_exploit.py`, mirror the change in `docs/engine.js` so the offline iPhone PWA stays consistent.
3. **Add tests:** Every math, parser, or solver change must include a unit test in `tests/test_engine.py` and pass `pytest -v`.
4. **Never commit personal data:** Keep `data/` (`*.db`) and personal `.txt` hand histories out of commits (`.gitignore` already excludes them).

## Opening a Pull Request

1. Fork the repository and create a descriptive branch (`feat/turn-cfr`, `fix/parser-ante`, etc.).
2. Run `pytest -v` and confirm all tests pass.
3. Open a Pull Request clearly describing the change and the math/motivation behind it.
