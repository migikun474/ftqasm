import math
from pathlib import Path

import pytest

from ftqasm.parser import parse
from ftqasm.semantic import BUILTIN_GATES, analyze, evaluate, fold

EXAMPLES = Path(__file__).parent.parent / "examples"

# Line 1 of most tests. The statement under test is on line 2.
PRELUDE = "qubit[3] q; bit[2] c; qubit one; bit flag;\n"


def errors(src: str, prelude: str = PRELUDE) -> list[tuple[int, int, str]]:
    program = parse(prelude + src).program
    return [(e.line, e.col, e.message) for e in analyze(program).errors]


def expr(text: str):  # noqa: ANN201  (an ast.Expr)
    return parse(f"rz({text}) q;").program.statements[0].params[0]


# --- clean programs --------------------------------------------------------------


@pytest.mark.parametrize("path", sorted(EXAMPLES.glob("*.qasm")), ids=lambda p: p.name)
def test_examples_have_no_errors(path: Path) -> None:
    assert analyze(parse(path.read_text()).program).errors == ()


@pytest.mark.parametrize(
    "src",
    [
        "h one; flag = measure one; reset one;",
        "barrier q; barrier q[0], one; barrier;",
        "for int r in [0:1] { rz(r * pi / 2) q[r]; }",
        "for int r in [0:1] { cx q[r], q[r + 1]; }",
        "gate later a { x a; }\nc[0] = measure q[0];\nif (c[0]) later q[1];",
        "c[0] = measure q[0];\nfor int r in [1:2] {\n  c[0] = measure q[0];\n"
        "  #pragma detector c[0]@r c[0]@r-1\n}",
        "for int r in [0:1] {\n  for int i in [0:1] {\n    c[i] = measure q[i];\n"
        "    #pragma detector c[0]@r\n  }\n}",
        "#pragma expect deterministic",
    ],
)
def test_valid_programs(src: str) -> None:
    assert errors(src) == []


def test_symbol_tables() -> None:
    result = analyze(parse(PRELUDE + "gate g(t) a, b { rz(t) a; cx a, b; }").program)
    q = result.registers["q"]
    assert (q.kind, q.size, q.line, q.col) == ("qubit", 3, 1, 1)
    assert result.registers["flag"].size is None
    g = result.gates["g"]
    assert (g.num_params, g.num_qubits) == (1, 2)
    assert g.definition is not None
    assert result.gates["cx"] == BUILTIN_GATES["cx"]


# --- one failing example per check -----------------------------------------------

