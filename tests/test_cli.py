import pytest

from ftqasm.cli import NOT_IMPLEMENTED_EXIT_CODE, SUBCOMMANDS, main


def test_help_lists_all_subcommands(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    for name in ("parse", "check", "compile", "test"):
        assert name in out


@pytest.mark.parametrize("command", sorted(SUBCOMMANDS))
def test_subcommands_not_implemented(
    command: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main([command, "examples/"]) == NOT_IMPLEMENTED_EXIT_CODE
    assert "not implemented yet" in capsys.readouterr().err
