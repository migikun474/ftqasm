"""Semantic analysis: checks a parsed program and collects every error.

`analyze(program)` returns all errors (sorted by position) together with the symbol
tables. Loops are walked once per iteration with the loop variable bound, so index
ranges and pragma bit references are checked against real values. An error that
repeats in several iterations is reported once, for the first iteration.

`evaluate` and `fold` are the constant folder for expressions, shared with lowering.
"""

import math
from collections.abc import Mapping
from dataclasses import dataclass, field

from ftqasm import ast
from ftqasm.ast import source

# --- results ---------------------------------------------------------------------


@dataclass(frozen=True)
class SemanticError:
    line: int
    col: int
    message: str


@dataclass(frozen=True)
class Register:
    name: str
    kind: str  # "qubit" or "bit"
    size: int | None  # None for the single form `qubit q;`
    line: int
    col: int


@dataclass(frozen=True)
class GateSignature:
    name: str
    num_params: int
    num_qubits: int
    definition: ast.GateDef | None = None  # None for built-in gates


BUILTIN_GATES: dict[str, GateSignature] = {
    name: GateSignature(name, num_params, num_qubits)
    for name, num_params, num_qubits in [
        ("id", 0, 1),
        ("x", 0, 1),
        ("y", 0, 1),
        ("z", 0, 1),
        ("h", 0, 1),
        ("s", 0, 1),
        ("sdg", 0, 1),
        ("t", 0, 1),
        ("tdg", 0, 1),
        ("rx", 1, 1),
        ("ry", 1, 1),
        ("rz", 1, 1),
        ("cx", 0, 2),
        ("cz", 0, 2),
        ("swap", 0, 2),
    ]
}

KNOWN_INCLUDES = ("stdgates.inc",)


@dataclass(frozen=True)
class Analysis:
    errors: tuple[SemanticError, ...]
    registers: dict[str, Register]
    gates: dict[str, GateSignature]


def analyze(program: ast.Program) -> Analysis:
    return _Checker(program).run()


# --- constant folding ------------------------------------------------------------


class EvalError(Exception):
    def __init__(self, node: ast.Node, message: str) -> None:
        self.node = node
        self.message = message
        super().__init__(message)


def evaluate(expr: ast.Expr, bindings: Mapping[str, int | float]) -> int | float:
    """The value of `expr`. Integers stay integers except through `/`."""
    match expr:
        case ast.Number(value=value):
            return value
        case ast.Pi():
            return math.pi
        case ast.Name(name=name):
            if name not in bindings:
                raise EvalError(expr, f"undeclared name '{name}'")
            return bindings[name]
        case ast.UnaryOp(operand=operand):
            return -evaluate(operand, bindings)
        case ast.BinOp(op=op, left=left, right=right):
            a, b = evaluate(left, bindings), evaluate(right, bindings)
            if op == "+":
                return a + b
            if op == "-":
                return a - b
            if op == "*":
                return a * b
            if b == 0:
                raise EvalError(expr, "division by zero")
            return a / b
    raise TypeError(f"not an expression: {expr!r}")


def fold(expr: ast.Expr, bindings: Mapping[str, int | float]) -> float:
    """Fold an angle expression to a float once its names are bound."""
    return float(evaluate(expr, bindings))


def names_in(expr: ast.Expr) -> list[ast.Name]:
    match expr:
        case ast.Name():
            return [expr]
        case ast.UnaryOp(operand=operand):
            return names_in(operand)
        case ast.BinOp(left=left, right=right):
            return names_in(left) + names_in(right)
    return []


# --- the checker -----------------------------------------------------------------

Bit = tuple[str, int]  # (register name, index); a single bit or qubit has index 0


class ResolveError(Exception):
    def __init__(self, message: str) -> None:
        self.message = message
        super().__init__(message)


@dataclass
class LoopFrame:
    var: str
    start: int
    value: int
    loop_start: int  # record length when the loop began
    iteration_starts: dict[int, int] = field(default_factory=dict)


