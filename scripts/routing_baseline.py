"""Phase 9 baseline: does Qiskit's router keep the circuit-level distance?

Each example is routed with Qiskit's `transpile` (optimization_level=1, a fixed
seed; see ftqasm.mapping) onto the smallest square grid that fits it and onto two
fake IBM heavy-hex devices. The result is read back into ftqasm, and the Phase 8
check computes its circuit-level distance, cross-checked as usual. Prints a
Markdown table; docs/report.md quotes it.

Run from the repository root:  python scripts/routing_baseline.py
"""

from pathlib import Path

from ftqasm.detectors import ensure_detectors
from ftqasm.ft_check import circuit_distance, fault_circuit, logical_error_faults
from ftqasm.lower import lower
from ftqasm.mapping import SEED, coupling_edges, route_with_qiskit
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


def shortest(circuit) -> str:  # noqa: ANN001
    """What the shortest undetectable logical error is made of, e.g. 'swap + cx'."""
    parts = []
    for fault in logical_error_faults(fault_circuit(circuit)):
        op = circuit.ops[fault.op_index]
        name = getattr(op, "name", type(op).__name__.lower())
        line = op.origin.gates[-1].line if op.origin.gates else op.origin.line
        parts.append(f"{name} (line {line})")
    return " + ".join(parts)


def main() -> None:
    print(f"Qiskit transpile, optimization_level=1, seed_transpiler={SEED}.\n")
    print(
        "| Example | Device | Qubits used | SWAPs | Depth before → after "
        "| Distance before | Distance after | Shortest logical error after routing |"
    )
    print("|---|---|---|---|---|---|---|---|")
    for name in EXAMPLES:
        circuit = load(name)
        before = distance(circuit)
        for device in DEVICES:
            routed = route_with_qiskit(
                circuit, coupling_edges(device, len(circuit.qubits))
            )
            after = distance(routed.circuit)
            print(
                f"| {name} | {device} | {len(routed.physical)} | {routed.swaps} "
                f"| {routed.depth_before} → {routed.depth} | {before} | {after} "
                f"| {shortest(routed.circuit)} |"
            )


if __name__ == "__main__":
    main()
