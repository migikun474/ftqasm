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
    return Routed(
        converted, physical, swaps, circuit_depth(converted), circuit_depth(circuit)
    )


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


# --- depth -----------------------------------------------------------------------


def circuit_depth(circuit: ir.Circuit) -> int:
    """The number of time steps if every operation runs as early as it can.

    An operation waits for the previous operation on each of its qubits. A
    conditional gate also waits for the measurement it depends on, and a barrier
    lines up its qubits. Used for both routers, so their depths compare fairly.
    """
    level: dict[int, int] = {}
    measured_at: dict[int, int] = {}
    depth = 0
    for op in circuit.ops:
        qubits = _op_qubits(op)
        if isinstance(op, ir.Barrier):
            top = max((level.get(q, 0) for q in qubits), default=0)
            for q in qubits:
                level[q] = top
            continue
        if not qubits:
            continue
        start = max(level.get(q, 0) for q in qubits)
        if isinstance(op, ir.Gate) and op.condition is not None:
            start = max(start, measured_at[op.condition])
        for q in qubits:
            level[q] = start + 1
        if isinstance(op, ir.Measure):
            measured_at[op.record_index] = start + 1
        depth = max(depth, start + 1)
    return depth


# --- the fault-tolerance-preserving router (Phase 9, step 3) ---------------------

# How many initial layouts the placement search scores in all, and how many of the
# best ones of each family it then routes.
MAX_LAYOUTS = 2000
ROUTED_LAYOUTS = 20
# How many upcoming two-qubit gates a SWAP choice looks at.
LOOKAHEAD = 12


class NoRoutingFound(MappingError):
    pass