class MeasurementRecord:
    """The numbered list of measurements, in the order they happen.

    Both the checker and the lowering pass walk the program in execution order
    (loops unrolled) and keep one of these. It owns the enclosing-loop stack, so it
    can resolve pragma references such as `c[0]@r-1` to a record index, following
    the rules in docs/language.md.
    """

    def __init__(self) -> None:
        self.length = 0
        self.history: dict[Bit, list[int]] = {}
        self.loops: list[LoopFrame] = []

    def measure(self, bit: Bit) -> int:
        index = self.length
        self.history.setdefault(bit, []).append(index)
        self.length += 1
        return index

    def latest(self, bit: Bit) -> int | None:
        records = self.history.get(bit)
        return records[-1] if records else None

    def enter_loop(self, var: str, start: int) -> LoopFrame:
        frame = LoopFrame(var, start, start, self.length)
        self.loops.append(frame)
        return frame

    def start_iteration(self, frame: LoopFrame, value: int) -> None:
        frame.value = value
        frame.iteration_starts[value] = self.length

    def exit_loop(self) -> None:
        self.loops.pop()

    def bindings(self) -> dict[str, int | float]:
        return {frame.var: frame.value for frame in self.loops}

    def when(self) -> str:
        """' (at r = 2)', naming the current iteration of every enclosing loop."""
        if not self.loops:
            return ""
        return " (at " + ", ".join(f"{f.var} = {f.value}" for f in self.loops) + ")"

    def resolve(self, b: ast.BitRef) -> int:
        """The record index `b` names. Raises `ResolveError` if there is none."""
        bit = (b.name, b.index)
        records = self.history.get(bit, [])
        text = source(b)
        if b.iteration is None:
            if not records:
                raise ResolveError(f"{text} has not been measured before this pragma")
            return records[-1]
        if not self.loops:
            raise ResolveError(f"'{text}' uses '@{b.iteration}' outside a for loop")
        loop = next((f for f in reversed(self.loops) if f.var == b.iteration), None)
        if loop is None:
            raise ResolveError(
                f"'@{b.iteration}' in '{text}' is not an enclosing loop variable"
            )
        target = loop.value - b.offset
        var, name = loop.var, f"{b.name}[{b.index}]"
        if target >= loop.start:
            lo = loop.iteration_starts[target]
            hi = loop.iteration_starts.get(target + 1, self.length)
            found = [r for r in records if lo <= r < hi]
            if not found:
                if b.offset == 0:
                    where = "yet in this iteration"
                else:
                    where = f"in iteration {var} = {target}"
                raise ResolveError(
                    f"'{text}': {name} is not measured {where}{self.when()}"
                )
            return found[-1]
        if target == loop.start - 1:
            found = [r for r in records if r < loop.loop_start]
            if not found:
                raise ResolveError(
                    f"'{text}' refers to the last measurement of {name} before the "
                    f"loop, but {name} is not measured before the loop{self.when()}"
                )
            return found[-1]
        raise ResolveError(
            f"'{text}' refers to iteration {var} = {target}{self.when()}; the "
            f"earliest that can be referenced is {var} = {loop.start - 1}, the "
            "code before the loop"
        )


