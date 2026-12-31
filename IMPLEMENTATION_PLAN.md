# ftqasm — Implementation Plan

A fault-tolerance-aware compiler and circuit-testing tool for a subset of OpenQASM 3, written in Python with a hand-written PLY lexer and parser.

`ftqasm` is a working name. Rename it freely; if you do, rename it everywhere in one commit.

## Overview

### What the tool does

1. It reads an OpenQASM 3 program: a quantum error correction (QEC) syndrome-extraction circuit, or any small Clifford circuit.
2. It checks the program: syntax, meaning, and (from Phase 8) fault tolerance. Problems are reported with source line numbers.
3. It compiles to two targets:
   - **Stim**, for fast noisy simulation that feeds the decoder project.
   - **OpenQASM 3**, flattened, for running on IBM hardware through Qiskit.
4. It runs circuit tests that are written into the program as `#pragma expect ...` lines (Phase 6).
5. From Phase 9, it maps circuits onto a chip layout without breaking fault tolerance. Ordinary transpilers do not check this.

### Coverage of the target internship's duties

| Duty | Where it is covered |
|---|---|
| OpenQASM circuit testing | Phases 1–3 (validation with line-numbered errors) and Phase 6 (the `ftqasm test` runner) |
| Fault-tolerant compilation checks | Phase 8 (fault-tolerance check pass) and Phase 9 (fault-tolerance-aware mapping) |
| Syndrome extraction | The example circuits; Phase 7 (detector inference); Phase 8 (hook-error analysis) |
| Realistic noise models | Phase 5b (noise models) and Phase 10 (real IBM hardware) |
| Technical research notes | `docs/learning_notes.md` every phase; `docs/report.md` in Phases 9 and 10 |
| Decoding | The companion project `realqec`, used in Phase 10 |

### Why the project is shaped this way

- **Plain conversion is not new.** Qiskit's QEC package (`qiskit_qec.utils.get_stim_circuits`) and Qrisp (`to_stim`, `find_detectors`) already convert circuits to Stim. Do not present conversion as new.
- **The new parts are the checks:**
  - fault-tolerance checking as a compiler pass, with source-located warnings
  - a circuit test runner
  - routing that keeps fault tolerance

### Language subset (version 1)

| Supported | Not supported |
|---|---|
| `OPENQASM 3.0;` header | `def` subroutines |
| `include "stdgates.inc";` (a built-in table; no files are read) | `while` |
| `qubit[n] name;` and `bit[n] name;` (also the single forms `qubit q;` and `bit b;`) | Classical arithmetic on bits |
| Gates from the built-in table: `x y z h s sdg t tdg cx cz swap rx ry rz id` | Timing and pulse-level statements (`delay`, `defcal`, `box`) |
| Custom `gate` definitions with qubit arguments and optional angle parameters, e.g. `gate syn(theta) a, b { ... }`. Gate bodies may call other gates, but not themselves, directly or indirectly. | Arrays, and register slices with steps |
| Angle expressions: number literals, `pi`, unary minus, `+ - * /`, parentheses, and parameter names | |
| `c[i] = measure q[j];` | |
| `reset q[j];` | |
| `barrier` (with or without operands) | |
| `if (c[i]) <gate call>;` and `if (c[i] == 1) <gate call>;`. The body is one gate call. | |
| `for int r in [a:b] { ... }`, an inclusive range with integer constants. Loops may be nested. | |
| `#pragma detector <bit refs>` — declares a detector | |
| `#pragma observable <k> <bit refs>` — declares logical observable `k` | |
| `#pragma expect ...` — test assertions (Phase 6) | |
| Comments: `//` and `/* */` | |

### Bit references inside `for` loops

A pragma inside a `for` loop may refer to measurements from earlier loop iterations. This is needed for detectors that compare round `r` with round `r-1`. Supported syntax:

```
c[i]@r      // the bit c[i] as measured in iteration r of the enclosing loop
c[i]@r-1    // the same bit as measured in the previous iteration
```

Resolution rules:

