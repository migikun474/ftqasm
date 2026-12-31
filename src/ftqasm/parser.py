"""Parser for the ftqasm subset of OpenQASM 3, built with PLY yacc.

`parse(source)` returns the `Program` AST plus any warnings. The first syntax error
raises `ParseError`; there is no error recovery. The text of `#pragma` lines is
parsed by a small hand-written parser at the bottom of this file.
"""

import re
import sys
from dataclasses import dataclass
from functools import cache

import ply.lex as lex
import ply.yacc as yacc

from ftqasm import ast
from ftqasm.lexer import (  # noqa: F401  (yacc reads `tokens` from this module)
    KEYWORDS,
    build_lexer,
    column,
    tokens,
)


class ParseError(Exception):
    def __init__(self, line: int, col: int, message: str) -> None:
        self.line = line
        self.col = col
        self.message = message
        super().__init__(f"{line}:{col}: {message}")


@dataclass(frozen=True)
class ParseWarning:
    line: int
    col: int
    message: str


@dataclass(frozen=True)
class ParseResult:
    program: ast.Program
    warnings: tuple[ParseWarning, ...]


def parse(source: str) -> ParseResult:
    """Parse `source`. Raises `LexError` or `ParseError` on the first problem."""
    lexer = build_lexer()
    # Grammar actions reach per-parse state through the lexer, which PLY passes
    # to every action as `p.lexer`.
    lexer.warnings = []
    try:
        program = _parser().parse(source, lexer=lexer)
    except _EndOfInput as eof:
        line, col = source.count("\n") + 1, column(source, len(source))
        raise ParseError(line, col, eof.message) from None
    return ParseResult(program, tuple(lexer.warnings))


class _EndOfInput(Exception):
    """Raised by `p_error` at end of input, where PLY gives it no token or source."""

    def __init__(self, message: str) -> None:
        self.message = message


# --- grammar ---------------------------------------------------------------------
#
# Each p_ function's docstring is a grammar rule. Node positions come from the
# first token of the rule, or from the first child node when the rule starts with
# a non-terminal.

start = "program"

precedence = (
    ("left", "PLUS", "MINUS"),
    ("left", "TIMES", "DIVIDE"),
    ("right", "UMINUS"),
)


def _pos(p: yacc.YaccProduction, i: int) -> dict[str, int]:
    """line= and col= of the i-th symbol, which must be a token."""
    return {"line": p.lineno(i), "col": column(p.lexer.lexdata, p.lexpos(i))}


def _at(node: ast.Node) -> dict[str, int]:
    return {"line": node.line, "col": node.col}


def p_program_with_header(p: yacc.YaccProduction) -> None:
    "program : OPENQASM version SEMI statements"
    p[0] = ast.Program(p[2], tuple(p[4]), line=p.lineno(1), col=1)


def p_program_without_header(p: yacc.YaccProduction) -> None:
    "program : statements"
    p[0] = ast.Program(None, tuple(p[1]), line=1, col=1)


def p_version(p: yacc.YaccProduction) -> None:
    """version : FLOAT
    | INT"""
    # Keep the version as written ("3.0"), not as the converted number.
    text = p.lexer.lexdata[p.lexpos(1) :]
    p[0] = re.match(r"[0-9.eE+-]+", text).group()


def p_statements(p: yacc.YaccProduction) -> None:
    "statements : statements statement"
    p[0] = p[1] if p[2] is None else [*p[1], p[2]]


def p_statements_empty(p: yacc.YaccProduction) -> None:
    "statements :"
    p[0] = []


def p_statement(p: yacc.YaccProduction) -> None:
    """statement : include
    | qubit_decl
    | bit_decl
    | gate_def
    | gate_call
    | measure
    | reset
    | barrier
    | if_stmt
    | for_stmt
    | pragma"""
    p[0] = p[1]


def p_include(p: yacc.YaccProduction) -> None:
    "include : INCLUDE STRING SEMI"
    p[0] = ast.Include(p[2], **_pos(p, 1))


def p_qubit_decl(p: yacc.YaccProduction) -> None:
    """qubit_decl : QUBIT LBRACKET INT RBRACKET IDENT SEMI
    | QUBIT IDENT SEMI"""
    if len(p) == 7:
        p[0] = ast.QubitDecl(p[5], p[3], **_pos(p, 1))
    else:
        p[0] = ast.QubitDecl(p[2], None, **_pos(p, 1))


