# Implementation log

| Phase | Status |
|---|---|
| 0. Scaffold | Complete |
| 1. Lexer | Complete |
| 2. Parser and AST | Complete |
| 3. Semantic analysis | Complete |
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

## Phase 2: Parser and AST — 2026-12-31

**Built:**
- `src/ftqasm/ast.py`: frozen dataclasses for every construct. Each node has `line`
  and `col` as keyword-only fields from the `Node` base class.
- `source()` renders expressions and references back to text. `format_ast()` is the
  pretty-printer used by `ftqasm parse`.
- `src/ftqasm/parser.py`: the PLY yacc grammar, with precedence `+ -` < `* /` <
  unary `-`, and a hand-written parser for `#pragma` text (`detector`, `observable`,
  and all six `expect` forms, with `@r` / `@r-k` bit references).
- `parse(source) -> ParseResult(program, warnings)`. Unknown pragmas are warnings.
  The first syntax error raises `ParseError(line, col, message)`, and the message
  names the unexpected token.
- `ftqasm parse file.qasm` prints the AST, and prints errors and warnings as
  `file:line:col: error|warning: message`.
- `docs/language.md`: the grammar in EBNF, the pragma syntax and the loop-reference
  rule, with four open questions.

**Files:** `src/ftqasm/ast.py`, `src/ftqasm/parser.py`, `src/ftqasm/cli.py`,
`tests/test_parser.py`, `tests/test_cli.py`, `docs/language.md`.

**Decisions:**
- The `OPENQASM` header is optional. The version is kept as written (`"3.0"`).
- Indices are expressions (`q[r]`), because loop variables must be usable as indices.
  Phase 3 checks that they are integers. Pragma bit indices are integers only.
- The grammar accepts any statement or a `{}` block as an `if` body, so Phase 3 can
  report "not a single gate call" with a clear message. `== n` with `n != 1` is
  rejected at parse time.
- A gate body holds only gate calls.
- `For` bounds may be negative integers.
- Pragma words are split at spaces and commas.
- Malformed `detector`, `observable` and `expect` pragmas, and unknown `expect`
  kinds, are errors. Unknown pragma names are warnings.
- Error messages do not list "expected" tokens. PLY's LALR tables merge contexts, so
  those lists were often wrong (e.g. they offered `)` after `h q[0]`).
- The parser is built once (`functools.cache`) with `write_tables=False`, so no
  `parsetab.py` is written. PLY's warning about the unused `AT` token is silenced; a
  test builds the grammar with a real logger and asserts there are no conflicts.
- Per-parse warnings are collected on the lexer object, because PLY passes it to
  every grammar action.

**Verified:** `ruff check .`, `ruff format --check .`, `pytest` (117 tests) pass,
locally on Python 3.14 and in CI on Python 3.11 and 3.12.

**Bug found by CI:** `p_error` was annotated with `yacc.LexToken`, which does not
exist (it is `ply.lex.LexToken`). Python 3.14 evaluates annotations lazily, so this
only failed on 3.11. `tests/test_annotations.py` now resolves every type hint in the
package, which fails on any Python version. The test was checked to fail before the fix.

**Review:** the owner approved `docs/language.md` on 2026-12-31 with these decisions:
- `@r-1` in a loop's first iteration means the last measurement before the loop
  (the code before the loop counts as iteration `start - 1`). The plan's Overview was
  updated to match. `rep_code_d3.qasm` is valid under this rule. Phase 3 implements
  the check.
- Pragma separators: spaces or commas.
- An unknown `expect` assertion is an error.
- `if` accepts only `== 1`.

## Phase 3: Semantic analysis — 2026-12-31

**Built:**
- `src/ftqasm/semantic.py`: `analyze(program) -> Analysis(errors, registers, gates)`.
  Errors are collected, de-duplicated by position and sorted.
- Symbol tables: `Register(name, kind, size)` and `GateSignature(name, num_params,
  num_qubits, definition)`, with the built-in gate table `BUILTIN_GATES`.
- Gate bodies are checked in their own scope.
- Every check in the plan, plus checks on register kinds, indexing rules, the
  version and include, where declarations may appear, and an `if` bit measured
  before use.
- A constant folder (`evaluate`, `fold`) for Phase 4 to reuse.
- `ftqasm check file.qasm` prints `file:line:col: error: ...` for every error and
  exits with 1, or prints `file: no errors`.

**How it works:** loops are walked once per iteration with the loop variable bound,
so indices such as `q[r]` are range-checked with real values. The checker keeps a
light measurement record: for each bit, the record positions it was measured into,
and for each loop, the record position where each iteration started. Pragma
references (`c[i]`, `@r`, `@r-k`) are checked against that record under the approved
rule (the code before a loop counts as iteration `start - 1`). An error repeated
across iterations is reported once, for the first iteration that has it, and its
message names that iteration (`(at r = 3)`).

**Files:** `src/ftqasm/semantic.py`, `src/ftqasm/cli.py`, `tests/test_semantic.py`,
`tests/test_cli.py`, `docs/language.md` (new section "Semantic rules"),
`examples/rep_code_d3.qasm`, `tests/test_lexer.py`.

**Decisions** (also in `docs/language.md`):
- Registers, gates and loop variables share one namespace, as in OpenQASM 3. Because
  of this, the syndrome register `s` in `rep_code_d3.qasm` clashed with the built-in
  `s` gate. It was renamed to `syn` (and the lexer test updated to match).
- Gate names are global (hoisted), so the plan's cycle detection is meaningful.
  Registers must be declared before use.
- No broadcasting: a sized register used in a gate call, measurement or reset must be
  indexed. `barrier q;` covers the whole register.
- A single `bit b;` cannot be referenced from a pragma, because pragma syntax needs
  an index.
- The built-in gates are available with or without `include "stdgates.inc"`. Any
  other include is an error.
- An `if` condition bit must already have been measured. The plan allowed this check
  in Phase 3 or Phase 4; doing it here gives a source-located error early.
- Division by zero inside a custom gate body is found by folding the body with the
  call's arguments, and is reported at the call site.
- `@r-k` with k ≥ 2 is always an error. Every loop runs its first iteration, where
  only one earlier iteration (the code before the loop) exists.

**Verified:** `ruff check .`, `ruff format --check .`, `pytest` (204 tests) pass.
`ftqasm check` reports no errors for every file in `examples/`. Each check has a
failing example asserting the exact line, column and message.
