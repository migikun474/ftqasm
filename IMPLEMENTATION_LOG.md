# Implementation log

| Phase | Status |
|---|---|
| 0. Scaffold | Complete |
| 1. Lexer | Complete |
| 2. Parser and AST | Complete |
| 3. Semantic analysis | Complete |
| 4. Lowering to IR | Complete |
| 5. Back ends and noise models | Complete (minimum viable product) |
| 6. Circuit test runner | Complete |
| 7. Detector inference | Complete |
| 8. Fault-tolerance check pass | Complete |
| 9. Fault-tolerance-aware mapping | Built; waiting for the owner to accept the table in `docs/report.md` |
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

## Phase 4: Lowering to IR — 2026-12-31

**Built:**
- `src/ftqasm/ir.py`: frozen IR operations (`Gate`, `Measure`, `Reset`, `Barrier`,
  `Detector`, `Observable`) with the fields from the plan, plus `origin`.
  - An `Origin` holds the line and column in the main program (for inlined gates,
    the call site), plus the chain of gate-body statements the operation was inlined
    through. `Origin.describe()` gives "in gate 'g' (line 3), called at line 9".
  - `Circuit` holds the operations, the source name of each qubit, the bit registers
    and the number of measurements.
  - `format_circuit` is the text printer.
- `src/ftqasm/lower.py`: `lower(program, analysis) -> Circuit`. It numbers qubits in
  declaration order, unrolls loops, inlines custom gates recursively, gives each
  measurement a record index, resolves detector and observable references to record
  indices, and turns `if (c[i])` into a gate conditioned on the latest record of
  `c[i]`.
- `ftqasm compile file.qasm --target ir` prints the IR. `--target` is required; only
  `ir` exists until Phase 5.

**Refactor:** the measurement-record logic moved out of the Phase 3 checker into
`semantic.MeasurementRecord`, which both the checker and the lowering pass use. The
`@r` / `@r-1` rule therefore has one implementation: the checker turns its
`ResolveError` into a source-located error, and lowering takes the record index. All
Phase 3 tests passed unchanged after the move.

**Files:** `src/ftqasm/ir.py`, `src/ftqasm/lower.py`, `src/ftqasm/semantic.py`,
`src/ftqasm/cli.py`, `tests/test_lower.py`, `tests/test_cli.py`.

**Decisions:**
- `lower` refuses a program with semantic errors (`LoweringError`), so it can assume
  every name, index and reference is valid.
- A bare `barrier;` lowers to a barrier on every qubit, and `barrier q;` to every
  qubit of `q`. The IR always lists qubits explicitly.
- A conditional custom gate puts the same condition on every operation it inlines
  to. Phase 5's Stim back end rejects conditional gates that are not Paulis.
- `expect` pragmas produce no IR. Phase 6 reads them from the AST.
- A single bit `b` is stored as `("b", 0)`; `Circuit.bit_registers` records that its
  size is `None`.

**Hand check of `rep_code_d3.qasm`'s IR.** Qubits are 0–2 = `d[0..2]` and
3–4 = `a[0..1]`. There are 36 operations and 9 measurements. I checked each part
against the source:

| Part | IR | Check |
|---|---|---|
| Each round | `reset 3`, `reset 4`, then `cx 0,3`, `cx 1,3`, `cx 1,4`, `cx 2,4`, then `measure 3`, `measure 4` | `zz_check d[i], d[i+1], a[i]` inlines to two CNOTs onto the ancilla, so `a[0]` collects Z(d0)Z(d1) and `a[1]` collects Z(d1)Z(d2). The origins show the call line and the body line (`@25:1 > zz_check@18:5`). |
| Records | round 0 → rec[0..1], r=1 → rec[2..3], r=2 → rec[4..5], data → rec[6..8] | One new record index per measurement, in execution order. |
| Round-0 detectors | `rec[0]`, `rec[1]` | The data qubits start in \|0>, so the first syndrome is 0 without noise. |
| r = 1 detectors | `rec[2] rec[0]`, `rec[3] rec[1]` | `syn[i]@r-1` in the first iteration is the last measurement before the loop (round 0), as approved in Phase 2. |
| r = 2 detectors | `rec[4] rec[2]`, `rec[5] rec[3]` | `@r-1` is iteration r = 1. |
| Boundary detectors | `rec[6] rec[7] rec[4]`, `rec[7] rec[8] rec[5]` | m[0]⊕m[1] equals the last syn[0], and m[1]⊕m[2] the last syn[1]. |
| Observable 0 | `rec[6]` | m[0], a logical Z of the repetition code. |