CASES = [
    # undeclared names and declaration order
    ("h w[0];", 2, 3, "undeclared name 'w'"),
    ("h q[i];", 2, 5, "undeclared name 'i'"),
    ("#pragma detector d[0]", 2, 18, "undeclared name 'd'"),
    ("for int r in [0:0] { h r; }", 2, 24, "'r' is a loop variable, not a register"),
    ("x h;", 2, 3, "'h' is a gate, not a register"),
    # duplicate declarations
    ("qubit[2] q;", 2, 1, "'q' is already declared at line 1"),
    ("bit[1] h;", 2, 1, "'h' is already the name of a gate"),
    ("gate h a { x a; }", 2, 1, "gate 'h' is built in and cannot be redefined"),
    (
        "gate g a { x a; }\ngate g a { y a; }",
        3,
        1,
        "gate 'g' is already defined at line 2",
    ),
    ("gate g a, a { }", 2, 1, "'a' is declared twice in gate 'g'"),
    ("gate g(t, t) a { }", 2, 1, "'t' is declared twice in gate 'g'"),
    (
        "for int q in [0:1] { }",
        2,
        1,
        "loop variable 'q' has the same name as a register",
    ),
    ("for int cx in [0:1] { }", 2, 1, "loop variable 'cx' has the same name as a gate"),
    (
        "for int r in [0:0] { for int r in [0:0] { } }",
        2,
        22,
        "loop variable 'r' is already used by an outer loop",
    ),
    # where things may appear
    (
        "for int r in [0:0] { qubit z; }",
        2,
        22,
        "declarations are only allowed at the top level",
    ),
    (
        "for int r in [0:0] { gate g a { } }",
        2,
        22,
        "gate definitions are only allowed at the top level",
    ),
    (
        'for int r in [0:0] { include "stdgates.inc"; }',
        2,
        22,
        "include is only allowed at the top level",
    ),
    (
        'include "other.inc";',
        2,
        1,
        "unknown include 'other.inc'; only \"stdgates.inc\" is available",
    ),
    ("qubit[0] w;", 2, 1, "register 'w' must have at least one qubit"),
    # indices
    ("h q[3];", 2, 3, "index 3 is out of range for 'q', which has 3 qubits"),
    ("h q[-1];", 2, 3, "index -1 is out of range for 'q', which has 3 qubits"),
    (
        "for int r in [0:3] { h q[r]; }",
        2,
        24,
        "index 3 is out of range for 'q', which has 3 qubits (at r = 3)",
    ),
    ("h q[1/2];", 2, 5, "an index must be a whole number, but 1 / 2 is 0.5"),
    ("h q[pi];", 2, 5, "an index must be a whole number, but pi is 3.14159"),
    ("h q;", 2, 3, "'q' has 3 qubits; pick one with an index, such as q[0]"),
    ("h one[0];", 2, 3, "'one' is a single qubit and cannot be indexed"),
    # register kinds
    ("h c[0];", 2, 3, "'c' is a bit register, not a qubit"),
    ("q[0] = measure q[1];", 2, 1, "'q' is a qubit register, not a bit"),
    ("c[0] = measure c[1];", 2, 16, "'c' is a bit register, not a qubit"),
    ("#pragma detector q[0]", 2, 18, "'q' is a qubit register, not a bit"),
    # gate calls: unknown gates and arity
    ("foo q[0];", 2, 1, "unknown gate 'foo'"),
    ("q q[0];", 2, 1, "'q' is a register, not a gate"),
    ("rz q[0];", 2, 1, "gate 'rz' takes 1 parameter, but 0 were given"),
    ("h(pi) q[0];", 2, 1, "gate 'h' takes 0 parameters, but 1 was given"),
    ("cx q[0];", 2, 1, "gate 'cx' takes 2 qubits, but 1 was given"),
    (
        "gate g a, b { cx a, b; }\ng q[0];",
        3,
        1,
        "gate 'g' takes 2 qubits, but 1 was given",
    ),
    ("gate g a { cx a; }", 2, 12, "gate 'cx' takes 2 qubits, but 1 was given"),
    ("gate g a { nope a; }", 2, 12, "unknown gate 'nope'"),
    # the same qubit twice
    ("cx q[1], q[1];", 2, 10, "qubit q[1] is used twice in one gate call"),
    (
        "for int i in [0:0] { cx q[i], q[0]; }",
        2,
        31,
        "qubit q[0] is used twice in one gate call",
    ),
    ("gate g a { cx a, a; }", 2, 18, "qubit 'a' is used twice in one gate call"),
    # gate body scope
    (
        "gate g a { h q; }",
        2,
        14,
        "'q' is not a qubit argument of gate 'g'; a gate body can only use its own "
        "qubit arguments",
    ),
    ("gate g a { h a[0]; }", 2, 14, "gate argument 'a' cannot be indexed"),
    (
        "gate g(t) a { rz(u) a; }",
        2,
        18,
        "undeclared name 'u' in gate 'g'; a gate body can only use its own parameters",
    ),
    # recursion
    ("gate g a { g a; }", 2, 12, "recursive gate definition: g -> g"),
    (
        "gate a x { b x; }\ngate b x { a x; }",
        3,
        12,
        "recursive gate definition: a -> b -> a",
    ),
    # if statements
    (
        "if (c[1]) x q[0];",
        2,
        5,
        "c[1] is used in an if condition before it is measured",
    ),
    (
        "c[0] = measure q[0];\nif (c[0]) reset q[0];",
        3,
        11,
        "an if body must be a gate call, not a reset",
    ),
    (
        "c[0] = measure q[0];\nif (c[0]) c[1] = measure q[1];",
        3,
        11,
        "an if body must be a gate call, not a measurement",
    ),
    (
        "c[0] = measure q[0];\nif (c[0]) #pragma detector c[0]\n",
        3,
        11,
        "an if body must be a gate call, not pragma",
    ),
    (
        "c[0] = measure q[0];\nif (c[0]) { x q[0]; z q[0]; }",
        3,
        1,
        "an if body must be one gate call, not 2 statements",
    ),
    (
        "c[0] = measure q[0];\nif (c[0]) { }",
        3,
        1,
        "an if body must be one gate call, but it is empty",
    ),
    # for loops
    (
        "for int r in [2:1] { }",
        2,
        1,
        "empty loop range [2:1]: the start is greater than the end",
    ),
    # pragma bit references
    (
        "#pragma detector c[5]",
        2,
        18,
        "index 5 is out of range for 'c', which has 2 bits",
    ),
    (
        "#pragma detector flag[0]",
        2,
        18,
        "'flag' is a single bit; pragmas can only refer to bits of a bit register, "
        "such as c[0]",
    ),
    (
        "#pragma observable 0 c[0]",
        2,
        22,
        "c[0] has not been measured before this pragma",
    ),
    (
        "c[0] = measure q[0];\n#pragma detector c[0]@r",
        3,
        18,
        "'c[0]@r' uses '@r' outside a for loop",
    ),
    (
        "for int r in [0:1] {\nc[0] = measure q[0];\n#pragma detector c[0]@i\n}",
        4,
        18,
        "'@i' in 'c[0]@i' is not an enclosing loop variable",
    ),
    (
        "for int r in [0:1] {\n#pragma detector c[0]@r\nc[0] = measure q[0];\n}",
        3,
        18,
        "'c[0]@r': c[0] is not measured yet in this iteration (at r = 0)",
    ),
    (
        "c[1] = measure q[0];\nfor int r in [0:1] {\nc[r] = measure q[0];\n"
        "#pragma detector c[1]@r-1\n}",
        5,
        18,
        "'c[1]@r-1': c[1] is not measured in iteration r = 0 (at r = 1)",
    ),
    (
        "for int r in [0:1] {\nc[0] = measure q[0];\n#pragma detector c[0]@r-1\n}",
        4,
        18,
        "'c[0]@r-1' refers to the last measurement of c[0] before the loop, but c[0] "
        "is not measured before the loop (at r = 0)",
    ),
    (
        "c[0] = measure q[0];\nfor int r in [0:1] {\nc[0] = measure q[0];\n"
        "#pragma detector c[0]@r-2\n}",
        5,
        18,
        "'c[0]@r-2' refers to iteration r = -2 (at r = 0); the earliest that can be "
        "referenced is r = -1, the code before the loop",
    ),
    # constant folding
    ("rz(pi/0) q[0];", 2, 4, "division by zero"),
    (
        "gate g(t) a { rz(pi/t) a; }\ng(0) q[0];",
        3,
        1,
        "division by zero in the body of gate 'g' (line 2)",
    ),
    (
        "gate inner(t) a { rz(1/t) a; }\ngate outer(u) a { inner(u - 1) a; }\n"
        "outer(1) q[0];",
        4,
        1,
        "division by zero in the body of gate 'inner' (line 2)",
    ),
]


