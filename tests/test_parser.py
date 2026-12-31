import io
from pathlib import Path

import ply.yacc as yacc
import pytest

from ftqasm import ast
from ftqasm import parser as parser_module
from ftqasm.ast import (
    Barrier,
    BinOp,
    BitDecl,
    BitRef,
    Detector,
    ExpectDeterministic,
    ExpectDistance,
    ExpectEquivalent,
    ExpectFt,
    ExpectGateset,
    ExpectQubits,
    For,
    GateCall,
    GateDef,
    If,
    Include,
    Measure,
    Name,
    Number,
    Observable,
    Pi,
    Program,
    QubitDecl,
    Ref,
    Reset,
    UnaryOp,
    format_ast,
    source,
)
from ftqasm.lexer import LexError
from ftqasm.parser import ParseError, ParseWarning, parse

EXAMPLES = Path(__file__).parent.parent / "examples"


def statements(src: str) -> tuple[ast.Statement, ...]:
    return parse(src).program.statements


def only(src: str) -> ast.Statement:
    (stmt,) = statements(src)
    return stmt


def expr(text: str) -> ast.Expr:
    """The single parameter of `rz(<text>) q;`."""
    stmt = only(f"rz({text}) q;")
    assert isinstance(stmt, GateCall)
    (param,) = stmt.params
    return param


def parse_error(src: str) -> ParseError:
    with pytest.raises(ParseError) as exc:
        parse(src)
    return exc.value


# --- grammar and examples --------------------------------------------------------


def test_grammar_has_no_conflicts() -> None:
    log = io.StringIO()
    yacc.yacc(
        module=parser_module,
        write_tables=False,
        debug=False,
        errorlog=yacc.PlyLogger(log),
    )
    assert "conflict" not in log.getvalue()


@pytest.mark.parametrize("path", sorted(EXAMPLES.glob("*.qasm")), ids=lambda p: p.name)
def test_every_example_parses_without_warnings(path: Path) -> None:
    assert parse(path.read_text()).warnings == ()


def test_bell_ast() -> None:
    program = parse((EXAMPLES / "bell.qasm").read_text()).program
    q0 = Ref("q", Number(0, line=8, col=5), line=8, col=3)
    assert program.version == "3.0"
    assert (program.line, program.col) == (2, 1)
    assert program.statements[0] == Include("stdgates.inc", line=3, col=1)
    assert program.statements[1] == QubitDecl("q", 2, line=5, col=1)
    assert program.statements[3] == GateCall("h", (), (q0,), line=8, col=1)
    assert program.statements[-4] == Detector(
        (BitRef("c", 0, line=13, col=18), BitRef("c", 1, line=13, col=23)),
        line=13,
        col=1,
    )


# --- each construct --------------------------------------------------------------


def test_header_is_optional() -> None:
    assert parse("qubit q;").program.version is None
    assert parse("OPENQASM 3;").program.version == "3"


def test_declarations() -> None:
    assert statements("qubit[3] d; qubit q; bit[2] c; bit b;") == (
        QubitDecl("d", 3, line=1, col=1),
        QubitDecl("q", None, line=1, col=13),
        BitDecl("c", 2, line=1, col=22),
        BitDecl("b", None, line=1, col=32),
    )


def test_gate_call_with_params_and_several_qubits() -> None:
    stmt = only("cu(pi, 0.5) q[0], r;")
    assert stmt == GateCall(
        "cu",
        (Pi(line=1, col=4), Number(0.5, line=1, col=8)),
        (Ref("q", Number(0, line=1, col=15), line=1, col=13), Ref("r", line=1, col=19)),
        line=1,
        col=1,
    )


def test_gate_call_with_empty_params() -> None:
    assert only("h() q;") == GateCall(
        "h", (), (Ref("q", line=1, col=5),), line=1, col=1
    )


def test_gate_definition_with_parameters() -> None:
    stmt = only("gate syn(theta, phi) a, b {\n  rz(theta / 2) a;\n  cx a, b;\n}")
    assert isinstance(stmt, GateDef)
    assert (stmt.name, stmt.params, stmt.qubits) == (
        "syn",
        ("theta", "phi"),
        ("a", "b"),
    )
    assert [call.name for call in stmt.body] == ["rz", "cx"]
    assert source(stmt.body[0].params[0]) == "theta / 2"
    assert (stmt.body[1].line, stmt.body[1].col) == (3, 3)