Every detector is a parity that is 0 without noise. Phase 5's noiseless Stim run
will check this by simulation.

**Verified:** `ruff check .`, `ruff format --check .`, `pytest` (227 tests) pass.

## Phase 5: Back ends and noise models — 2026-12-31

**Built:**
- `src/ftqasm/backends/stim_backend.py`: `to_stim(circuit, noise) -> stim.Circuit`.
  - It maps gates, rotations at multiples of π/2 and Pauli feedback, converts
    absolute records to `rec[-k]`, and groups operations into TICK-separated layers.
  - Unsupported operations (`t`, `tdg`, other angles, non-Pauli conditional gates)
    are collected and raised together, each with its source position. An inlined
    gate's error also names the gate and its body line.
- `src/ftqasm/noise.py`: `parse_noise` and the models `none`, `depolarizing:p` and
  `si1000:p`, called through four hooks: after a gate, before a measurement, after a
  reset, and at the end of a layer.
- `src/ftqasm/backends/qasm3_backend.py`: `to_qasm3(circuit)`, a flat OpenQASM 3
  program with a single qubit register.
- `ftqasm compile --target ir|stim|qasm3 [--noise MODEL]`. `--noise` other than
  `none` is only allowed with `--target stim`.
- `docs/design.md`: the gate and rotation maps, the TICK layering rule, the noise
  models with the SI1000 citation, and the OpenQASM 3 output format.
- README: a working `compile` example.

**SI1000 source.** The rates were read from Gidney, Newman, Fowler and Broughton,
"A Fault-Tolerant Honeycomb Memory", Quantum 5, 605 (2021), arXiv:2108.10457:
Table 2 (SI1000 column, page 4) and Table 1 (definitions). They were extracted from
the arXiv PDF with `pdftotext`, not filled in from memory. They are: CZ(p),
AnyClifford1(p/10), InitZ(2p), MZ(5p), Idle(p/10), ResonatorIdle(2p), with the rules
stacking. `docs/design.md` has the table.

**Files:** `src/ftqasm/backends/stim_backend.py`, `src/ftqasm/backends/qasm3_backend.py`,
`src/ftqasm/noise.py`, `src/ftqasm/cli.py`, `pyproject.toml`, `README.md`,
`docs/design.md`, `tests/conftest.py`, `tests/test_stim_backend.py`,
`tests/test_noise.py`, `tests/test_qasm3_backend.py`, `tests/test_cli.py`.

**Dependencies:** `qiskit` and `qiskit-qasm3-import` were added to the `dev` extra
only. The plan requires a test that the OpenQASM 3 output loads with
`qiskit.qasm3.loads`, and that loader needs `qiskit-qasm3-import`. Neither is needed
to run ftqasm. Tested with stim 1.16.0, qiskit 2.6.3 and qiskit-qasm3-import 0.6.0.

**Decisions:**
- Empty layers never get a `TICK`, so a barrier only ends a non-empty layer. This
  keeps idle noise from being added for time steps that do nothing.
- Feedback that depends on a measurement in the current layer starts a new layer.
- A conditional gate is accepted when its Stim form is X, Y or Z, so
  `if (c) rz(pi) q;` becomes `CZ rec[-k] q`. A global phase controlled by a classical
  bit is unobservable.
- Feedback gets no noise; it is treated as a Pauli-frame update.
- The OpenQASM 3 output keeps non-Clifford gates, because hardware can run them.
- Noise strengths are bounded so that every Stim channel is valid: p ≤ 0.75 for
  depolarizing, and p ≤ 0.2 for si1000 (because of MZ(5p)).

**Owner decisions (asked together, after the clear parts were built):**
1. **si1000 and CX/SWAP:** decompose to the paper's gate set. Under `si1000`, CX is
   emitted as H·CZ·H on the target and SWAP as three such CXs. The noise hooks gained
   `native_gates`, which only SI1000 overrides. The temporary
   "not decided yet" error for CX under si1000 was removed.
