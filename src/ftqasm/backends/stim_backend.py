"""Stim back end: IR -> `stim.Circuit`, with optional noise.

- Gates map to Stim gates. `rx`, `ry` and `rz` are accepted only at multiples of
  pi/2 and become Clifford gates, ignoring global phase. `t`, `tdg` and any other
  angle are errors.
- A gate conditioned on a measurement must be a Pauli (X, Y or Z) and becomes Stim
  feedback, e.g. `CX rec[-1] 3`.
- Record indices are absolute in the IR and become Stim's relative `rec[-k]` here.
- Operations are grouped into time steps (layers) separated by TICK. A layer ends
  when the next operation touches a qubit already used in it, depends on a
  measurement made in it, or is a different kind (gates and measurements/resets
  never share a layer). A barrier also ends the layer. See docs/design.md.

All unsupported operations are collected and raised together as `StimTargetError`.
"""

import math
from dataclasses import dataclass

import stim

from ftqasm import ir
from ftqasm.noise import Layer, NoiseModel

ANGLE_TOLERANCE = 1e-9

_FIXED_GATES = {
    "id": "I",
    "x": "X",
    "y": "Y",
    "z": "Z",
    "h": "H",
    "s": "S",
    "sdg": "S_DAG",
    "cx": "CX",
    "cz": "CZ",
    "swap": "SWAP",
}

# Stim gate for 0, 1, 2 and 3 quarter turns (multiples of pi/2).
_QUARTER_TURNS = {
    "rx": ("I", "SQRT_X", "X", "SQRT_X_DAG"),
    "ry": ("I", "SQRT_Y", "Y", "SQRT_Y_DAG"),
    "rz": ("I", "S", "Z", "S_DAG"),
}

_PAULIS = ("X", "Y", "Z")

# The two kinds of layer. Measurements and resets are slow on superconducting
# hardware, so they never share a time step with gates.
GATE_LAYER = "gate"
MEASURE_RESET_LAYER = "measure/reset"


@dataclass(frozen=True)
class BackendError:
    origin: ir.Origin
    message: str


class StimTargetError(Exception):
    def __init__(self, errors: list[BackendError]) -> None:
        self.errors = errors
        super().__init__(f"{len(errors)} operation(s) not supported by the stim target")


def to_stim(circuit: ir.Circuit, noise: NoiseModel | None = None) -> stim.Circuit:
    return _Emitter(circuit, noise or NoiseModel()).run()


def stim_gate(gate: ir.Gate) -> str:
    """The Stim name for `gate`. Raises ValueError if it is not Clifford."""
    if gate.name in _FIXED_GATES:
        return _FIXED_GATES[gate.name]
    if gate.name in _QUARTER_TURNS:
        (theta,) = gate.params
        turns = round(theta / (math.pi / 2))
        if abs(theta - turns * math.pi / 2) <= ANGLE_TOLERANCE:
            return _QUARTER_TURNS[gate.name][turns % 4]
        raise ValueError(
            f"non-Clifford gate '{gate.name}({theta:.12g})' not supported by the "
            "stim target; rotation angles must be multiples of pi/2"
        )
    raise ValueError(
        f"non-Clifford gate '{gate.name}' not supported by the stim target"
    )


def _in_gate(origin: ir.Origin) -> str:
    if not origin.gates:
        return ""
    inner = origin.gates[-1]
    return f" (inside gate '{inner.gate}', line {inner.line})"


class _Emitter:
    def __init__(self, circuit: ir.Circuit, noise: NoiseModel) -> None:
        self.circuit = circuit
        self.noise = noise
        self.lines: list[str] = []
        self.errors: list[BackendError] = []
        self.measurements = 0
        self.layer_used: set[int] = set()
        self.layer_measured_or_reset: set[int] = set()
        self.layer_kind = GATE_LAYER
        self.layer_first_record = 0  # measurements made before this layer

    def run(self) -> stim.Circuit:
        for op in self.circuit.ops:
            self.op(op)
        self.end_layer(tick=False)
        if self.errors:
            raise StimTargetError(self.errors)
        return stim.Circuit("\n".join(self.lines))

    def error(self, op: ir.Operation, message: str) -> None:
        self.errors.append(BackendError(op.origin, message + _in_gate(op.origin)))

    def rec(self, record: int) -> str:
        return f"rec[{record - self.measurements}]"

    # --- layers -------------------------------------------------------------------

    def touch(
        self, qubits: tuple[int, ...], kind: str, depends_on: int | None = None
    ) -> None:
        """Start a new layer if this operation cannot join the current one."""
        clash = not self.layer_used.isdisjoint(qubits) or kind != self.layer_kind
        if depends_on is not None and depends_on >= self.layer_first_record:
            clash = True
        if clash:
            self.end_layer(tick=True)
        self.layer_used.update(qubits)
        self.layer_kind = kind

    def end_layer(self, tick: bool) -> None:
        """Add idle noise for the layer and, between layers, a TICK."""
        if not self.layer_used:
            return
        layer = Layer(
            frozenset(self.layer_used), frozenset(self.layer_measured_or_reset)
        )
        self.lines += self.noise.after_layer(layer, len(self.circuit.qubits))
        if tick:
            self.lines.append("TICK")
        self.layer_used.clear()
        self.layer_measured_or_reset.clear()
        self.layer_first_record = self.measurements

    # --- operations ---------------------------------------------------------------

    def op(self, op: ir.Operation) -> None:
        match op:
            case ir.Gate():
                self.gate(op)
            case ir.Measure(qubit=qubit):
                self.touch((qubit,), MEASURE_RESET_LAYER)
                self.layer_measured_or_reset.add(qubit)
                self.lines += self.noise.before_measure(qubit)
                self.lines.append(f"M {qubit}")
                self.measurements += 1
            case ir.Reset(qubit=qubit):
                self.touch((qubit,), MEASURE_RESET_LAYER)
                self.layer_measured_or_reset.add(qubit)
                self.lines.append(f"R {qubit}")
                self.lines += self.noise.after_reset(qubit)
            case ir.Barrier():
                self.end_layer(tick=True)
            case ir.Detector(records=records):
                self.lines.append("DETECTOR " + " ".join(self.rec(r) for r in records))
            case ir.Observable(index=index, records=records):
                targets = " ".join(self.rec(r) for r in records)
                self.lines.append(f"OBSERVABLE_INCLUDE({index}) {targets}")

    def gate(self, gate: ir.Gate) -> None:
        try:
            name = stim_gate(gate)
        except ValueError as err:
            self.error(gate, str(err))
            return
        if gate.condition is not None:
            if name not in _PAULIS:
                self.error(
                    gate,
                    f"conditional gate '{gate.name}' not supported by the stim "
                    "target; only Pauli gates (x, y, z) can depend on a measurement",
                )
                return
            # Feedback is a Pauli-frame update, so no noise is added to it.
            self.touch(gate.qubits, GATE_LAYER, depends_on=gate.condition)
            (target,) = gate.qubits
            self.lines.append(f"C{name} {self.rec(gate.condition)} {target}")
            return
        # A noise model may first rewrite the gate into its native gate set.
        for native, qubits in self.noise.native_gates(name, gate.qubits):
            self.touch(qubits, GATE_LAYER)
            self.lines.append(f"{native} " + " ".join(str(q) for q in qubits))
            self.lines += self.noise.after_gate(native, qubits)
