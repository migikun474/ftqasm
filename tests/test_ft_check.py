from collections.abc import Callable
from pathlib import Path

import pytest
import stim

from ftqasm import ft_check, ir
from ftqasm.cli import ERROR_EXIT_CODE, main
from ftqasm.ft_check import (
    Fault,
    FtCheckError,
    check_ft,
    checkpoint,
    circuit_distance,
    effective_weights,
    exhaustive_distance,
    fault_circuit,
    propagate,
    short_logical_symptoms,
    single_faults,
)
from ftqasm.testing import FAIL, PASS, run_file

EXAMPLES = Path(__file__).parent.parent / "examples"
ToIR = Callable[[str], ir.Circuit]

BAD = (EXAMPLES / "bad_hook_order.qasm").read_text()
# The paper's fix applied to the bad file: Z stabilizers go top right, bottom
# right, top left, bottom left, i.e. steps 2 and 3 of the Z CNOTs swap.
STEP_2_Z = "cx d1, z0; cx d3, z1; cx d5, z3;"
STEP_3_Z = "cx d5, z0; cx d7, z1; cx d3, z2;"
FIXED = (
    BAD.replace(STEP_2_Z, "<step 2>")
    .replace(STEP_3_Z, STEP_2_Z)
    .replace("<step 2>", STEP_3_Z)
)

SMALL = (
    "qubit[2] q; bit[2] c;\n"
    "reset q[0];\n"
    "h q[0];\n"
    "cx q[0], q[1];\n"
    "c[0] = measure q[0];\n"
    "if (c[0]) x q[1];\n"
    "c[1] = measure q[1];\n"
    "#pragma detector c[1]\n"
    "#pragma observable 0 c[0]\n"
)


def bad_line(text: str) -> int:
    """The first line of bad_hook_order.qasm that contains `text`."""
    return next(i for i, line in enumerate(BAD.splitlines(), 1) if text in line)


# The two calls of `extract`: round 0, then the loop for rounds 1 and 2.
CALLS = [
    i
    for i, line in enumerate(BAD.splitlines(), 1)
    if line.strip().startswith("extract d[0]")
]


# --- the fault model -------------------------------------------------------------


def test_fault_circuit_tags_every_fault_location(to_ir: ToIR) -> None:
    assert fault_circuit(to_ir(SMALL)) == stim.Circuit(
        """
        R 0
        DEPOLARIZE1[op0](0.001) 0
        H 0
        DEPOLARIZE1[op1](0.001) 0
        CX 0 1
        DEPOLARIZE2[op2](0.001) 0 1
        M[op3](0.001) 0
        DEPOLARIZE1[op3](0.001) 0
        CX rec[-1] 1
        DEPOLARIZE1[op4](0.001) 1
        M[op5](0.001) 1
        DEPOLARIZE1[op5](0.001) 1
        DETECTOR rec[-1]
        OBSERVABLE_INCLUDE(0) rec[-2]
        """
    )


def test_single_faults(to_ir: ToIR) -> None:
    faults = single_faults(to_ir(SMALL))
    per_op = [sum(f.op_index == k for f in faults) for k in range(6)]
    # reset 3, h 3, cx 15, measure 3 + flip, feedback x 3, measure 3 + flip
    assert per_op == [3, 3, 15, 4, 3, 4]
    assert Fault(3, flips_result=True) in faults


def test_fault_labels(to_ir: ToIR) -> None:
    circuit = to_ir(SMALL)
    cx, measure = circuit.ops[2], circuit.ops[3]
    assert Fault(2, ((1, "X"),)).label(cx) == "I⊗X"
    assert Fault(2, ((0, "Y"), (1, "Z"))).label(cx) == "Y⊗Z"
    assert Fault(3, flips_result=True).label(measure) == "flipped result"
    assert Fault(3, ((0, "Z"),)).label(measure) == "Z"


def test_checkpoint_is_just_before_the_next_measurements(to_ir: ToIR) -> None:
    circuit = to_ir((EXAMPLES / "rep_code_d3.qasm").read_text())
    kinds = [type(op).__name__ for op in circuit.ops[:12]]
    assert kinds[:8] == ["Reset"] * 2 + ["Gate"] * 4 + ["Measure"] * 2
    # Round 0 is ops 0-9; its measurements are ops 6-7.
    assert [checkpoint(circuit, k) for k in range(6)] == [5] * 6
    assert checkpoint(circuit, 6) == 6  # then measure 7 follows
    assert checkpoint(circuit, 7) == 15  # the next round's measurements start at 16
    assert checkpoint(circuit, len(circuit.ops) - 1) == len(circuit.ops) - 1


# --- check (a) -------------------------------------------------------------------


