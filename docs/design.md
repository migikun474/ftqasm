# ftqasm design notes

How the compiler works after the front end (lexer, parser, checker; see
`language.md`), and the choices behind it.

## Pipeline

```
source → lexer → parser → AST → semantic check → lowering → IR → back end
                                                               ├─ stim   (+ noise)
                                                               ├─ qasm3
                                                               └─ ir     (text listing)
```

The IR (`ir.py`) is a flat list of operations on numbered qubits. Every
measurement has an absolute index in the measurement record. Every operation keeps
its source position, plus the gate-body lines it was inlined through.

## Stim back end (`backends/stim_backend.py`)

### Gates

| ftqasm | Stim |
|---|---|
| `id x y z h s sdg` | `I X Y Z H S S_DAG` |
| `cx cz swap` | `CX CZ SWAP` |
| `measure` / `reset` | `M` / `R` |
| detector / observable k | `DETECTOR rec[-k] ...` / `OBSERVABLE_INCLUDE(k) rec[-k] ...` |

**Rotations.** `rx(θ)`, `ry(θ)` and `rz(θ)` are accepted only when θ is a multiple of
π/2, within an absolute tolerance of 1e-9. They become Clifford gates, ignoring
global phase:

| quarter turns (θ / (π/2), mod 4) | 0 | 1 | 2 | 3 |
|---|---|---|---|---|
| `rx` | `I` | `SQRT_X` | `X` | `SQRT_X_DAG` |
| `ry` | `I` | `SQRT_Y` | `Y` | `SQRT_Y_DAG` |
| `rz` | `I` | `S` | `Z` | `S_DAG` |

A test checks each entry against the rotation's unitary, using
`stim.Tableau.from_unitary_matrix`. `t`, `tdg` and any other angle give
"non-Clifford gate ... not supported by the stim target" at the source line. Every
such error in the file is reported together.

**Record indices.** Stim refers to measurements relative to the latest one
(`rec[-1]` is the most recent). An absolute record index `r` is emitted as
`rec[r - m]`, where `m` is the number of measurements emitted so far.

**Feedback.** A gate conditioned on a measurement must become X, Y or Z after the
rotation mapping, and is emitted as `CX rec[-k] q`, `CY rec[-k] q` or
`CZ rec[-k] q`. Any other conditional gate is an error. So `if (c[0]) rz(pi) q;` is
accepted, because `rz(π)` is Z up to a global phase. A global phase controlled by a
classical bit is unobservable. Feedback gets no noise: it is treated as a classical
Pauli-frame update rather than a physical gate.

### Time steps (layers) and TICK

Operations are grouped into layers, in IR order, and layers are separated by
`TICK`. The rule:

1. An operation joins the current layer unless one of these holds, in which case
   the layer ends with a `TICK` first:
   - it touches a qubit already used in that layer;
   - it is feedback that depends on a measurement made in that layer;
   - it is a different kind of operation from the layer's. Gates (including
     feedback) form one kind, and measurements and resets the other, so the two
     never share a layer.
2. A barrier ends the current layer.
3. A `TICK` is never emitted for an empty layer. A barrier at the start of the
   circuit, or right after another barrier, adds nothing. This matters for idle
   noise: an empty layer would otherwise add a time step of idle noise to every
   qubit.
4. Detectors and observables touch no qubits and do not affect layers.

The plan specified only the first bullet of rule 1.
- **The feedback bullet** is ours: feedback cannot use a result in the same time
  step that produces it.
- **The kind bullet** was approved by the owner in Phase 5. On superconducting
  hardware, and in SI1000, measurement and reset take about ten times longer than a
  gate. Without the rule, `rep_code_d3.qasm`'s first ancilla measurement would share
  a time step with the last CNOT, and the two ancilla measurements would land in
  different time steps. Under SI1000, that means two slow measurement steps per
  round, with extra `ResonatorIdle` noise. With the rule, each round's measurements
  form one time step.

**Limitation.** The rule is greedy and follows source order. It does not reorder
operations to pack layers tighter.

## Noise models (`noise.py`)

The model is chosen with `--noise none|depolarizing:p|si1000:p` and inserted while
Stim is emitted. A model adds instructions after a gate, before a measurement, after
a reset, and at the end of each layer (idle noise).

### `depolarizing:p`

| Event | Noise |
|---|---|
| after a 1-qubit gate | `DEPOLARIZE1(p)` |
| after a 2-qubit gate | `DEPOLARIZE2(p)` |
| before a measurement | `X_ERROR(p)` |
| after a reset | `X_ERROR(p)` |
| idle qubits | none |

`p` must be between 0 and 0.75, the largest strength Stim allows for `DEPOLARIZE1`.

### `si1000:p`