2. **Layering:** measurements and resets never share a time step with gates. Each
   round's ancilla measurements in `rep_code_d3.qasm` now form one time step. This
   changes the TICK positions for every noise model, so the hand-written expected
   circuit was re-derived by hand under the new rule.

The plan's 5a.4 and 5b were annotated with both decisions, and `docs/design.md`
describes them.

**Verified:** `ruff check .`, `ruff format --check .`, `pytest` (304 tests) pass,
locally and in CI on Python 3.11 and 3.12.
- **Main correctness test:** every example runs noiselessly in Stim with all-zero
  detectors and observables over 1000 shots. This also holds under `si1000:0`.
- **Hand-written circuits:** `rep_code_d3.qasm` matches one with no noise, `bell.qasm`
  one with depolarizing noise, and a small circuit one with si1000 (CX decomposition,
  idle and resonator-idle noise).
- **Decompositions:** each si1000 decomposition (CX, SWAP) has the same tableau as
  the original gate.
- **Qiskit:** the OpenQASM 3 output loads with the right numbers of qubits, clbits
  and operations.
- **Errors:** `t` and non-Pauli conditional gates give errors at their source lines.
- **README:** the example `ftqasm compile examples/rep_code_d3.qasm --target stim
  --noise depolarizing:0.001` runs.

**The minimum viable product is complete** (plan, Phase 5).

## Phase 6: Circuit test runner — 2026-12-31

**Built:**
- `src/ftqasm/testing.py`: `run_file(path) -> list[Outcome]`, which runs every
  `#pragma expect` in a file (including inside loops), and `qasm_files(path)`.
  - The assertions are `deterministic`, `qubits`, `gateset` and `equivalent`.
    `distance` and `ft` report `SKIP (needs Phase 8)`.
  - Every FAIL has a reason that names source lines where it can: "detector at line
    40 fired in 498/1000", "uses gates outside the set: t (line 3)", "error D0 D1 has
    probability 0.00153 here, 0.00253 there".
- `ftqasm test PATH` prints one line per assertion and a summary, and exits with 1 on
  any failure.
- CI now runs `ftqasm test examples/`.
- `expect` pragmas were added to every example. A new example,
  `examples/rep_code_d3_unrolled.qasm`, writes the same circuit without the loop or
  the custom gate; the two files assert `equivalent` to each other.
- `docs/design.md`: a new section on the runner, the equivalence method and its
  limitation.

**Files:** `src/ftqasm/testing.py`, `src/ftqasm/cli.py`, `.github/workflows/ci.yml`,
`examples/*.qasm`, `tests/test_testing.py`, `tests/test_lexer.py`,
`tests/test_parser.py`, `tests/test_cli.py`, `docs/design.md`.

**Decisions:**
- `ftqasm test` takes a file or a directory. Directories are searched recursively,
  in sorted order.
- `qubits n` counts declared qubits (the flattened `qubit[N]`), not only the qubits
  that are used.
- `gateset` checks gates only; measure, reset and barrier are always allowed. Naming
  a non-built-in gate in the list is a FAIL, since it could never match.
- `deterministic` samples with a fixed seed (0), so runs are reproducible.
- Before the error models are compared with `approx_equals`, they are put in a
  canonical form (mechanisms sorted and combined). Otherwise two equivalent circuits
  could fail only because Stim lists their mechanisms in a different order. The plan
  asked for `approx_equals` with atol 1e-9, and that is still the final comparison.
- `equivalent` needs equal qubit counts when it compares tableaux, but not when it
  compares error models.
- A file that fails to load is reported as one FAIL, at line 0, with the error.

**Verified:**
- `ruff check .`, `ruff format --check .` and `pytest` (346 tests) pass.
- `ftqasm test examples/` gives 9 passed, 0 failed, 2 skipped.
- Each implemented assertion has a pass test and a fail test.
- `equivalent` passes for different but equivalent programs (H·H vs id,
  CX vs H·CZ·H, SWAP vs three CXs, a loop with a custom gate vs inline code). It
  fails when one CNOT has its control and target swapped, in both the tableau case
  and the error-model case. In the error-model case, the swapped circuit still
  passes `deterministic`.