- Each loop iteration measures into the same classical bits. The compiler keeps a measurement record: a single numbered list of every measurement, in the order they happen.
- A reference resolves to that bit's entry in the record for the given iteration.
- The code just before a loop counts as iteration `start - 1`, so `c[i]@r-1` in the first iteration means the last measurement of `c[i]` before the loop. A reference further back, or to a measurement that does not exist, is a semantic error. (Changed from the original strict rule, with the owner's approval in Phase 2; see `docs/language.md`.)
- Write this design up in `docs/language.md` in Phase 2 and get the owner's OK before building on it. Of all the choices in this plan, it is the one most worth reviewing.

### Repository layout (target)

```
ftqasm/
  pyproject.toml
  src/ftqasm/
    lexer.py      parser.py    ast.py
    semantic.py   ir.py        lower.py
    backends/stim_backend.py   backends/qasm3_backend.py
    noise.py      detectors.py ft_check.py
    mapping.py    testing.py   cli.py
  tests/          (pytest; one file per module)
  examples/       (rep_code_d3.qasm, rep_code_d5.qasm, surface_d3.qasm, bad_hook_order.qasm, ...)
  docs/           (language.md, design.md, learning_notes.md, report.md)
  IMPLEMENTATION_PLAN.md   IMPLEMENTATION_LOG.md   CLAUDE.md
```

### Tooling

- Python 3.11 or newer, packaged with `pyproject.toml`.
- Dependencies: `ply`, `stim`, `numpy`. Later phases add `qiskit`, `qiskit-qasm3-import` and `qiskit-ibm-runtime`.
- `pytest`, plus `ruff` for linting and formatting.
- GitHub Actions runs `ruff check`, `ruff format --check` and `pytest` on every push and pull request, on Python 3.11 and 3.12.

## Phase 0: Scaffold

1. Create the layout above with empty modules.
2. Add `pyproject.toml` with a console script `ftqasm = ftqasm.cli:main`.
3. Add a CI workflow.
4. Add a README stub (purpose, status, a "how to run" placeholder).
5. Create `IMPLEMENTATION_LOG.md`.
6. Write `cli.py` with sub-commands `parse`, `check`, `compile` and `test`. Each prints "not implemented yet" and exits with code 2.

**Done when:** `pip install -e .` works, `ftqasm --help` lists the four sub-commands, and CI passes with a placeholder test.

## Phase 1: Lexer (PLY)

1. Token list:
   - keywords: `OPENQASM include qubit bit gate measure reset barrier if for int in pi`
   - `IDENT`, `INT`, `FLOAT`, `STRING`
   - `PRAGMA`: the rest of the line after `#pragma`, kept as one token and split later by the pragma parser
   - punctuation: `; , [ ] { } ( ) = == : @ + - * /`
   - an arrow token is not needed in version 1
2. Ignore whitespace and both comment styles. Track line numbers through newlines, including newlines inside block comments.
3. Track the column of each token, computed from `lexpos` and the start of the current line.
4. Report illegal characters as `LexError(line, col, char)`. Do not print and continue.

**Tests:**
- a token stream for each file in `examples/`
- line and column of tokens after a multi-line comment
- an illegal character gives the right line and column
- `1.5e-3` and `pi` tokenize correctly

**Done when:** all lexer tests pass. The first two examples to write are `rep_code_d3.qasm` (3 data qubits, 2 ancillas, 3 rounds) and `bell.qasm`.

## Phase 2: Parser and AST (PLY yacc)

1. **AST.** Define frozen dataclasses in `ast.py` for every construct in the subset. Every node carries `line` and `col`.
2. **Grammar.** Write it in `parser.py`, with operator precedence for angle expressions.
3. **Pragmas.**
   - Parse the text of `detector`, `observable` and `expect` pragmas, including the `@r` and `@r-1` bit references from the Overview.
   - An unknown pragma gives a warning, not an error.
4. **Syntax errors.** Raise `ParseError` with line, column and a message naming the unexpected token. After the first error, stop parsing; error recovery is not needed in version 1.
5. **`parse` sub-command.** `ftqasm parse file.qasm` pretty-prints the AST.
6. **Documentation.** Write `docs/language.md` (the grammar in EBNF, plus the loop-reference rule), then stop and show it to the owner.

**Tests:**
- every construct parses to the expected AST
- precedence, e.g. `-pi/2*3`
- nested `for` loops
- a gate definition with parameters
- syntax errors with the right line numbers

**Done when:** the tests pass and the owner has approved `docs/language.md`.

## Phase 3: Semantic analysis

Build a checker in `semantic.py` that runs over the AST and collects every error before reporting. Do not stop at the first error.

1. **Symbol tables:**
   - registers: name, kind (qubit or bit) and size
   - gates: the built-in table plus custom definitions, each with its number of parameters and number of qubits
2. **Scopes:** a gate body sees only its own parameters and qubit arguments, plus global gate names. It cannot see registers.
3. **Checks:**
   - an undeclared name
   - a duplicate declaration
   - an index out of range, after loop bounds are known
   - wrong arity: the number of parameters or qubits passed to a gate
   - the same qubit used twice in one gate call (e.g. `cx q[0], q[0];`)
   - recursive gate definitions, direct or through other gates, found by cycle detection on the gate call graph
   - an `if` body that is not a single gate call
   - a pragma bit reference that does not exist or is out of range
   - a loop iteration reference (`@r-1`) used outside a loop, or pointing before the first iteration
   - a `for` range where `a > b`, which is an error
4. **Constant folding:** fold angle expressions to floats once parameters are bound.
5. **`check` sub-command:** `ftqasm check file.qasm` prints every error as `file:line:col: error: message` and exits with code 1 if there are any.

**Tests:** one failing example for each check, asserting the exact line, column and message, plus a test that all of `examples/` passes cleanly.

**Done when:** all of the above pass.

## Phase 4: Lowering to IR

### IR definition (`ir.py`)

A flat list of operations. Each operation carries the source line and column of the statement that produced it, so later passes can point at source lines.

| Operation | Fields |
|---|---|
| `Gate` | `name`, `qubits: tuple[int]`, `params: tuple[float]`, `condition: int \| None` |
| `Measure` | `qubit: int`, `bit: (reg, idx)`, `record_index: int` |
| `Reset` | `qubit: int` |
| `Barrier` | `qubits` |
| `Detector` | `records: tuple[int]` |
| `Observable` | `index: int`, `records: tuple[int]` |

In a `Gate`, `condition` is the measurement record index the gate depends on.

### Lowering steps (`lower.py`)

1. Give every qubit a global index in declaration order. Keep a map back to its `name[i]`.
2. Unroll `for` loops, binding the loop variable.
3. Inline custom gates recursively, substituting parameters and qubit arguments. Each inlined operation keeps the line and column of the call site and also records the gate-body line, so messages can say "in gate `syn`, called at line 12".
4. Give every `Measure` the next measurement record index.
5. Turn `#pragma detector` and `#pragma observable` into `Detector` and `Observable` operations whose bit references are resolved to record indices, using the rule in the Overview.
6. Turn `if (c[i])` into a gate whose `condition` is the most recent measurement record index for `c[i]` at that point. If `c[i]` has not been measured yet, that is a semantic error; check it here if Phase 3 could not.
7. Add an IR text printer and the sub-command `ftqasm compile file.qasm --target ir`.

**Tests:**
- loop unrolling produces the right number of operations and record indices
- nested custom gates inline correctly, keeping the line of the call site
- detector references across iterations resolve to the right record indices
- a conditional gate points at the right record

**Done when:** the tests pass and the IR for `rep_code_d3.qasm` has been checked by hand and recorded in the log.

## Phase 5: Back ends and noise models (minimum viable product)

### 5a. Stim back end (`backends/stim_backend.py`)

1. **Gate map:** `x y z h s sdg cx cz swap id` → `X Y Z H S S_DAG CX CZ SWAP I`. Also: `measure` → `M`, `reset` → `R`, `Detector` → `DETECTOR rec[-k] ...` and `Observable` → `OBSERVABLE_INCLUDE(k) rec[-k] ...`. Convert absolute record indices to Stim's relative `rec[-k]` form at the point of emission.
2. **Angle gates.** `rz(θ)`, `rx(θ)` and `ry(θ)` are accepted only when θ is a multiple of π/2, within a tolerance of 1e-9. Map them to Clifford gates, ignoring global phase. For example, `rz(pi/2)` → `S`, `rz(pi)` → `Z`, `rz(-pi/2)` → `S_DAG`, and `rx(pi/2)` → `SQRT_X`. Anything else, including `t` and `tdg`, is an error naming the source line: "non-Clifford gate not supported by the stim target".
3. **Conditional gates.** A conditional Pauli `X`, `Y` or `Z` becomes Stim feedback, e.g. `CX rec[-k] target`. Any other conditional gate is an error with the source line.
4. **Barriers** emit `TICK`. Also emit a `TICK` between "layers": a layer ends when the next operation touches a qubit already used in the current layer. Document this rule in `docs/design.md`. (Added with the owner's approval in Phase 5: measurements and resets never share a layer with gates, and feedback starts a new layer if it depends on a measurement in the current one.)

### 5b. Noise models (`noise.py`)

Noise is inserted while emitting Stim, chosen with `--noise none|depolarizing:p|si1000:p`.

- **`depolarizing:p`:**
  - `DEPOLARIZE1(p)` after each 1-qubit gate
  - `DEPOLARIZE2(p)` after each 2-qubit gate
  - `X_ERROR(p)` before each `M` and after each `R`
  - idle qubits get no noise in this model
- **`si1000:p`:** the superconducting-inspired model from Gidney, Newman, Fowler and Broughton, *A Fault-Tolerant Honeycomb Memory* (2021). Before implementing, look up the exact per-operation rates in that paper and copy them into `docs/design.md` with the citation. If you cannot find the paper's table, stop and ask; do not fill in rates from memory. This model needs idle noise on qubits not used in a layer, so it depends on the `TICK` layering from 5a. (Decided with the owner in Phase 5: SI1000's only two-qubit gate is CZ, so under `si1000` CX is emitted as H·CZ·H and SWAP as three such CXs.)

### 5c. OpenQASM 3 back end (`backends/qasm3_backend.py`)

1. Emit a flattened program:
   - one `qubit[N] q;`
   - the original bit registers
   - no loops and no custom gates, with every gate taken from `stdgates.inc`
   - `if` statements kept
2. Detectors and observables become comments, because hardware does not use them.
3. The output must load with `qiskit.qasm3.loads`, which needs the `qiskit-qasm3-import` package. Make that a test-only dependency.

**Tests:**
- For every example circuit, a noiseless Stim run (`compile_detector_sampler().sample(1000)`) gives all-zero detectors and observables. This is the main correctness test.
- The Stim output for `rep_code_d3.qasm` matches a hand-written expected circuit.
- The OpenQASM 3 output loads in Qiskit with the right number of qubits, clbits and operations.
- `t` and non-Pauli conditional gates give clear errors pointing at source lines.

**Done when:**
- all of the above pass
- the README has a working example: `ftqasm compile examples/rep_code_d3.qasm --target stim --noise depolarizing:0.001`
- the log notes that the minimum viable product is complete

## Phase 6: Circuit test runner (`ftqasm test`)

Tests live inside the circuit file as pragmas, so each example is its own test.

| Pragma | What it checks | Available from |
|---|---|---|
| `#pragma expect deterministic` | All detectors and observables are 0 in a noiseless simulation, over N = 1000 shots | This phase |
| `#pragma expect qubits <n>` | The program uses exactly `n` qubits | This phase |
| `#pragma expect gateset <g1> <g2> ...` | The flattened program uses only these gates | This phase |
| `#pragma expect equivalent <path.qasm>` | The two programs are equivalent | This phase |
| `#pragma expect distance <d>` | The circuit-level distance is exactly `d` | Phase 8 |
| `#pragma expect ft` | No dangerous single fault (Phase 8's definition) | Phase 8 |

**How equivalence is checked:**

- **When neither program has measurements, resets or conditional gates:** compare `stim.Tableau.from_circuit(...)` of both.
- **Otherwise:** both programs must declare the same number of detectors and observables. Under a fixed reference noise model (`depolarizing:0.001`), check that their detector error models are equal with `stim.DetectorErrorModel.approx_equals`, using an explicit atol of 1e-9.
- **Limitation:** this tests "same detectors, same error behaviour", which is weaker than full equivalence. State that plainly in `docs/design.md`.

**The runner:**

1. `ftqasm test examples/` runs every `.qasm` file with `expect` pragmas.
2. It prints a pass or fail line for each assertion, with the reason when one fails.
3. It exits with code 1 on any failure.
4. CI runs it.
5. An `expect` that needs a later phase is reported as `SKIP (needs Phase N)`, not as a pass.

**Tests:**
- one pass and one fail case for each implemented assertion
- the `equivalent` assertion: two different but equivalent ways to write the same circuit pass, and a circuit with one CNOT swapped fails

**Done when:** the above pass and CI runs `ftqasm test examples/`.

## Phase 7: Detector inference (`detectors.py`)

Goal: when a file has no `#pragma detector` lines, infer the detectors automatically.

### Method

1. **Sample** the noiseless Stim circuit (without detectors) S times, with S = m + 64 where m is the number of measurements. Then XOR each shot with a reference sample, so that deterministic parities become 0.
2. **Find the null space** of the resulting S × m matrix over GF(2). Each vector in it is a set of measurements whose parity is always 0, which makes it a valid detector. There is a 2⁻⁶⁴-scale chance of a false parity; record that in the docs.
3. **Find a sparse, local basis.** The raw null-space basis is not local, so reduce it:
   - First try "time-like" candidates: two consecutive measurements of the same ancilla qubit, and the first measurement of each ancilla when it starts in a known state.
   - Then add "boundary" candidates for the final data-qubit measurements.
   - Keep each candidate that is in the null space and is independent of those already chosen.
   - Stop when the rank equals the null-space dimension.
   - If the local candidates cannot reach full rank, stop and report which dimension is missing. Do not fill the gap with non-local vectors without asking the owner.
4. Write the inferred detectors as IR `Detector` operations, with the line of the last measurement in each.

**Tests:**
- For each example that has hand-written detectors, remove them, infer them, and check that the two sets span the same GF(2) space. The sets need not be identical, but their spans must match.
- The inferred circuits pass `expect deterministic`.

**Done when:** the tests pass for the repetition-code examples and `surface_d3.qasm`.

## Phase 8: Fault-tolerance check pass (`ft_check.py`)

### Definitions (also write these into `docs/design.md`)

- **Fault location:** any point right after a gate, reset or measurement.
- **Single fault:**
  - one Pauli (X, Y or Z) on one qubit after a 1-qubit operation
  - any of the 15 non-identity 2-qubit Paulis after a 2-qubit gate
  - a flipped measurement result
- **Dangerous fault:** a single fault that either
  - (a) flips a logical observable and no detector, or
  - (b) leaves a data-qubit error that the code cannot correct, of weight above ⌊(d−1)/2⌋ where `d` is the code distance declared by `#pragma code_distance <d>`. (Changed with the owner's approval in Phase 8: weight alone also flags the harmless perpendicular hooks of correct circuits, so (b) is reported when the error's effective weight, ignoring stabilizer parts, is above ⌊(d−1)/2⌋ and the fault is part of an undetectable logical error of fewer than d faults. See `docs/design.md`.)
- If (b) needs information that is missing (which qubits are data qubits, or the code distance), skip it and report that it was skipped. Declare data qubits with `#pragma data_qubits q[0], q[2], ...`; add this pragma to the parser in this phase.

### Method

1. Use Stim's detector error model with `decompose_errors=False` on the circuit with uniform noise at every fault location. Each error mechanism lists the detectors and observables it flips.
2. For check (b), propagate each fault forward with Stim's Pauli-frame tools (`stim.FlipSimulator`, or tableau propagation) to the end of the round. Count the weight on data qubits.
3. Map every dangerous fault back to its IR operation, and from there to the source line and column (and to the gate body line if the fault is inside an inlined gate).

### Circuit-level distance

- Use `circuit.search_for_undetectable_logical_errors(...)` from Stim.
- For circuits with at most 30 qubits, cross-check against your own breadth-first search over combinations of the error mechanisms, using at most 4 faults.
- If they disagree, the check fails loudly.

### Output

Running `ftqasm check --ft file.qasm` prints, for example:

```
file:14:3: warning: one fault after this CX (Y⊗X) flips 2 data qubits (weight 2 > 1); hook error?
distance: 2 (expected 3)
```

### Example circuits to add

- `surface_d3.qasm`, with a correct CNOT order
- `bad_hook_order.qasm`, with a CNOT order known to cause hook errors (decided in Phase 8: Tomita & Svore's "same order for X and Z" case, in an X-basis memory, where its hook error breaks the logical Z chain)

Before writing them, find the correct and the bad orderings in Tomita & Svore, *Low-distance surface codes under realistic quantum noise* (2014), or in another citable source, and cite the source in the example files. Do not invent an ordering and assert that it is correct.

### Tests

- The correct order gives distance 3 and no warnings.
- The bad order gives a distance below 3, and the warning points at the right line.
- `expect distance` and `expect ft` now run in Phase 6's runner.

**Done when:** the above pass.

## Phase 9: Fault-tolerance-aware hardware mapping (`mapping.py`)

This is the research part. Build it in steps and stop at each check-in.

1. **Coupling maps:**
   - a square grid of n × n
   - a heavy-hex patch taken from a Qiskit fake backend's coupling map, chosen by name with `--device`
   - a coupling map is a list of edges
2. **Baseline.** Route the circuit with Qiskit's `transpile` (`optimization_level=1`, fixed `seed_transpiler`). Read the result back through the OpenQASM 3 back end into ftqasm, then run the Phase 8 checks. Record the distance before and after routing for each example.
   - **Check-in:** show the owner the table. Routing may or may not break fault tolerance on these small examples. If it doesn't, the owner decides the next examples.
3. **Our router:**
   - placement by search over initial layouts, bounded at 2000 layouts
   - then a SWAP-insertion router
   - **rule:** a routing step is accepted only if the circuit-level distance after it is still at least the distance before routing
   - **goal:** minimise the number of SWAPs, then the depth
   - if nothing valid is found within the limits, report "no fault-tolerance-preserving routing found within limits" rather than returning a broken circuit
4. **Output:** a table of baseline vs ftqasm routing for each example and device: number of SWAPs, depth and distance. Save it to `docs/report.md`.

**Open choice to raise with the owner before step 3:** whether CNOT reordering within a syndrome round, as well as SWAPs, is allowed. It changes how hard the search is.

**Done when:** the owner has accepted the table.

## Phase 10: IBM hardware experiment and research note

1. **Circuits.** Write repetition-code memory experiments in OpenQASM 3: distance 3 and 5, with rounds r ∈ {1, 2, 4, 8}. Compile them with ftqasm, onto the device's coupling map using Phase 9's router.
2. **Budget first.**
   - Estimate the quantum runtime from shots × circuits.
   - The IBM Open Plan gives about 10 minutes per 28-day window.
   - Show the estimate to the owner and get approval before submitting any job.
   - Do not submit jobs on your own.
3. **Run** with `qiskit-ibm-runtime` `SamplerV2`. Save the raw bitstrings to `data/ibm/<date>_<backend>/` with a JSON metadata file: backend, calibration timestamp, shots, circuits.
4. **Decode** with the decoder package from the companion project (`pip install` it from its repository) and with PyMatching. Report the logical error per round, with confidence intervals.
5. **Compare** with simulation of the same circuits under `si1000` at the device's reported median error rates.
6. **Write `docs/report.md`:** method, results tables and plots, the limitations, and what didn't work. Every number must come from a script in the repository; the report must say which script.

**Done when:** the owner has reviewed the report.

## Stretch goals (only if the owner asks)

- A Stim `REPEAT` block output in place of unrolling.
- A language server or VS Code syntax highlighting.
- A lattice-surgery logical layer.
