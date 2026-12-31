"""Lexer for the ftqasm subset of OpenQASM 3, built with PLY.

`tokenize(source)` turns source text into a list of `Token`s, each with a 1-based
line and column. Whitespace and both comment styles are skipped. A `#pragma` line
becomes one PRAGMA token holding the rest of the line; the pragma parser (Phase 2)
splits it further.
"""

import sys
from dataclasses import dataclass

import ply.lex as lex


class LexError(Exception):
    """An illegal character, or a block comment that never ends."""

    def __init__(self, line: int, col: int, char: str, message: str = "") -> None:
        self.line = line
        self.col = col
        self.char = char
        self.message = message or f"illegal character {char!r}"
        super().__init__(f"{line}:{col}: {self.message}")


@dataclass(frozen=True)
class Token:
    type: str
    value: str | int | float
    line: int
    col: int


# Keyword spelling -> token type. The `int` keyword is INT_TYPE so it does not clash
# with INT, the integer literal.
KEYWORDS: dict[str, str] = {
    "OPENQASM": "OPENQASM",
    "include": "INCLUDE",
    "qubit": "QUBIT",
    "bit": "BIT",
    "gate": "GATE",
    "measure": "MEASURE",
    "reset": "RESET",
    "barrier": "BARRIER",
    "if": "IF",
    "for": "FOR",
    "int": "INT_TYPE",
    "in": "IN",
    "pi": "PI",
}

tokens = (
    *KEYWORDS.values(),
    "IDENT",
    "INT",
    "FLOAT",
    "STRING",
    "PRAGMA",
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
)

# PLY tries function rules in the order they are defined, then string rules from
# the longest regex to the shortest (so "==" is tried before "=").
t_SEMI = r";"
t_COMMA = r","
t_LBRACKET = r"\["
t_RBRACKET = r"\]"
t_LBRACE = r"\{"
t_RBRACE = r"\}"
t_LPAREN = r"\("
t_RPAREN = r"\)"
t_EQEQ = r"=="
t_EQUALS = r"="
t_COLON = r":"
t_AT = r"@"
t_PLUS = r"\+"
t_MINUS = r"-"
t_TIMES = r"\*"
t_DIVIDE = r"/"

t_ignore = " \t\r"


def t_PRAGMA(t: lex.LexToken) -> lex.LexToken:
    r"\#pragma[^\n]*"
    t.value = t.value[len("#pragma") :].strip()
    return t


def t_BLOCK_COMMENT(t: lex.LexToken) -> None:
    r"/\*[\s\S]*?\*/"
    t.lexer.lineno += t.value.count("\n")


def t_UNTERMINATED_COMMENT(t: lex.LexToken) -> None:
    r"/\*[\s\S]*"
    raise LexError(
        t.lineno, column(t.lexer.lexdata, t.lexpos), "/*", "unterminated block comment"
    )


def t_LINE_COMMENT(t: lex.LexToken) -> None:
    r"//[^\n]*"


def t_FLOAT(t: lex.LexToken) -> lex.LexToken:
    r"(\d+\.\d*|\.\d+)([eE][-+]?\d+)?|\d+[eE][-+]?\d+"
    t.value = float(t.value)
    return t


def t_INT(t: lex.LexToken) -> lex.LexToken:
    r"\d+"
    t.value = int(t.value)
    return t


def t_STRING(t: lex.LexToken) -> lex.LexToken:
    r"\"[^\"\n]*\""
    t.value = t.value[1:-1]
    return t


def t_IDENT(t: lex.LexToken) -> lex.LexToken:
    r"[A-Za-z_][A-Za-z0-9_]*"
    t.type = KEYWORDS.get(t.value, "IDENT")
    return t


def t_newline(t: lex.LexToken) -> None:
    r"\n+"
    t.lexer.lineno += len(t.value)


def t_error(t: lex.LexToken) -> None:
    raise LexError(t.lineno, column(t.lexer.lexdata, t.lexpos), t.value[0])


def column(data: str, pos: int) -> int:
    """1-based column of the character at `pos`."""
    return pos - data.rfind("\n", 0, pos)


def build_lexer() -> lex.Lexer:
    """A fresh PLY lexer for this token set, starting at line 1."""
    return lex.lex(module=sys.modules[__name__])


def tokenize(source: str) -> list[Token]:
    """Every token in `source`, in order. Raises `LexError` on bad input."""
    lexer = build_lexer()
    lexer.input(source)
    return [
        Token(tok.type, tok.value, tok.lineno, column(source, tok.lexpos))
        for tok in iter(lexer.token, None)
    ]
