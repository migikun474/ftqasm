"""The intermediate representation: a flat list of operations.

Loops are unrolled, custom gates are inlined, qubits are global integers and every
measurement has an index in the measurement record. Each operation keeps an
`Origin`, so later passes can point back at the source.
"""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class GateFrame:
    """A statement inside a gate body that an inlined operation came from."""

    gate: str
    line: int
    col: int


@dataclass(frozen=True)
class Origin:
    """Where an operation came from.

    `line` and `col` are the statement in the main program (for an inlined gate,
    the call site). `gates` lists the gate-body statements it was inlined through,
    outermost first.
    """

    line: int
    col: int
    gates: tuple[GateFrame, ...] = ()

    def describe(self) -> str:
        """'line 25, col 1', plus "in gate 'g' (line 18), called at line 25"."""
        if not self.gates:
            return f"line {self.line}, col {self.col}"
        inner = self.gates[-1]
        return f"in gate '{inner.gate}' (line {inner.line}), called at line {self.line}"


@dataclass(frozen=True, kw_only=True)
class Op:
    origin: Origin


@dataclass(frozen=True)
class Gate(Op):
    name: str
    qubits: tuple[int, ...]
    params: tuple[float, ...] = ()
    condition: int | None = None  # the record index this gate depends on


@dataclass(frozen=True)
class Measure(Op):
    qubit: int
    bit: tuple[str, int]  # (register, index); a single bit has index 0
    record_index: int


@dataclass(frozen=True)
class Reset(Op):
    qubit: int


@dataclass(frozen=True)
class Barrier(Op):
    qubits: tuple[int, ...]


@dataclass(frozen=True)
class Detector(Op):
    records: tuple[int, ...]


@dataclass(frozen=True)
class Observable(Op):
    index: int
    records: tuple[int, ...]


Operation = Gate | Measure | Reset | Barrier | Detector | Observable


@dataclass(frozen=True)
class Circuit:
    ops: tuple[Operation, ...]
    qubits: tuple[str, ...]  # qubits[i] is the source name of qubit i, e.g. "d[0]"
    bit_registers: tuple[tuple[str, int | None], ...] = field(default=())
    num_measurements: int = 0
    # From `#pragma data_qubits` and `#pragma code_distance`; None if not declared.
    data_qubits: tuple[int, ...] | None = None
    code_distance: int | None = None


# --- text form -------------------------------------------------------------------

_OP_COLUMN = 36


def format_circuit(circuit: Circuit) -> str:
    """A readable listing: a header, then one operation per line with its origin."""
    names = " ".join(f"{i}={name}" for i, name in enumerate(circuit.qubits))
    lines = [
        f"# qubits: {names}",
        f"# measurements: {circuit.num_measurements}",
    ]
    for op in circuit.ops:
        text = format_op(op)
        lines.append(f"{text:<{_OP_COLUMN}} @{_format_origin(op.origin)}")
    return "\n".join(lines)


def format_op(op: Operation) -> str:
    match op:
        case Gate(name=name, qubits=qubits, params=params, condition=condition):
            text = name
            if params:
                text += "(" + ", ".join(f"{p:.12g}" for p in params) + ")"
            text += " " + ", ".join(str(q) for q in qubits)
            if condition is not None:
                text = f"if rec[{condition}] {text}"
            return text
        case Measure(qubit=qubit, bit=(reg, index), record_index=record):
            return f"measure {qubit} -> rec[{record}] ({reg}[{index}])"
        case Reset(qubit=qubit):
            return f"reset {qubit}"
        case Barrier(qubits=qubits):
            return "barrier " + ", ".join(str(q) for q in qubits)
        case Detector(records=records):
            return "detector " + _records(records)
        case Observable(index=index, records=records):
            return f"observable {index} " + _records(records)
    raise TypeError(f"not an IR operation: {op!r}")


def _records(records: tuple[int, ...]) -> str:
    return " ".join(f"rec[{r}]" for r in records)


def _format_origin(origin: Origin) -> str:
    text = f"{origin.line}:{origin.col}"
    for frame in origin.gates:
        text += f" > {frame.gate}@{frame.line}:{frame.col}"
    return text
