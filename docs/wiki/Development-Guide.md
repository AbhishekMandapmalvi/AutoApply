# Development Guide

```bash
git clone https://github.com/AbhishekMandapmalvi/AutoApply.git
cd AutoApply
python -m venv venv
venv\Scripts\activate          # Windows
source venv/bin/activate       # macOS/Linux
pip install -e ".[dev]"
playwright install chromium
```

Checks, as CI runs them:

```bash
ruff check .
mypy app.py app_state.py run.py config/ core/ db/ routes/
pytest tests/ -q
```

Tests that use the network are not allowed; feed and page tests use the saved responses in
`tests/fixtures/real/`. Branches start from `develop` and pull requests target it. See
`CONTRIBUTING.md`.
