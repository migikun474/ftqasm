import math
from pathlib import Path

import pytest

from ftqasm import ir
from ftqasm.lower import LoweringError, lower
from ftqasm.parser import parse
from ftqasm.semantic import analyze

EXAMPLES = Path(__file__).parent.parent / "examples"


def compile_ir(src: str) -> ir.Circuit:
    program = parse(src).program
    return lower(program, analyze(program))


def ops_of(circuit: ir.Circuit, kind: type) -> list:
    return [op for op in circuit.ops if isinstance(op, kind)]


@pytest.mark.parametrize("path", sorted(EXAMPLES.glob("*.qasm")), ids=lambda p: p.name)
def test_every_example_lowers(path: Path) -> None:
    assert compile_ir(path.read_text()).ops


# --- rep_code_d3: unrolling and records ------------------------------------------


@pytest.fixture
def rep_code() -> ir.Circuit:
    return compile_ir((EXAMPLES / "rep_code_d3.qasm").read_text())


def test_rep_code_qubits(rep_code: ir.Circuit) -> None:
    assert rep_code.qubits == ("d[0]", "d[1]", "d[2]", "a[0]", "a[1]")
    assert rep_code.bit_registers == (("syn", 2), ("m", 3))


def test_rep_code_unrolls_three_rounds(rep_code: ir.Circuit) -> None:
    # Each round: 2 resets, 2 inlined zz_checks (4 CX), 2 measurements, 2 detectors.
    # Then 3 data measurements, 2 boundary detectors and 1 observable.
    assert len(rep_code.ops) == 3 * 10 + 6
    assert len(ops_of(rep_code, ir.Gate)) == 12
    assert rep_code.num_measurements == 9
    measures = ops_of(rep_code, ir.Measure)
    assert [m.record_index for m in measures] == list(range(9))
    assert [(m.qubit, m.bit) for m in measures[:2]] == [
        (3, ("syn", 0)),
        (4, ("syn", 1)),
    ]


def test_rep_code_detectors_resolve_across_iterations(rep_code: ir.Circuit) -> None:
    assert [d.records for d in ops_of(rep_code, ir.Detector)] == [
        (0,),  # round 0, against the known start state
        (1,),
        (2, 0),  # r = 1: syn[0]@r-1 is round 0, measured before the loop
        (3, 1),
        (4, 2),  # r = 2: syn[0]@r-1 is iteration r = 1
        (5, 3),
        (6, 7, 4),  # m[0] m[1] and the latest syn[0]
        (7, 8, 5),
    ]
    (observable,) = ops_of(rep_code, ir.Observable)
    assert (observable.index, observable.records) == (0, (6,))


def test_rep_code_loop_ops_keep_source_lines(rep_code: ir.Circuit) -> None:
    resets = ops_of(rep_code, ir.Reset)
    assert [r.origin.line for r in resets] == [23, 24, 34, 35, 34, 35]


# --- qubit numbering -------------------------------------------------------------


def test_qubits_are_numbered_in_declaration_order() -> None:
    circuit = compile_ir("qubit[2] a; bit[1] c; qubit one; qubit[1] b;\ncx b[0], one;")
    assert circuit.qubits == ("a[0]", "a[1]", "one", "b[0]")
    (gate,) = circuit.ops
    assert gate.qubits == (3, 2)


# --- inlining --------------------------------------------------------------------

NESTED = """\
qubit[2] q;
gate inner(t) a {
  rz(t / 2) a;
}
gate outer(u) a, b {
  inner(u * 2) b;
  cx a, b;
}
outer(pi) q[0], q[1];
"""


def test_nested_gates_inline_with_substitution() -> None:
    rz, cx = compile_ir(NESTED).ops
    assert isinstance(rz, ir.Gate) and isinstance(cx, ir.Gate)
    assert (rz.name, rz.qubits) == ("rz", (1,))
    assert rz.params == pytest.approx((math.pi,))
    assert (cx.name, cx.qubits, cx.params) == ("cx", (0, 1), ())


def test_inlined_ops_keep_call_site_and_body_lines() -> None:
    rz, cx = compile_ir(NESTED).ops
    assert rz.origin == ir.Origin(
        9, 1, (ir.GateFrame("outer", 6, 3), ir.GateFrame("inner", 3, 3))
    )
    assert cx.origin == ir.Origin(9, 1, (ir.GateFrame("outer", 7, 3),))
    assert rz.origin.describe() == "in gate 'inner' (line 3), called at line 9"
    assert ir.Origin(4, 2).describe() == "line 4, col 2"


def test_gate_called_before_its_definition() -> None:
    (gate,) = compile_ir("qubit q;\nlater q;\ngate later a { h a; }").ops
    assert gate.name == "h" and gate.origin.line == 2


