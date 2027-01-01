# ftqasm report

Results from running ftqasm on its examples. Every number here comes from a script
in this repository, named next to it.

## Phase 9, step 2: Qiskit routing as a baseline

**Question.** If a fault-tolerant circuit is routed onto real hardware connectivity
with a standard transpiler, is it still fault-tolerant?

**Method** (`scripts/routing_baseline.py`):
1. Each example is sent through ftqasm's OpenQASM 3 back end into Qiskit 2.6.3, and
   routed with `transpile`: `optimization_level=1`, `seed_transpiler=7`, coupling map
   only, no basis translation.
2. The target is either the smallest square grid that fits, or the full coupling map
   of one of two fake IBM heavy-hex devices from `qiskit-ibm-runtime` 0.53.0:
   - FakeSherbrooke, 127 qubits (Eagle);
   - FakeTorino, 133 qubits (Heron).
3. The routed circuit is read back into ftqasm with its detectors and observables.
   The Phase 8 check then computes the circuit-level distance, and the exhaustive
   search over up to 4 faults cross-checks it.

**Results.** Reproduce with `python scripts/routing_baseline.py`:

Qiskit transpile, optimization_level=1, seed_transpiler=7.

| Example | Device | Qubits used | SWAPs | Depth before → after | Distance before | Distance after | Shortest logical error after routing |
|---|---|---|---|---|---|---|---|
| rep_code_d3 | grid | 5 | 0 | 14 → 14 | 3 | 3 | cx (line 19) + cx (line 18) + cx (line 19) |
| rep_code_d3 | fake_sherbrooke | 5 | 0 | 14 → 14 | 3 | 3 | cx (line 19) + cx (line 18) + cx (line 19) |
| rep_code_d3 | fake_torino | 5 | 0 | 14 → 14 | 3 | 3 | cx (line 19) + cx (line 18) + cx (line 19) |
| rep_code_d5 | grid | 9 | 0 | 26 → 26 | 5 | 5 | cx (line 19) + cx (line 18) + cx (line 19) + cx (line 19) + cx (line 19) |
| rep_code_d5 | fake_sherbrooke | 9 | 0 | 26 → 26 | 5 | 5 | cx (line 19) + cx (line 18) + cx (line 19) + cx (line 19) + cx (line 19) |
| rep_code_d5 | fake_torino | 9 | 0 | 26 → 26 | 5 | 5 | cx (line 19) + cx (line 18) + cx (line 19) + cx (line 19) + cx (line 19) |
| surface_d3 | grid | 18 | 20 | 24 → 38 | 3 | 2 | swap (line 47) + cx (line 51) |
| surface_d3 | fake_sherbrooke | 18 | 80 | 24 → 53 | 3 | 2 | swap (line 51) + swap (line 54) |
| surface_d3 | fake_torino | 17 | 76 | 24 → 56 | 3 | 2 | swap (line 53) + cx (line 51) |
| bad_hook_order | grid | 17 | 18 | 24 → 43 | 2 | 2 | cx (line 55) + swap (line 56) |
| bad_hook_order | fake_sherbrooke | 17 | 64 | 24 → 49 | 2 | 2 | swap (line 55) + swap (line 56) |
| bad_hook_order | fake_torino | 18 | 67 | 24 → 52 | 2 | 2 | swap (line 55) + cx (line 53) |

"Shortest logical error" lists the faults of the shortest undetectable logical
error that Stim's search finds after routing, each with its source line. For faults
inside the surface code's `extract` gate, that is the line in the gate body. An
inserted SWAP is given the line of the next operation on its qubits.

**What this shows.**
- **The repetition codes** are a line of nearest-neighbour CNOTs, so they embed in
  every device with no SWAPs and keep their distance.
- **The distance-3 surface code** needs 20 SWAPs on the grid and 76–80 on heavy-hex,
  where no qubit has the four neighbours an ancilla needs. On every device its
  distance drops from 3 to 2, and the shortest logical error always includes a
  fault on an inserted SWAP. A SWAP moves two qubits' states at once, so one fault
  on it can damage both. When those two qubits sit along a logical operator, that
  is the same mechanism as a badly ordered hook error.
- **`bad_hook_order`** already had distance 2, and routing keeps it at 2.

So, on these examples, routing does break fault tolerance. Under the plan, this
answered the step-2 check-in, and the owner chose a SWAP-only router for step 3.

## Phase 9, step 4: a router that keeps the distance

**Method** (`scripts/routing_comparison.py`). The ftqasm router
(`ftqasm.mapping.route_fault_tolerantly`) inserts SWAPs only; it never changes the
circuit's own CNOT order.
- **Placement:** 2000 initial layouts are scored by the fewest SWAPs they could
  need. Half may use any physical qubit; the other half only the best-connected
  ones (the degree-3 hubs of heavy-hex), which leaves the qubits between them free.
  The best 20 of each half are routed.