@pytest.mark.parametrize(("src", "line", "col", "message"), CASES)
def test_each_check(src: str, line: int, col: int, message: str) -> None:
    assert errors(src) == [(line, col, message)]


def test_unsupported_version() -> None:
    assert errors("OPENQASM 2.0;\nqubit q;", prelude="") == [
        (1, 1, "unsupported OpenQASM version 2.0; ftqasm reads OpenQASM 3")
    ]


def test_use_before_declaration() -> None:
    assert errors("h late;\nqubit late;", prelude="") == [
        (1, 3, "'late' is used before it is declared (line 2)")
    ]


def test_all_errors_are_collected_and_sorted() -> None:
    src = "gate g a { g a; }\nfoo q[0];\nh q[9];\ncx q[0], q[0];"
    assert [(line, col) for line, col, _ in errors(src)] == [
        (2, 12),
        (3, 1),
        (4, 3),
        (5, 10),
    ]


def test_loop_errors_are_reported_once() -> None:
    assert errors("for int r in [0:5] { foo q[0]; h q[9]; }") == [
        (2, 22, "unknown gate 'foo'"),
        (2, 34, "index 9 is out of range for 'q', which has 3 qubits (at r = 0)"),
    ]


def test_empty_loop_body_is_not_checked() -> None:
    # The range error is the only one; the body never runs.
    assert errors("for int r in [1:0] { foo q[0]; }") == [
        (2, 1, "empty loop range [1:0]: the start is greater than the end")
    ]


# --- constant folding ------------------------------------------------------------


def test_fold_respects_precedence() -> None:
    assert fold(expr("-pi/2*3"), {}) == pytest.approx(-3 * math.pi / 2)


def test_fold_binds_names() -> None:
    assert fold(expr("theta / 2 + 1"), {"theta": math.pi}) == pytest.approx(
        math.pi / 2 + 1
    )


def test_evaluate_keeps_integers() -> None:
    value = evaluate(expr("2 * r - 1"), {"r": 3})
    assert value == 5 and isinstance(value, int)
    assert isinstance(fold(expr("2"), {}), float)


# --- fault-tolerance pragmas (Phase 8) -------------------------------------------


@pytest.mark.parametrize(
    "src",
    [
        "#pragma data_qubits q[0], q[2], one\n#pragma code_distance 3",
        "#pragma data_qubits q",
        "for int r in [0:2] {\n  #pragma code_distance 3\n}",
    ],
)
def test_valid_ft_pragmas(src: str) -> None:
    assert errors(src) == []


@pytest.mark.parametrize(
    ("src", "line", "col", "message"),
    [
        (
            "#pragma data_qubits q[3]",
            2,
            21,
            "index 3 is out of range for 'q', which has 3 qubits",
        ),
        ("#pragma data_qubits c", 2, 21, "'c' is a bit register, not a qubit"),
        ("#pragma data_qubits zz", 2, 21, "undeclared name 'zz'"),
        (
            "#pragma code_distance 3\n#pragma code_distance 5",
            3,
            1,
            "the code distance is already declared at line 2",
        ),
    ],
)
def test_bad_ft_pragmas(src: str, line: int, col: int, message: str) -> None:
    assert errors(src) == [(line, col, message)]
