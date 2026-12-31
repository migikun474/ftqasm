import pytest

from ftqasm import ir
from ftqasm.lower import lower
from ftqasm.parser import parse
from ftqasm.semantic import analyze


def compile_source(src: str) -> ir.Circuit:
    """Parse, check and lower `src`, failing the test on any error."""
    program = parse(src).program
    analysis = analyze(program)
    assert analysis.errors == ()
    return lower(program, analysis)


@pytest.fixture
def to_ir():  # noqa: ANN201
    return compile_source
