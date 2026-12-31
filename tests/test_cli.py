from pathlib import Path

import pytest

from ftqasm.cli import ERROR_EXIT_CODE, NOT_IMPLEMENTED_EXIT_CODE, main

EXAMPLES = Path(__file__).parent.parent / "examples"


def test_help_lists_all_subcommands(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    for name in ("parse", "check", "compile", "test"):
        assert name in out


def test_test_subcommand_not_implemented(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["test", "examples/"]) == NOT_IMPLEMENTED_EXIT_CODE
    assert "not implemented yet" in capsys.readouterr().err


def test_parse_prints_ast(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["parse", str(EXAMPLES / "bell.qasm")]) == 0
    out = capsys.readouterr().out
    assert out.startswith("Program @2:1  version='3.0'\n")
    assert "    Detector @13:1  bits=(c[0], c[1])" in out


def test_parse_reports_errors_with_location(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bad = tmp_path / "bad.qasm"
    bad.write_text("qubit[2] q;\nh q[0]\nx q[1];\n")
    assert main(["parse", str(bad)]) == ERROR_EXIT_CODE
    assert capsys.readouterr().err == f"{bad}:3:1: error: unexpected identifier 'x'\n"


def test_parse_reports_lex_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bad = tmp_path / "bad.qasm"
    bad.write_text("h $q;")
    assert main(["parse", str(bad)]) == ERROR_EXIT_CODE
    assert capsys.readouterr().err == f"{bad}:1:3: error: illegal character '$'\n"


def test_parse_prints_warnings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    src = tmp_path / "warn.qasm"
    src.write_text("#pragma frobnicate 3\n")
    assert main(["parse", str(src)]) == 0
    err = capsys.readouterr().err
    assert err == f"{src}:1:9: warning: unknown pragma 'frobnicate' ignored\n"


def test_parse_missing_file(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["parse", "no/such/file.qasm"]) == ERROR_EXIT_CODE
    assert "cannot read file" in capsys.readouterr().err


@pytest.mark.parametrize("path", sorted(EXAMPLES.glob("*.qasm")), ids=lambda p: p.name)
def test_check_passes_examples(path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["check", str(path)]) == 0
    assert capsys.readouterr().out == f"{path}: no errors\n"


def test_check_reports_every_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bad = tmp_path / "bad.qasm"
    bad.write_text("qubit[2] q;\ncx q[0], q[0];\nh q[2];\n")
    assert main(["check", str(bad)]) == ERROR_EXIT_CODE
    assert capsys.readouterr().err == (
        f"{bad}:2:10: error: qubit q[0] is used twice in one gate call\n"
        f"{bad}:3:3: error: index 2 is out of range for 'q', which has 2 qubits\n"
    )


def test_check_reports_parse_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bad = tmp_path / "bad.qasm"
    bad.write_text("qubit q\n")
    assert main(["check", str(bad)]) == ERROR_EXIT_CODE
    assert capsys.readouterr().err == f"{bad}:2:1: error: unexpected end of file\n"


def test_compile_ir(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["compile", str(EXAMPLES / "bell.qasm"), "--target", "ir"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "# qubits: 0=q[0] 1=q[1]",
        "# measurements: 2",
        "h 0                                  @8:1",
        "cx 0, 1                              @9:1",
        "measure 0 -> rec[0] (c[0])           @10:1",
        "measure 1 -> rec[1] (c[1])           @11:1",
        "detector rec[0] rec[1]               @13:1",
    ]


def test_compile_needs_a_target(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["compile", str(EXAMPLES / "bell.qasm")])
    assert exc.value.code == 2
    assert "--target" in capsys.readouterr().err


def test_compile_reports_semantic_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bad = tmp_path / "bad.qasm"
    bad.write_text("qubit q;\nfoo q;\n")
    assert main(["compile", str(bad), "--target", "ir"]) == ERROR_EXIT_CODE
    assert capsys.readouterr().err == f"{bad}:2:1: error: unknown gate 'foo'\n"


def test_compile_stim_with_noise(capsys: pytest.CaptureFixture[str]) -> None:
    path = str(EXAMPLES / "bell.qasm")
    assert (
        main(["compile", path, "--target", "stim", "--noise", "depolarizing:0.01"]) == 0
    )
    assert capsys.readouterr().out.splitlines()[:2] == ["H 0", "DEPOLARIZE1(0.01) 0"]


def test_compile_qasm3(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["compile", str(EXAMPLES / "bell.qasm"), "--target", "qasm3"]) == 0
    assert capsys.readouterr().out.startswith("OPENQASM 3.0;\n")


def test_compile_stim_reports_unsupported_gates(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bad = tmp_path / "bad.qasm"
    bad.write_text("qubit q;\nh q;\nt q;\n")
    assert main(["compile", str(bad), "--target", "stim"]) == ERROR_EXIT_CODE
    assert capsys.readouterr().err == (
        f"{bad}:3:1: error: non-Clifford gate 't' not supported by the stim target\n"
    )


def test_compile_bad_noise_spec(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["compile", "x.qasm", "--target", "stim", "--noise", "depolarizing:2"])
    assert exc.value.code == 2
    assert "must be between 0 and 0.75" in capsys.readouterr().err


def test_noise_needs_stim_target(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["compile", "x.qasm", "--target", "ir", "--noise", "depolarizing:0.1"])
    assert exc.value.code == 2
    assert "--noise only applies to --target stim" in capsys.readouterr().err