def p_bit_decl(p: yacc.YaccProduction) -> None:
    """bit_decl : BIT LBRACKET INT RBRACKET IDENT SEMI
    | BIT IDENT SEMI"""
    if len(p) == 7:
        p[0] = ast.BitDecl(p[5], p[3], **_pos(p, 1))
    else:
        p[0] = ast.BitDecl(p[2], None, **_pos(p, 1))


def p_gate_def(p: yacc.YaccProduction) -> None:
    "gate_def : GATE IDENT gate_params ident_list LBRACE gate_body RBRACE"
    p[0] = ast.GateDef(p[2], tuple(p[3]), tuple(p[4]), tuple(p[6]), **_pos(p, 1))


def p_gate_params(p: yacc.YaccProduction) -> None:
    """gate_params : LPAREN ident_list RPAREN
    | LPAREN RPAREN
    |"""
    p[0] = p[2] if len(p) == 4 else []


def p_ident_list(p: yacc.YaccProduction) -> None:
    """ident_list : IDENT
    | ident_list COMMA IDENT"""
    p[0] = [p[1]] if len(p) == 2 else [*p[1], p[3]]


def p_gate_body(p: yacc.YaccProduction) -> None:
    """gate_body : gate_body gate_call
    |"""
    p[0] = [*p[1], p[2]] if len(p) == 3 else []


def p_gate_call(p: yacc.YaccProduction) -> None:
    """gate_call : IDENT ref_list SEMI
    | IDENT LPAREN expr_list RPAREN ref_list SEMI
    | IDENT LPAREN RPAREN ref_list SEMI"""
    if len(p) == 4:
        params, qubits = [], p[2]
    elif len(p) == 7:
        params, qubits = p[3], p[5]
    else:
        params, qubits = [], p[4]
    p[0] = ast.GateCall(p[1], tuple(params), tuple(qubits), **_pos(p, 1))


def p_measure(p: yacc.YaccProduction) -> None:
    "measure : ref EQUALS MEASURE ref SEMI"
    p[0] = ast.Measure(p[1], p[4], **_at(p[1]))


def p_reset(p: yacc.YaccProduction) -> None:
    "reset : RESET ref SEMI"
    p[0] = ast.Reset(p[2], **_pos(p, 1))


def p_barrier(p: yacc.YaccProduction) -> None:
    """barrier : BARRIER ref_list SEMI
    | BARRIER SEMI"""
    qubits = p[2] if len(p) == 4 else []
    p[0] = ast.Barrier(tuple(qubits), **_pos(p, 1))


def p_if(p: yacc.YaccProduction) -> None:
    """if_stmt : IF LPAREN ref RPAREN if_body
    | IF LPAREN ref EQEQ INT RPAREN if_body"""
    if len(p) == 8 and p[5] != 1:
        raise ParseError(
            p.lineno(5),
            column(p.lexer.lexdata, p.lexpos(5)),
            f"only '== 1' is supported in an if condition, not '== {p[5]}'",
        )
    p[0] = ast.If(p[3], tuple(p[len(p) - 1]), **_pos(p, 1))


def p_if_body(p: yacc.YaccProduction) -> None:
    """if_body : statement
    | LBRACE statements RBRACE"""
    if len(p) == 2:
        p[0] = [] if p[1] is None else [p[1]]
    else:
        p[0] = p[2]


def p_for(p: yacc.YaccProduction) -> None:
    """for_stmt : FOR INT_TYPE IDENT IN LBRACKET signed_int COLON signed_int RBRACKET \
LBRACE statements RBRACE"""
    p[0] = ast.For(p[3], p[6], p[8], tuple(p[11]), **_pos(p, 1))


def p_signed_int(p: yacc.YaccProduction) -> None:
    """signed_int : INT
    | MINUS INT"""
    p[0] = p[1] if len(p) == 2 else -p[2]


def p_ref_list(p: yacc.YaccProduction) -> None:
    """ref_list : ref
    | ref_list COMMA ref"""
    p[0] = [p[1]] if len(p) == 2 else [*p[1], p[3]]


def p_ref(p: yacc.YaccProduction) -> None:
    """ref : IDENT
    | IDENT LBRACKET expr RBRACKET"""
    index = p[3] if len(p) == 5 else None
    p[0] = ast.Ref(p[1], index, **_pos(p, 1))


def p_expr_list(p: yacc.YaccProduction) -> None:
    """expr_list : expr
    | expr_list COMMA expr"""
    p[0] = [p[1]] if len(p) == 2 else [*p[1], p[3]]


def p_expr_binop(p: yacc.YaccProduction) -> None:
    """expr : expr PLUS expr
    | expr MINUS expr
    | expr TIMES expr
    | expr DIVIDE expr"""
    p[0] = ast.BinOp(p[2], p[1], p[3], **_at(p[1]))


