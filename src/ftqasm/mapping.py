"""Hardware mapping (Phase 9): coupling maps, and routing with Qiskit as a baseline.

A coupling map is a list of undirected edges between physical qubits: two-qubit
gates may only act along an edge. `route_with_qiskit` sends a circuit through the
OpenQASM 3 back end into Qiskit, routes it with Qiskit's `transpile`, and converts
the result back into ftqasm IR, so the Phase 8 checks can run on it.

Qiskit is imported only inside the functions that need it, so the rest of ftqasm
works without it (install the `mapping` extra).
"""

import math
import re
from dataclasses import dataclass, replace
from typing import Any

from ftqasm import ir
from ftqasm.semantic import BUILTIN_GATES

# Qiskit's transpile options for the baseline (plan, Phase 9 step 2).
OPTIMIZATION_LEVEL = 1
SEED = 7

Edge = tuple[int, int]


class MappingError(Exception):
    pass


# --- coupling maps ---------------------------------------------------------------


def grid_edges(n: int) -> list[Edge]:
    """An n x n square grid; qubit r * n + c sits at row r, column c."""
    edges = []
    for r in range(n):
        for c in range(n):
            q = r * n + c
            if c + 1 < n:
                edges.append((q, q + 1))
            if r + 1 < n:
                edges.append((q, q + n))
    return edges


def device_edges(name: str) -> list[Edge]:
    """The coupling map of one of Qiskit's fake IBM devices, e.g. `fake_sherbrooke`."""
    from qiskit_ibm_runtime import fake_provider

    class_name = "Fake" + "".join(
        part.capitalize() for part in name.removeprefix("fake_").split("_")
    )
    backend_class = getattr(fake_provider, class_name, None)
    if backend_class is None or not class_name.isidentifier():
        raise MappingError(
            f"unknown device '{name}'; use grid, grid:<n>, or a fake IBM device "
            "such as fake_sherbrooke or fake_torino"
        )
    return undirected(backend_class().coupling_map.get_edges())


def undirected(edges: list[Edge]) -> list[Edge]:
    """Each edge once, as (low, high), sorted. Gate direction is not a constraint."""
    return sorted({(min(a, b), max(a, b)) for a, b in edges if a != b})


def coupling_edges(spec: str, num_qubits: int) -> list[Edge]:
    """`grid` (the smallest square grid that fits), `grid:<n>`, or a device name."""
    if spec == "grid":
        return grid_edges(max(1, math.isqrt(num_qubits - 1) + 1))
    m = re.fullmatch(r"grid:(\d+)", spec)
    edges = grid_edges(int(m.group(1))) if m else device_edges(spec)
    size = 1 + max((q for e in edges for q in e), default=-1)
    if size < num_qubits:
        raise MappingError(
            f"device '{spec}' has {size} qubits, but the circuit needs {num_qubits}"
        )
    return edges


# --- routing with Qiskit ---------------------------------------------------------


@dataclass(frozen=True)
class Routed:
    circuit: ir.Circuit  # on physical qubits; qubit i is physical qubit physical[i]
    physical: tuple[int, ...]
    swaps: int
    depth: int  # after routing
    depth_before: int


def route_with_qiskit(
    circuit: ir.Circuit, edges: list[Edge], seed: int = SEED
) -> Routed:
    """Route `circuit` onto `edges` with Qiskit's transpile, and read it back."""
    import qiskit.qasm3
    from qiskit import transpile
    from qiskit.transpiler import CouplingMap

    from ftqasm.backends.qasm3_backend import to_qasm3

    coupling = CouplingMap([list(e) for e in edges])
    coupling.make_symmetric()
    loaded = qiskit.qasm3.loads(to_qasm3(circuit))
    routed = transpile(
        loaded,
        coupling_map=coupling,
        optimization_level=OPTIMIZATION_LEVEL,
        seed_transpiler=seed,
    )
    layout = routed.layout.initial_index_layout() if routed.layout else None
    converted, physical = from_qiskit(routed, circuit, layout)
    swaps = sum(1 for i in routed.data if i.operation.name == "swap")
    return Routed(converted, physical, swaps, routed.depth(), loaded.depth())


def from_qiskit(
    qc: Any,  # a qiskit.QuantumCircuit; Qiskit is optional, so not imported here
    original: ir.Circuit,
    layout: list[int] | None = None,
) -> tuple[ir.Circuit, tuple[int, ...]]:
    """Convert a routed Qiskit circuit back into IR, keeping detectors and observables.

    Measurements still write the same bits, and writes to one bit keep their order,
    so the j-th measurement into bit b in `qc` is the j-th one in `original`.
    Detectors and observables are re-attached through that correspondence. Qiskit
    may reorder measurements on independent qubits, so they are put at the end of
    the circuit, in their original order: detector k stays detector k.

    `layout[v]` is the physical qubit that the original qubit v starts on; it is
    used to give each operation its original source position (see `_Positions`).
    """
    used = sorted({qc.find_bit(q).index for inst in qc.data for q in inst.qubits})
    index = {p: i for i, p in enumerate(used)}
    positions = _Positions(original, layout, qc.num_qubits)
    ops: list[ir.Operation] = []
    record_of: dict[tuple[tuple[str, int], int], int] = {}  # (bit, occurrence)
    writes: dict[tuple[str, int], int] = {}
    latest: dict[tuple[str, int], int] = {}

    def bit(clbit: object) -> tuple[str, int]:
        register, i = qc.find_bit(clbit).registers[0]
        return register.name, i

    for inst in qc.data:
        name = inst.operation.name
        physical = [qc.find_bit(q).index for q in inst.qubits]
        qubits = tuple(index[p] for p in physical)
        origin = positions.match(name, physical)
        if name == "measure":
            b = bit(inst.clbits[0])
            record = len(record_of)
            record_of[(b, writes.get(b, 0))] = record
            writes[b] = writes.get(b, 0) + 1
            latest[b] = record
            ops.append(ir.Measure(qubits[0], b, record, origin=origin))
        elif name == "reset":
            ops.append(ir.Reset(qubits[0], origin=origin))
        elif name == "barrier":
            ops.append(ir.Barrier(qubits, origin=origin))
        elif name == "if_else":
            ops.append(_conditional(inst, qubits, latest, bit, origin))
        elif name in BUILTIN_GATES:
            params = tuple(float(p) for p in inst.operation.params)
            ops.append(ir.Gate(name, qubits, params, origin=origin))
        else:
            raise MappingError(f"cannot read back operation '{name}' from Qiskit")
    ops = positions.fill_swaps(ops)
    ops = _reattach(original, ops, record_of)
    circuit = replace(
        original,
        ops=tuple(ops),
        qubits=tuple(f"${p}" for p in used),
        num_measurements=len(record_of),
        data_qubits=None,  # routing moves data qubits around; see docs/design.md
    )
    return circuit, tuple(used)


