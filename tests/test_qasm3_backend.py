from collections.abc import Callable
from pathlib import Path

import pytest
import qiskit.qasm3

from ftqasm import ir
from ftqasm.backends.qasm3_backend import to_qasm3

EXAMPLES = Path(__file__).parent.parent / "examples"
ToIR = Callable[[str], ir.Circuit]


def test_bell_output(to_ir: ToIR) -> None:
    assert to_qasm3(to_ir((EXAMPLES / "bell.qasm").read_text())) == (
        "OPENQASM 3.0;\n"
        'include "stdgates.inc";\n'
        "// Flattened by ftqasm. Qubit map: q[0] = q[0], q[1] = q[1]\n"
        "qubit[2] q;\n"
        "bit[2] c;\n"
        "h q[0];\n"
        "cx q[0], q[1];\n"
        "c[0] = measure q[0];\n"
        "c[1] = measure q[1];\n"
        "// detector: c[0] (rec 0), c[1] (rec 1)\n"
    )


@pytest.mark.parametrize("path", sorted(EXAMPLES.glob("*.qasm")), ids=lambda p: p.name)
def test_examples_load_in_qiskit(to_ir: ToIR, path: Path) -> None:
    circuit = to_ir(path.read_text())
    qc = qiskit.qasm3.loads(to_qasm3(circuit))
    assert qc.num_qubits == len(circuit.qubits)
    num_bits = sum(1 if size is None else size for _, size in circuit.bit_registers)
    assert qc.num_clbits == num_bits
    hardware_ops = [
        op for op in circuit.ops if not isinstance(op, (ir.Detector, ir.Observable))
    ]
    assert len(qc.data) == len(hardware_ops)


def test_rep_code_is_flat(to_ir: ToIR) -> None:
    text = to_qasm3(to_ir((EXAMPLES / "rep_code_d3.qasm").read_text()))
    starts = {line.split(" ")[0] for line in text.splitlines()}
    assert starts.isdisjoint({"for", "gate", "zz_check"})
    assert "qubit[5] q;" in text
    assert "// detector: syn[0] (rec 2), syn[0] (rec 0)" in text
    assert "// observable 0: m[0] (rec 6)" in text


def test_conditions_params_barriers_and_single_bits(to_ir: ToIR) -> None:
    src = (
        "qubit[2] q; bit[1] c; bit b;\n"
        "rx(pi/4) q[0]; c[0] = measure q[0]; if (c[0]) x q[1];\n"
        "b = measure q[1]; if (b == 1) z q[0]; barrier;"
    )
    text = to_qasm3(to_ir(src))
    assert text.splitlines()[4:] == [
        "bit[1] c;",
        "bit b;",
        "rx(0.7853981633974483) q[0];",
        "c[0] = measure q[0];",
        "if (c[0]) x q[1];",
        "b = measure q[1];",
        "if (b) z q[0];",
        "barrier q[0], q[1];",
    ]
    qc = qiskit.qasm3.loads(text)
    assert [i.operation.name for i in qc.data] == [
        "rx",
        "measure",
        "if_else",
        "measure",
        "if_else",
        "barrier",
    ]


def test_non_clifford_gates_are_kept(to_ir: ToIR) -> None:
    text = to_qasm3(to_ir("qubit q;\nt q; tdg q; rz(0.3) q;"))
    assert text.endswith("t q[0];\ntdg q[0];\nrz(0.3) q[0];\n")
    assert len(qiskit.qasm3.loads(text).data) == 3


def test_qubit_register_avoids_bit_register_names(to_ir: ToIR) -> None:
    text = to_qasm3(to_ir("qubit a; bit[1] q;\nq[0] = measure a;"))
    assert "qubit[1] q_;" in text and "q[0] = measure q_[0];" in text
    assert qiskit.qasm3.loads(text).num_qubits == 1