## Phase 7: Detector inference — 2026-12-31

**Built:**
- `src/ftqasm/detectors.py`: `infer_detectors(circuit) -> Inference` and
  `ensure_detectors(circuit)`, which infers only when a circuit measures but has no
  detectors. It implements the plan's method:
  - sample S = m + 64 noiseless shots, XOR with the reference sample;
  - take the GF(2) null space;
  - pick a basis from time-like candidates, then boundary candidates;
  - stop with a report if they cannot reach full rank.
- The GF(2) helpers `gf2_rank` and `gf2_null_space` are written with numpy, so no
  new dependency is needed.
- **Wiring:** `ftqasm compile --target stim|ir` infers and prints a note; `--target
  qasm3` does not infer. In `ftqasm test`, `deterministic` and `equivalent` infer as
  needed, including for the other file of `equivalent`.
- **New examples:**
  - `examples/surface_d3.qasm`: the 17-qubit rotated surface code, Z memory,
    3 rounds.
  - `examples/rep_code_d5.qasm`: the distance-5 repetition code, 5 rounds.
- **Docs:** a "Detector inference" section in `docs/design.md`, and a note in
  `docs/language.md`.

**surface_d3 source.** The CNOT orders come from Tomita & Svore, "Low-distance
surface codes under realistic quantum noise", Phys. Rev. A 90, 062320 (2014),
arXiv:1404.3747:
- Sec. II.1: X stabilizers use the order top, left, right, bottom (b, a, d, c).
- Sec. III.2: Z stabilizers use top right, bottom right, top left, bottom left
  (b, d, a, c), chosen so the hook pair is perpendicular to the logical chain.

The text was read from the arXiv PDF with `pdftotext`, and the quotes were checked
against it. The paper describes the standard order on diamond-shaped patches; I
mapped it to square plaquettes using the paper's own labels (b = top right,
d = bottom right, a = top left, c = bottom left, as in Sec. III.2). I also chose the
layout's orientation, so that the logical Z is horizontal as the paper's rule
requires. The file's header comment cites the source. The plan lists
`surface_d3.qasm` under Phase 8, but Phase 7's "done" condition needs it, so it was
written now with its citation. Its `expect distance 3` and `expect ft` stay SKIP
until Phase 8 checks them.

**Decisions:**
- **Observables are added to the basis before any candidate.** This is the main
  deviation from the plan's text. Without noise, the logical value of a memory
  experiment is deterministic, so the null space has one more dimension than the
  detectors: 9 vs 8 for `rep_code_d3`. Without this step, a data measurement such
  as m[0] alone would be accepted as a "detector", and the span test against the
  hand-written detectors would fail. With it, `rep_code_d3` infers exactly its
  hand-written detectors. If a file declares no observable, the logical value is
  reported as a missing parity, with a hint to declare it.
- **Single-measurement candidates are for ancillas only,** as the plan says. A qubit
  is an ancilla if it is measured more than once, or if a partner is measured after
  it. This also works for single-round circuits, where ancillas are measured once.
- **Boundary candidates** use only each ancilla's last measurement and its last
  window of interactions. Using earlier rounds would give valid but non-local
  detectors that span rounds.
- **Detector order:** inferred detectors are sorted by their last record, and each
  is placed right after that measurement in the IR.
- **Seeds:** sampling uses a fixed seed (0), so inference is reproducible.

**Verified:**
- `ruff check .`, `ruff format --check .` and `pytest` (388 tests) pass.
- `ftqasm test examples/` gives 15 passed, 0 failed, 6 skipped (Phase 8).
- For every example with hand-written detectors (bell, rep_code_d3, its unrolled
  copy, rep_code_d5, surface_d3), removing them and inferring gives a basis of the
  same size that spans the same GF(2) space. Every inferred circuit passes
  `expect deterministic`.
- Also tested: the missing-observable report, a GHZ circuit with no local
  candidates (reported, not guessed), non-Clifford input, detector placement, and
  `equivalent` with one side inferred.

## Phase 8: Fault-tolerance check pass — 2027-01-01

