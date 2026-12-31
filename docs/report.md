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
answers the step-2 check-in. Steps 3 and 4, a router that keeps the distance and a
comparison table, are next.
