"""OpenQASM 3 back end: IR -> a flattened program for hardware.

The output has one qubit register, the original bit registers, no loops and no
custom gates. Every gate is from stdgates.inc, `if` statements are kept, and
detectors and observables become comments, since hardware does not use them.
"""

from ftqasm import ir


def to_qasm3(circuit: ir.Circuit) -> str:
    qreg = _qubit_register_name(circuit)
    sizes = dict(circuit.bit_registers)

    def bit(reg: str, index: int) -> str:
        return reg if sizes[reg] is None else f"{reg}[{index}]"

    def qubit(q: int) -> str:
        return f"{qreg}[{q}]"

    record_bits: dict[int, str] = {}
    lines = [
        "OPENQASM 3.0;",
        'include "stdgates.inc";',
        "// Flattened by ftqasm. Qubit map: "
        + ", ".join(f"{qubit(i)} = {name}" for i, name in enumerate(circuit.qubits)),
    ]
    if circuit.qubits:
        lines.append(f"qubit[{len(circuit.qubits)}] {qreg};")
    for name, size in circuit.bit_registers:
        lines.append(f"bit {name};" if size is None else f"bit[{size}] {name};")

    def records(rs: tuple[int, ...]) -> str:
        return ", ".join(f"{record_bits[r]} (rec {r})" for r in rs)

    for op in circuit.ops:
        match op:
            case ir.Gate(name=name, qubits=qs, params=params, condition=condition):
                text = name
                if params:
                    text += "(" + ", ".join(repr(p) for p in params) + ")"
                text += " " + ", ".join(qubit(q) for q in qs) + ";"
                if condition is not None:
                    text = f"if ({record_bits[condition]}) {text}"
                lines.append(text)
            case ir.Measure(qubit=q, bit=(reg, index), record_index=record):
                record_bits[record] = bit(reg, index)
                lines.append(f"{bit(reg, index)} = measure {qubit(q)};")
            case ir.Reset(qubit=q):
                lines.append(f"reset {qubit(q)};")
            case ir.Barrier(qubits=qs):
                operands = ", ".join(qubit(q) for q in qs)
                lines.append(f"barrier {operands};" if qs else "barrier;")
            case ir.Detector(records=rs):
                lines.append(f"// detector: {records(rs)}")
            case ir.Observable(index=index, records=rs):
                lines.append(f"// observable {index}: {records(rs)}")
    return "\n".join(lines) + "\n"


def _qubit_register_name(circuit: ir.Circuit) -> str:
    """`q`, unless a bit register already has that name."""
    taken = {name for name, _ in circuit.bit_registers}
    name = "q"
    while name in taken:
        name += "_"
    return name