**Source:** C. Gidney, M. Newman, A. Fowler and M. Broughton, "A Fault-Tolerant
Honeycomb Memory", *Quantum* 5, 605 (2021), doi:10.22331/q-2021-12-20-605,
arXiv:2108.10457.
- The rates are the SI1000 ("superconducting inspired") column of **Table 2**
  ("The three noisy gate sets investigated in this paper", page 4).
- The channels are defined in **Table 1**, which also says that "noisy rules stack
  with each other".
- They were read from the arXiv PDF.

| Paper's name | Meaning (Table 1) | Stim |
|---|---|---|
| `CZ(p)` | CZ followed by a 2-qubit depolarizing channel of strength p | `CZ`, then `DEPOLARIZE2(p)` |
| `AnyClifford1(p/10)` | any 1-qubit Clifford, followed by 1-qubit depolarizing of strength p/10 | gate, then `DEPOLARIZE1(p/10)` |
| `InitZ(2p)` | initialise to \|0⟩, then a bit flip of strength 2p | `R`, then `X_ERROR(2p)` |
| `MZ(5p)` | a bit flip of strength 5p, then a Z-basis measurement | `X_ERROR(5p)`, then `M` |
| `Idle(p/10)` | a qubit not used in a time step gets 1-qubit depolarizing of strength p/10 | `DEPOLARIZE1(p/10)` at the end of the layer |
| `ResonatorIdle(2p)` | a qubit not measured or reset, in a time step where others are, gets 1-qubit depolarizing of strength 2p | `DEPOLARIZE1(2p)` at the end of the layer |

- **Native gates.** SI1000's only two-qubit gate is CZ. Under `si1000` (and only
  there), CX(c, t) is emitted as `H t`, `CZ c t`, `H t`. SWAP(a, b) is emitted as
  CX(a, b) CX(b, a) CX(a, b), each decomposed the same way. Each H gets
  `AnyClifford1(p/10)` and each CZ gets `CZ(p)`. A test checks that each
  decomposition has the same tableau as the original gate. This was the owner's
  choice in Phase 5 over two alternatives: giving CX CZ's noise without
  decomposing, or rejecting CX.
- **Time steps** are the layers above, so the H and CZ gates of a decomposed CX take
  three time steps, and other qubits get idle noise in each.
- **Stacking:** an unused qubit in a layer with a measurement gets both `Idle` and
  `ResonatorIdle`, following Table 1's rule.
- **Limit:** `p` must be at most 0.2, so that `MZ(5p)` is a valid probability.

## OpenQASM 3 back end (`backends/qasm3_backend.py`)

The output is a flat program for hardware:
- `OPENQASM 3.0;`, `include "stdgates.inc";`, and a comment mapping each flat qubit
  to its source name.
- One `qubit[N] q;`. The name becomes `q_` if a bit register is already called `q`.
- The original bit registers, unchanged.
- Gates, measurements, resets and barriers in IR order, with loops unrolled and
  custom gates inlined. Every gate is from `stdgates.inc`. Angles are written with
  full `repr` precision. Non-Clifford gates such as `t` are kept, because hardware
  can run them.
- `if (c[i]) gate ...;` for conditional gates, naming the bit that holds the record
  entry the gate depends on.
- Detectors and observables as comments, e.g.
  `// detector: syn[0] (rec 2), syn[0] (rec 0)`.

Tests load the output with `qiskit.qasm3.loads` and check the numbers of qubits,
clbits and operations. Qiskit and `qiskit-qasm3-import` are test-only dependencies.

## Circuit test runner (`testing.py`, `ftqasm test`)

Tests live inside circuit files as `#pragma expect ...` lines.
- `ftqasm test PATH` runs every `expect` pragma in `PATH`, or in every `.qasm` file
  under it, searched recursively.
- It prints one line per assertion, `file:line: assertion: PASS`,
  `... FAIL (reason)` or `... SKIP (needs Phase N)`, then a summary.
- It exits with 1 if anything failed.
- A file that does not parse or check counts as one failure.
- Files without `expect` pragmas print nothing.
- CI runs `ftqasm test examples/`.

| Assertion | Passes when |
|---|---|
| `deterministic` | In a noiseless Stim simulation of 1000 shots (seed 0), every detector and observable is always 0. |
| `qubits n` | The flattened program has exactly `n` qubits: the size of `qubit[N] q;` in the OpenQASM 3 output, counting declared qubits even if unused. |
| `gateset g ...` | Every gate in the flattened program (after inlining) is in the list. Measurements, resets and barriers are not gates and are always allowed. Naming something that is not a built-in gate, such as `measure` or a custom gate, fails, because it can never appear in the flattened program. |
| `equivalent path.qasm` | The two programs are equivalent, as below. `path` is relative to the file containing the pragma. |
| `distance d`, `ft` | Skipped until Phase 8. |

