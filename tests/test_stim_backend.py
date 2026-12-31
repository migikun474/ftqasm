import math
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest
import stim

from ftqasm import ir
from ftqasm.backends.stim_backend import StimTargetError, stim_gate, to_stim
from ftqasm.noise import parse_noise

EXAMPLES = Path(__file__).parent.parent / "examples"
ToIR = Callable[[str], ir.Circuit]


def stim_of(to_ir: ToIR, src: str, noise: str = "none") -> stim.Circuit:
    return to_stim(to_ir(src), parse_noise(noise))


def stim_errors(to_ir: ToIR, src: str) -> list[tuple[int, int, str]]:
    with pytest.raises(StimTargetError) as exc:
        to_stim(to_ir(src))
    return [(e.origin.line, e.origin.col, e.message) for e in exc.value.errors]


# --- the main correctness test ---------------------------------------------------


@pytest.mark.parametrize("path", sorted(EXAMPLES.glob("*.qasm")), ids=lambda p: p.name)
def test_noiseless_examples_are_deterministic(to_ir: ToIR, path: Path) -> None:
    circuit = to_stim(to_ir(path.read_text()))
    assert circuit.num_detectors > 0
    sampler = circuit.compile_detector_sampler()
    detectors, observables = sampler.sample(1000, separate_observables=True)
    assert not detectors.any()
    assert not observables.any()


# --- hand-written expected output ------------------------------------------------

# Written by applying the layering rule in docs/design.md to the IR by hand: a new
# layer (TICK) starts when an operation touches a qubit already used in the layer.
REP_CODE_D3 = """
R 3
R 4
TICK
CX 0 3
TICK
CX 1 3
TICK
CX 1 4
TICK
CX 2 4
M 3
TICK
M 4
DETECTOR rec[-2]
DETECTOR rec[-1]
R 3
TICK
R 4
CX 0 3
TICK
CX 1 3
TICK
CX 1 4
TICK
CX 2 4
M 3
TICK
M 4
DETECTOR rec[-2] rec[-4]
DETECTOR rec[-1] rec[-3]
R 3
TICK
R 4
CX 0 3
TICK
CX 1 3
TICK
CX 1 4
TICK
CX 2 4
M 3
TICK
M 4
DETECTOR rec[-2] rec[-4]
DETECTOR rec[-1] rec[-3]
M 0
M 1
M 2
DETECTOR rec[-3] rec[-2] rec[-5]
DETECTOR rec[-2] rec[-1] rec[-4]
OBSERVABLE_INCLUDE(0) rec[-3]
"""


def test_rep_code_d3_matches_hand_written_circuit(to_ir: ToIR) -> None:
    actual = to_stim(to_ir((EXAMPLES / "rep_code_d3.qasm").read_text()))
    assert actual == stim.Circuit(REP_CODE_D3)


def test_bell_with_depolarizing_noise(to_ir: ToIR) -> None:
    actual = stim_of(to_ir, (EXAMPLES / "bell.qasm").read_text(), "depolarizing:0.001")
    assert actual == stim.Circuit(
        """
        H 0
        DEPOLARIZE1(0.001) 0
        TICK
        CX 0 1
        DEPOLARIZE2(0.001) 0 1
        TICK
        X_ERROR(0.001) 0
        M 0
        X_ERROR(0.001) 1
        M 1
        DETECTOR rec[-2] rec[-1]
        """
    )


def test_depolarizing_reset_noise_comes_after_reset(to_ir: ToIR) -> None:
    assert stim_of(
        to_ir, "qubit q;\nreset q; x q;", "depolarizing:0.01"
    ) == stim.Circuit("R 0\nX_ERROR(0.01) 0\nTICK\nX 0\nDEPOLARIZE1(0.01) 0")


def test_noisy_rep_code_has_a_valid_error_model(to_ir: ToIR) -> None:
    circuit = stim_of(
        to_ir, (EXAMPLES / "rep_code_d3.qasm").read_text(), "depolarizing:0.001"
    )
    dem = circuit.detector_error_model(decompose_errors=True)
    assert dem.num_detectors == 8 and dem.num_observables == 1


# --- gate mapping ----------------------------------------------------------------


def _rotation(axis: str, theta: float) -> np.ndarray:
    pauli = {
        "x": np.array([[0, 1], [1, 0]]),
        "y": np.array([[0, -1j], [1j, 0]]),
        "z": np.array([[1, 0], [0, -1]]),
    }[axis]
    return math.cos(theta / 2) * np.eye(2) - 1j * math.sin(theta / 2) * pauli


@pytest.mark.parametrize(
    ("name", "turns", "expected"),
    [
        ("rz", 0, "I"),
        ("rz", 1, "S"),
        ("rz", 2, "Z"),
        ("rz", -1, "S_DAG"),
        ("rz", 3, "S_DAG"),
        ("rz", 4, "I"),
        ("rx", 1, "SQRT_X"),
        ("rx", 2, "X"),
        ("rx", -1, "SQRT_X_DAG"),
        ("ry", 1, "SQRT_Y"),
        ("ry", 2, "Y"),
        ("ry", -1, "SQRT_Y_DAG"),
    ],
)
def test_quarter_turn_rotations(name: str, turns: int, expected: str) -> None:
    theta = turns * math.pi / 2
    gate = ir.Gate(name, (0,), (theta,), origin=ir.Origin(1, 1))
    assert stim_gate(gate) == expected
    # The same Clifford, up to global phase, as the rotation's unitary.
    unitary = _rotation(name[1], theta)
    assert stim.Tableau.from_unitary_matrix(unitary, endian="little") == (
        stim.Tableau.from_named_gate(expected)
    )


