from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest

from ftqasm import ir
from ftqasm.cli import ERROR_EXIT_CODE, main
from ftqasm.detectors import (
    InferenceError,
    ensure_detectors,
    gf2_null_space,
    gf2_rank,
    infer_detectors,
    needs_inference,
)
from ftqasm.testing import PASS, run_file

EXAMPLES = Path(__file__).parent.parent / "examples"
ToIR = Callable[[str], ir.Circuit]
WITH_DETECTORS = sorted(
    p for p in EXAMPLES.glob("*.qasm") if "#pragma detector" in p.read_text()
)


def without_detectors(text: str) -> str:
    return "\n".join(
        line
        for line in text.splitlines()
        if not line.strip().startswith("#pragma detector")
    )


def detector_matrix(records: list[tuple[int, ...]], m: int) -> np.ndarray:
    matrix = np.zeros((len(records), m), dtype=np.uint8)
    for i, rs in enumerate(records):
        for r in rs:
            matrix[i, r] ^= 1
    return matrix


def same_span(a: np.ndarray, b: np.ndarray) -> bool:
    return gf2_rank(a) == gf2_rank(b) == gf2_rank(np.vstack([a, b]))


# --- the plan's tests ------------------------------------------------------------


def test_every_example_with_detectors_is_covered() -> None:
    names = {p.name for p in WITH_DETECTORS}
    assert {"rep_code_d3.qasm", "rep_code_d5.qasm", "surface_d3.qasm"} <= names


@pytest.mark.parametrize("path", WITH_DETECTORS, ids=lambda p: p.name)
def test_inferred_detectors_span_the_hand_written_ones(to_ir: ToIR, path: Path) -> None:
    text = path.read_text()
    hand = [op.records for op in to_ir(text).ops if isinstance(op, ir.Detector)]
    inference = infer_detectors(to_ir(without_detectors(text)))
    m = inference.circuit.num_measurements
    assert same_span(
        detector_matrix(hand, m), detector_matrix(list(inference.detectors), m)
    )
    assert len(inference.detectors) == len(hand)  # both are bases


@pytest.mark.parametrize("path", WITH_DETECTORS, ids=lambda p: p.name)
def test_inferred_circuits_pass_expect_deterministic(
    tmp_path: Path, path: Path
) -> None:
    stripped = tmp_path / path.name
    stripped.write_text(without_detectors(path.read_text()))
    outcomes = [o for o in run_file(stripped) if o.assertion == "expect deterministic"]
    assert [(o.status, o.reason) for o in outcomes] == [(PASS, "")]


# --- what is inferred ------------------------------------------------------------


def test_rep_code_d3_infers_exactly_the_hand_written_detectors(to_ir: ToIR) -> None:
    text = without_detectors((EXAMPLES / "rep_code_d3.qasm").read_text())
    inference = infer_detectors(to_ir(text))
    assert inference.detectors == (
        (0,),
        (1,),
        (0, 2),
        (1, 3),
        (2, 4),
        (3, 5),
        (4, 6, 7),
        (5, 7, 8),
    )
    # 9 deterministic parities: the 8 detectors and the logical observable m[0].
    assert (inference.null_space_dimension, inference.observable_dimension) == (9, 1)


def test_surface_code_infers_z_and_x_detectors(to_ir: ToIR) -> None:
    text = without_detectors((EXAMPLES / "surface_d3.qasm").read_text())
    inference = infer_detectors(to_ir(text))
    # Round 0: 4 Z syndromes. Rounds 1-2: 8 comparisons each. End: 4 boundaries.
    assert len(inference.detectors) == 4 + 8 + 8 + 4
    sizes = sorted(len(d) for d in inference.detectors)
    assert sizes == [1] * 4 + [2] * 16 + [3, 3, 5, 5]


def test_bell_pair_uses_a_boundary_candidate(to_ir: ToIR) -> None:
    text = without_detectors((EXAMPLES / "bell.qasm").read_text())
    assert infer_detectors(to_ir(text)).detectors == ((0, 1),)


def test_detectors_are_placed_after_their_last_measurement(to_ir: ToIR) -> None:
    src = "qubit[2] q; bit[2] c;\nh q[0];\ncx q[0], q[1];\nc[0] = measure q[0];\n"
    src += "c[1] = measure q[1];\nx q[0];\n"
    ops = infer_detectors(to_ir(src)).circuit.ops
    kinds = [type(op).__name__ for op in ops]
    assert kinds == ["Gate", "Gate", "Measure", "Measure", "Detector", "Gate"]
    assert ops[4].records == (0, 1)
    assert ops[4].origin == ir.Origin(5, 1)