def test_gate_definition_without_parameters_or_body() -> None:
    assert only("gate noop a {}") == GateDef("noop", (), ("a",), (), line=1, col=1)
    assert only("gate noop() a {}") == GateDef("noop", (), ("a",), (), line=1, col=1)


def test_measure_reset_barrier() -> None:
    measure, reset, barrier, bare = statements(
        "c[1] = measure q[0]; reset q[2]; barrier q[0], q[1]; barrier;"
    )
    assert isinstance(measure, Measure)
    assert (source(measure.bit), source(measure.qubit)) == ("c[1]", "q[0]")
    assert (measure.line, measure.col) == (1, 1)
    assert isinstance(reset, Reset) and source(reset.qubit) == "q[2]"
    assert isinstance(barrier, Barrier)
    assert [source(r) for r in barrier.qubits] == ["q[0]", "q[1]"]
    assert bare == Barrier((), line=1, col=54)


@pytest.mark.parametrize("cond", ["c[0]", "c[0] == 1", "c[0]==1"])
def test_if(cond: str) -> None:
    stmt = only(f"if ({cond}) x q[1];")
    assert isinstance(stmt, If)
    assert source(stmt.bit) == "c[0]"
    (body,) = stmt.body
    assert isinstance(body, GateCall) and body.name == "x"


def test_if_with_block_body() -> None:
    # Allowed by the grammar; Phase 3 reports a body that is not one gate call.
    stmt = only("if (c[0]) { x q; z q; }")
    assert isinstance(stmt, If)
    assert [s.name for s in stmt.body] == ["x", "z"]


def test_if_only_accepts_equals_one() -> None:
    err = parse_error("if (c[0] == 0) x q;")
    assert (err.line, err.col) == (1, 13)
    assert err.message == "only '== 1' is supported in an if condition, not '== 0'"


def test_for_loop() -> None:
    stmt = only("for int r in [0:2] { h q[r]; }")
    assert isinstance(stmt, For)
    assert (stmt.var, stmt.start, stmt.end) == ("r", 0, 2)
    (call,) = stmt.body
    assert source(call.qubits[0]) == "q[r]"


def test_for_loop_negative_bounds_and_empty_body() -> None:
    assert only("for int i in [-1:1] {}") == For("i", -1, 1, (), line=1, col=1)


def test_nested_for_loops() -> None:
    src = """
for int r in [0:2] {
    for int i in [0:1] {
        cx d[i], a[i];
        #pragma detector s[0]@r s[0]@r-1
    }
    s[0] = measure a[0];
}
"""
    outer = only(src)
    assert isinstance(outer, For) and outer.var == "r"
    inner, measure = outer.body
    assert isinstance(inner, For) and inner.var == "i"
    assert (inner.line, inner.col) == (3, 5)
    assert isinstance(measure, Measure)
    call, detector = inner.body
    assert source(call.qubits[0]) == "d[i]"
    assert detector == Detector(
        (
            BitRef("s", 0, "r", 0, line=5, col=26),
            BitRef("s", 0, "r", 1, line=5, col=33),
        ),
        line=5,
        col=9,
    )


def test_comments_are_ignored_by_parser() -> None:
    assert statements("// a\nqubit q; /* b\n c */ h q;") == (
        QubitDecl("q", None, line=2, col=1),
        GateCall("h", (), (Ref("q", line=3, col=9),), line=3, col=7),
    )


# --- expressions -----------------------------------------------------------------


def test_precedence_unary_minus_binds_tightest() -> None:
    e = expr("-pi/2*3")
    assert e == BinOp(
        "*",
        BinOp(
            "/",
            UnaryOp("-", Pi(line=1, col=5), line=1, col=4),
            Number(2, line=1, col=8),
            line=1,
            col=4,
        ),
        Number(3, line=1, col=10),
        line=1,
        col=4,
    )
    assert source(e) == "-pi / 2 * 3"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1 + 2 * 3", "1 + 2 * 3"),
        ("(1 + 2) * 3", "(1 + 2) * 3"),
        ("1 - 2 - 3", "1 - 2 - 3"),  # left-associative
        ("1 - (2 - 3)", "1 - (2 - 3)"),
        ("pi / 2 / 2", "pi / 2 / 2"),
        ("--theta", "--theta"),
        ("-(pi + 1)", "-(pi + 1)"),
        ("1.5e-3 * theta", "0.0015 * theta"),
    ],
)
def test_expression_structure(text: str, expected: str) -> None:
    assert source(expr(text)) == expected


