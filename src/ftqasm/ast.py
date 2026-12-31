"""AST for the ftqasm subset of OpenQASM 3.

Every node is a frozen dataclass and carries the 1-based `line` and `col` of the
first token that produced it. `format_ast` pretty-prints a tree for `ftqasm parse`.
"""

from dataclasses import dataclass, fields


@dataclass(frozen=True, kw_only=True)
class Node:
    line: int
    col: int


# --- expressions -----------------------------------------------------------------


@dataclass(frozen=True)
class Number(Node):
    value: int | float


@dataclass(frozen=True)
class Pi(Node):
    pass


@dataclass(frozen=True)
class Name(Node):
    """A gate parameter or loop variable used in an expression."""

    name: str


@dataclass(frozen=True)
class UnaryOp(Node):
    op: str
    operand: "Expr"


@dataclass(frozen=True)
class BinOp(Node):
    op: str
    left: "Expr"
    right: "Expr"


Expr = Number | Pi | Name | UnaryOp | BinOp


# --- references ------------------------------------------------------------------


@dataclass(frozen=True)
class Ref(Node):
    """A register or gate argument, optionally indexed: `q`, `q[0]`, `q[r]`."""

    name: str
    index: Expr | None = None


@dataclass(frozen=True)
class BitRef(Node):
    """A bit in a pragma: `c[i]`, or `c[i]@r` / `c[i]@r-k` inside a `for` loop.

    `iteration` is the loop variable named after `@`, and `offset` is k (0 for `@r`).
    """

    name: str
    index: int
    iteration: str | None = None
    offset: int = 0


# --- statements ------------------------------------------------------------------


@dataclass(frozen=True)
class Include(Node):
    path: str


@dataclass(frozen=True)
class QubitDecl(Node):
    name: str
    size: int | None  # None for the single form `qubit q;`


@dataclass(frozen=True)
class BitDecl(Node):
    name: str
    size: int | None  # None for the single form `bit b;`


@dataclass(frozen=True)
class GateCall(Node):
    name: str
    params: tuple[Expr, ...]
    qubits: tuple[Ref, ...]


@dataclass(frozen=True)
class GateDef(Node):
    name: str
    params: tuple[str, ...]
    qubits: tuple[str, ...]
    body: tuple[GateCall, ...]


@dataclass(frozen=True)
class Measure(Node):
    bit: Ref
    qubit: Ref


@dataclass(frozen=True)
class Reset(Node):
    qubit: Ref


@dataclass(frozen=True)
class Barrier(Node):
    qubits: tuple[Ref, ...]  # empty for a bare `barrier;`


@dataclass(frozen=True)
class If(Node):
    """`if (c[i]) ...` or `if (c[i] == 1) ...`. Phase 3 checks the body is one gate."""

    bit: Ref
    body: tuple["Statement", ...]


@dataclass(frozen=True)
class For(Node):
    var: str
    start: int
    end: int  # inclusive
    body: tuple["Statement", ...]


@dataclass(frozen=True)
class Detector(Node):
    bits: tuple[BitRef, ...]


@dataclass(frozen=True)
class Observable(Node):
    index: int
    bits: tuple[BitRef, ...]


@dataclass(frozen=True)
class ExpectDeterministic(Node):
    pass


@dataclass(frozen=True)
class ExpectQubits(Node):
    count: int


@dataclass(frozen=True)
class ExpectGateset(Node):
    gates: tuple[str, ...]


@dataclass(frozen=True)
class ExpectEquivalent(Node):
    path: str


@dataclass(frozen=True)
class ExpectDistance(Node):
    distance: int


@dataclass(frozen=True)
class ExpectFt(Node):
    pass


@dataclass(frozen=True)
class DataQubits(Node):
    """`#pragma data_qubits d[0], d[2]`, or `#pragma data_qubits d` for a register."""

    qubits: tuple[Ref, ...]


@dataclass(frozen=True)
class CodeDistance(Node):
    """`#pragma code_distance 3`: the distance the code is meant to have."""

    distance: int


Expect = (
    ExpectDeterministic
    | ExpectQubits
    | ExpectGateset
    | ExpectEquivalent
    | ExpectDistance
    | ExpectFt
)
Pragma = Detector | Observable | DataQubits | CodeDistance | Expect
Statement = (
    Include
    | QubitDecl
    | BitDecl
    | GateDef
    | GateCall
    | Measure
    | Reset
    | Barrier
    | If
    | For
    | Pragma
)


@dataclass(frozen=True)
class Program(Node):
    version: str | None  # None when there is no `OPENQASM` header
    statements: tuple[Statement, ...]


# --- pretty printing -------------------------------------------------------------

# Nodes printed inline as OpenQASM text rather than as nested lines.
_INLINE_TYPES = (Number, Pi, Name, UnaryOp, BinOp, Ref, BitRef)

_PRECEDENCE = {"+": 1, "-": 1, "*": 2, "/": 2}


def source(node: Expr | Ref | BitRef, parent_prec: int = 0) -> str:
    """Render an expression or reference back to OpenQASM text."""
    match node:
        case Number(value=value):
            return repr(value)
        case Pi():
            return "pi"
        case Name(name=name):
            return name
        case UnaryOp(op=op, operand=operand):
            return f"{op}{source(operand, 3)}"
        case BinOp(op=op, left=left, right=right):
            prec = _PRECEDENCE[op]
            # Operators are left-associative, so a right operand of equal precedence
            # needs parentheses: a - (b - c).
            text = f"{source(left, prec)} {op} {source(right, prec + 1)}"
            return f"({text})" if prec < parent_prec else text
        case Ref(name=name, index=None):
            return name
        case Ref(name=name, index=index):
            return f"{name}[{source(index)}]"
        case BitRef(name=name, index=index, iteration=None):
            return f"{name}[{index}]"
        case BitRef(name=name, index=index, iteration=var, offset=0):
            return f"{name}[{index}]@{var}"
        case BitRef(name=name, index=index, iteration=var, offset=offset):
            return f"{name}[{index}]@{var}-{offset}"
    raise TypeError(f"cannot render {node!r}")


def format_ast(node: Node, indent: int = 0) -> str:
    """An indented, one-node-per-line view of `node` and its children."""
    pad = "  " * indent
    inline: list[str] = []
    children: list[str] = []
    for f in fields(node):
        if f.name in ("line", "col"):
            continue
        value = getattr(node, f.name)
        if _is_statement_list(value):
            children.append(f"{pad}  {f.name}:")
            children.extend(format_ast(child, indent + 2) for child in value)
        else:
            inline.append(f"{f.name}={_inline(value)}")
    head = f"{pad}{type(node).__name__} @{node.line}:{node.col}"
    if inline:
        head += "  " + " ".join(inline)
    return "\n".join([head, *children])


def _is_statement_list(value: object) -> bool:
    return (
        isinstance(value, tuple)
        and bool(value)
        and isinstance(value[0], Node)
        and not isinstance(value[0], _INLINE_TYPES)
    )


def _inline(value: object) -> str:
    if isinstance(value, _INLINE_TYPES):
        return source(value)
    if isinstance(value, tuple):
        return "(" + ", ".join(_inline(v) for v in value) + ")"
    return repr(value)