def p_expr_uminus(p: yacc.YaccProduction) -> None:
    "expr : MINUS expr %prec UMINUS"
    p[0] = ast.UnaryOp("-", p[2], **_pos(p, 1))


def p_expr_group(p: yacc.YaccProduction) -> None:
    "expr : LPAREN expr RPAREN"
    p[0] = p[2]


def p_expr_number(p: yacc.YaccProduction) -> None:
    """expr : INT
    | FLOAT"""
    p[0] = ast.Number(p[1], **_pos(p, 1))


def p_expr_pi(p: yacc.YaccProduction) -> None:
    "expr : PI"
    p[0] = ast.Pi(**_pos(p, 1))


def p_expr_name(p: yacc.YaccProduction) -> None:
    "expr : IDENT"
    p[0] = ast.Name(p[1], **_pos(p, 1))


def p_pragma(p: yacc.YaccProduction) -> None:
    "pragma : PRAGMA"
    data = p.lexer.lexdata
    text_start = p.lexpos(1) + len("#pragma")
    end = data.find("\n", text_start)
    text = data[text_start : len(data) if end == -1 else end]
    col = column(data, text_start)
    p[0] = parse_pragma(text, p.lineno(1), col, p.lexer.warnings)


# Readable names for tokens in error messages.
_TOKEN_NAMES = {
    "IDENT": "identifier",
    "INT": "integer",
    "FLOAT": "number",
    "STRING": "string",
    "PRAGMA": "#pragma",
    "SEMI": "';'",
    "COMMA": "','",
    "LBRACKET": "'['",
    "RBRACKET": "']'",
    "LBRACE": "'{'",
    "RBRACE": "'}'",
    "LPAREN": "'('",
    "RPAREN": "')'",
    "EQUALS": "'='",
    "EQEQ": "'=='",
    "COLON": "':'",
    "AT": "'@'",
    "PLUS": "'+'",
    "MINUS": "'-'",
    "TIMES": "'*'",
    "DIVIDE": "'/'",
    "$end": "end of file",
    **{token_type: f"'{word}'" for word, token_type in KEYWORDS.items()},
}


def p_error(tok: lex.LexToken | None) -> None:
    # PLY's LALR tables merge contexts, so the set of tokens it would have accepted
    # here is often wider than what is really valid. The message names only what was
    # found, rather than a misleading "expected" list.
    if tok is None:
        raise _EndOfInput("unexpected end of file")
    found = _TOKEN_NAMES[tok.type]
    if tok.type in ("IDENT", "INT", "FLOAT"):
        found += f" '{tok.value}'"
    line, col = tok.lineno, column(tok.lexer.lexdata, tok.lexpos)
    raise ParseError(line, col, f"unexpected {found}")


@cache
def _parser() -> yacc.LRParser:
    return yacc.yacc(
        module=sys.modules[__name__],
        write_tables=False,
        debug=False,
        errorlog=yacc.NullLogger(),
    )


# --- pragmas ---------------------------------------------------------------------
#
# A pragma's text is split into words at spaces and commas. Bit references are
# `name[index]`, optionally followed by `@var` or `@var-k` (k >= 0). Qubit
# references (in `data_qubits`) are `name[index]`, or `name` for a whole register.

_BIT_REF = re.compile(r"([A-Za-z_]\w*)\[(\d+)\](?:@([A-Za-z_]\w*)(?:-(\d+))?)?\Z")
_QUBIT_REF = re.compile(r"([A-Za-z_]\w*)(?:\[(\d+)\])?\Z")
_INT = re.compile(r"\d+\Z")
_IDENT = re.compile(r"[A-Za-z_]\w*\Z")

_EXPECT_USAGE = {
    "deterministic": "#pragma expect deterministic",
    "qubits": "#pragma expect qubits <n>",
    "gateset": "#pragma expect gateset <gate> <gate> ...",
    "equivalent": "#pragma expect equivalent <path.qasm>",
    "distance": "#pragma expect distance <d>",
    "ft": "#pragma expect ft",
}


@dataclass(frozen=True)
class _Word:
    text: str
    col: int


