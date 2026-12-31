"""Fault-tolerance check pass: find dangerous single faults and the circuit distance.

Definitions (also in docs/design.md):

- A *fault location* is the point right after a gate, a reset or a measurement.
- A *single fault* is one Pauli (X, Y or Z) on the qubit after a 1-qubit operation
  (including a reset or a measurement), any of the 15 non-identity 2-qubit Paulis
  after a 2-qubit gate, or a flipped measurement result.
- A fault is *dangerous* if it (a) flips a logical observable and no detector, or
  (b) leaves an error on the data qubits that the code cannot correct: its
  effective weight is above t = floor((d - 1) / 2) and the fault is part of an
  undetectable logical error of fewer than d faults (see `hook_faults`). Check (b)
  needs `#pragma data_qubits` and `#pragma code_distance` and is skipped, with a
  note, when either is missing.

The *circuit-level distance* is the smallest number of single faults that together
flip an observable and no detector. It comes from Stim's
`search_for_undetectable_logical_errors`, cross-checked for circuits of at most
`BFS_MAX_QUBITS` qubits by an exhaustive search over up to `BFS_MAX_FAULTS` faults.
"""

from dataclasses import dataclass
from itertools import combinations, product

import numpy as np
import stim

from ftqasm import ir
from ftqasm.backends.stim_backend import stim_gate

# Any small probability works: only which errors exist matters, not how likely.
FAULT_PROBABILITY = 0.001
BFS_MAX_QUBITS = 30
BFS_MAX_FAULTS = 4
# Limits for Stim's search, chosen so it does not truncate the search space for
# the circuits ftqasm targets (see docs/design.md).
SEARCH_MAX_DETECTION_EVENTS = 8
SEARCH_MAX_EDGE_DEGREE = 8
# The most data errors `effective_weights` will try before giving up on a fault.
MAX_ENUMERATED_ERRORS = 2_000_000

PAULIS = ("X", "Y", "Z")


class FtCheckError(Exception):
    """The check cannot run, or its two distance computations disagree."""


@dataclass(frozen=True)
class Fault:
    """One single fault: Paulis right after an operation, or a flipped result."""

    op_index: int
    paulis: tuple[tuple[int, str], ...] = ()  # (qubit, "X" | "Y" | "Z")
    flips_result: bool = False

    def label(self, op: ir.Operation) -> str:
        """e.g. 'Y⊗X' for a 2-qubit gate, in the order of the gate's qubits."""
        if self.flips_result:
            return "flipped result"
        if isinstance(op, ir.Gate) and len(op.qubits) == 2:
            on = dict(self.paulis)
            return "⊗".join(on.get(q, "I") for q in op.qubits)
        ((_, pauli),) = self.paulis
        return pauli


@dataclass(frozen=True)
class FtWarning:
    origin: ir.Origin
    message: str


@dataclass(frozen=True)
class Distance:
    value: int | None  # None if no undetectable logical error was found
    exhaustive: int | None  # the cross-check's answer; None if not run or > 4
    cross_checked: bool


@dataclass(frozen=True)
class FtReport:
    warnings: tuple[FtWarning, ...]
    distance: Distance | None  # None when the circuit has no observables
    notes: tuple[str, ...]


# --- the circuit with one noise channel per fault location -----------------------


def fault_circuit(circuit: ir.Circuit, p: float = FAULT_PROBABILITY) -> stim.Circuit:
    """The circuit with noise right after every operation, tagged with its index.

    Each noise instruction carries the tag `op<k>`, so an error Stim reports can be
    traced back to IR operation k, and from there to its source line.
    """
    return stim.Circuit("\n".join(_fault_lines(circuit, p)))


def _fault_lines(circuit: ir.Circuit, p: float) -> list[str]:
    lines: list[str] = []
    measurements = 0

    def rec(record: int) -> str:
        return f"rec[{record - measurements}]"

    for k, op in enumerate(circuit.ops):
        tag = f"[op{k}]"
        match op:
            case ir.Gate(qubits=qubits, condition=condition):
                name = _stim_name(op)
                targets = " ".join(str(q) for q in qubits)
                if condition is None:
                    lines.append(f"{name} {targets}")
                else:
                    lines.append(f"C{name} {rec(condition)} {targets}")
                channel = "DEPOLARIZE1" if len(qubits) == 1 else "DEPOLARIZE2"
                lines.append(f"{channel}{tag}({p}) {targets}")
            case ir.Measure(qubit=q):
                lines.append(f"M{tag}({p}) {q}")  # the flipped-result fault
                lines.append(f"DEPOLARIZE1{tag}({p}) {q}")
                measurements += 1
            case ir.Reset(qubit=q):
                lines.append(f"R {q}")
                lines.append(f"DEPOLARIZE1{tag}({p}) {q}")
            case ir.Detector(records=records):
                lines.append("DETECTOR " + " ".join(rec(r) for r in records))
            case ir.Observable(index=index, records=records):
                targets = " ".join(rec(r) for r in records)
                lines.append(f"OBSERVABLE_INCLUDE({index}) {targets}")
    return lines