def test_loop_variable_in_angles_is_folded_per_iteration() -> None:
    circuit = compile_ir("qubit[2] q;\nfor int r in [0:1] { rz(r * pi / 2) q[r]; }")
    assert [(g.qubits, g.params) for g in circuit.ops] == [
        ((0,), (0.0,)),
        ((1,), (pytest.approx(math.pi / 2),)),
    ]


def test_nested_loops_unroll() -> None:
    src = "qubit[2] q;\nfor int r in [0:2] { for int i in [0:1] { h q[i]; } }"
    circuit = compile_ir(src)
    assert [g.qubits for g in circuit.ops] == [(0,), (1,)] * 3


# --- conditions ------------------------------------------------------------------


def test_conditional_gate_points_at_latest_record() -> None:
    src = (
        "qubit[3] q; bit[2] c;\n"
        "c[0] = measure q[0];\n"
        "c[1] = measure q[1];\n"
        "c[0] = measure q[2];\n"
        "if (c[0]) x q[1];\n"
        "if (c[1] == 1) z q[0];\n"
    )
    x, z = ops_of(compile_ir(src), ir.Gate)
    assert (x.name, x.condition) == ("x", 2)
    assert (z.name, z.condition) == ("z", 1)


def test_conditional_gate_inside_loop() -> None:
    src = (
        "qubit[2] q; bit[1] c;\n"
        "for int r in [0:2] { c[0] = measure q[0]; if (c[0]) x q[1]; }"
    )
    assert [g.condition for g in ops_of(compile_ir(src), ir.Gate)] == [0, 1, 2]


def test_conditional_custom_gate_conditions_every_inlined_op() -> None:
    src = (
        "qubit[2] q; bit[1] c;\n"
        "gate pair a, b { x a; z b; }\n"
        "c[0] = measure q[0];\n"
        "if (c[0]) pair q[0], q[1];"
    )
    assert [(g.name, g.condition) for g in ops_of(compile_ir(src), ir.Gate)] == [
        ("x", 0),
        ("z", 0),
    ]


# --- other operations ------------------------------------------------------------


def test_reset_and_barriers() -> None:
    src = "qubit[2] q; qubit a;\nreset a; barrier q; barrier q[1], a; barrier;"
    reset, whole, some, bare = compile_ir(src).ops
    assert reset == ir.Reset(2, origin=ir.Origin(2, 1))
    assert whole.qubits == (0, 1)
    assert some.qubits == (1, 2)
    assert bare.qubits == (0, 1, 2)


def test_single_bit_measurement() -> None:
    (m,) = compile_ir("qubit q; bit b;\nb = measure q;").ops
    assert m == ir.Measure(0, ("b", 0), 0, origin=ir.Origin(2, 1))


def test_expect_pragmas_produce_no_ops() -> None:
    assert compile_ir("qubit q;\n#pragma expect qubits 1\n").ops == ()


def test_refuses_programs_with_errors() -> None:
    program = parse("qubit q;\nfoo q;").program
    with pytest.raises(LoweringError, match="1 semantic error"):
        lower(program, analyze(program))


# --- text form -------------------------------------------------------------------


def test_format_op() -> None:
    origin = ir.Origin(1, 1)
    assert ir.format_op(ir.Gate("rz", (2,), (math.pi / 2,), 5, origin=origin)) == (
        "if rec[5] rz(1.57079632679) 2"
    )
    assert ir.format_op(ir.Observable(1, (3, 4), origin=origin)) == (
        "observable 1 rec[3] rec[4]"
    )
    assert ir.format_op(ir.Barrier((0, 1), origin=origin)) == "barrier 0, 1"


def test_format_circuit_shows_inlining_path() -> None:
    text = ir.format_circuit(compile_ir(NESTED))
    assert text.splitlines() == [
        "# qubits: 0=q[0] 1=q[1]",
        "# measurements: 0",
        "rz(3.14159265359) 1                  @9:1 > outer@6:3 > inner@3:3",
        "cx 0, 1                              @9:1 > outer@7:3",
    ]


# --- fault-tolerance pragmas (Phase 8) -------------------------------------------


def test_data_qubits_and_code_distance() -> None:
    src = "qubit[3] d; qubit a; qubit[2] b;\n#pragma data_qubits d[2], b\n"
    src += "#pragma data_qubits d[0] a\n#pragma code_distance 3\n"
    circuit = compile_ir(src)
    assert circuit.data_qubits == (0, 2, 3, 4, 5)  # sorted, without repeats
    assert circuit.code_distance == 3


def test_ft_pragmas_default_to_none() -> None:
    circuit = compile_ir("qubit q;\nh q;")
    assert (circuit.data_qubits, circuit.code_distance) == (None, None)