def parse_pragma(
    text: str, line: int, col: int, warnings: list[ParseWarning]
) -> ast.Pragma | None:
    """Parse the text after `#pragma`, which starts at (`line`, `col`).

    Returns None, and adds a warning, for a pragma ftqasm does not know.
    """
    words = [_Word(m.group(), col + m.start()) for m in re.finditer(r"[^\s,]+", text)]
    pragma_col = col - len("#pragma")
    if not words:
        warnings.append(ParseWarning(line, pragma_col, "empty #pragma ignored"))
        return None
    kind, args = words[0], words[1:]
    at = {"line": line, "col": pragma_col}
    match kind.text:
        case "detector":
            return ast.Detector(_bit_refs(args, kind, line), **at)
        case "observable":
            if not args:
                raise ParseError(line, kind.col, "observable needs an index")
            index = _int(args[0], line, "observable index")
            return ast.Observable(index, _bit_refs(args[1:], kind, line), **at)
        case "data_qubits":
            if not args:
                raise ParseError(line, kind.col, "data_qubits needs at least one qubit")
            return ast.DataQubits(tuple(_qubit_ref(w, line) for w in args), **at)
        case "code_distance":
            if len(args) != 1:
                raise ParseError(
                    line, kind.col, "usage: #pragma code_distance <d>, e.g. 3"
                )
            distance = _int(args[0], line, "code distance")
            if distance < 1:
                raise ParseError(line, args[0].col, "code distance must be at least 1")
            return ast.CodeDistance(distance, **at)
        case "expect":
            return _expect(args, kind, line, pragma_col)
    warnings.append(
        ParseWarning(line, kind.col, f"unknown pragma '{kind.text}' ignored")
    )
    return None


def _bit_refs(words: list[_Word], kind: _Word, line: int) -> tuple[ast.BitRef, ...]:
    if not words:
        raise ParseError(
            line, kind.col, f"{kind.text} needs at least one bit reference"
        )
    return tuple(_bit_ref(w, line) for w in words)


def _bit_ref(word: _Word, line: int) -> ast.BitRef:
    m = _BIT_REF.match(word.text)
    if m is None:
        raise ParseError(
            line,
            word.col,
            f"invalid bit reference '{word.text}'; "
            "expected name[i], name[i]@var or name[i]@var-k",
        )
    name, index, var, offset = m.groups()
    return ast.BitRef(name, int(index), var, int(offset or 0), line=line, col=word.col)


def _qubit_ref(word: _Word, line: int) -> ast.Ref:
    m = _QUBIT_REF.match(word.text)
    if m is None:
        raise ParseError(
            line,
            word.col,
            f"invalid qubit reference '{word.text}'; expected name[i] or name",
        )
    name, index = m.groups()
    at = {"line": line, "col": word.col}
    if index is None:
        return ast.Ref(name, **at)
    # The index's own column: after the name and the '['.
    number = ast.Number(int(index), line=line, col=word.col + len(name) + 1)
    return ast.Ref(name, number, **at)


def _int(word: _Word, line: int, what: str) -> int:
    if not _INT.match(word.text):
        raise ParseError(
            line, word.col, f"{what} must be a non-negative integer, not '{word.text}'"
        )
    return int(word.text)


def _expect(
    args: list[_Word], keyword: _Word, line: int, pragma_col: int
) -> ast.Expect:
    if not args:
        raise ParseError(
            line,
            keyword.col,
            "expect needs an assertion: " + ", ".join(_EXPECT_USAGE),
        )
    kind, rest = args[0], args[1:]
    at = {"line": line, "col": pragma_col}
    if kind.text not in _EXPECT_USAGE:
        raise ParseError(
            line,
            kind.col,
            f"unknown expect assertion '{kind.text}'; "
            "expected one of: " + ", ".join(_EXPECT_USAGE),
        )
    usage = f"usage: {_EXPECT_USAGE[kind.text]}"
    takes_one = kind.text in ("qubits", "equivalent", "distance")
    takes_none = kind.text in ("deterministic", "ft")
    if (
        (takes_one and len(rest) != 1)
        or (takes_none and rest)
        or not (takes_one or takes_none or rest)
    ):
        raise ParseError(
            line, kind.col, f"wrong arguments to expect {kind.text}; {usage}"
        )
    match kind.text:
        case "deterministic":
            return ast.ExpectDeterministic(**at)
        case "ft":
            return ast.ExpectFt(**at)
        case "qubits":
            return ast.ExpectQubits(_int(rest[0], line, "qubit count"), **at)
        case "distance":
            return ast.ExpectDistance(_int(rest[0], line, "distance"), **at)
        case "equivalent":
            return ast.ExpectEquivalent(rest[0].text, **at)
        case _:
            for w in rest:
                if not _IDENT.match(w.text):
                    raise ParseError(line, w.col, f"invalid gate name '{w.text}'")
            return ast.ExpectGateset(tuple(w.text for w in rest), **at)