**Built:**
- **Pragmas:** `#pragma data_qubits <qubits>` (indexed qubits, or a bare register
  name for the whole register; repeatable) and `#pragma code_distance <d>` (once,
  d ≥ 1). They go through the parser, AST (`DataQubits`, `CodeDistance`), semantic
  checks and lowering, into the new `Circuit.data_qubits` and
  `Circuit.code_distance` fields.
- **`src/ftqasm/ft_check.py`:**
  - `fault_circuit`: the IR as Stim, with a tagged noise channel after every
    operation.
  - Check (a), `undetected_logical_faults`: Stim's detector error model plus
    `explain_detector_error_model_errors`.
  - Check (b), `hook_faults`: each single fault is propagated with `FlipSimulator`
    to the end of its round, then the approved rule is applied, using
    `effective_weights` and `short_logical_symptoms`.
  - `circuit_distance`: Stim's `search_for_undetectable_logical_errors`,
    cross-checked by `exhaustive_distance`, a search over up to 4 faults for
    circuits of at most 30 qubits. A disagreement raises `FtCheckError`.
  - `check_ft`: runs everything and returns warnings grouped by source location.
- **`ftqasm check --ft`:** prints warnings, notes and `distance: N (expected d)`.
  It exits with 1 on a warning, or if the distance is below the declared code
  distance.
- **The runner:** `expect distance d` and `expect ft` are now implemented, so
  nothing reports SKIP any more.
- **Examples:**
  - New `examples/bad_hook_order.qasm`: an X-basis memory using Tomita & Svore's
    old CNOT order, with the citation in the file.
  - `data_qubits` and `code_distance` added to `surface_d3`, `rep_code_d3` and
    `rep_code_d5`.
- **Docs:** a "Fault-tolerance check" section in `docs/design.md`, the new pragmas
  in `docs/language.md`, and annotations on the plan for the two owner decisions.

**Files:** `src/ftqasm/ft_check.py`, `src/ftqasm/ast.py`, `src/ftqasm/parser.py`,
`src/ftqasm/semantic.py`, `src/ftqasm/lower.py`, `src/ftqasm/ir.py`,
`src/ftqasm/cli.py`, `src/ftqasm/testing.py`, `examples/*.qasm`,
`tests/test_ft_check.py` and additions to the parser, semantic, lowering, lexer and
runner tests, `docs/design.md`, `docs/language.md`, `IMPLEMENTATION_PLAN.md`,
`pyproject.toml`, `README.md`.

**Dependencies:** none added. The `stim` requirement was raised from `>=1.13` to
`>=1.15`, because the check relies on instruction tags and
`CircuitErrorLocation.noise_tag`, which arrived in Stim 1.15. Tested with 1.16.0.

**Owner decisions (asked together after the clear parts were built and measured):**
1. **Check (b)'s rule.** The plan's literal rule ("weight above ⌊(d−1)/2⌋") flagged
   58 places in the *correct* `surface_d3`. Correct CNOT orders still have weight-2
   hooks, only perpendicular ones, and 74 of the flagged faults had no effect at
   all, such as a fault that spreads to a whole stabilizer. That contradicted the
   plan's own test, "correct order gives no warnings".
   - **Chosen:** report a fault when the effective weight of its leftover error,
     ignoring stabilizer parts, is above ⌊(d−1)/2⌋ **and** the fault is part of an
     undetectable logical error of fewer than d faults.
   - **Measured:** 0 warnings on the correct circuits, 6 on the bad one.
   - **Also tried and rejected:** effective weight alone (16 false warnings), and
     minimum-weight decoding of the leftover error, which depends on the decoder
     (16–24 false warnings).
2. **`bad_hook_order.qasm`:** the paper's exact old order ("same order for X and
   Z"), in an X-basis memory, because its hook breaks the logical Z chain. A test
   applies the paper's fix to the same file and gets distance 3 with no warnings,
   so the two differ only in the CNOT order.

**Other decisions:**
- **Fault model:** a measurement gets both a flipped result (Stim `M(p)`, state
  unchanged) and a Pauli after it. Resets get a Pauli after them. Feedback gates are
  fault locations. Barriers and idling are not (the plan lists only gates, resets
  and measurements).
- **End of a round:** just before the first measurement after the fault (see
  `checkpoint`). An earlier version read the error after the measurement block,
  but in `surface_d3` the last round's ancilla block runs straight into the final
  data measurements, so errors would have been read after they could still matter.
