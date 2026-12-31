import re
from pathlib import Path

import pytest
import stim

from ftqasm.cli import ERROR_EXIT_CODE, main
from ftqasm.testing import (
    FAIL,
    PASS,
    SKIP,
    Outcome,
    _error_rates,
    qasm_files,
    run_file,
)

EXAMPLES = Path(__file__).parent.parent / "examples"


def write(tmp_path: Path, name: str, text: str) -> Path:
    path = tmp_path / name
    path.write_text(text)
    return path


def run(tmp_path: Path, text: str) -> list[tuple[str, str]]:
    """(status, reason) for each expect pragma in `text`."""
    path = write(tmp_path, "test.qasm", text)
    return [(o.status, o.reason) for o in run_file(path)]


# --- the examples ----------------------------------------------------------------


@pytest.mark.parametrize("path", sorted(EXAMPLES.glob("*.qasm")), ids=lambda p: p.name)
def test_examples_have_no_failures(path: Path) -> None:
    outcomes = run_file(path)
    assert outcomes
    assert [o.format() for o in outcomes if o.status == FAIL] == []


# --- expect deterministic --------------------------------------------------------


def test_deterministic_passes(tmp_path: Path) -> None:
    src = "qubit[2] q; bit[2] c;\nh q[0]; cx q[0], q[1];\n"
    src += "c[0] = measure q[0]; c[1] = measure q[1];\n"
    src += "#pragma detector c[0] c[1]\n#pragma expect deterministic\n"
    assert run(tmp_path, src) == [(PASS, "")]


def test_deterministic_fails_on_a_random_detector(tmp_path: Path) -> None:
    src = "qubit q; bit[1] c;\nh q;\nc[0] = measure q;\n#pragma detector c[0]\n"
    src += "#pragma expect deterministic\n"
    ((status, reason),) = run(tmp_path, src)
    assert status == FAIL
    assert re.fullmatch(r"detector at line 4 fired in \d+/1000", reason)


def test_deterministic_fails_on_a_random_observable(tmp_path: Path) -> None:
    src = "qubit q; bit[1] c;\nh q;\nc[0] = measure q;\n#pragma observable 0 c[0]\n"
    src += "#pragma expect deterministic\n"
    ((status, reason),) = run(tmp_path, src)
    assert status == FAIL
    assert re.fullmatch(r"observable 0 \(line 4\) flipped in \d+/1000", reason)


def test_deterministic_fails_on_non_clifford(tmp_path: Path) -> None:
    assert run(tmp_path, "qubit q;\nt q;\n#pragma expect deterministic\n") == [
        (
            FAIL,
            "cannot simulate: line 2: non-Clifford gate 't' not supported by the stim "
            "target",
        )
    ]


def test_many_failures_are_shortened(tmp_path: Path) -> None:
    src = "qubit[5] q; bit[5] c;\n"
    for i in range(5):
        src += f"h q[{i}]; c[{i}] = measure q[{i}];\n#pragma detector c[{i}]\n"
    src += "#pragma expect deterministic\n"
    ((status, reason),) = run(tmp_path, src)
    assert status == FAIL
    assert reason.endswith(", ... (5 in all)")
    assert reason.count("detector at line") == 3


# --- expect qubits ---------------------------------------------------------------


def test_qubits(tmp_path: Path) -> None:
    src = "qubit[2] q; qubit a;\nh q[0];\n"
    src += "#pragma expect qubits 3\n#pragma expect qubits 2\n"
    assert run(tmp_path, src) == [(PASS, ""), (FAIL, "the program has 3 qubits")]
    assert run(tmp_path, "qubit q;\n#pragma expect qubits 2\n") == [
        (FAIL, "the program has 1 qubit")
    ]


# --- expect gateset --------------------------------------------------------------


def test_gateset_passes_for_inlined_gates(tmp_path: Path) -> None:
    src = "qubit[2] q;\ngate g a, b { h a; cx a, b; }\ng q[0], q[1];\n"
    src += "#pragma expect gateset h cx\n"
    assert run(tmp_path, src) == [(PASS, "")]


def test_gateset_fails_with_lines(tmp_path: Path) -> None:
    src = "qubit[2] q;\nh q[0];\nt q[0];\ncz q[0], q[1];\nt q[1];\n"
    src += "#pragma expect gateset h\n"
    assert run(tmp_path, src) == [
        (FAIL, "uses gates outside the set: t (line 3), cz (line 4)")
    ]