class _Checker:
    def __init__(self, program: ast.Program) -> None:
        self.program = program
        self.errors: dict[tuple[int, int], SemanticError] = {}
        self.registers: dict[str, Register] = {}
        self.gates: dict[str, GateSignature] = dict(BUILTIN_GATES)
        self.recursive: set[str] = set()
        self.record = MeasurementRecord()
        self.code_distance: ast.CodeDistance | None = None
        self.top_level_decls = {
            s.name: s
            for s in reversed(program.statements)
            if isinstance(s, (ast.QubitDecl, ast.BitDecl))
        }

    def run(self) -> Analysis:
        self.check_version()
        self.collect_gates()
        self.walk(self.program.statements, top_level=True)
        errors = sorted(self.errors.values(), key=lambda e: (e.line, e.col))
        return Analysis(tuple(errors), self.registers, self.gates)

    def error(self, node: ast.Node, message: str) -> None:
        self.errors.setdefault(
            (node.line, node.col), SemanticError(node.line, node.col, message)
        )

    def check_version(self) -> None:
        version = self.program.version
        if version is not None and version.split(".")[0] != "3":
            self.error(
                self.program,
                f"unsupported OpenQASM version {version}; ftqasm reads OpenQASM 3",
            )

    # --- gate definitions ---------------------------------------------------------

    def collect_gates(self) -> None:
        """Gate names are global, so a gate may call one defined later in the file."""
        defs = [s for s in self.program.statements if isinstance(s, ast.GateDef)]
        for d in defs:
            existing = self.gates.get(d.name)
            if existing is None:
                self.gates[d.name] = GateSignature(
                    d.name, len(d.params), len(d.qubits), d
                )
            elif existing.definition is None:
                self.error(d, f"gate '{d.name}' is built in and cannot be redefined")
            else:
                first = existing.definition.line
                self.error(d, f"gate '{d.name}' is already defined at line {first}")
        defined = [g.definition for g in self.gates.values() if g.definition]
        for d in defined:
            self.check_gate_def(d)
        self.find_recursion(defined)

    def check_gate_def(self, d: ast.GateDef) -> None:
        seen: set[str] = set()
        for name in (*d.params, *d.qubits):
            if name in seen:
                self.error(d, f"'{name}' is declared twice in gate '{d.name}'")
            seen.add(name)
        for call in d.body:
            sig = self.gates.get(call.name)
            if sig is None:
                self.error(call, f"unknown gate '{call.name}'")
            else:
                self.check_arity(call, sig)
            for expr in call.params:
                for n in names_in(expr):
                    if n.name not in d.params:
                        self.error(
                            n,
                            f"undeclared name '{n.name}' in gate '{d.name}'; a gate "
                            "body can only use its own parameters",
                        )
            used: set[str] = set()
            for ref in call.qubits:
                if ref.name not in d.qubits:
                    self.error(
                        ref,
                        f"'{ref.name}' is not a qubit argument of gate '{d.name}'; a "
                        "gate body can only use its own qubit arguments",
                    )
                elif ref.index is not None:
                    self.error(ref, f"gate argument '{ref.name}' cannot be indexed")
                elif ref.name in used:
                    self.error(
                        ref, f"qubit '{ref.name}' is used twice in one gate call"
                    )
                used.add(ref.name)

    def find_recursion(self, defs: list[ast.GateDef]) -> None:
        """Report each cycle in the gate call graph at the call that closes it."""
        custom = {d.name for d in defs}
        done: set[str] = set()
        stack: list[str] = []

        def visit(d: ast.GateDef) -> None:
            stack.append(d.name)
            for call in d.body:
                if call.name not in custom:
                    continue
                if call.name in stack:
                    cycle = stack[stack.index(call.name) :]
                    self.recursive.update(cycle)
                    path = " -> ".join([*cycle, call.name])
                    self.error(call, f"recursive gate definition: {path}")
                elif call.name not in done:
                    callee = self.gates[call.name].definition
                    assert callee is not None
                    visit(callee)
            stack.pop()
            done.add(d.name)

        for d in defs:
            if d.name not in done:
                visit(d)

    def check_arity(self, call: ast.GateCall, sig: GateSignature) -> bool:
        ok = True
        if len(call.params) != sig.num_params:
            self.error(
                call,
                f"gate '{sig.name}' takes {_count(sig.num_params, 'parameter')}, "
                f"but {len(call.params)} {_were(len(call.params))} given",
            )
            ok = False
        if len(call.qubits) != sig.num_qubits:
            self.error(
                call,
                f"gate '{sig.name}' takes {_count(sig.num_qubits, 'qubit')}, "
                f"but {len(call.qubits)} {_were(len(call.qubits))} given",
            )
            ok = False
        return ok

    # --- statements ---------------------------------------------------------------

    def walk(self, statements: tuple[ast.Statement, ...], top_level: bool) -> None:
        for s in statements:
            self.statement(s, top_level)

    def statement(self, s: ast.Statement, top_level: bool) -> None:
        match s:
            case ast.Include():
                self.include(s, top_level)
            case ast.QubitDecl():
                self.declare(s, "qubit", top_level)
            case ast.BitDecl():
                self.declare(s, "bit", top_level)
            case ast.GateDef():
                if not top_level:
                    self.error(s, "gate definitions are only allowed at the top level")
            case ast.GateCall():
                self.gate_call(s)
            case ast.Measure():
                bits = self.resolve(s.bit, "bit")
                self.resolve(s.qubit, "qubit")
                for bit in bits:
                    self.record.measure(bit)
            case ast.Reset():
                self.resolve(s.qubit, "qubit")
            case ast.Barrier():
                for ref in s.qubits:
                    self.resolve(ref, "qubit", whole_register_ok=True)
            case ast.If():
                self.if_stmt(s)
            case ast.For():
                self.for_loop(s)
            case ast.Detector() | ast.Observable():
                for b in s.bits:
                    self.bit_ref(b)
            case ast.DataQubits():
                for ref in s.qubits:
                    self.resolve(ref, "qubit", whole_register_ok=True)
            case ast.CodeDistance():
                first = self.code_distance
                if first is None:
                    self.code_distance = s
                elif first is not s:  # a loop body is walked more than once
                    self.error(
                        s, f"the code distance is already declared at line {first.line}"
                    )

    def include(self, s: ast.Include, top_level: bool) -> None:
        if not top_level:
            self.error(s, "include is only allowed at the top level")
        elif s.path not in KNOWN_INCLUDES:
            self.error(
                s, f"unknown include '{s.path}'; only \"stdgates.inc\" is available"
            )

    def declare(self, s: ast.QubitDecl | ast.BitDecl, kind: str, top: bool) -> None:
        if not top:
            self.error(s, "declarations are only allowed at the top level")
        if s.name in self.registers:
            first = self.registers[s.name].line
            if (first, self.registers[s.name].col) != (s.line, s.col):
                self.error(s, f"'{s.name}' is already declared at line {first}")
            return
        if s.name in self.gates:
            self.error(s, f"'{s.name}' is already the name of a gate")
            return
        if s.size == 0:
            self.error(s, f"register '{s.name}' must have at least one {kind}")
            return
        self.registers[s.name] = Register(s.name, kind, s.size, s.line, s.col)

    def gate_call(self, call: ast.GateCall) -> None:
        sig = self.gates.get(call.name)
        if sig is None:
            if call.name in self.registers:
                self.error(call, f"'{call.name}' is a register, not a gate")
            else:
                self.error(call, f"unknown gate '{call.name}'")
        arity_ok = sig is not None and self.check_arity(call, sig)
        values: list[float] = []
        for expr in call.params:
            try:
                values.append(fold(expr, self.loop_bindings()))
            except EvalError as err:
                self.error(err.node, err.message)
        seen: set[Bit] = set()
        for ref in call.qubits:
            for bit in self.resolve(ref, "qubit"):
                if bit in seen:
                    self.error(
                        ref,
                        f"qubit {_show(bit, self.registers)} is used twice in "
                        "one gate call",
                    )
                seen.add(bit)
        if arity_ok and len(values) == len(call.params) and sig.definition:
            self.check_body_angles(sig, values, call)

    def check_body_angles(
        self, sig: GateSignature, values: list[float], call: ast.GateCall
    ) -> None:
        """Fold every angle in the (nested) body of a custom gate with real values."""
        if sig.name in self.recursive or sig.definition is None:
            return
        bindings = dict(zip(sig.definition.params, values, strict=True))
        for inner in sig.definition.body:
            try:
                inner_values = [fold(e, bindings) for e in inner.params]
            except EvalError as err:
                self.error(
                    call,
                    f"{err.message} in the body of gate '{sig.name}' "
                    f"(line {err.node.line})",
                )
                return
            callee = self.gates.get(inner.name)
            if callee and callee.definition and callee.num_params == len(inner_values):
                self.check_body_angles(callee, inner_values, call)

    def if_stmt(self, s: ast.If) -> None:
        for bit in self.resolve(s.bit, "bit"):
            if self.record.latest(bit) is None:
                self.error(
                    s.bit,
                    f"{_show(bit, self.registers)} is used in an if condition before "
                    "it is measured",
                )
        if not s.body:
            self.error(s, "an if body must be one gate call, but it is empty")
        elif len(s.body) > 1:
            self.error(
                s,
                f"an if body must be one gate call, not {len(s.body)} statements",
            )
        elif not isinstance(s.body[0], ast.GateCall):
            kind = _DESCRIPTIONS.get(type(s.body[0]), "pragma")
            self.error(s.body[0], f"an if body must be a gate call, not {kind}")
        else:
            self.gate_call(s.body[0])

    def for_loop(self, s: ast.For) -> None:
        if s.var in self.registers or s.var in self.top_level_decls:
            self.error(s, f"loop variable '{s.var}' has the same name as a register")
        elif s.var in self.gates:
            self.error(s, f"loop variable '{s.var}' has the same name as a gate")
        elif any(loop.var == s.var for loop in self.record.loops):
            self.error(s, f"loop variable '{s.var}' is already used by an outer loop")
        if s.start > s.end:
            self.error(
                s,
                f"empty loop range [{s.start}:{s.end}]: the start is greater than "
                "the end",
            )
            return
        frame = self.record.enter_loop(s.var, s.start)
        for value in range(s.start, s.end + 1):
            self.record.start_iteration(frame, value)
            self.walk(s.body, top_level=False)
        self.record.exit_loop()

    # --- references ---------------------------------------------------------------

    def loop_bindings(self) -> dict[str, int | float]:
        return self.record.bindings()

    def lookup(self, ref: ast.Ref | ast.BitRef) -> Register | None:
        reg = self.registers.get(ref.name)
        if reg is not None:
            return reg
        name = ref.name
        if name in self.gates:
            self.error(ref, f"'{name}' is a gate, not a register")
        elif any(loop.var == name for loop in self.record.loops):
            self.error(ref, f"'{name}' is a loop variable, not a register")
        elif name in self.top_level_decls:
            line = self.top_level_decls[name].line
            self.error(ref, f"'{name}' is used before it is declared (line {line})")
        else:
            self.error(ref, f"undeclared name '{name}'")
        return None

    def resolve(
        self, ref: ast.Ref, kind: str, whole_register_ok: bool = False
    ) -> list[Bit]:
        """The bits or qubits `ref` names, or [] after reporting an error."""
        reg = self.lookup(ref)
        if reg is None:
            return []
        if reg.kind != kind:
            self.error(ref, f"'{ref.name}' is a {reg.kind} register, not a {kind}")
            return []
        if ref.index is None:
            if reg.size is None:
                return [(reg.name, 0)]
            if whole_register_ok:
                return [(reg.name, i) for i in range(reg.size)]
            self.error(
                ref,
                f"'{ref.name}' has {_count(reg.size, kind)}; pick one with an index, "
                f"such as {ref.name}[0]",
            )
            return []
        if reg.size is None:
            self.error(ref, f"'{ref.name}' is a single {kind} and cannot be indexed")
            return []
        index = self.index(ref.index)
        if index is None:
            return []
        if not 0 <= index < reg.size:
            self.error(
                ref,
                f"index {index} is out of range for '{ref.name}', which has "
                f"{_count(reg.size, kind)}{self.record.when()}",
            )
            return []
        return [(reg.name, index)]

    def index(self, expr: ast.Expr) -> int | None:
        try:
            value = evaluate(expr, self.loop_bindings())
        except EvalError as err:
            self.error(err.node, err.message)
            return None
        if isinstance(value, float) and not value.is_integer():
            self.error(
                expr,
                f"an index must be a whole number, but {source(expr)} is {value:g}",
            )
            return None
        return int(value)

    def bit_ref(self, b: ast.BitRef) -> None:
        """Check a pragma bit reference against the measurement record."""
        reg = self.lookup(b)
        if reg is None:
            return
        if reg.kind != "bit":
            self.error(b, f"'{b.name}' is a qubit register, not a bit")
            return
        if reg.size is None:
            self.error(
                b,
                f"'{b.name}' is a single bit; pragmas can only refer to bits of a "
                "bit register, such as c[0]",
            )
            return
        if not 0 <= b.index < reg.size:
            self.error(
                b,
                f"index {b.index} is out of range for '{b.name}', which has "
                f"{_count(reg.size, 'bit')}",
            )
            return
        try:
            self.record.resolve(b)
        except ResolveError as err:
            self.error(b, err.message)


_DESCRIPTIONS: dict[type, str] = {
    ast.Include: "an include",
    ast.QubitDecl: "a declaration",
    ast.BitDecl: "a declaration",
    ast.GateDef: "a gate definition",
    ast.Measure: "a measurement",
    ast.Reset: "a reset",
    ast.Barrier: "a barrier",
    ast.If: "another if",
    ast.For: "a for loop",
}


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def _were(n: int) -> str:
    return "was" if n == 1 else "were"


def _show(bit: Bit, registers: Mapping[str, Register]) -> str:
    name, index = bit
    return name if registers[name].size is None else f"{name}[{index}]"