- **Grouping:** warnings are grouped by gate-body statement, located at the first
  call site and listing all call sites, so a gate used every round gives one warning
  per CNOT.
- **Search limits:** Stim's search runs with detection-event and edge-degree limits
  of 8 and no symptom-degree truncation. The exhaustive cross-check confirms every
  example's distance up to 4.
- **`expect ft`** covers checks (a) and (b) only. A short distance is
  `expect distance`'s job.

**Verified:**
- `ruff check .`, `ruff format --check .` and `pytest` (447 tests) pass.
- `ftqasm test examples/` gives 25 passed, 0 failed, 0 skipped.
- Circuit-level distances, from `ftqasm check --ft` and asserted in
  `tests/test_ft_check.py`, with Stim and the exhaustive search agreeing:

  | Example | Distance |
  |---|---|
  | `rep_code_d3` | 3 |
  | `rep_code_d5` | 5 (exhaustive: none up to 4) |
  | `surface_d3` | 3 |
  | `bad_hook_order` | 2 |
- The correct order gives no warnings. The bad order's warnings include `cx d1, z0`
  and `cx d3, z1`, the second CNOTs of z0 and z1, with the classic hook fault I⊗Z
  (a Z on the ancilla), at the right body lines and call sites.

## Phase 9: Fault-tolerance-aware mapping — steps 1–2, 2027-01-01 (waiting for check-in)

**Built:**
- `src/ftqasm/mapping.py`:
  - Coupling maps: `grid_edges`, `device_edges` (fake IBM devices from
    `qiskit-ibm-runtime`), and `coupling_edges` for `grid`, `grid:<n>` and
    `fake_<name>`.
  - `route_with_qiskit`: the circuit goes through the OpenQASM 3 back end into
    Qiskit, is routed with `transpile` (`optimization_level=1`,
    `seed_transpiler=7`, no basis translation), and is read back into IR by
    `from_qiskit`. Detectors and observables are re-attached through each
    measurement's bit and occurrence, and every operation gets its source position
    back.
- `ft_check.logical_error_faults`: the faults of the shortest logical error Stim
  finds.
- `check_ft(..., skip_b=reason)`, for routed circuits.
- `--device` on `ftqasm compile` and `ftqasm check --ft`.
- `scripts/routing_baseline.py`: the step-2 table, quoted in a new `docs/report.md`.
- A "Hardware mapping" section in `docs/design.md`, and a README update.

**Files:** `src/ftqasm/mapping.py`, `src/ftqasm/ft_check.py`, `src/ftqasm/cli.py`,
`scripts/routing_baseline.py`, `tests/test_mapping.py`, `pyproject.toml`,
`docs/design.md`, `docs/report.md`, `README.md`.

**Dependencies:** a new optional extra, `mapping`, with `qiskit`,
`qiskit-qasm3-import` and `qiskit-ibm-runtime` (`dev` includes it).
- `qiskit` provides `transpile`.
- `qiskit-ibm-runtime` provides the fake heavy-hex devices the plan asks for
  (Qiskit 1.0 moved them there), and Phase 10 needs it to run on hardware.
- Qiskit is imported only inside `mapping.py`'s functions, so the rest of ftqasm
  does not need it.
- Tested with qiskit 2.6.3 and qiskit-ibm-runtime 0.53.0.

**Decisions:**
- **Undirected edges:** coupling maps treat gate direction as no constraint, so
  routing only inserts SWAPs, never direction fixes.
- **Full device maps:** the heavy-hex "patch" is the device's whole coupling map;
  Qiskit's layout picks the region.
- **No basis translation:** the routed circuit keeps ftqasm's gate set (CX, H and
  SWAP), so the Phase 8 fault model applies unchanged. A SWAP is one 2-qubit fault
  location, like any 2-qubit gate.
- **Reading back from Qiskit:** the routed circuit is converted from Qiskit's
  object, not re-parsed from Qiskit's OpenQASM 3 text. That text uses physical
  qubits (`$0`) and has no detector information, so parsing it would need language
  changes.
- **Detector order:** after routing, detectors and observables sit at the end of
  the circuit in their original order. Qiskit can reorder measurements on
  independent qubits, so "after the last measurement" would renumber them.