def test_angle_tolerance() -> None:
    origin = ir.Origin(1, 1)
    near = ir.Gate("rz", (0,), (math.pi / 2 + 1e-10,), origin=origin)
    assert stim_gate(near) == "S"
    far = ir.Gate("rz", (0,), (math.pi / 2 + 1e-8,), origin=origin)
    with pytest.raises(ValueError, match="non-Clifford"):
        stim_gate(far)


@pytest.mark.parametrize(
    ("qasm", "stim_name"),
    [
        ("id", "I"),
        ("x", "X"),
        ("y", "Y"),
        ("z", "Z"),
        ("h", "H"),
        ("s", "S"),
        ("sdg", "S_DAG"),
    ],
)
def test_fixed_single_qubit_gates(to_ir: ToIR, qasm: str, stim_name: str) -> None:
    assert stim_of(to_ir, f"qubit q;\n{qasm} q;") == stim.Circuit(f"{stim_name} 0")


def test_fixed_two_qubit_gates(to_ir: ToIR) -> None:
    assert stim_of(
        to_ir, "qubit[2] q;\ncx q[0], q[1]; cz q[1], q[0]; swap q[0], q[1];"
    ) == (stim.Circuit("CX 0 1\nTICK\nCZ 1 0\nTICK\nSWAP 0 1"))


# --- errors ----------------------------------------------------------------------


def test_t_gate_is_an_error_at_its_line(to_ir: ToIR) -> None:
    assert stim_errors(to_ir, "qubit[2] q;\nh q[0];\nt q[1];\ntdg q[0];") == [
        (3, 1, "non-Clifford gate 't' not supported by the stim target"),
        (4, 1, "non-Clifford gate 'tdg' not supported by the stim target"),
    ]


def test_non_clifford_angle_is_an_error(to_ir: ToIR) -> None:
    assert stim_errors(to_ir, "qubit q;\nrz(0.3) q;") == [
        (
            2,
            1,
            "non-Clifford gate 'rz(0.3)' not supported by the stim target; rotation "
            "angles must be multiples of pi/2",
        )
    ]


def test_error_inside_a_gate_names_the_gate(to_ir: ToIR) -> None:
    src = "qubit q;\ngate g a {\n  h a;\n  t a;\n}\ng q;"
    assert stim_errors(to_ir, src) == [
        (
            6,
            1,
            "non-Clifford gate 't' not supported by the stim target "
            "(inside gate 'g', line 4)",
        )
    ]


def test_conditional_non_pauli_is_an_error(to_ir: ToIR) -> None:
    src = "qubit[2] q; bit[1] c;\nc[0] = measure q[0];\nif (c[0]) h q[1];"
    assert stim_errors(to_ir, src) == [
        (
            3,
            11,
            "conditional gate 'h' not supported by the stim target; only Pauli gates "
            "(x, y, z) can depend on a measurement",
        )
    ]


# --- feedback --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("gate", "expected"),
    [("x", "CX"), ("y", "CY"), ("z", "CZ"), ("rz(pi)", "CZ"), ("rx(-pi)", "CX")],
)
def test_conditional_paulis_become_feedback(
    to_ir: ToIR, gate: str, expected: str
) -> None:
    src = (
        "qubit[2] q; bit[2] c;\nc[0] = measure q[0];\nc[1] = measure q[1];\n"
        f"if (c[0]) {gate} q[1];"
    )
    circuit = stim_of(to_ir, src)
    assert circuit == stim.Circuit(f"M 0 1\nTICK\n{expected} rec[-2] 1")


def test_feedback_has_no_noise(to_ir: ToIR) -> None:
    src = "qubit[2] q; bit[1] c;\nc[0] = measure q[0];\nif (c[0]) x q[1];"
    assert stim_of(to_ir, src, "depolarizing:0.01") == stim.Circuit(
        "X_ERROR(0.01) 0\nM 0\nTICK\nCX rec[-1] 1"
    )


def test_feedback_corrects_the_state(to_ir: ToIR) -> None:
    # Measure a |+> qubit, then flip it back to |0> if the result was 1.
    src = (
        "qubit q; bit[2] c;\n"
        "h q; c[0] = measure q; if (c[0]) x q; c[1] = measure q;\n"
        "#pragma detector c[1]"
    )
    detectors = stim_of(to_ir, src).compile_detector_sampler().sample(200)
    assert not detectors.any()


# --- layers and TICKs ------------------------------------------------------------


def test_independent_ops_share_a_layer(to_ir: ToIR) -> None:
    assert stim_of(to_ir, "qubit[3] q;\nh q[0]; x q[1]; cx q[0], q[2];") == (
        stim.Circuit("H 0\nX 1\nTICK\nCX 0 2")
    )


def test_barrier_ends_the_layer(to_ir: ToIR) -> None:
    assert stim_of(to_ir, "qubit[2] q;\nh q[0]; barrier; h q[1];") == (
        stim.Circuit("H 0\nTICK\nH 1")
    )


def test_barriers_never_make_empty_layers(to_ir: ToIR) -> None:
    src = "qubit[2] q;\nbarrier; h q[0]; barrier; barrier q; h q[0];"
    assert stim_of(to_ir, src) == stim.Circuit("H 0\nTICK\nH 0")


def test_detectors_do_not_affect_layers(to_ir: ToIR) -> None:
    src = (
        "qubit[2] q; bit[2] c;\nc[0] = measure q[0];\n"
        "#pragma detector c[0]\nc[1] = measure q[1];"
    )
    assert stim_of(to_ir, src) == stim.Circuit("M 0\nDETECTOR rec[-1]\nM 1")
