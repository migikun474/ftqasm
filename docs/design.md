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
  `... FAIL (reason)` or `... SKIP (needs Phase N)`, then a summary. Since Phase 8
  every assertion is implemented, so nothing is skipped.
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
| `distance d` | The circuit-level distance (see "Fault-tolerance check") is exactly `d`. Fails if the circuit has no observable. |
| `ft` | No dangerous single fault: checks (a) and (b) give no warnings. If check (b) was skipped for lack of `data_qubits` or `code_distance`, the PASS says so. |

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

## Fault-tolerance check (`ft_check.py`, `ftqasm check --ft`)

### Definitions

- **Fault location:** the point right after a gate, a reset or a measurement.
  Barriers and idle qubits are not fault locations. Feedback gates are.
- **Single fault:**
  - one Pauli (X, Y or Z) on the qubit after a 1-qubit operation, including a
    reset or a measurement (a Pauli after a measurement acts on the post-measurement
    state);
  - any of the 15 non-identity 2-qubit Paulis after a 2-qubit gate;
  - a flipped measurement result. The state is not changed: Stim's `M(p)`.
- **Dangerous single fault**, either of:
  - **(a)** it flips a logical observable and no detector;
  - **(b)** it leaves an error on the data qubits that the code cannot correct.
    This is reported when the error's *effective weight* is above
    t = ⌊(d−1)/2⌋, **and** the fault is part of an undetectable logical error of
    fewer than d faults. Here d is from `#pragma code_distance`, and the data qubits
    are from `#pragma data_qubits`. Without both pragmas, check (b) is skipped with
    a note.
- **Circuit-level distance:** the smallest number of single faults that together
  flip an observable and no detector.

### Why check (b) is not just "weight > t"

The plan first defined (b) as "a data-qubit error of weight above ⌊(d−1)/2⌋". Taken
literally, that flags 58 places in the correct `surface_d3.qasm`, for two reasons.
1. **Harmless hooks.** Every surface-code schedule has *hook errors*: a fault on an
   ancilla halfway through its CNOTs spreads to two data qubits. A good CNOT order
   does not remove hooks; it makes them perpendicular to the logical operator they
   could otherwise complete. Such a weight-2 error is still corrected.
2. **Stabilizers.** Some faults spread to a whole stabilizer, e.g. an X on an X
   ancilla right after its first H becomes X0 X1 X3 X4. That has weight 4 but
   changes nothing at all.

The owner approved the two-part rule above (Phase 8). In it:
- **Effective weight** is the weight of the lightest data error with the same
  effect on every later detector and observable, so stabilizer parts do not count.
- **Part of a logical error of fewer than d faults** is what tells an aligned hook
  from a perpendicular one. It is decided in the same error model as the distance.

Measured on the examples: the rule gives 0 warnings for `surface_d3.qasm`, and 6
for `bad_hook_order.qasm`, at the CNOT lines whose faults leave aligned pairs.
Two other rules were tried and rejected:
- Effective weight alone gives 16 warnings on the correct circuit, because
  perpendicular hooks really are weight 2.
- "Minimum-weight decoding of the leftover error" depends on the decoder. A
  decoder that counts Y as weight 1 cannot tell X1·Z4 from Y4·X6, and gave 16–24
  false warnings.

### Method

1. **Fault circuit.** The IR is emitted to Stim with one noise channel after every
   operation: `DEPOLARIZE1` / `DEPOLARIZE2` after gates and resets, and `M(p)` plus
   `DEPOLARIZE1` for measurements. Each channel is tagged with its IR operation
   (`DEPOLARIZE2[op17](0.001) 3 12`), so every error Stim reports leads back to an
   operation, and from there to the source line and column, and to the gate-body
   line if it was inlined. The probability (0.001) does not matter; only which
   errors exist does.
2. **Check (a)** uses Stim's detector error model (`decompose_errors=False`). Every
   mechanism that flips observables and no detectors is explained with
   `explain_detector_error_model_errors` to find its circuit locations.
