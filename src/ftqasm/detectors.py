"""Detector inference: find detectors for a circuit that declares none.

1. Sample the noiseless circuit S = m + 64 times (m = number of measurements) and
   XOR every shot with a reference sample, so deterministic parities become 0.
2. The null space of that S x m matrix over GF(2) is the space of measurement sets
   whose parity is always 0. It contains every valid detector, but also the
   declared logical observables (a memory experiment's logical value is
   deterministic without noise). The observables are put in the basis first, so
   no detector is ever just an observable in disguise.
3. Choose a sparse, local basis of the rest from candidates, in this order:
   - time-like: the first measurement of each ancilla on its own, and every two
     consecutive measurements of the same qubit;
   - boundary: each ancilla's last measurement together with the final
     measurements of the qubits it interacted with since its previous reset or
     measurement.
   A qubit is an ancilla if it is measured more than once, or if a qubit it
   interacted with is measured after it; the others are data qubits.
   A candidate is kept if it is in the null space and independent of those kept.
   If the candidates cannot span the whole null space, inference stops and
   reports the missing dimensions instead of adding non-local detectors.
4. Each detector becomes an IR `Detector`, placed right after (and located at) the
   last measurement in it.

A parity that is not deterministic passes all S shots with probability about
2^-(S - rank) <= 2^-64, so a false detector is possible but very unlikely.
"""

from dataclasses import dataclass, replace

import numpy as np

from ftqasm import ir
from ftqasm.backends.stim_backend import StimTargetError, to_stim

EXTRA_SHOTS = 64
SEED = 0


class InferenceError(Exception):
    pass


@dataclass(frozen=True)
class Inference:
    circuit: ir.Circuit  # the input circuit with the inferred detectors added
    detectors: tuple[tuple[int, ...], ...]  # record indices of each detector
    null_space_dimension: int
    observable_dimension: int  # how much of the null space the observables cover


def needs_inference(circuit: ir.Circuit) -> bool:
    """True when the circuit measures something but declares no detectors."""
    has_detectors = any(isinstance(op, ir.Detector) for op in circuit.ops)
    return circuit.num_measurements > 0 and not has_detectors


def ensure_detectors(circuit: ir.Circuit) -> tuple[ir.Circuit, int]:
    """The circuit with detectors inferred if it needs them, and how many were.

    Raises `InferenceError` if inference was needed and failed.
    """
    if not needs_inference(circuit):
        return circuit, 0
    inference = infer_detectors(circuit)
    return inference.circuit, len(inference.detectors)


def infer_detectors(circuit: ir.Circuit) -> Inference:
    m = circuit.num_measurements
    samples = _parity_samples(circuit)
    null_dim = m - gf2_rank(samples)
    basis = _Basis(m)
    observable_dim = 0
    for records in _observables(circuit):
        vector = _vector(records, m)
        if _always_zero(samples, vector) and basis.add(vector):
            observable_dim += 1
    target = null_dim - observable_dim
    chosen: list[tuple[int, ...]] = []
    for records in _candidates(circuit):
        if len(chosen) == target:
            break
        vector = _vector(records, m)
        if _always_zero(samples, vector) and basis.add(vector):
            chosen.append(records)
    if len(chosen) < target:
        raise InferenceError(_missing_report(circuit, samples, basis, target))
    chosen.sort(key=lambda rs: (max(rs), rs))
    return Inference(
        _with_detectors(circuit, chosen), tuple(chosen), null_dim, observable_dim
    )


# --- sampling --------------------------------------------------------------------


def _parity_samples(circuit: ir.Circuit) -> np.ndarray:
    """S x m matrix of 0/1: each noiseless shot XOR the reference sample."""
    try:
        stim_circuit = to_stim(circuit)
    except StimTargetError as err:
        reasons = "; ".join(f"line {e.origin.line}: {e.message}" for e in err.errors)
        raise InferenceError(f"cannot simulate the circuit: {reasons}") from None
    shots = circuit.num_measurements + EXTRA_SHOTS
    sampler = stim_circuit.compile_sampler(seed=SEED)
    samples = sampler.sample(shots) ^ stim_circuit.reference_sample()
    return samples.astype(np.uint8)


def _observables(circuit: ir.Circuit) -> list[tuple[int, ...]]:
    """The record sets of each declared observable, merging repeated indices."""
    merged: dict[int, set[int]] = {}
    for op in circuit.ops:
        if isinstance(op, ir.Observable):
            merged.setdefault(op.index, set()).symmetric_difference_update(op.records)
    return [tuple(sorted(rs)) for _, rs in sorted(merged.items()) if rs]


def _always_zero(samples: np.ndarray, vector: np.ndarray) -> bool:
    return not (samples @ vector & 1).any()


def _vector(records: tuple[int, ...], m: int) -> np.ndarray:
    vector = np.zeros(m, dtype=np.uint8)
    vector[list(records)] ^= 1
    return vector


# --- GF(2) linear algebra --------------------------------------------------------


def gf2_rank(matrix: np.ndarray) -> int:
    basis = _Basis(matrix.shape[1])
    return sum(basis.add(row) for row in matrix)