def _conditional(inst, qubits, latest, bit, origin) -> ir.Gate:  # noqa: ANN001
    true_body, *false_body = inst.operation.blocks
    target, value = inst.operation.condition
    body = [i for i in true_body.data]
    if false_body or len(body) != 1 or value not in (1, True):
        raise MappingError("cannot read back an if statement that is not 'if (c) gate'")
    gate = body[0]
    inner = tuple(qubits[true_body.find_bit(q).index] for q in gate.qubits)
    params = tuple(float(p) for p in gate.operation.params)
    return ir.Gate(
        gate.operation.name, inner, params, latest[bit(target)], origin=origin
    )


def _reattach(
    original: ir.Circuit,
    ops: list[ir.Operation],
    record_of: dict[tuple[tuple[str, int], int], int],
) -> list[ir.Operation]:
    """Append the original detectors and observables, with new record indices."""
    occurrence: dict[tuple[str, int], int] = {}
    new_record: dict[int, int] = {}
    for op in original.ops:
        if isinstance(op, ir.Measure):
            j = occurrence.get(op.bit, 0)
            occurrence[op.bit] = j + 1
            new_record[op.record_index] = record_of[(op.bit, j)]
    annotations = [
        replace(op, records=tuple(new_record[r] for r in op.records))
        for op in original.ops
        if isinstance(op, (ir.Detector, ir.Observable))
    ]
    return [*ops, *annotations]


class _Positions:
    """Gives each routed operation the source position of the operation it came from.

    Routing does not change the order of the operations on any one original qubit,
    it only adds SWAPs that move qubits between physical positions. So, following
    the SWAPs from the initial layout, the next routed operation on an original
    qubit is the next original operation on it. An inserted SWAP gets the position
    of the next operation that uses one of its qubits. Anything that cannot be
    matched (for example, a gate the optimizer removed) gets position 0:0.
    """

    def __init__(
        self, original: ir.Circuit, layout: list[int] | None, num_physical: int
    ) -> None:
        self.original = original
        self.where: dict[int, int] = {}  # physical qubit -> original qubit on it
        if layout is not None:
            for virtual, physical in enumerate(layout[: len(original.qubits)]):
                self.where[physical] = virtual
        self.queues: dict[int, list[int]] = {}
        for k, op in enumerate(original.ops):
            for q in _op_qubits(op):
                self.queues.setdefault(q, []).append(k)

    def match(self, name: str, physical: list[int]) -> ir.Origin | None:
        if name == "swap":
            a, b = physical
            wa, wb = self.where.get(a), self.where.get(b)
            self._move(a, wb)
            self._move(b, wa)
            return None
        virtual = [self.where.get(p) for p in physical]
        if None in virtual:
            return ir.Origin(0, 0)
        heads = {self.queues.get(v, [None])[0] for v in virtual}
        if len(heads) != 1 or None in heads:
            return ir.Origin(0, 0)
        (k,) = heads
        if _qiskit_name(self.original.ops[k]) != name:
            return ir.Origin(0, 0)
        for v in virtual:
            self.queues[v].pop(0)
        return self.original.ops[k].origin

    def _move(self, physical: int, virtual: int | None) -> None:
        if virtual is None:
            self.where.pop(physical, None)
        else:
            self.where[physical] = virtual

    def fill_swaps(self, ops: list) -> list[ir.Operation]:  # noqa: ANN001
        """Give each SWAP (origin None) the origin of the next op on its qubits."""
        result = list(ops)
        for i, op in enumerate(result):
            if op.origin is not None:
                continue
            later = (
                o.origin
                for o in result[i + 1 :]
                if o.origin is not None and set(_op_qubits(o)) & set(op.qubits)
            )
            result[i] = replace(op, origin=next(later, ir.Origin(0, 0)))
        return result


def _op_qubits(op: ir.Operation) -> tuple[int, ...]:
    match op:
        case ir.Gate(qubits=qubits) | ir.Barrier(qubits=qubits):
            return qubits
        case ir.Measure(qubit=q) | ir.Reset(qubit=q):
            return (q,)
    return ()


def _qiskit_name(op: ir.Operation) -> str:
    match op:
        case ir.Gate(name=name, condition=None):
            return name
        case ir.Gate():
            return "if_else"
        case ir.Measure():
            return "measure"
        case ir.Reset():
            return "reset"
        case ir.Barrier():
            return "barrier"
    return ""
