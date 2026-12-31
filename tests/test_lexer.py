from collections import Counter
from pathlib import Path

import pytest

from ftqasm.lexer import LexError, Token, tokenize

EXAMPLES = Path(__file__).parent.parent / "examples"


def types(source: str) -> list[str]:
    return [tok.type for tok in tokenize(source)]


# --- example files ---------------------------------------------------------------


@pytest.mark.parametrize("path", sorted(EXAMPLES.glob("*.qasm")), ids=lambda p: p.name)
def test_every_example_tokenizes(path: Path) -> None:
    assert tokenize(path.read_text())


def test_bell_token_stream() -> None:
    toks = tokenize((EXAMPLES / "bell.qasm").read_text())
    header = ["OPENQASM", "FLOAT", "SEMI", "INCLUDE", "STRING", "SEMI"]
    decls = ["QUBIT", "LBRACKET", "INT", "RBRACKET", "IDENT", "SEMI"]
    decls += ["BIT", "LBRACKET", "INT", "RBRACKET", "IDENT", "SEMI"]
    q0 = ["IDENT", "LBRACKET", "INT", "RBRACKET"]
    gates = ["IDENT", *q0, "SEMI", "IDENT", *q0, "COMMA", *q0, "SEMI"]
    measure = [*q0, "EQUALS", "MEASURE", *q0, "SEMI"]
    assert [t.type for t in toks] == [
        *header,
        *decls,
        *gates,
        *measure,
        *measure,
        *["PRAGMA"] * 4,  # the detector, then three expect pragmas
    ]
    assert toks[0] == Token("OPENQASM", "OPENQASM", 2, 1)
    assert toks[4] == Token("STRING", "stdgates.inc", 3, 9)
    assert toks[-4] == Token("PRAGMA", "detector c[0] c[1]", 13, 1)


def test_rep_code_d3_token_stream() -> None:
    toks = tokenize((EXAMPLES / "rep_code_d3.qasm").read_text())
    counts = Counter(t.type for t in toks)
    assert counts["QUBIT"] == 2
    assert counts["BIT"] == 2
    assert counts["GATE"] == 1
    assert counts["RESET"] == 4
    assert counts["MEASURE"] == 7
    assert counts["FOR"] == 1
    assert counts["INT_TYPE"] == 1
    assert counts["IN"] == 1
    assert [t.value for t in toks if t.type == "PRAGMA"] == [
        "detector syn[0]",
        "detector syn[1]",
        "detector syn[0]@r syn[0]@r-1",
        "detector syn[1]@r syn[1]@r-1",
        "detector m[0] m[1] syn[0]",
        "detector m[1] m[2] syn[1]",
        "observable 0 m[0]",
        "data_qubits d",
        "code_distance 3",
        "expect deterministic",
        "expect qubits 5",
        "expect gateset cx",
        "expect equivalent rep_code_d3_unrolled.qasm",
        "expect distance 3",
        "expect ft",
    ]
    loop = [t for t in toks if t.type == "FOR"][0]
    assert (loop.line, loop.col) == (33, 1)


# --- individual tokens -----------------------------------------------------------


def test_float_with_exponent() -> None:
    assert tokenize("1.5e-3") == [Token("FLOAT", 1.5e-3, 1, 1)]


@pytest.mark.parametrize(
    ("text", "value"), [("3.0", 3.0), (".5", 0.5), ("2e3", 2000.0), ("7.", 7.0)]
)
def test_float_forms(text: str, value: float) -> None:
    assert tokenize(text) == [Token("FLOAT", value, 1, 1)]


def test_int() -> None:
    assert tokenize("42") == [Token("INT", 42, 1, 1)]


def test_pi_is_a_keyword() -> None:
    assert types("-pi/2*3") == ["MINUS", "PI", "DIVIDE", "INT", "TIMES", "INT"]


def test_keywords_and_identifiers() -> None:
    src = "OPENQASM include qubit bit gate measure reset barrier if for int in pi"
    assert types(src) == [
        "OPENQASM",
        "INCLUDE",
        "QUBIT",
        "BIT",
        "GATE",
        "MEASURE",
        "RESET",
        "BARRIER",
        "IF",
        "FOR",
        "INT_TYPE",
        "IN",
        "PI",
    ]
    assert types("cx pin qubits _a1") == ["IDENT"] * 4


def test_punctuation() -> None:
    assert types("; , [ ] { } ( ) = == : @ + - * /") == [
        "SEMI",
        "COMMA",
        "LBRACKET",
        "RBRACKET",
        "LBRACE",
        "RBRACE",
        "LPAREN",
        "RPAREN",
        "EQUALS",
        "EQEQ",
        "COLON",
        "AT",
        "PLUS",
        "MINUS",
        "TIMES",
        "DIVIDE",
    ]


def test_eqeq_without_spaces() -> None:
    assert types("c[0]==1") == ["IDENT", "LBRACKET", "INT", "RBRACKET", "EQEQ", "INT"]


def test_string() -> None:
    assert tokenize('include "stdgates.inc";')[1] == Token(
        "STRING", "stdgates.inc", 1, 9
    )


def test_pragma_keeps_rest_of_line() -> None:
    toks = tokenize("  #pragma  detector c[0]@r c[0]@r-1  \nh q;")
    assert toks[0] == Token("PRAGMA", "detector c[0]@r c[0]@r-1", 1, 3)
    assert toks[1] == Token("IDENT", "h", 2, 1)


# --- comments, lines and columns -------------------------------------------------


def test_comments_are_ignored() -> None:
    assert types("// all of this\nh /* and this */ q;") == ["IDENT", "IDENT", "SEMI"]


def test_position_after_multiline_comment() -> None:
    src = "h q;\n/* one\n   two\n   three */  x q;\n"
    toks = tokenize(src)
    assert toks[3] == Token("IDENT", "x", 4, 14)
    assert toks[4] == Token("IDENT", "q", 4, 16)


def test_columns_reset_on_each_line() -> None:
    toks = tokenize("qubit q;\n    bit b;")
    assert [(t.line, t.col) for t in toks] == [
        (1, 1),
        (1, 7),
        (1, 8),
        (2, 5),
        (2, 9),
        (2, 10),
    ]


def test_tokenize_starts_at_line_one_each_call() -> None:
    tokenize("\n\n\nh q;")
    assert tokenize("h")[0].line == 1


# --- errors ----------------------------------------------------------------------


def test_illegal_character_position() -> None:
    with pytest.raises(LexError) as exc:
        tokenize("h q[0];\n/* a\n b */ cx q[0], $q[1];")
    err = exc.value
    assert (err.line, err.col, err.char) == (3, 16, "$")
    assert str(err) == "3:16: illegal character '$'"


def test_hash_without_pragma_is_illegal() -> None:
    with pytest.raises(LexError) as exc:
        tokenize("#include")
    assert (exc.value.line, exc.value.col, exc.value.char) == (1, 1, "#")


def test_unterminated_block_comment() -> None:
    with pytest.raises(LexError) as exc:
        tokenize("h q;\n  /* never closed\n")
    assert (exc.value.line, exc.value.col) == (2, 3)
    assert exc.value.message == "unterminated block comment"