- **Routing:** operations are taken in circuit order. When a two-qubit gate's
  qubits are not neighbours, the router tries SWAPs in a fixed preference order:
  1. a step along a shortest path onto an unused qubit;
  2. a detour through unused qubits;
  3. moving a blocking qubit aside onto an unused qubit;
  4. a step onto a used qubit.

  A SWAP is kept only if the circuit, with it and with the rest still to route, has
  no undetectable logical error of fewer faults than the original distance. That
  check is exhaustive over the circuit's error model. A SWAP that returns to an
  arrangement already seen for the same gate is skipped.
- **Choice:** of the routings that succeed, the one with the fewest SWAPs, then the
  lowest depth, wins. If none succeeds, the router reports "no
  fault-tolerance-preserving routing found within limits".

Depth is `ftqasm.mapping.circuit_depth` for both routers: operations as early as
possible, one time step each. The distance is the Phase 8 check's, cross-checked by
the exhaustive search where the circuit has at most 30 qubits. The script also
asserts that every two-qubit gate of every routed circuit lies on a device edge.

**Results.** Reproduce with `python scripts/routing_comparison.py`, which takes
about 4 minutes:

Seed 7; ftqasm router: 2000 layouts scored, best 20 of each family routed.
| Example | Device | Distance before | Depth before | Qiskit SWAPs | Qiskit depth | Qiskit distance | ftqasm SWAPs | ftqasm depth | ftqasm distance |
|---|---|---|---|---|---|---|---|---|---|
| rep_code_d3 | grid | 3 | 14 | 0 | 14 | 3 | 0 | 14 | 3 |
| rep_code_d3 | fake_sherbrooke | 3 | 14 | 0 | 14 | 3 | 0 | 14 | 3 |
| rep_code_d3 | fake_torino | 3 | 14 | 0 | 14 | 3 | 0 | 14 | 3 |
| rep_code_d5 | grid | 5 | 26 | 0 | 26 | 5 | 0 | 26 | 5 |
| rep_code_d5 | fake_sherbrooke | 5 | 26 | 0 | 26 | 5 | 0 | 26 | 5 |
| rep_code_d5 | fake_torino | 5 | 26 | 0 | 26 | 5 | 0 | 26 | 5 |
| surface_d3 | grid | 3 | 24 | 20 | 38 | 2 | 0 | 24 | 3 |
| surface_d3 | fake_sherbrooke | 3 | 24 | 80 | 53 | 2 | 291 | 79 | 3 |
| surface_d3 | fake_torino | 3 | 24 | 76 | 56 | 2 | 302 | 123 | 3 |
| bad_hook_order | grid | 2 | 24 | 18 | 43 | 2 | 0 | 24 | 2 |
| bad_hook_order | fake_sherbrooke | 2 | 24 | 64 | 49 | 2 | 107 | 65 | 2 |
| bad_hook_order | fake_torino | 2 | 24 | 67 | 52 | 2 | 110 | 57 | 2 |

**What this shows.**
- **On the grid,** the layout search finds a placement of `surface_d3` that needs
  no SWAPs at all: the rotated surface code's interaction graph fits in a 5 × 5
  grid. Qiskit's router used 20 SWAPs and lost one unit of distance.
- **On heavy-hex,** the ftqasm router keeps distance 3, which Qiskit's does not.
  The cost is 3.6–4× as many SWAPs (291 against 80, and 302 against 76) and a
  deeper circuit (79–123 time steps against 53–56).
  - It succeeds because it routes through unused qubits. A fault on a SWAP
    between a used and an unused qubit harms only one real qubit, like an ordinary
    single-qubit error.
  - With qubits packed tightly, no such SWAP was available at some step, and every
    SWAP between two used qubits lowered the distance. That is why the hub-only
    layout family exists.
- **`bad_hook_order`** starts at distance 2. Both routers keep it at 2; the ftqasm
  router uses more SWAPs, because it still prefers SWAPs with unused qubits.
- **The repetition codes** need no SWAPs with either router.

**Limitations.**
- **Greedy routing.** The router is greedy, in circuit order, with a fixed
  preference order, so it is not optimal. Routing more layouts per family (the
  `routed_layouts` argument of `route_fault_tolerantly`) tends to lower the SWAP
  count, at the cost of time; the table uses the default of 20.
- **Fault model.** A SWAP is modelled as one two-qubit gate with one fault location.
  On IBM hardware it is three CNOTs (or CZ-based gates), which have more fault
  locations. A routing that keeps the distance under one-gate SWAPs has not been
  checked with decomposed SWAPs.
- **Check (b).** It does not run on routed circuits, because data qubits move.
