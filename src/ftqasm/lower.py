"""Lowering: turn a checked AST into the flat IR in `ir.py`.

Steps, in one walk over the program in execution order:

1. Every qubit gets a global index in declaration order.
2. `for` loops are unrolled with the loop variable bound.
3. Custom gates are inlined recursively, with parameters and qubit arguments
   substituted. Inlined operations keep the call site's position, plus the
   gate-body statements they came through.
4. Every measurement gets the next measurement-record index.
5. Detector and observable pragmas become operations whose bit references are
   resolved to record indices.
6. `if (c[i])` becomes a gate whose `condition` is the latest record index of c[i].

The program must have passed `semantic.analyze`; `lower` refuses one with errors.
"""

from collections.abc import Mapping

from ftqasm import ast, ir
from ftqasm.semantic import Analysis, MeasurementRecord, evaluate, fold


class LoweringError(Exception):
    pass


def lower(program: ast.Program, analysis: Analysis) -> ir.Circuit:
    if analysis.errors:
        raise LoweringError(
            f"cannot lower a program with {len(analysis.errors)} semantic error(s)"
        )
    return _Lowerer(program, analysis).run()


class _Lowerer:
    def __init__(self, program: ast.Program, analysis: Analysis) -> None:
        self.program = program
        self.analysis = analysis
        self.record = MeasurementRecord()
        self.ops: list[ir.Operation] = []
        self.qubit_index: dict[tuple[str, int], int] = {}
        self.qubit_names: list[str] = []
        self.bit_registers: list[tuple[str, int | None]] = []
        self.data_qubits: set[int] | None = None
        self.code_distance: int | None = None

    def run(self) -> ir.Circuit:
        for reg in self.analysis.registers.values():
            if reg.kind == "qubit":
                self.add_qubits(reg.name, reg.size)
            else:
                self.bit_registers.append((reg.name, reg.size))
        self.walk(self.program.statements)
        data = None if self.data_qubits is None else tuple(sorted(self.data_qubits))
        return ir.Circuit(
            tuple(self.ops),
            tuple(self.qubit_names),
            tuple(self.bit_registers),
            self.record.length,
            data,
            self.code_distance,
        )

    def add_qubits(self, name: str, size: int | None) -> None:
        if size is None:
            self.qubit_index[(name, 0)] = len(self.qubit_names)
            self.qubit_names.append(name)
            return
        for i in range(size):
            self.qubit_index[(name, i)] = len(self.qubit_names)
            self.qubit_names.append(f"{name}[{i}]")

    # --- statements ---------------------------------------------------------------

    def walk(self, statements: tuple[ast.Statement, ...]) -> None:
        for s in statements:
            self.statement(s)

    def statement(self, s: ast.Statement) -> None:
        origin = ir.Origin(s.line, s.col)
        match s:
            case ast.GateCall():
                self.gate_call(s, condition=None)
            case ast.Measure():
                bit = self.bit(s.bit)
                record = self.record.measure(bit)
                qubit = self.qubit(s.qubit)
                self.ops.append(ir.Measure(qubit, bit, record, origin=origin))
            case ast.Reset():
                self.ops.append(ir.Reset(self.qubit(s.qubit), origin=origin))
            case ast.Barrier():
                self.ops.append(ir.Barrier(self.barrier_qubits(s), origin=origin))
            case ast.If():
                (call,) = s.body
                assert isinstance(call, ast.GateCall)
                condition = self.record.latest(self.bit(s.bit))
                assert condition is not None
                self.gate_call(call, condition)
            case ast.For():
                frame = self.record.enter_loop(s.var, s.start)
                for value in range(s.start, s.end + 1):
                    self.record.start_iteration(frame, value)
                    self.walk(s.body)
                self.record.exit_loop()
            case ast.Detector(bits=bits):
                records = tuple(self.record.resolve(b) for b in bits)
                self.ops.append(ir.Detector(records, origin=origin))
            case ast.Observable(index=index, bits=bits):
                records = tuple(self.record.resolve(b) for b in bits)
                self.ops.append(ir.Observable(index, records, origin=origin))
            case ast.DataQubits(qubits=refs):
                if self.data_qubits is None:
                    self.data_qubits = set()
                self.data_qubits.update(self.qubits_of(refs))
            case ast.CodeDistance(distance=distance):
                self.code_distance = distance
            # Declarations, includes, gate definitions and expect pragmas produce
            # no operations.

    def gate_call(self, call: ast.GateCall, condition: int | None) -> None:
        params = tuple(fold(e, self.record.bindings()) for e in call.params)
        qubits = tuple(self.qubit(ref) for ref in call.qubits)
        self.emit_gate(
            call.name, params, qubits, condition, ir.Origin(call.line, call.col)
        )

    def emit_gate(
        self,
        name: str,
        params: tuple[float, ...],
        qubits: tuple[int, ...],
        condition: int | None,
        origin: ir.Origin,
    ) -> None:
        """Emit a built-in gate, or inline a custom one."""
        definition = self.analysis.gates[name].definition
        if definition is None:
            self.ops.append(ir.Gate(name, qubits, params, condition, origin=origin))
            return
        bindings: Mapping[str, float] = dict(
            zip(definition.params, params, strict=True)
        )
        arguments = dict(zip(definition.qubits, qubits, strict=True))
        for inner in definition.body:
            frame = ir.GateFrame(name, inner.line, inner.col)
            self.emit_gate(
                inner.name,
                tuple(fold(e, bindings) for e in inner.params),
                tuple(arguments[ref.name] for ref in inner.qubits),
                condition,
                ir.Origin(origin.line, origin.col, (*origin.gates, frame)),
            )

    # --- references ---------------------------------------------------------------

    def index(self, ref: ast.Ref) -> int:
        if ref.index is None:
            return 0
        return int(evaluate(ref.index, self.record.bindings()))

    def qubit(self, ref: ast.Ref) -> int:
        return self.qubit_index[(ref.name, self.index(ref))]

    def bit(self, ref: ast.Ref) -> tuple[str, int]:
        return (ref.name, self.index(ref))

    def barrier_qubits(self, s: ast.Barrier) -> tuple[int, ...]:
        """A bare `barrier;` covers every qubit; `barrier q;` covers register q."""
        if not s.qubits:
            return tuple(range(len(self.qubit_names)))
        return self.qubits_of(s.qubits)

    def qubits_of(self, refs: tuple[ast.Ref, ...]) -> tuple[int, ...]:
        """The qubits `refs` name, with an unindexed register meaning all of it."""
        qubits: list[int] = []
        for ref in refs:
            size = self.analysis.registers[ref.name].size
            if ref.index is None and size is not None:
                qubits.extend(self.qubit_index[(ref.name, i)] for i in range(size))
            else:
                qubits.append(self.qubit(ref))
        return tuple(qubits)
