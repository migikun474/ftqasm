# Implementation log

| Phase | Status |
|---|---|
| 0. Scaffold | Complete |
| 1. Lexer | Complete |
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

## Phase 1: Lexer — 2026-12-31

**Built:** `src/ftqasm/lexer.py`, a PLY lexer with `tokenize(source) -> list[Token]`.
`Token` is a frozen dataclass `(type, value, line, col)`. Keywords, `IDENT`, `INT`,
`FLOAT`, `STRING`, `PRAGMA` and all the punctuation in the plan. Both comment styles
are skipped, and line numbers are kept through newlines inside block comments.
Columns are 1-based, computed from `lexpos` and the last newline before it. Bad input
raises `LexError(line, col, char)`. Added the first two examples, `bell.qasm` and
`rep_code_d3.qasm`.

**Files:** `src/ftqasm/lexer.py`, `tests/test_lexer.py`, `examples/bell.qasm`,
`examples/rep_code_d3.qasm` (removed `examples/.gitkeep`).

**Decisions:**
- The `int` keyword's token type is `INT_TYPE`, because `INT` is the integer literal.
- Literal values are converted: `INT` holds an `int`, `FLOAT` a `float`, `STRING` the
  text without quotes, `PRAGMA` the rest of the line after `#pragma` with surrounding
  spaces stripped.
- An unterminated `/*` is a `LexError` ("unterminated block comment") rather than
  lexing as `/` and `*`.
- A `#` not followed by `pragma` is an illegal character.
- `build_lexer()` returns a fresh PLY lexer for the Phase 2 parser; each call starts
  at line 1.
- In the examples, pragma bit references are separated by spaces. The final syntax
  is fixed in `docs/language.md` (Phase 2).
- `rep_code_d3.qasm` writes round 0 outside the loop and rounds 1–2 inside
  `for int r in [1:2]`. Whether `@r-1` in the loop's first iteration may refer to the
  measurement made before the loop is an open question for Phase 2.

**Verified:** `ruff check .`, `ruff format --check .`, `pytest` (28 tests) pass.
Tests cover a token stream for each example, line and column after a multi-line
comment, illegal characters, unterminated comments, `1.5e-3`, and `pi`.