def test_gateset_rejects_non_builtin_names(tmp_path: Path) -> None:
    src = "qubit q;\nh q;\n#pragma expect gateset h measure zz_check\n"
    assert run(tmp_path, src) == [
        (
            FAIL,
            "not built-in gate(s): measure, zz_check; the flattened program only "
            "contains built-in gates",
        )
    ]


# --- expect equivalent: unitary programs (tableau comparison) --------------------


@pytest.mark.parametrize(
    ("mine", "theirs"),
    [
        ("h q[0]; h q[0];", "id q[0];"),
        ("rz(pi) q[0];", "z q[0];"),
        ("s q[0]; s q[0];", "z q[0];"),
        ("cx q[0], q[1];", "h q[1]; cz q[0], q[1]; h q[1];"),
        ("swap q[0], q[1];", "cx q[0], q[1]; cx q[1], q[0]; cx q[0], q[1];"),
        ("h q[0];", "h q[0]; barrier; x q[1]; x q[1];"),
    ],
)
def test_equivalent_unitaries_pass(tmp_path: Path, mine: str, theirs: str) -> None:
    write(tmp_path, "other.qasm", f"qubit[2] q;\n{theirs}\n")
    src = f"qubit[2] q;\n{mine}\n#pragma expect equivalent other.qasm\n"
    assert run(tmp_path, src) == [(PASS, "")]


def test_unitary_with_cnot_swapped_fails(tmp_path: Path) -> None:
    other = write(tmp_path, "other.qasm", "qubit[2] q;\nh q[0]; cx q[1], q[0];\n")
    src = "qubit[2] q;\nh q[0]; cx q[0], q[1];\n#pragma expect equivalent other.qasm\n"
    assert run(tmp_path, src) == [(FAIL, f"the Clifford unitaries differ from {other}")]


def test_unitary_qubit_counts_must_match(tmp_path: Path) -> None:
    other = write(tmp_path, "other.qasm", "qubit[3] q;\nh q[0];\n")
    src = "qubit[2] q;\nh q[0];\n#pragma expect equivalent other.qasm\n"
    assert run(tmp_path, src) == [
        (FAIL, f"different qubit counts: 2 here, 3 in {other}")
    ]


# --- expect equivalent: programs with measurements (error-model comparison) ------

ROUND = """\
qubit[2] d; qubit a; bit[1] syn; bit[2] m;
reset a;
{checks}
syn[0] = measure a;
m[0] = measure d[0];
m[1] = measure d[1];
#pragma detector syn[0]
#pragma detector m[0] m[1] syn[0]
#pragma observable 0 m[0]
"""
PLAIN = ROUND.format(checks="cx d[0], a;\ncx d[1], a;")
WITH_GATE = ROUND.format(
    checks="gate parity x, y, anc { cx x, anc; cx y, anc; }\n"
    "for int r in [0:0] { parity d[0], d[1], a; }"
)
SWAPPED = ROUND.format(checks="cx a, d[0];\ncx d[1], a;")


def test_equivalent_programs_written_differently_pass(tmp_path: Path) -> None:
    write(tmp_path, "other.qasm", PLAIN)
    assert run(tmp_path, WITH_GATE + "#pragma expect equivalent other.qasm\n") == [
        (PASS, "")
    ]


def test_program_with_one_cnot_swapped_fails(tmp_path: Path) -> None:
    other = write(tmp_path, "other.qasm", PLAIN)
    ((status, reason),) = run(
        tmp_path, SWAPPED + "#pragma expect equivalent other.qasm\n"
    )
    assert status == FAIL
    assert reason.startswith(
        f"the detector error models differ from {other} under depolarizing:0.001: "
        "error "
    )


def test_detector_counts_must_match(tmp_path: Path) -> None:
    fewer = PLAIN.replace("#pragma detector syn[0]\n", "")
    other = write(tmp_path, "other.qasm", fewer)
    assert run(tmp_path, PLAIN + "#pragma expect equivalent other.qasm\n") == [
        (FAIL, f"different numbers of detectors: 2 here, 1 in {other}")
    ]


def test_equivalent_resolves_paths_relative_to_the_file(tmp_path: Path) -> None:
    (tmp_path / "sub").mkdir()
    write(tmp_path / "sub", "other.qasm", PLAIN)
    assert run(tmp_path, PLAIN + "#pragma expect equivalent sub/other.qasm\n") == [
        (PASS, "")
    ]