### How equivalence is checked

- **Neither program has measurements, resets or conditional gates.** Both are
  compiled to Stim and compared with `stim.Tableau.from_circuit`. This is exact
  equivalence of the Clifford unitaries, up to global phase. Both programs must
  declare the same number of qubits.
- **Otherwise:**
  - Both programs must declare the same numbers of detectors and observables.
  - Both are compiled under the fixed reference noise model `depolarizing:0.001`,
    and their detector error models are compared.
  - Each model is first put in a canonical form: error mechanisms are keyed by
    their sorted detector/observable targets, and repeated mechanisms are combined
    with p = p₁(1−p₂) + p₂(1−p₁). The canonical models are then compared with
    `stim.DetectorErrorModel.approx_equals` at atol 1e-9.
  - The canonical form makes the comparison independent of the order Stim lists
    the mechanisms in.

**Limitation.** The second case tests "same detectors, same error behaviour under
one noise model". That is weaker than full equivalence:
- Two different circuits can have equal error models.
- Equal error models under `depolarizing:0.001` do not imply equal models under
  other noise.
- Detectors are compared by index, so the two programs must declare them in the same
  order.
- It says nothing about non-Clifford parts, which Stim cannot simulate; those make
  the check fail with "cannot compare".

For example, `rep_code_d3.qasm` (loop and custom gate) and
`rep_code_d3_unrolled.qasm` (written out by hand, with six syndrome bits instead of
two) pass. A version with one CNOT's control and target swapped is still
deterministic, but fails equivalence.

## Detector inference (`detectors.py`)

When a file measures something but has no `#pragma detector` lines, ftqasm infers
its detectors.

1. **Sample.** The noiseless Stim circuit (no detectors yet) is sampled
   S = m + 64 times, where m is the number of measurements and the seed is 0. Each
   shot is XORed with Stim's reference sample, so every deterministic parity reads 0.
2. **Null space.** A set of measurements is a candidate detector exactly when its
   parity is 0 in every shot, i.e. it lies in the null space of the S × m matrix
   over GF(2). The dimension of that space is m minus the matrix's rank.
   **Chance of a false parity:** a parity that is really random survives all S shots
   only if the sampled matrix has lower rank than the true random part. That has
   probability at most about 2^-(S - m) = 2^-64.
3. **Observables first.** Without noise, a memory experiment's logical value is
   also deterministic, so the declared observables lie in the null space too. They
   are added to the basis before any candidate. This way no inferred detector is
   an observable in disguise, which would let a "detector" see logical errors. The
   number of detectors to find is the null-space dimension minus the dimension the
   observables cover.
4. **Local candidates,** tried in this order; each is kept if it is in the null
   space and independent of everything kept so far:
   - **Time-like:** each ancilla's first measurement on its own (valid when the
     ancilla starts in a known state), and every two consecutive measurements of
     the same qubit.
   - **Boundary:** each ancilla's last measurement, together with the final
     measurements of the qubits it interacted with (through two-qubit gates) since
     its previous reset or measurement.

   A qubit is an **ancilla** if it is measured more than once, or if a qubit it
   interacted with is measured after it. All other measured qubits are data qubits,
   and their final measurements are never candidates on their own.
5. **Incomplete.** If the candidates cannot reach the needed dimension, inference
   stops with an error. The error lists each missing parity by its record indices
   and source lines, and suggests `#pragma detector` or, if it is a logical value,
   `#pragma observable`. No non-local vector is ever added to fill the gap.
6. **Output.** Each detector becomes an IR `Detector`, placed right after the last
   measurement it uses and given that measurement's source position. Detectors are
   ordered by their last record.

**Where it runs.**
- `ftqasm compile --target stim` and `--target ir` infer and print a note to
  stderr.
- `--target qasm3` does not infer, since hardware ignores detectors, so a
  non-Clifford program still compiles for hardware.
- In `ftqasm test`, the `deterministic` and `equivalent` assertions infer as
  needed; `qubits` and `gateset` do not need detectors.

**Results on the examples.** With their `#pragma detector` lines removed:
- `rep_code_d3.qasm` gets exactly its hand-written detectors.
- `rep_code_d5.qasm`, `surface_d3.qasm` and the others get detector sets that span
  the same GF(2) space as the hand-written ones. For `surface_d3.qasm` that is 24
  detectors: 4 first-round Z checks, 16 round-to-round comparisons and 4 boundary
  checks.
- Every inferred circuit passes `expect deterministic`.

**Known gap.** A circuit with no ancilla-style structure has no local candidates.
For example, a GHZ state measured once per qubit has deterministic pairwise
parities, but none of them are candidates, so it is reported as missing rather
than guessed.