- **Check (b) on routed circuits** is skipped with a note, because data qubits move
  under SWAPs.

**Baseline result:** see `docs/report.md`.
- The repetition codes need no SWAPs and keep distances 3 and 5.
- `surface_d3` drops from distance 3 to 2 on the grid (20 SWAPs), FakeSherbrooke
  (80) and FakeTorino (76). Every shortest logical error includes a SWAP fault.
- So routing does break fault tolerance on these examples.

**Verified:**
- `ruff check .`, `ruff format --check .` and `pytest` (462 tests) pass.
- `ftqasm test examples/` gives 25 passed.
- Routed circuits are deterministic, keep every detector and observable (in
  order), and keep the source position of every operation.

**Open (check-in):** the plan's question before step 3: may the router reorder CNOTs
within a syndrome round, or only insert SWAPs?

## Phase 9: steps 3–4, 2027-01-01 (waiting for the owner to accept the table)

**Owner decision at the step-2 check-in:** after seeing the baseline (Qiskit
routing drops `surface_d3` from distance 3 to 2 on every device), the owner chose
a **SWAP-only** router: no CNOT reordering, so the cited CNOT schedule is kept.

**Built:**
- `ftqasm.mapping.route_fault_tolerantly`:
  - placement over up to 2000 layouts, in two families (any qubit, or hubs only);
  - a greedy SWAP router that keeps a SWAP only if no logical error of fewer
    faults than the original distance appears;
  - the best routing by SWAPs, then depth, or `NoRoutingFound`.
- `circuit_depth`, a single depth measure for both routers; `route_with_qiskit` now
  uses it too. The step-2 numbers did not change.
- `respects`, which checks every two-qubit gate is on a device edge.
- `--router ftqasm|qiskit` for `--device`, with ftqasm the default.
- `scripts/routing_comparison.py`: the step-4 table, quoted in `docs/report.md`.
- Design notes for the router in `docs/design.md`.

**What was learned while building it** (recorded because it shaped the design):
1. **Shortest paths alone failed** on heavy-hex. At some step, every
   distance-reducing SWAP was between two used qubits, and each of those lowered
   the distance to 2.
2. **Detours and stepping aside**, both through unused qubits, were added next.
   The first version oscillated: a detour step was undone by a shortest-path step,
   giving 261 SWAPs for 5 CNOTs. Skipping arrangements already seen for the same
   gate fixed it.
3. **Packing was the real problem:** tight layouts left no unused qubits near the
   action. Placing qubits only on heavy-hex hubs leaves the bridge qubits free.
   With that layout family, heavy-hex routing keeps distance 3.
4. **More layouts mean fewer SWAPs:** in exploratory runs (not a script),
   routing 10, 20 and 40 layouts per family gave about 430, 300 and 240 SWAPs. 20
   was chosen as the default, at about 30 s per device. `docs/report.md` quotes
   only the scripted default.

**Result** (`scripts/routing_comparison.py`, in `docs/report.md`):

| Circuit | Device | ftqasm router | Qiskit |
|---|---|---|---|
| `surface_d3` | grid | 0 SWAPs, distance 3 | 20 SWAPs, distance 2 |
| `surface_d3` | heavy-hex | 291–302 SWAPs, distance 3 | 76–80 SWAPs, distance 2 |
| `bad_hook_order` | grid | 0 SWAPs, distance 2 | 18 SWAPs, distance 2 |
| `bad_hook_order` | heavy-hex | 107–110 SWAPs, distance 2 | 64–67 SWAPs, distance 2 |
| repetition codes | all | 0 SWAPs | 0 SWAPs |

Every routed circuit uses only device edges and stays deterministic.

**Verified:**
- `ruff check .`, `ruff format --check .` and `pytest` (469 tests) pass.
- `ftqasm test examples/` gives 25 passed.
- Router tests: the grid embedding (0 SWAPs, distance 3); heavy-hex (distance 3,
  every gate on an edge, deterministic, SWAPs carry source positions); the "none
  found" report; a circuit with no observable; and the CLI with both routers.

**Open:** the plan's "done" condition for Phase 9 is that the owner accepts the
table in `docs/report.md`.