def _stim_name(gate: ir.Gate) -> str:
    try:
        name = stim_gate(gate)
    except ValueError as err:
        raise FtCheckError(f"line {gate.origin.line}: {err}") from None
    if gate.condition is not None and name not in PAULIS:
        raise FtCheckError(
            f"line {gate.origin.line}: conditional gate '{gate.name}' is not a Pauli"
        )
    return name


# --- check (a): a single fault flips an observable and no detector ---------------


def undetected_logical_faults(
    circuit: ir.Circuit, noisy: stim.Circuit
) -> list[tuple[Fault, tuple[int, ...]]]:
    """Every single fault that flips observables and no detector, with the
    observables it flips."""
    dem = noisy.detector_error_model(decompose_errors=False)
    silent = stim.DetectorErrorModel()
    for instruction in dem.flattened():
        if instruction.type != "error":
            continue
        targets = instruction.targets_copy()
        if targets and all(t.is_logical_observable_id() for t in targets):
            silent.append(instruction)
    if not silent.num_errors:
        return []
    found = []
    for explained in noisy.explain_detector_error_model_errors(
        dem_filter=silent, reduce_to_one_representative_error=False
    ):
        observables = tuple(sorted(t.dem_target.val for t in explained.dem_error_terms))
        for location in explained.circuit_error_locations:
            found.append((_fault_at(location), observables))
    return found


def _fault_at(location: stim.CircuitErrorLocation) -> Fault:
    op_index = int(location.noise_tag.removeprefix("op"))
    if location.flipped_measurement is not None:
        return Fault(op_index, flips_result=True)
    paulis = tuple(
        (g.gate_target.value, g.gate_target.pauli_type)
        for g in location.flipped_pauli_product
    )
    return Fault(op_index, paulis)


# --- circuit-level distance ------------------------------------------------------


def circuit_distance(circuit: ir.Circuit, noisy: stim.Circuit) -> Distance:
    """Stim's search, cross-checked by an exhaustive search for small circuits."""
    try:
        errors = noisy.search_for_undetectable_logical_errors(
            dont_explore_detection_event_sets_with_size_above=SEARCH_MAX_DETECTION_EVENTS,
            dont_explore_edges_with_degree_above=SEARCH_MAX_EDGE_DEGREE,
            dont_explore_edges_increasing_symptom_degree=False,
            canonicalize_circuit_errors=True,
        )
        found: int | None = len(errors)
    except ValueError:
        found = None  # Stim found no undetectable logical error within its limits
    if len(circuit.qubits) > BFS_MAX_QUBITS:
        return Distance(found, None, cross_checked=False)
    exhaustive = exhaustive_distance(noisy.detector_error_model(decompose_errors=False))
    agree = (
        exhaustive == found
        if exhaustive is not None
        else (found is None or found > BFS_MAX_FAULTS)
    )
    if not agree:
        raise FtCheckError(
            f"distance cross-check failed: Stim's search found {found}, the "
            f"exhaustive search over up to {BFS_MAX_FAULTS} faults found "
            f"{exhaustive if exhaustive is not None else 'none'}"
        )
    return Distance(found, exhaustive, cross_checked=True)


def logical_error_faults(noisy: stim.Circuit) -> list[Fault]:
    """The faults of the shortest undetectable logical error Stim's search finds.

    One representative fault per error mechanism. Empty if none is found.
    """
    try:
        errors = noisy.search_for_undetectable_logical_errors(
            dont_explore_detection_event_sets_with_size_above=SEARCH_MAX_DETECTION_EVENTS,
            dont_explore_edges_with_degree_above=SEARCH_MAX_EDGE_DEGREE,
            dont_explore_edges_increasing_symptom_degree=False,
            canonicalize_circuit_errors=True,
        )
    except ValueError:
        return []
    return [_fault_at(e.circuit_error_locations[0]) for e in errors]