def test_equivalent_reports_load_errors(tmp_path: Path) -> None:
    bad = write(tmp_path, "bad.qasm", "qubit q;\nfoo q;\n")
    missing = tmp_path / "missing.qasm"
    src = "qubit q;\n#pragma expect equivalent bad.qasm\n"
    src += "#pragma expect equivalent missing.qasm\n"
    assert run(tmp_path, src) == [
        (FAIL, f"cannot load {bad}: {bad}:2:1: unknown gate 'foo'"),
        (
            FAIL,
            f"cannot load {missing}: cannot read {missing}: No such file or directory",
        ),
    ]


def test_error_rates_combine_repeated_mechanisms() -> None:
    dem = stim.DetectorErrorModel("error(0.1) D0 D1\nerror(0.2) D1 D0\nerror(0.3) L0")
    rates = _error_rates(dem)
    assert rates[("D0", "D1")] == pytest.approx(0.1 * 0.8 + 0.2 * 0.9)
    assert rates[("L0",)] == pytest.approx(0.3)


# --- skips, loading and discovery ------------------------------------------------


def test_later_phase_assertions_are_skipped(tmp_path: Path) -> None:
    src = "qubit q;\n#pragma expect distance 3\n#pragma expect ft\n"
    assert run(tmp_path, src) == [(SKIP, "needs Phase 8"), (SKIP, "needs Phase 8")]


def test_file_that_does_not_load_fails(tmp_path: Path) -> None:
    path = write(tmp_path, "bad.qasm", "qubit q;\nh q[0];\n#pragma expect ft\n")
    assert run_file(path) == [
        Outcome(
            str(path),
            0,
            "load",
            FAIL,
            f"{path}:2:3: 'q' is a single qubit and cannot be indexed",
        )
    ]


def test_expects_inside_loops_are_found(tmp_path: Path) -> None:
    src = "qubit q;\nfor int r in [0:2] {\n  h q;\n  #pragma expect qubits 1\n}\n"
    assert run(tmp_path, src) == [(PASS, "")]


def test_file_without_expects_has_no_outcomes(tmp_path: Path) -> None:
    assert run(tmp_path, "qubit q;\nh q;\n") == []


def test_outcome_format() -> None:
    assert Outcome("a.qasm", 3, "expect qubits 2", PASS).format() == (
        "a.qasm:3: expect qubits 2: PASS"
    )
    assert Outcome("a.qasm", 4, "expect ft", SKIP, "needs Phase 8").format() == (
        "a.qasm:4: expect ft: SKIP (needs Phase 8)"
    )


def test_qasm_files(tmp_path: Path) -> None:
    write(tmp_path, "b.qasm", "")
    (tmp_path / "sub").mkdir()
    write(tmp_path / "sub", "a.qasm", "")
    write(tmp_path, "notes.txt", "")
    assert qasm_files(tmp_path) == [tmp_path / "b.qasm", tmp_path / "sub" / "a.qasm"]
    assert qasm_files(tmp_path / "b.qasm") == [tmp_path / "b.qasm"]


# --- ftqasm test -----------------------------------------------------------------


def test_cli_runs_examples(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["test", str(EXAMPLES)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert f"{EXAMPLES}/bell.qasm:15: expect deterministic: PASS" in out
    assert (
        f"{EXAMPLES}/rep_code_d3.qasm:56: expect distance 3: SKIP (needs Phase 8)"
        in out
    )
    assert re.fullmatch(r"\d+ passed, 0 failed, \d+ skipped", out[-1])


def test_cli_exits_with_error_on_failure(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(tmp_path, "a.qasm", "qubit q;\n#pragma expect qubits 1\n")
    write(tmp_path, "b.qasm", "qubit q;\n#pragma expect qubits 4\n#pragma expect ft\n")
    assert main(["test", str(tmp_path)]) == ERROR_EXIT_CODE
    assert capsys.readouterr().out.splitlines() == [
        f"{tmp_path}/a.qasm:2: expect qubits 1: PASS",
        f"{tmp_path}/b.qasm:2: expect qubits 4: FAIL (the program has 1 qubit)",
        f"{tmp_path}/b.qasm:3: expect ft: SKIP (needs Phase 8)",
        "1 passed, 1 failed, 1 skipped",
    ]


def test_cli_with_no_files(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["test", str(tmp_path)]) == ERROR_EXIT_CODE
    assert "no .qasm files found" in capsys.readouterr().err