def test_silent_logical_flip_is_reported(to_ir: ToIR) -> None:
    # Nothing checks c[0], so flipping its result flips the observable silently.
    src = (
        "qubit q; bit[1] c;\nh q;\nh q;\nc[0] = measure q;\n#pragma observable 0 c[0]\n"
    )
    report = check_ft(to_ir(src))
    messages = [(w.origin.line, w.message) for w in report.warnings]
    assert (
        4,
        "one fault after this measurement (flipped result) flips logical observable "
        "0 and no detector",
    ) in messages
    assert (
        2,
        "one fault after this h (Y or Z) flips logical observable 0 and no detector",
    ) in messages
    assert report.distance is not None and report.distance.value == 1


def test_examples_have_no_silent_faults(to_ir: ToIR) -> None:
    for name in ["rep_code_d3", "rep_code_d5", "surface_d3", "bad_hook_order"]:
        circuit = to_ir((EXAMPLES / f"{name}.qasm").read_text())
        silent = ft_check.undetected_logical_faults(circuit, fault_circuit(circuit))
        assert silent == [], name


# --- distance --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("dem", "expected"),
    [
        ("error(0.1) L0", 1),
        ("error(0.1) D0 L0\nerror(0.1) D0", 2),
        ("error(0.1) D0 L0\nerror(0.1) D0 D1\nerror(0.1) D1", 3),
        ("error(0.1) D0 L0\nerror(0.1) D0 D1\nerror(0.1) D1 D2\nerror(0.1) D2", 4),
        (
            "error(0.1) D0 L0\nerror(0.1) D0 D1\nerror(0.1) D1 D2\n"
            "error(0.1) D2 D3\nerror(0.1) D3",
            None,
        ),
        ("error(0.1) D0\nerror(0.1) D0 D1", None),  # no observable
    ],
)
def test_exhaustive_distance(dem: str, expected: int | None) -> None:
    assert exhaustive_distance(stim.DetectorErrorModel(dem)) == expected


@pytest.mark.parametrize(
    ("name", "distance"),
    [("rep_code_d3", 3), ("rep_code_d5", 5), ("surface_d3", 3), ("bad_hook_order", 2)],
)
def test_distance_of_examples(to_ir: ToIR, name: str, distance: int) -> None:
    circuit = to_ir((EXAMPLES / f"{name}.qasm").read_text())
    result = circuit_distance(circuit, fault_circuit(circuit))
    assert result.value == distance
    assert result.cross_checked
    # The exhaustive search only goes up to 4 faults.
    assert result.exhaustive == (distance if distance <= 4 else None)


def test_distance_cross_check_fails_loudly(
    to_ir: ToIR, monkeypatch: pytest.MonkeyPatch
) -> None:
    circuit = to_ir((EXAMPLES / "rep_code_d3.qasm").read_text())
    monkeypatch.setattr(ft_check, "exhaustive_distance", lambda dem: 2)
    with pytest.raises(FtCheckError) as exc:
        circuit_distance(circuit, fault_circuit(circuit))
    assert str(exc.value) == (
        "distance cross-check failed: Stim's search found 3, the exhaustive search "
        "over up to 4 faults found 2"
    )


# --- check (b) -------------------------------------------------------------------


def test_hook_error_leaves_two_data_qubits(to_ir: ToIR) -> None:
    # An X on the ancilla after 2 of its 4 CNOTs spreads to the last two data qubits.
    src = "qubit[4] d; qubit a;\nreset a;\nh a;\n"
    src += "cx a, d[0];\ncx a, d[1];\ncx a, d[2];\ncx a, d[3];\n"
    circuit = to_ir(src)
    prop = propagate(circuit, (0, 1, 2, 3))
    i = prop.faults.index(Fault(3, ((4, "X"),)))  # op 3 is `cx a, d[1]`
    assert prop.data_x[i].tolist() == [False, False, True, True]
    assert prop.data_weight[i] == 2


def test_effective_weight_ignores_stabilizers(to_ir: ToIR) -> None:
    circuit = to_ir((EXAMPLES / "surface_d3.qasm").read_text())
    prop = propagate(circuit, circuit.data_qubits)
    # An X on ancilla x0 right after its first H spreads to all of X0 X1 X3 X4,
    # which is the stabilizer itself: weight 4, but it changes nothing.
    first_h = next(k for k, op in enumerate(circuit.ops) if isinstance(op, ir.Gate))
    x0 = circuit.ops[first_h].qubits[0]
    i = prop.faults.index(Fault(first_h, ((x0, "X"),)))
    assert prop.data_weight[i] == 4
    assert effective_weights(circuit, prop, [i]) == {i: 0}


def test_short_logical_symptoms() -> None:
    dem = stim.DetectorErrorModel(
        "error(0.1) D0 L0\nerror(0.1) D0\nerror(0.1) D1 D2\nerror(0.1) L1"
    )
    assert short_logical_symptoms(dem, below=2) == {(0, 2)}
    assert short_logical_symptoms(dem, below=3) == {(0, 2), (1, 1), (1, 0)}


def test_correct_order_has_no_warnings(to_ir: ToIR) -> None:
    for text in [(EXAMPLES / "surface_d3.qasm").read_text(), FIXED]:
        report = check_ft(to_ir(text))
        assert report.warnings == ()
        assert report.notes == ()
        assert report.distance is not None and report.distance.value == 3