def exhaustive_distance(
    dem: stim.DetectorErrorModel, max_faults: int = BFS_MAX_FAULTS
) -> int | None:
    """The fewest error mechanisms that flip an observable and no detector.

    Breadth-first in the number of faults (1, 2, 3, 4). Each mechanism is a pair of
    bitmasks (detectors, observables); a set of mechanisms is a logical error when
    their detector masks XOR to 0 and their observable masks do not. Sizes 2 to 4
    are found by matching on detector masks (meet in the middle), so the cost is
    about N^2 for N mechanisms. Returns None if there is none of up to
    `max_faults` (at most 4).
    """
    mechanisms = symptoms(dem)
    if any(d == 0 and o != 0 for d, o in mechanisms):
        return 1
    singles: dict[int, set[int]] = {}
    for d, o in mechanisms:
        singles.setdefault(d, set()).add(o)
    if max_faults >= 2 and any(len(obs) > 1 for obs in singles.values()):
        return 2
    if max_faults < 3:
        return None
    pairs: dict[int, set[int]] = {}
    for (d1, o1), (d2, o2) in combinations(mechanisms, 2):
        d, o = d1 ^ d2, o1 ^ o2
        if any(o3 != o for o3 in singles.get(d, ())):
            return 3
        pairs.setdefault(d, set()).add(o)
    if max_faults >= 4 and any(len(obs) > 1 for obs in pairs.values()):
        return 4
    return None


def symptoms(dem: stim.DetectorErrorModel) -> list[tuple[int, int]]:
    """Each error mechanism as (detector bitmask, observable bitmask)."""
    result = []
    for instruction in dem.flattened():
        if instruction.type != "error":
            continue
        d = o = 0
        for t in instruction.targets_copy():
            if t.is_relative_detector_id():
                d ^= 1 << t.val
            elif t.is_logical_observable_id():
                o ^= 1 << t.val
        result.append((d, o))
    return result


# --- check (b): propagate each single fault to the end of its round --------------


def single_faults(circuit: ir.Circuit) -> list[Fault]:
    """Every single fault at every fault location, in circuit order."""
    faults = []
    for k, op in enumerate(circuit.ops):
        match op:
            case ir.Gate(qubits=(q,)) | ir.Reset(qubit=q):
                faults.extend(Fault(k, ((q, p),)) for p in PAULIS)
            case ir.Gate(qubits=(a, b)):
                for pa, pb in product(("I", *PAULIS), repeat=2):
                    paulis = tuple((q, p) for q, p in ((a, pa), (b, pb)) if p != "I")
                    if paulis:
                        faults.append(Fault(k, paulis))
            case ir.Measure(qubit=q):
                faults.append(Fault(k, flips_result=True))
                faults.extend(Fault(k, ((q, p),)) for p in PAULIS)
    return faults


def checkpoint(circuit: ir.Circuit, k: int) -> int:
    """Where the data error left by a fault after op k is read: the end of its round.

    A round ends with a block of measurements, so the error is read just before
    the first measurement after op k, i.e. after the op returned here. Data qubits
    are not touched by the ancilla measurements in that block, and in the last
    round the block also measures the data, so reading just before it captures
    exactly the error that gets measured. If no measurement follows, the round
    runs to the end of the circuit.
    """
    ops = circuit.ops
    j = next(
        (i for i in range(k + 1, len(ops)) if isinstance(ops[i], ir.Measure)), None
    )
    return len(ops) - 1 if j is None else j - 1


@dataclass(frozen=True)
class Propagation:
    """What each single fault does, from simulating it on its own."""

    faults: tuple[Fault, ...]
    # The error each fault leaves on the data qubits at the end of its round:
    # (faults, data qubits) bool arrays of its X and Z parts.
    data_x: np.ndarray
    data_z: np.ndarray
    detectors: np.ndarray  # (faults, detectors) bool: detectors the fault flips
    observables: np.ndarray  # (faults, observables) bool

    @property
    def data_weight(self) -> np.ndarray:
        return (self.data_x | self.data_z).sum(axis=1)


def propagate(circuit: ir.Circuit, data_qubits: tuple[int, ...]) -> Propagation:
    """Simulate every single fault on its own, and read its data error."""
    faults = single_faults(circuit)
    reads = {i: checkpoint(circuit, f.op_index) for i, f in enumerate(faults)}
    x, z, detectors, observables = simulate(circuit, faults, data_qubits, reads)
    return Propagation(tuple(faults), x, z, detectors, observables)