def test_left_associativity_tree() -> None:
    e = expr("1 - 2 - 3")
    assert isinstance(e, BinOp) and isinstance(e.left, BinOp)
    assert e.right == Number(3, line=1, col=12)


def test_parameter_names() -> None:
    assert expr("theta") == Name("theta", line=1, col=4)


# --- pragmas ---------------------------------------------------------------------


def test_detector_pragma() -> None:
    stmt = only("#pragma detector c[0] c[1]@r c[2]@r-1, c[3]@round-2")
    assert stmt == Detector(
        (
            BitRef("c", 0, line=1, col=18),
            BitRef("c", 1, "r", 0, line=1, col=23),
            BitRef("c", 2, "r", 1, line=1, col=30),
            BitRef("c", 3, "round", 2, line=1, col=40),
        ),
        line=1,
        col=1,
    )


def test_observable_pragma() -> None:
    assert only("#pragma observable 1 m[0] m[2]") == Observable(
        1,
        (BitRef("m", 0, line=1, col=22), BitRef("m", 2, line=1, col=27)),
        line=1,
        col=1,
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("deterministic", ExpectDeterministic(line=1, col=1)),
        ("qubits 5", ExpectQubits(5, line=1, col=1)),
        ("gateset h cx measure", ExpectGateset(("h", "cx", "measure"), line=1, col=1)),
        (
            "equivalent other/bell_v2.qasm",
            ExpectEquivalent("other/bell_v2.qasm", line=1, col=1),
        ),
        ("distance 3", ExpectDistance(3, line=1, col=1)),
        ("ft", ExpectFt(line=1, col=1)),
    ],
)
def test_expect_pragmas(text: str, expected: ast.Expect) -> None:
    assert only(f"#pragma expect {text}") == expected


def test_unknown_pragma_is_a_warning() -> None:
    result = parse("qubit q;\n  #pragma  frobnicate 3\nh q;")
    assert [type(s) for s in result.program.statements] == [QubitDecl, GateCall]
    assert result.warnings == (
        ParseWarning(2, 12, "unknown pragma 'frobnicate' ignored"),
    )


def test_empty_pragma_is_a_warning() -> None:
    assert parse("#pragma\n").warnings == (ParseWarning(1, 1, "empty #pragma ignored"),)


def test_unknown_pragma_as_if_body_leaves_empty_body() -> None:
    stmt = only("if (c[0]) #pragma nothing\n")
    assert isinstance(stmt, If) and stmt.body == ()


@pytest.mark.parametrize(
    ("src", "col", "message"),
    [
        (
            "#pragma detector",
            9,
            "detector needs at least one bit reference",
        ),
        (
            "#pragma detector c[0] c1",
            23,
            "invalid bit reference 'c1'; "
            "expected name[i], name[i]@var or name[i]@var-k",
        ),
        (
            "#pragma detector c[0]@r+1",
            18,
            "invalid bit reference 'c[0]@r+1'; "
            "expected name[i], name[i]@var or name[i]@var-k",
        ),
        ("#pragma observable", 9, "observable needs an index"),
        (
            "#pragma observable x m[0]",
            20,
            "observable index must be a non-negative integer, not 'x'",
        ),
        ("#pragma observable 0", 9, "observable needs at least one bit reference"),
        (
            "#pragma expect",
            9,
            "expect needs an assertion: deterministic, qubits, gateset, equivalent, "
            "distance, ft",
        ),
        (
            "#pragma expect fast",
            16,
            "unknown expect assertion 'fast'; expected one of: deterministic, qubits, "
            "gateset, equivalent, distance, ft",
        ),
        (
            "#pragma expect qubits",
            16,
            "wrong arguments to expect qubits; usage: #pragma expect qubits <n>",
        ),
        (
            "#pragma expect ft now",
            16,
            "wrong arguments to expect ft; usage: #pragma expect ft",
        ),
        (
            "#pragma expect gateset",
            16,
            "wrong arguments to expect gateset; "
            "usage: #pragma expect gateset <gate> <gate> ...",
        ),
        (
            "#pragma expect gateset h 2x",
            26,
            "invalid gate name '2x'",
        ),
        (
            "#pragma expect distance three",
            25,
            "distance must be a non-negative integer, not 'three'",
        ),
    ],
)
def test_bad_pragmas(src: str, col: int, message: str) -> None:
    err = parse_error("qubit q;\n" + src)
    assert (err.line, err.col, err.message) == (2, col, message)


