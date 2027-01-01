"""Phase 9, step 4: Qiskit's router vs the ftqasm router.

For each example and device, routes the circuit twice:
- with Qiskit's `transpile` (the baseline from scripts/routing_baseline.py), and
- with `ftqasm.mapping.route_fault_tolerantly`: SWAPs only, keeping a SWAP only if
  the circuit-level distance does not drop, using its default limits (2000
  layouts scored, the best 20 of each layout family routed).
It then reports SWAPs, depth (ftqasm.mapping.circuit_depth for both) and the
circuit-level distance from the Phase 8 check. Prints a Markdown table;
docs/report.md quotes it.

Run from the repository root:  python scripts/routing_comparison.py
"""

from pathlib import Path

from ftqasm.detectors import ensure_detectors
from ftqasm.ft_check import circuit_distance, fault_circuit
from ftqasm.lower import lower
from ftqasm.mapping import (
    MAX_LAYOUTS,
    ROUTED_LAYOUTS,
    SEED,
    NoRoutingFound,
    circuit_depth,
    coupling_edges,
    respects,
    route_fault_tolerantly,
    route_with_qiskit,
)
from ftqasm.parser import parse
from ftqasm.semantic import analyze

EXAMPLES = ["rep_code_d3", "rep_code_d5", "surface_d3", "bad_hook_order"]
DEVICES = ["grid", "fake_sherbrooke", "fake_torino"]


def load(name: str):  # noqa: ANN201
    program = parse(Path(f"examples/{name}.qasm").read_text()).program
    circuit, _ = ensure_detectors(lower(program, analyze(program)))
    return circuit


def distance(circuit) -> int | None:  # noqa: ANN001
    return circuit_distance(circuit, fault_circuit(circuit)).value


def main() -> None:
    print(
        f"Seed {SEED}; ftqasm router: {MAX_LAYOUTS} layouts scored, best "
        f"{ROUTED_LAYOUTS} of each family routed.\n"
    )
    print(
        "| Example | Device | Distance before | Depth before "
        "| Qiskit SWAPs | Qiskit depth | Qiskit distance "
        "| ftqasm SWAPs | ftqasm depth | ftqasm distance |"
    )
    print("|---|---|---|---|---|---|---|---|---|---|")
    for name in EXAMPLES:
        circuit = load(name)
        before = distance(circuit)
        for device in DEVICES:
            edges = coupling_edges(device, len(circuit.qubits))
            baseline = route_with_qiskit(circuit, edges)
            assert respects(baseline, edges)
            cells = [
                name,
                device,
                str(before),
                str(circuit_depth(circuit)),
                str(baseline.swaps),
                str(baseline.depth),
                str(distance(baseline.circuit)),
            ]
            try:
                ours = route_fault_tolerantly(circuit, edges)
            except NoRoutingFound:
                cells += ["none found", "", ""]
            else:
                assert respects(ours, edges)
                cells += [str(ours.swaps), str(ours.depth), str(distance(ours.circuit))]
            print("| " + " | ".join(cells) + " |")


if __name__ == "__main__":
    main()