def simulate(
    circuit: ir.Circuit,
    faults: list[Fault],
    data_qubits: tuple[int, ...],
    reads: dict[int, int],
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Run each fault in its own Pauli-frame instance of Stim's FlipSimulator.

    The simulator tracks, per instance, how the state differs from the noiseless
    run. With stabilizer randomization off, an instance carries only the one fault
    injected into it. Instance i's frame on the data qubits is read right after
    op `reads[i]`. Returns the X and Z parts of those frames, as (faults, data)
    arrays, and the detectors and observables each fault flips.
    """
    n = len(faults)
    sim = stim.FlipSimulator(
        batch_size=n,
        disable_stabilizer_randomization=True,
        num_qubits=len(circuit.qubits),
    )
    by_op: dict[int, list[int]] = {}
    read_at: dict[int, list[int]] = {}
    for i, fault in enumerate(faults):
        by_op.setdefault(fault.op_index, []).append(i)
        read_at.setdefault(reads[i], []).append(i)
    data = list(data_qubits)
    x = np.zeros((n, len(data)), dtype=bool)
    z = np.zeros((n, len(data)), dtype=bool)
    # With p = 0 the noise lines do nothing; they only keep the op/line pairing.
    lines = _fault_lines(circuit, p=0)
    cursor = 0
    for k, op in enumerate(circuit.ops):
        count = _line_count(op)
        here = by_op.get(k, [])
        flips = [i for i in here if faults[i].flips_result]
        if isinstance(op, ir.Measure):
            for i in flips:  # X before and after a measurement flips only its result
                sim.set_pauli_flip("X", qubit_index=op.qubit, instance_index=i)
        sim.do(stim.Circuit("\n".join(lines[cursor : cursor + count])))
        cursor += count
        if isinstance(op, ir.Measure):
            for i in flips:
                sim.set_pauli_flip("I", qubit_index=op.qubit, instance_index=i)
        for i in here:
            for qubit, pauli in faults[i].paulis:
                sim.set_pauli_flip(pauli, qubit_index=qubit, instance_index=i)
        if k in read_at and data:
            xs, zs, *_ = sim.to_numpy(output_xs=True, output_zs=True)
            for i in read_at[k]:
                x[i] = xs[data, i]
                z[i] = zs[data, i]
    detectors = sim.get_detector_flips(bit_packed=False).T
    observables = sim.get_observable_flips(bit_packed=False).T
    return x, z, detectors, observables


def _line_count(op: ir.Operation) -> int:
    """How many lines `_fault_lines` emits for `op`."""
    match op:
        case ir.Gate() | ir.Measure() | ir.Reset():
            return 2
        case ir.Detector() | ir.Observable():
            return 1
    return 0


# --- check (b): heavy data errors the code cannot correct ------------------------


def hook_faults(circuit: ir.Circuit, noisy: stim.Circuit) -> list[tuple[Fault, int]]:
    """Check (b). Each reported fault comes with its effective data weight.

    A fault is reported when both hold:
    1. The data error it leaves at the end of its round has *effective weight*
       above t = floor((d - 1) / 2). The effective weight is the weight of the
       lightest data error with the same effect on every later detector and
       observable, so a part of the error that is a stabilizer, and so does
       nothing, does not count.
    2. The fault is part of an undetectable logical error of fewer than d faults in
       the circuit's error model, so the code really cannot correct what it leaves.

    Condition 1 alone would also flag "perpendicular" hook errors, which every
    surface-code schedule has and which are harmless; condition 2 tells them apart
    from hooks that line up with a logical operator.
    """
    assert circuit.data_qubits is not None and circuit.code_distance is not None
    t = (circuit.code_distance - 1) // 2
    prop = propagate(circuit, circuit.data_qubits)
    heavy = [i for i, w in enumerate(prop.data_weight) if w > t]
    if not heavy:
        return []
    dem = noisy.detector_error_model(decompose_errors=False)
    short = short_logical_symptoms(dem, below=circuit.code_distance)
    # Faults that flip no detector are check (a)'s; do not report them twice.
    candidates = [
        i for i in heavy if _symptom(prop, i) in short and prop.detectors[i].any()
    ]
    weights = effective_weights(circuit, prop, candidates)
    return [(prop.faults[i], weights[i]) for i in candidates if weights[i] > t]


def _mask(row: np.ndarray) -> int:
    mask = 0
    for j in np.nonzero(row)[0]:
        mask |= 1 << int(j)
    return mask


def _symptom(prop: Propagation, i: int) -> tuple[int, int]:
    return _mask(prop.detectors[i]), _mask(prop.observables[i])


def short_logical_symptoms(
    dem: stim.DetectorErrorModel, below: int
) -> set[tuple[int, int]]:
    """Symptoms of the mechanisms that are part of a logical error of < `below` faults.

    Searches sets of up to min(below - 1, 4) distinct mechanisms, the same way as
    `exhaustive_distance`.
    """
    mechanisms = sorted(set(symptoms(dem)))
    size = min(below - 1, BFS_MAX_FAULTS)
    part: set[tuple[int, int]] = set()
    if size >= 1:
        part |= {(d, o) for d, o in mechanisms if d == 0 and o}
    by_detectors: dict[int, set[int]] = {}
    for d, o in mechanisms:
        by_detectors.setdefault(d, set()).add(o)
    if size >= 2:
        for d, observables in by_detectors.items():
            if len(observables) > 1:
                part |= {(d, o) for o in observables}
    if size >= 3:
        pairs: dict[int, list[tuple[int, tuple[int, int], tuple[int, int]]]] = {}
        for a, b in combinations(mechanisms, 2):
            d, o = a[0] ^ b[0], a[1] ^ b[1]
            for c_obs in by_detectors.get(d, ()):
                c = (d, c_obs)
                if c_obs != o and c not in (a, b):
                    part |= {a, b, c}
            if size >= 4:
                pairs.setdefault(d, []).append((o, a, b))
        for group in pairs.values():
            for (o1, a, b), (o2, c, e) in combinations(group, 2):
                if o1 != o2 and not {a, b} & {c, e}:
                    part |= {a, b, c, e}
    return part


def effective_weights(
    circuit: ir.Circuit, prop: Propagation, which: list[int]
) -> dict[int, int]:
    """The effective weight of the data error each fault in `which` leaves.

    The effect of a data error, injected at a fault's checkpoint, on later
    detectors and observables is linear over GF(2), so it is the XOR of the
    effects of its single-qubit X and Z parts. Those 2 x (data qubits) effects are
    simulated once per checkpoint; data errors are then enumerated by increasing
    weight until each fault's effect has been matched.
    """
    data = circuit.data_qubits
    assert data is not None
    points = {i: checkpoint(circuit, prop.faults[i].op_index) for i in which}
    jobs = [
        Fault(r, ((q, p),))
        for r in sorted(set(points.values()))
        for q in data
        for p in "XZ"
    ]
    reads = {k: f.op_index for k, f in enumerate(jobs)}
    _, _, detectors, observables = simulate(circuit, jobs, data, reads)
    single = {
        (f.op_index, f.paulis[0]): (_mask(detectors[k]), _mask(observables[k]))
        for k, f in enumerate(jobs)
    }

    def effect(r: int, error: tuple[tuple[int, str], ...]) -> tuple[int, int]:
        d = o = 0
        for qubit, pauli in error:
            for part in ("X", "Z") if pauli == "Y" else (pauli,):
                dd, oo = single[(r, (qubit, part))]
                d, o = d ^ dd, o ^ oo
        return d, o

    result: dict[int, int] = {}
    for r in sorted(set(points.values())):
        mine = [i for i in which if points[i] == r]
        wanted = {i: effect(r, _data_error(prop, i, data)) for i in mine}
        lightest: dict[tuple[int, int], int] = {}
        tried = 0
        for weight in range(max(int(prop.data_weight[i]) for i in mine) + 1):
            if set(wanted.values()) <= lightest.keys():
                break
            count = len(list(combinations(data, weight))) * 3**weight
            if tried + count > MAX_ENUMERATED_ERRORS:
                break  # too many to try: fall back to the plain weight below
            tried += count
            for qubits in combinations(data, weight):
                for paulis in product(PAULIS, repeat=weight):
                    error = tuple(zip(qubits, paulis, strict=True))
                    lightest.setdefault(effect(r, error), weight)
        for i in mine:
            result[i] = lightest.get(wanted[i], int(prop.data_weight[i]))
    return result


def _data_error(
    prop: Propagation, i: int, data: tuple[int, ...]
) -> tuple[tuple[int, str], ...]:
    error = []
    for k, qubit in enumerate(data):
        x, z = prop.data_x[i, k], prop.data_z[i, k]
        if x or z:
            error.append((qubit, "Y" if x and z else "X" if x else "Z"))
    return tuple(error)


# --- the whole check -------------------------------------------------------------


def check_ft(circuit: ir.Circuit, skip_b: str | None = None) -> FtReport:
    """Run checks (a) and (b) and compute the circuit-level distance.

    The circuit must already have its detectors (see detectors.ensure_detectors).
    `skip_b` gives a reason to skip check (b). Raises FtCheckError if the circuit
    cannot be simulated, or if the two distance computations disagree.
    """
    noisy = fault_circuit(circuit)
    notes: list[str] = []
    found: list[FtWarning] = []
    silent = undetected_logical_faults(circuit, noisy)
    found += _warnings(circuit, [f for f, _ in silent], _silent_message(silent))
    missing = [
        f"#pragma {name}"
        for name, value in [
            ("data_qubits", circuit.data_qubits),
            ("code_distance", circuit.code_distance),
        ]
        if value is None
    ]
    if skip_b is not None:
        notes.append(f"check (b) skipped: {skip_b}")
    elif missing:
        notes.append(f"check (b) skipped: needs {' and '.join(missing)}")
    else:
        assert circuit.code_distance is not None
        if circuit.code_distance - 1 > BFS_MAX_FAULTS:
            notes.append(
                f"check (b) only looks for logical errors of up to {BFS_MAX_FAULTS} "
                "faults"
            )
        hooks = hook_faults(circuit, noisy)
        t = (circuit.code_distance - 1) // 2
        weights = {f: w for f, w in hooks}
        found += _warnings(circuit, [f for f, _ in hooks], _hook_message(weights, t))
    distance = None
    if noisy.num_observables == 0:
        notes.append("distance not computed: the circuit has no #pragma observable")
    else:
        distance = circuit_distance(circuit, noisy)
    found.sort(key=_position)
    return FtReport(tuple(found), distance, tuple(notes))


def _silent_message(silent: list[tuple[Fault, tuple[int, ...]]]):  # noqa: ANN202
    flips = dict(silent)

    def message(faults: list[Fault]) -> str:
        observables = sorted({o for f in faults for o in flips[f]})
        names = " and ".join(str(o) for o in observables)
        noun = "observable" if len(observables) == 1 else "observables"
        return f"flips logical {noun} {names} and no detector"

    return message


def _hook_message(weights: dict[Fault, int], t: int):  # noqa: ANN202
    def message(faults: list[Fault]) -> str:
        w = max(weights[f] for f in faults)
        return f"flips {w} data qubits (weight {w} > {t}); hook error?"

    return message


def _warnings(circuit: ir.Circuit, faults: list[Fault], effect) -> list[FtWarning]:  # noqa: ANN001
    """One warning per source location, listing the faults found there.

    Faults inside an inlined gate are grouped by the gate-body statement, so a
    gate called in every round gives one warning, at its first call site.
    """
    groups: dict[tuple, list[Fault]] = {}
    for fault in faults:
        op = circuit.ops[fault.op_index]
        where = op.origin.gates or (op.origin.line, op.origin.col)
        groups.setdefault((where, _describe(op)), []).append(fault)
    result = []
    for (_, what), group in groups.items():
        ops = [circuit.ops[f.op_index] for f in group]
        first = min((op.origin for op in ops), key=lambda o: (o.line, o.col))
        labels = sorted({f.label(circuit.ops[f.op_index]) for f in group})
        shown = " or ".join(labels[:3]) + (", ..." if len(labels) > 3 else "")
        text = f"one fault after this {what} ({shown}) {effect(group)}"
        if first.gates:
            frame = first.gates[-1]
            calls = sorted({op.origin.line for op in ops})
            text += (
                f" (inside gate '{frame.gate}', line {frame.line}, col {frame.col}; "
                f"called at line{'s' if len(calls) > 1 else ''} {_and(calls)})"
            )
        result.append(FtWarning(first, text))
    return result


def _position(warning: FtWarning) -> tuple[int, ...]:
    """Sort key: the call site, then the line and column inside the gate, if any."""
    o = warning.origin
    inner = (o.gates[-1].line, o.gates[-1].col) if o.gates else ()
    return (o.line, o.col, *inner)


def _describe(op: ir.Operation) -> str:
    match op:
        case ir.Gate(name=name):
            return name
        case ir.Measure():
            return "measurement"
        case ir.Reset():
            return "reset"
    return type(op).__name__.lower()


def _and(items: list[int]) -> str:
    words = [str(i) for i in items]
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]