# --- syntax errors ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("src", "line", "col", "message"),
    [
        ("qubit[2] q;\nh q[0]\nx q[1];", 3, 1, "unexpected identifier 'x'"),
        ("qubit[2] q;\ncx q[0] q[1];", 2, 9, "unexpected identifier 'q'"),
        ("qubit[2.5] q;", 1, 7, "unexpected number '2.5'"),
        ("OPENQASM 3.0\nqubit q;", 2, 1, "unexpected 'qubit'"),
        ("h q;\n}", 2, 1, "unexpected '}'"),
        ("for int r in [0:2] {\n  h q;\n", 3, 1, "unexpected end of file"),
        ("for r in [0:2] { }", 1, 5, "unexpected identifier 'r'"),
        # Inside a gate body `c` is read as a gate name, so '[' is the bad token.
        ("gate g a { c[0] = measure a; }", 1, 13, "unexpected '['"),
        ("gate g a {\n  #pragma detector c[0]\n}", 2, 3, "unexpected #pragma"),
        ("rz(pi/) q;", 1, 7, "unexpected ')'"),
        ("measure q;", 1, 1, "unexpected 'measure'"),
    ],
)
def test_syntax_errors(src: str, line: int, col: int, message: str) -> None:
    err = parse_error(src)
    assert (err.line, err.col, err.message) == (line, col, message)
    assert str(err) == f"{line}:{col}: {message}"


def test_lex_errors_pass_through() -> None:
    with pytest.raises(LexError):
        parse("qubit q;\nh q; ?")


def test_parser_state_does_not_leak_between_parses() -> None:
    parse("#pragma unknown_one\n")
    assert parse("qubit q;").warnings == ()
    with pytest.raises(ParseError):
        parse("h q")
    assert parse("\n\nh q;").program.statements[0].line == 3


# --- pretty printer --------------------------------------------------------------


def test_format_ast_nests_bodies() -> None:
    program = parse("for int r in [0:1] {\n  if (c[0]) x q[r];\n}").program
    assert format_ast(program) == (
        "Program @1:1  version=None\n"
        "  statements:\n"
        "    For @1:1  var='r' start=0 end=1\n"
        "      body:\n"
        "        If @2:3  bit=c[0]\n"
        "          body:\n"
        "            GateCall @2:13  name='x' params=() qubits=(q[r])"
    )


def test_program_type() -> None:
    assert isinstance(parse("").program, Program)


# --- fault-tolerance pragmas (Phase 8) -------------------------------------------


def test_data_qubits_pragma() -> None:
    stmt = only("#pragma data_qubits d[0], d[2] a")
    assert stmt == ast.DataQubits(
        (
            Ref("d", Number(0, line=1, col=23), line=1, col=21),
            Ref("d", Number(2, line=1, col=29), line=1, col=27),
            Ref("a", line=1, col=32),
        ),
        line=1,
        col=1,
    )


def test_code_distance_pragma() -> None:
    assert only("#pragma code_distance 5") == ast.CodeDistance(5, line=1, col=1)


@pytest.mark.parametrize(
    ("src", "col", "message"),
    [
        ("#pragma data_qubits", 9, "data_qubits needs at least one qubit"),
        (
            "#pragma data_qubits d[x]",
            21,
            "invalid qubit reference 'd[x]'; expected name[i] or name",
        ),
        ("#pragma code_distance", 9, "usage: #pragma code_distance <d>, e.g. 3"),
        ("#pragma code_distance 3 5", 9, "usage: #pragma code_distance <d>, e.g. 3"),
        ("#pragma code_distance 0", 23, "code distance must be at least 1"),
        (
            "#pragma code_distance three",
            23,
            "code distance must be a non-negative integer, not 'three'",
        ),
    ],
)
def test_bad_ft_pragmas(src: str, col: int, message: str) -> None:
    err = parse_error(src)
    assert (err.line, err.col, err.message) == (1, col, message)
