# Contributing to Poker Advisor

Thanks for your interest in contributing! This entire project is **100% open-source under the MIT License** — bug reports, mathematical improvements, UI refinements, and new offline study tools are all welcome.

## Strict Ethical Boundary (No RTA)

Pull requests that add **screen capture, OCR, window hooking, memory reading, or live real-time table scraping** will not be accepted. This repository is strictly for **offline study, decision training, and post-session hand-history analysis**.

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