3. **Check (b)** simulates every single fault in its own instance of Stim's
   `FlipSimulator`, with stabilizer randomization off, so an instance carries only
   its own fault.
   - **Where the leftover error is read:** at the end of the fault's round, just
     before the first measurement after the fault. The ancilla measurements in
     that block do not touch the data, and in the last round the block measures
     the data, so this captures exactly the error that gets measured.
   - **Effective weight:** a data error's effect on later detectors and observables
     is linear, so it is the XOR of the effects of its single-qubit X and Z parts.
     Those are simulated once per checkpoint, then data errors are enumerated by
     increasing weight until each fault's effect is matched (capped at 2,000,000
     candidates per checkpoint).
   - **Short logical errors** are found exhaustively, for up to 4 faults. If the
     declared distance is more than 5, check (b) says so in a note.
4. **Warnings** are grouped by source location. Faults inside an inlined gate are
   grouped by the gate-body statement, so a gate called every round gives one
   warning, at its first call site, naming the body line and all call sites.

### Distance and its cross-check

- **Stim's search.** The distance comes from Stim's
  `search_for_undetectable_logical_errors`, with
  `dont_explore_detection_event_sets_with_size_above=8`,
  `dont_explore_edges_with_degree_above=8` and no
  `dont_explore_edges_increasing_symptom_degree`.
- **Why a cross-check.** Stim documents this search as a heuristic. So for circuits
  of at most 30 qubits, ftqasm also runs its own exhaustive search over the error
  mechanisms:
  - It goes breadth-first in the number of faults (1, 2, 3, 4).
  - Each mechanism is a pair of bitmasks (detectors, observables). A set of
    mechanisms is a logical error when the detector masks XOR to 0 and the
    observable masks do not.
  - Sets of 2 to 4 are found by matching on detector masks (meet in the middle),
    so the cost is about N² for N mechanisms.
- **Disagreement fails loudly.** The two must agree: equal when the exhaustive
  search finds an error of up to 4 faults, and Stim's above 4 (or none) when it
  does not. Any disagreement raises an error ("distance cross-check failed"). It
  never silently picks one.

| Example | Distance | Exhaustive check |
|---|---|---|
| `rep_code_d3.qasm` | 3 | 3 |
| `rep_code_d5.qasm` | 5 | none up to 4 |
| `surface_d3.qasm` | 3 | 3 |
| `bad_hook_order.qasm` | 2 | 2 |

These numbers come from `ftqasm check --ft examples/<file>`, and
`tests/test_ft_check.py` asserts them.

### Output

`ftqasm check --ft file.qasm` prints one warning per dangerous fault location, as
`file:line:col: warning: ...` on stderr, and the distance on stdout. For example,
one of `bad_hook_order.qasm`'s warnings and its distance line (wrapped here):

```
bad_hook_order.qasm:69:1: warning: one fault after this cx (I⊗Y or I⊗Z or X⊗Y, ...)
  flips 2 data qubits (weight 2 > 1); hook error? (inside gate 'extract', line 53,
  col 5; called at lines 69 and 84)
distance: 2 (expected 3)
```

It exits with 1 if there is a warning, or if the distance is below the declared
code distance.

### The bad-order example

`bad_hook_order.qasm` uses the CNOT order that Tomita & Svore (2014, Sec. III.2)
report as failing: the standard order of their Fig. 2 for both stabilizer types.
- **Why X basis:** a Z-ancilla hook lands on two horizontally aligned data qubits,
  parallel to the logical Z chain. That flips the logical X observable, so the
  example is an X-basis memory.
- **The comparison:** a test applies the paper's fix to this file (swapping the Z
  CNOT steps 2 and 3, so nothing else changes) and checks that the distance
  returns to 3 with no warnings.

## Hardware mapping (`mapping.py`, `--device`)

**Coupling maps** are lists of undirected edges between physical qubits. Gate
direction is not treated as a constraint: Qiskit's routing gets a symmetric map.
- `grid`: the smallest n × n square grid with at least as many qubits as the
  circuit; qubit r·n + c sits at row r, column c.
- `grid:<n>`: an n × n grid.
- `fake_<name>`, e.g. `fake_sherbrooke` or `fake_torino`: the full coupling map of
  that fake IBM device from `qiskit-ibm-runtime`. Current IBM devices are heavy-hex
  lattices, where no qubit has more than three neighbours.