def route_fault_tolerantly(
    circuit: ir.Circuit,
    edges: list[Edge],
    max_layouts: int = MAX_LAYOUTS,
    routed_layouts: int = ROUTED_LAYOUTS,
    seed: int = SEED,
) -> Routed:
    """Route with SWAPs only, never lowering the circuit-level distance.

    1. Placement: up to `max_layouts` initial layouts are generated and scored by
       the SWAPs they would need at least (`_layouts`). Half may use any physical
       qubit; the other half only the best-connected ones (on heavy-hex, the
       degree-3 hubs), which leaves the qubits between them free to route through.
    2. The `routed_layouts` best of each half are each routed by `_Router`, which
       inserts SWAPs one at a time and keeps a SWAP only if the circuit, with that
       SWAP and the rest still to route, has no undetectable logical error of
       fewer faults than the original distance.
    3. Of the routings that succeed, the one with the fewest SWAPs, then the
       lowest depth, is returned. If none succeeds, NoRoutingFound is raised.
    """
    from ftqasm.ft_check import circuit_distance, fault_circuit

    target = circuit_distance(circuit, fault_circuit(circuit)).value
    if target is None:
        raise MappingError(
            "routing needs the circuit's distance: declare an observable"
        )
    graph = _Graph(edges, len(circuit.qubits))
    hubs = graph.hubs()
    layouts = [
        *_layouts(circuit, graph, max_layouts // 2, seed, None)[:routed_layouts],
        *_layouts(circuit, graph, max_layouts // 2, seed, hubs)[:routed_layouts],
    ]
    best: Routed | None = None
    for layout in layouts:
        ops = _Router(circuit, graph, layout, target).run()
        if ops is None:
            continue
        routed = _compact(circuit, ops, circuit_depth(circuit))
        if best is None or (routed.swaps, routed.depth) < (best.swaps, best.depth):
            best = routed
    if best is None:
        raise NoRoutingFound(
            "no fault-tolerance-preserving routing found within limits"
        )
    return best


class _Graph:
    """A coupling map with all shortest-path distances."""

    def __init__(self, edges: list[Edge], needed: int) -> None:
        size = 1 + max((q for e in edges for q in e), default=-1)
        if size < needed:
            raise MappingError(f"the device has {size} qubits, but {needed} are needed")
        self.size = size
        self.neighbours: list[list[int]] = [[] for _ in range(size)]
        for a, b in undirected(edges):
            self.neighbours[a].append(b)
            self.neighbours[b].append(a)
        self.dist = [self._bfs(p) for p in range(size)]

    def hubs(self) -> set[int] | None:
        """The physical qubits with the most neighbours, if not all have as many."""
        top = max(len(n) for n in self.neighbours)
        hubs = {p for p in range(self.size) if len(self.neighbours[p]) == top}
        return hubs if len(hubs) < self.size else None

    def _bfs(self, start: int) -> list[int]:
        far = self.size + 1  # "unreachable"
        dist = [far] * self.size
        dist[start] = 0
        frontier = [start]
        while frontier:
            nxt = []
            for p in frontier:
                for q in self.neighbours[p]:
                    if dist[q] == far:
                        dist[q] = dist[p] + 1
                        nxt.append(q)
            frontier = nxt
        return dist


def _interactions(circuit: ir.Circuit) -> dict[tuple[int, int], int]:
    """How many two-qubit gates each pair of qubits shares."""
    counts: dict[tuple[int, int], int] = {}
    for op in circuit.ops:
        if isinstance(op, ir.Gate) and len(op.qubits) == 2:
            a, b = sorted(op.qubits)
            counts[(a, b)] = counts.get((a, b), 0) + 1
    return counts


def _layouts(
    circuit: ir.Circuit,
    graph: _Graph,
    limit: int,
    seed: int,
    allowed: set[int] | None,
) -> list[tuple[int, ...]]:
    """Up to `limit` distinct initial layouts, best first, using only `allowed`
    physical qubits (or any, if None).

    Each layout places the qubits one at a time, in breadth-first order of their
    interactions, each on the free physical qubit closest (weighted by gate count)
    to the qubits it interacts with that are already placed. Layouts differ in the
    physical qubit the first one starts on and in random tie-breaking. A layout's
    score is the fewest SWAPs its gates could need: each gate costs its qubits'
    distance minus 1.
    """
    import random

    n = len(circuit.qubits)
    if allowed is not None and len(allowed) < n:
        return []
    free = sorted(allowed) if allowed is not None else list(range(graph.size))
    counts = _interactions(circuit)
    partners: dict[int, dict[int, int]] = {v: {} for v in range(n)}
    for (a, b), c in counts.items():
        partners[a][b] = c
        partners[b][a] = c
    first = max(range(n), key=lambda v: (sum(partners[v].values()), -v))
    order = [first]
    for v in order:
        order.extend(
            u
            for u in sorted(partners[v], key=lambda u: -partners[v][u])
            if u not in order
        )
    order.extend(v for v in range(n) if v not in order)

    rng = random.Random(seed)
    found: dict[tuple[int, ...], int] = {}
    attempts = 0
    while len(found) < limit and attempts < 5 * limit:
        if attempts < len(free):
            start = free[attempts]
        else:
            start = rng.choice(free)
        attempts += 1
        layout = _place(order, partners, graph, start, rng, n, free)
        if layout is not None and layout not in found:
            found[layout] = sum(
                c * (graph.dist[layout[a]][layout[b]] - 1)
                for (a, b), c in counts.items()
            )
    return sorted(found, key=lambda layout: (found[layout], layout))


def _place(order, partners, graph, start, rng, n, free) -> tuple[int, ...] | None:  # noqa: ANN001
    where: dict[int, int] = {order[0]: start}
    used = {start}
    for v in order[1:]:
        placed = [(where[u], c) for u, c in partners[v].items() if u in where]
        best_cost, choices = None, []
        for p in free:
            if p in used:
                continue
            if placed:
                cost = sum(c * graph.dist[q][p] for q, c in placed)
            else:
                cost = min(graph.dist[q][p] for q in used)
            if best_cost is None or cost < best_cost:
                best_cost, choices = cost, [p]
            elif cost == best_cost:
                choices.append(p)
        if not choices:
            return None
        p = rng.choice(choices)
        where[v] = p
        used.add(p)
    return tuple(where[v] for v in range(n))


class _Router:
    """Insert SWAPs for one initial layout, checking fault tolerance as it goes."""

    def __init__(
        self, circuit: ir.Circuit, graph: _Graph, layout: tuple[int, ...], target: int
    ) -> None:
        self.circuit = circuit
        self.graph = graph
        self.target = target
        self.at = list(layout)  # logical qubit -> physical qubit
        self.holds: dict[int, int] = {p: v for v, p in enumerate(layout)}
        self.out: list[ir.Operation] = []

    def run(self) -> list[ir.Operation] | None:
        ops = self.circuit.ops
        for i, op in enumerate(ops):
            if isinstance(op, ir.Gate) and len(op.qubits) == 2:
                a, b = op.qubits
                # Arrangements already reached while routing this gate. Never
                # coming back to one rules out going round in circles.
                seen = {tuple(self.at)}
                while self.graph.dist[self.at[a]][self.at[b]] > 1:
                    if not self._swap_towards(a, b, op, ops[i:], seen):
                        return None
            self.out.append(_on(op, self.at))
        return self.out

    def _swap_towards(
        self,
        a: int,
        b: int,
        gate: ir.Gate,
        rest: tuple[ir.Operation, ...],
        seen: set[tuple[int, ...]],
    ) -> bool:
        """Add one SWAP towards bringing a and b together.

        Candidates, tried in this order (by lookahead within each kind), until one
        keeps the distance:
        0. move a or b one step along a shortest path, onto an unused qubit;
        1. move a or b one step along the shortest path that goes only through
           unused qubits (a detour);
        2. move a qubit that blocks a shortest path aside, onto an unused qubit;
        3. move a or b one step along a shortest path onto a used qubit.
        Kinds 0-2 only ever SWAP a used qubit with an unused one, so a fault on
        the SWAP harms a single qubit. A SWAP that returns to an arrangement in
        `seen` is skipped. Returns False if no candidate keeps the distance.
        """
        dist = self.graph.dist
        options: list[tuple[int, int, int, int]] = []

        def add(kind: int, p: int, q: int) -> None:
            options.append((kind, self._lookahead(p, q, rest), p, q))

        for mover, other in ((a, b), (b, a)):
            p, target = self.at[mover], self.at[other]
            for q in self.graph.neighbours[p]:
                if dist[q][target] < dist[p][target]:
                    if q not in self.holds:
                        add(0, p, q)
                    else:
                        add(3, p, q)
                        for e in self.graph.neighbours[q]:
                            if e not in self.holds:
                                add(2, q, e)
            hop = self._detour(p, target)
            if hop is not None:
                add(1, p, hop)
        tried: set[tuple[int, int]] = set()
        for _, _, p, q in sorted(options):
            if (p, q) in tried:
                continue
            tried.add((p, q))
            self._apply(p, q)
            if tuple(self.at) in seen:
                self._apply(p, q)
                continue
            swap = ir.Gate("swap", (p, q), origin=gate.origin)
            trial = [*self.out, swap, *(_on(op, self.at) for op in rest)]
            if self._keeps_distance(trial):
                self.out.append(swap)
                seen.add(tuple(self.at))
                return True
            self._apply(p, q)  # undo
        return False

    def _detour(self, start: int, target: int) -> int | None:
        """The first step of the shortest path from `start` to a neighbour of
        `target` that goes only through unused qubits, or None."""
        previous = {start: start}
        frontier = [start]
        while frontier:
            nxt = []
            for p in frontier:
                for q in self.graph.neighbours[p]:
                    if q in previous or q in self.holds:
                        continue
                    previous[q] = p
                    if self.graph.dist[q][target] == 1:
                        while previous[q] != start:
                            q = previous[q]
                        return q
                    nxt.append(q)
            frontier = nxt
        return None

    def _apply(self, p: int, q: int) -> None:
        vp, vq = self.holds.pop(p, None), self.holds.pop(q, None)
        if vp is not None:
            self.at[vp] = q
            self.holds[q] = vp
        if vq is not None:
            self.at[vq] = p
            self.holds[p] = vq

    def _lookahead(self, p: int, q: int, rest: tuple[ir.Operation, ...]) -> int:
        """Total distance of the next LOOKAHEAD two-qubit gates after SWAP(p, q)."""
        self._apply(p, q)
        total, seen = 0, 0
        for op in rest:
            if isinstance(op, ir.Gate) and len(op.qubits) == 2:
                x, y = op.qubits
                total += self.graph.dist[self.at[x]][self.at[y]]
                seen += 1
                if seen == LOOKAHEAD:
                    break
        self._apply(p, q)
        return total

    def _keeps_distance(self, ops: list[ir.Operation]) -> bool:
        from ftqasm.ft_check import (
            BFS_MAX_FAULTS,
            circuit_distance,
            exhaustive_distance,
            fault_circuit,
        )

        trial = replace(
            self.circuit,
            ops=tuple(ops),
            qubits=tuple(f"${p}" for p in range(self.graph.size)),
            data_qubits=None,
        )
        noisy = fault_circuit(trial)
        if self.target - 1 <= BFS_MAX_FAULTS:
            dem = noisy.detector_error_model(decompose_errors=False)
            return exhaustive_distance(dem, max_faults=self.target - 1) is None
        found = circuit_distance(trial, noisy).value
        return found is None or found >= self.target


def respects(routed: Routed, edges: list[Edge]) -> bool:
    """True if every two-qubit gate of `routed` acts along an edge of `edges`."""
    allowed = set(undirected(edges))
    for op in routed.circuit.ops:
        if isinstance(op, ir.Gate) and len(op.qubits) == 2:
            a, b = (routed.physical[q] for q in op.qubits)
            if (min(a, b), max(a, b)) not in allowed:
                return False
    return True


def _on(op: ir.Operation, at: list[int]) -> ir.Operation:
    """`op` with its logical qubits replaced by their current physical qubits."""
    match op:
        case ir.Gate(qubits=qubits) | ir.Barrier(qubits=qubits):
            return replace(op, qubits=tuple(at[q] for q in qubits))
        case ir.Measure(qubit=q) | ir.Reset(qubit=q):
            return replace(op, qubit=at[q])
    return op


def _compact(
    original: ir.Circuit, ops: list[ir.Operation], depth_before: int
) -> Routed:
    """Renumber a routed circuit's physical qubits to just the ones it uses."""
    used = sorted({q for op in ops for q in _op_qubits(op)})
    index = {p: i for i, p in enumerate(used)}
    renumbered = [
        _on(op, [index.get(p, -1) for p in range(max(used, default=0) + 1)])
        for op in ops
    ]
    circuit = replace(
        original,
        ops=tuple(renumbered),
        qubits=tuple(f"${p}" for p in used),
        data_qubits=None,
    )
    swaps = sum(1 for op in ops if isinstance(op, ir.Gate) and op.name == "swap")
    return Routed(circuit, tuple(used), swaps, circuit_depth(circuit), depth_before)