def test_fixed_variant_differs_only_in_the_z_order() -> None:
    changed = [
        (a, b)
        for a, b in zip(BAD.splitlines(), FIXED.splitlines(), strict=True)
        if a != b
    ]
    assert changed == [
        (STEP_2_Z.join(["    ", ""]), STEP_3_Z.join(["    ", ""])),
        (STEP_3_Z.join(["    ", ""]), STEP_2_Z.join(["    ", ""])),
    ]


def test_bad_order_warns_at_the_hook_cnots(to_ir: ToIR) -> None:
    report = check_ft(to_ir(BAD))
    assert report.distance is not None and report.distance.value == 2
    call = CALLS[0]
    body = bad_line(STEP_2_Z)
    by_place = {
        (w.origin.gates[-1].line, w.origin.gates[-1].col): w for w in report.warnings
    }
    # z0's and z1's second CNOTs: a Z on the ancilla after them reaches two
    # horizontally aligned data qubits, as Tomita & Svore describe.
    for col in (5, 16):
        warning = by_place[(body, col)]
        assert (warning.origin.line, warning.origin.col) == (call, 1)
        assert "I⊗Z" in warning.message
        assert "flips 2 data qubits (weight 2 > 1); hook error?" in warning.message
        assert warning.message.endswith(
            f"(inside gate 'extract', line {body}, col {col}; called at lines "
            f"{CALLS[0]} and {CALLS[1]})"
        )


def test_check_b_is_skipped_without_its_pragmas(to_ir: ToIR) -> None:
    text = (EXAMPLES / "surface_d3.qasm").read_text()
    text = text.replace("#pragma data_qubits d\n", "")
    report = check_ft(to_ir(text))
    assert report.notes == ("check (b) skipped: needs #pragma data_qubits",)


def test_large_distance_note(to_ir: ToIR) -> None:
    src = "qubit[2] q;\nh q[0];\n#pragma data_qubits q\n#pragma code_distance 7\n"
    report = check_ft(to_ir(src))
    assert report.notes == (
        "check (b) only looks for logical errors of up to 4 faults",
        "distance not computed: the circuit has no #pragma observable",
    )


def test_non_clifford_circuit_is_an_error(to_ir: ToIR) -> None:
    with pytest.raises(FtCheckError, match="line 2: non-Clifford gate 't'"):
        check_ft(to_ir("qubit q;\nt q;\n"))


# --- ftqasm check --ft and the runner --------------------------------------------


def test_cli_reports_hooks_and_distance(capsys: pytest.CaptureFixture[str]) -> None:
    path = EXAMPLES / "bad_hook_order.qasm"
    assert main(["check", "--ft", str(path)]) == ERROR_EXIT_CODE
    captured = capsys.readouterr()
    assert captured.out == "distance: 2 (expected 3)\n"
    lines = captured.err.splitlines()
    assert lines and all(
        line.startswith(f"{path}:{CALLS[0]}:1: warning: one fault ") for line in lines
    )


def test_cli_passes_correct_circuit(capsys: pytest.CaptureFixture[str]) -> None:
    path = EXAMPLES / "surface_d3.qasm"
    assert main(["check", "--ft", str(path)]) == 0
    captured = capsys.readouterr()
    assert captured.out == f"distance: 3\n{path}: no dangerous single faults\n"
    assert captured.err == ""


def test_cli_without_ft_does_not_run_the_check(
    capsys: pytest.CaptureFixture[str],
) -> None:
    path = EXAMPLES / "bad_hook_order.qasm"
    assert main(["check", str(path)]) == 0
    assert capsys.readouterr().out == f"{path}: no errors\n"


def test_cli_reports_check_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "t.qasm"
    path.write_text("qubit q;\nt q;\n")
    assert main(["check", "--ft", str(path)]) == ERROR_EXIT_CODE
    assert capsys.readouterr().err.startswith(
        f"{path}: error: cannot check fault tolerance: line 2: non-Clifford gate 't'"
    )


def test_expect_distance_and_ft(tmp_path: Path) -> None:
    path = tmp_path / "bad.qasm"
    path.write_text(BAD + "#pragma expect distance 3\n#pragma expect ft\n")
    outcomes = {o.assertion: o for o in run_file(path)}
    assert outcomes["expect distance 2"].status == PASS
    wrong = outcomes["expect distance 3"]
    assert (wrong.status, wrong.reason) == (FAIL, "the circuit-level distance is 2")
    ft = outcomes["expect ft"]
    assert ft.status == FAIL
    assert ft.reason.startswith(f"line {CALLS[0]}: one fault after this cx")
    assert ft.reason.endswith("in all)")


def test_expect_distance_needs_an_observable(tmp_path: Path) -> None:
    path = tmp_path / "t.qasm"
    path.write_text("qubit q;\nh q;\n#pragma expect distance 1\n")
    (outcome,) = run_file(path)
    assert (outcome.status, outcome.reason) == (
        FAIL,
        "the circuit has no #pragma observable, so its distance is undefined",
    )