def gf2_null_space(matrix: np.ndarray) -> list[np.ndarray]:
    """A basis of {v : matrix @ v = 0 (mod 2)}, by row reduction."""
    rows = matrix.copy() & 1
    m = rows.shape[1]
    pivots: list[int] = []
    r = 0
    for col in range(m):
        hits = np.nonzero(rows[r:, col])[0]
        if hits.size == 0:
            continue
        pivot_row = r + hits[0]
        rows[[r, pivot_row]] = rows[[pivot_row, r]]
        others = np.nonzero(rows[:, col])[0]
        others = others[others != r]
        rows[others] ^= rows[r]
        pivots.append(col)
        r += 1
        if r == rows.shape[0]:
            break
    basis = []
    for free in (c for c in range(m) if c not in pivots):
        v = np.zeros(m, dtype=np.uint8)
        v[free] = 1
        for i, col in enumerate(pivots):
            v[col] = rows[i, free]
        basis.append(v)
    return basis


class _Basis:
    """Vectors over GF(2), kept with distinct leading bits for independence tests."""

    def __init__(self, length: int) -> None:
        self.length = length
        self.rows: dict[int, np.ndarray] = {}

    def reduce(self, vector: np.ndarray) -> np.ndarray:
        v = vector.copy() & 1
        while v.any():
            lead = int(np.argmax(v))
            if lead not in self.rows:
                break
            v ^= self.rows[lead]
        return v

    def add(self, vector: np.ndarray) -> bool:
        """Add `vector` if it is independent of the basis. Returns whether it was."""
        v = self.reduce(vector)
        if not v.any():
            return False
        self.rows[int(np.argmax(v))] = v
        return True


# --- candidates ------------------------------------------------------------------


def _candidates(circuit: ir.Circuit) -> list[tuple[int, ...]]:
    """Time-like candidates first, then boundary candidates."""
    by_qubit: dict[int, list[int]] = {}
    partners_at: dict[int, set[int]] = {}  # record -> qubits it interacted with
    window: dict[int, set[int]] = {}  # qubit -> partners since its last reset/measure
    partners: dict[int, set[int]] = {}  # qubit -> every qubit it interacted with
    for op in circuit.ops:
        match op:
            case ir.Gate(qubits=(a, b)):
                window.setdefault(a, set()).add(b)
                window.setdefault(b, set()).add(a)
                partners.setdefault(a, set()).add(b)
                partners.setdefault(b, set()).add(a)
            case ir.Measure(qubit=q, record_index=r):
                by_qubit.setdefault(q, []).append(r)
                partners_at[r] = window.pop(q, set())
            case ir.Reset(qubit=q):
                window.pop(q, None)

    def is_ancilla(q: int) -> bool:
        records = by_qubit[q]
        later = (
            by_qubit[p][-1] > records[-1] for p in partners.get(q, ()) if p in by_qubit
        )
        return len(records) > 1 or any(later)

    ancillas = {q: rs for q, rs in by_qubit.items() if is_ancilla(q)}
    time_like: list[tuple[int, ...]] = []
    for records in ancillas.values():
        time_like.append((records[0],))
        time_like.extend(zip(records, records[1:], strict=False))
    time_like.sort()

    boundary: list[tuple[int, ...]] = []
    for records in ancillas.values():
        last = records[-1]
        finals = [by_qubit[p][-1] for p in sorted(partners_at[last]) if by_qubit.get(p)]
        later = sorted(f for f in finals if f > last)
        if later:
            boundary.append((last, *later))
    boundary.sort()
    return time_like + boundary


# --- results ---------------------------------------------------------------------


def _with_detectors(
    circuit: ir.Circuit, detectors: list[tuple[int, ...]]
) -> ir.Circuit:
    """Insert each detector right after the last measurement it uses."""
    after: dict[int, list[tuple[int, ...]]] = {}
    for records in detectors:
        after.setdefault(max(records), []).append(records)
    ops: list[ir.Operation] = []
    for op in circuit.ops:
        ops.append(op)
        if isinstance(op, ir.Measure):
            for records in after.get(op.record_index, []):
                ops.append(ir.Detector(records, origin=op.origin))
    return replace(circuit, ops=tuple(ops))


def _missing_report(
    circuit: ir.Circuit, samples: np.ndarray, basis: _Basis, target: int
) -> str:
    """Describe the deterministic parities that no local candidate covers."""
    lines = {
        op.record_index: op.origin.line
        for op in circuit.ops
        if isinstance(op, ir.Measure)
    }
    missing = []
    for vector in gf2_null_space(samples):
        if basis.add(vector):
            records = [int(r) for r in np.nonzero(vector)[0]]
            where = ", ".join(f"rec[{r}] (line {lines[r]})" for r in records)
            missing.append(where)
    found = target - len(missing)
    return (
        f"found local detectors for {found} of {target} deterministic parities; "
        f"{len(missing)} remaining parity(ies) have no local detector: "
        + "; ".join(f"{{{m}}}" for m in missing)
        + ". Declare them with #pragma detector, or with #pragma observable if "
        "they are logical observables."
    )