**Routing with Qiskit (the baseline).** `route_with_qiskit` works in three steps:
1. It sends the circuit through ftqasm's OpenQASM 3 back end into Qiskit
   (`qiskit.qasm3.loads`).
2. It routes it with `transpile(coupling_map=..., optimization_level=1,
   seed_transpiler=7)`, without basis translation, so the gates stay in ftqasm's
   gate set and SWAPs appear as `swap`.
3. It converts the result back into ftqasm IR.

Reading back needs three pieces of bookkeeping:
- **Records.** Qiskit keeps each measurement's target bit and the order of writes
  to any one bit, but may reorder measurements on independent qubits. The j-th
  measurement into bit b is therefore matched with the original j-th one. Detectors
  and observables are re-attached through that match and appended at the end of
  the circuit, in their original order, so detector k is still detector k.
- **Source positions.** Routing keeps the order of operations on each original
  qubit and only adds SWAPs. Following the SWAPs from Qiskit's initial layout, each
  routed operation is matched with the original one it came from, and gets its
  source position. An inserted SWAP gets the position of the next operation on its
  qubits. Anything that cannot be matched gets 0:0; on the examples, everything
  matches.
- **Qubits.** The routed circuit uses only the physical qubits it touches, named
  `$p` after the physical qubit.

**Check (b) after routing** is not run yet. SWAPs move the data qubits from one
physical qubit to another, while `#pragma data_qubits` names fixed qubits. Check (a)
and the distance need no notion of data qubits, so they run as usual.

**CLI.**
- `ftqasm compile --device D` routes before emitting.
- `ftqasm check --ft --device D` routes, then runs the check.

Both print a note with the SWAP count and depth. Qiskit is an optional dependency:
`pip install -e ".[mapping]"`.

### The fault-tolerance-preserving router (`route_fault_tolerantly`)

Phase 9, step 3. With the owner's choice, it uses **SWAPs only**: the circuit's own
CNOT order, which carries its hook-error design, is never changed.

1. **Placement** (`_layouts`) generates up to 2000 initial layouts.
   - Each layout places the qubits one at a time, in breadth-first order of their
     interactions. Each goes on the free physical qubit with the lowest
     gate-weighted distance to its already-placed partners.
   - Layouts differ in the starting physical qubit and in random tie-breaking
     (seed 7).
   - There are two families: any physical qubit, or only the best-connected ones
     (heavy-hex hubs). The second leaves the qubits between hubs unused, so the
     router can pass through them.
   - A layout's score is Σ over two-qubit gates of (distance − 1): a lower bound on
     the SWAPs it needs.
2. **Routing** (`_Router`) takes the best 20 layouts of each family. It walks the
   circuit in order, and while a two-qubit gate's qubits are not neighbours it
   inserts one SWAP, trying in order:
   1. a step along a shortest path onto an unused qubit;
   2. a detour through unused qubits;
   3. moving a blocking qubit aside onto an unused qubit;
   4. a step onto a used qubit.

   Ties are broken by a lookahead: the total distance of the next 12 two-qubit
   gates.
   - **The rule:** a SWAP is kept only if the whole circuit, routed so far plus
     the SWAP plus the rest relabelled to the new layout, still has no undetectable
     logical error of fewer faults than the original distance. For distances up to
     5 this uses the exhaustive search over at most 4 faults, which is exact and
     takes milliseconds; beyond that, Stim's search.
   - **No circles:** a SWAP that returns to an arrangement already reached for the
     same gate is skipped.
   - **Positions:** each inserted SWAP carries the source position of the gate it
     was inserted for.
3. **Choice:** the routing with the fewest SWAPs, then the lowest depth. If no
   layout routes, `NoRoutingFound` ("no fault-tolerance-preserving routing found
   within limits") is raised, never a circuit that loses distance.

Measurements keep their order, so records and detectors carry over unchanged. The
results against Qiskit's router are in `docs/report.md`.

**CLI.** `--device D` now routes with this router by default; `--router qiskit`
selects the Qiskit baseline. The router needs the circuit's distance, so the
circuit must declare an observable.