def test_missing_observable_is_reported(to_ir: ToIR) -> None:
    text = (EXAMPLES / "rep_code_d3.qasm").read_text()
    text = without_detectors(text).replace("#pragma observable 0 m[0]", "")
    with pytest.raises(InferenceError) as exc:
        infer_detectors(to_ir(text))
    assert str(exc.value) == (
        "found local detectors for 8 of 9 deterministic parities; 1 remaining "
        "parity(ies) have no local detector: {rec[6] (line 41)}. Declare them with "
        "#pragma detector, or with #pragma observable if they are logical observables."
    )


def test_non_local_parity_is_reported_not_guessed(to_ir: ToIR) -> None:
    # A GHZ state: c[0]^c[1] and c[1]^c[2] are deterministic. q[1] counts as an
    # ancilla, but its only candidates are c[1] alone and c[1]^c[0]^c[2], which are
    # random. Inference reports the gap instead of inventing detectors.
    src = "qubit[3] q; bit[3] c;\nh q[0]; cx q[0], q[1]; cx q[1], q[2];\n"
    src += "c[1] = measure q[1];\nc[0] = measure q[0];\nc[2] = measure q[2];\n"
    with pytest.raises(InferenceError, match="0 of 2 deterministic parities"):
        infer_detectors(to_ir(src))


def test_non_clifford_cannot_be_inferred(to_ir: ToIR) -> None:
    src = "qubit q; bit[1] c;\nt q;\nc[0] = measure q;\n"
    with pytest.raises(InferenceError, match="cannot simulate the circuit: line 2"):
        infer_detectors(to_ir(src))


def test_needs_inference(to_ir: ToIR) -> None:
    assert not needs_inference(to_ir("qubit q;\nh q;"))  # no measurements
    assert needs_inference(to_ir("qubit q; bit[1] c;\nc[0] = measure q;"))
    with_detector = "qubit q; bit[1] c;\nc[0] = measure q;\n#pragma detector c[0]"
    circuit = to_ir(with_detector)
    assert not needs_inference(circuit)
    assert ensure_detectors(circuit) == (circuit, 0)


# --- GF(2) helpers ---------------------------------------------------------------


def test_gf2_rank_and_null_space() -> None:
    rng = np.random.default_rng(1)
    matrix = rng.integers(0, 2, size=(6, 10), dtype=np.uint8)
    matrix[5] = matrix[0] ^ matrix[1]  # one dependent row
    rank = gf2_rank(matrix)
    assert rank == 5
    basis = gf2_null_space(matrix)
    assert len(basis) == 10 - rank
    for v in basis:
        assert not (matrix @ v & 1).any()
    assert gf2_rank(np.array(basis)) == len(basis)


# --- the pipeline ----------------------------------------------------------------


def test_compile_infers_detectors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "bell.qasm"
    path.write_text(without_detectors((EXAMPLES / "bell.qasm").read_text()))
    assert main(["compile", str(path), "--target", "stim"]) == 0
    captured = capsys.readouterr()
    assert (
        captured.err
        == f"{path}: note: no #pragma detector lines; inferred 1 detectors\n"
    )
    assert "DETECTOR rec[-2] rec[-1]" in captured.out


def test_compile_reports_inference_failure(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "t.qasm"
    path.write_text("qubit q; bit[1] c;\nt q;\nc[0] = measure q;\n")
    assert main(["compile", str(path), "--target", "ir"]) == ERROR_EXIT_CODE
    assert capsys.readouterr().err.startswith(
        f"{path}: error: cannot infer detectors: cannot simulate the circuit"
    )


def test_qasm3_target_does_not_infer(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "t.qasm"
    path.write_text("qubit q; bit[1] c;\nt q;\nc[0] = measure q;\n")
    assert main(["compile", str(path), "--target", "qasm3"]) == 0
    assert capsys.readouterr().err == ""


def test_equivalent_accepts_an_inferred_side(tmp_path: Path) -> None:
    stripped = tmp_path / "rep.qasm"
    text = without_detectors((EXAMPLES / "rep_code_d3.qasm").read_text())
    other = (EXAMPLES / "rep_code_d3_unrolled.qasm").resolve()
    stripped.write_text(text.replace("rep_code_d3_unrolled.qasm", str(other)))
    outcomes = [
        o for o in run_file(stripped) if o.assertion.startswith("expect equivalent")
    ]
    assert [(o.status, o.reason) for o in outcomes] == [(PASS, "")]
