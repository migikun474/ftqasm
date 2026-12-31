# Implementation log

| Phase | Status |
|---|---|
| 0. Scaffold | Complete |
| 1. Lexer | Not started |
| 2. Parser and AST | Not started |
| 3. Semantic analysis | Not started |
| 4. Lowering to IR | Not started |
| 5. Back ends and noise models | Not started |
| 6. Circuit test runner | Not started |
| 7. Detector inference | Not started |
| 8. Fault-tolerance check pass | Not started |
| 9. Fault-tolerance-aware mapping | Not started |
| 10. IBM hardware experiment | Not started |

## Phase 0: Scaffold — 2026-12-31

**Built:** the repository layout from the plan with empty modules, `pyproject.toml`
with the `ftqasm` console script, a CLI with `parse`, `check`, `compile` and `test`
sub-commands that print "not implemented yet" and exit with code 2, a GitHub Actions
workflow (ruff check, ruff format --check, pytest on Python 3.11 and 3.12), a README
stub, and this log.

**Files:** `pyproject.toml`, `src/ftqasm/*.py`, `src/ftqasm/backends/*.py`,
`tests/test_cli.py`, `.github/workflows/ci.yml`, `README.md`, `.gitignore`,
`docs/learning_notes.md`.

**Decisions:**
- Build backend: setuptools with a `src/` layout.
- Dependencies `ply`, `stim`, `numpy` are declared now because the plan lists them
  as the core set; `pytest` and `ruff` are in the `dev` extra.
- Ruff rules: `E F I UP B`, line length 88.
- Each sub-command takes one positional `path` argument; real options arrive with
  their phases.

**Verified:** `pip install -e ".[dev]"`, `ftqasm --help` lists the four sub-commands,
`ruff check .`, `ruff format --check .`, `pytest` all pass locally; CI on GitHub.
