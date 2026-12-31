"""The circuit test runner behind `ftqasm test`.

Tests live in the circuit file as `#pragma expect ...` lines. Each one becomes an
`Outcome`: PASS, FAIL (with a reason) or SKIP (for assertions that need a later
phase). See docs/design.md for what each assertion checks.
"""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

import stim

from ftqasm import ast, ir
from ftqasm.backends.stim_backend import StimTargetError, to_stim
from ftqasm.detectors import InferenceError, ensure_detectors
from ftqasm.ft_check import FtCheckError, check_ft, circuit_distance, fault_circuit
from ftqasm.lexer import LexError
from ftqasm.lower import lower
from ftqasm.noise import Depolarizing
from ftqasm.parser import ParseError, parse
from ftqasm.semantic import BUILTIN_GATES, analyze

SHOTS = 1000
SEED = 0
# The fixed noise model under which two programs' error models are compared.
REFERENCE_NOISE = Depolarizing(0.001)
DEM_TOLERANCE = 1e-9
# How many failing detectors or gates a FAIL reason lists before "...".
MAX_LISTED = 3

PASS, FAIL, SKIP = "PASS", "FAIL", "SKIP"


@dataclass(frozen=True)
class Outcome:
    path: str
    line: int
    assertion: str  # e.g. "expect qubits 5"
    status: str
    reason: str = ""

    def format(self) -> str:
        """e.g. 'bell.qasm:16: expect qubits 3: FAIL (the program has 2 qubits)'."""
        text = f"{self.path}:{self.line}: {self.assertion}: {self.status}"
        return f"{text} ({self.reason})" if self.reason else text


class LoadError(Exception):
    pass


def load(path: Path) -> tuple[ast.Program, ir.Circuit]:
    """Parse, check and lower `path`. Raises `LoadError` with the first problem."""
    try:
        source = path.read_text()
    except OSError as err:
        raise LoadError(f"cannot read {path}: {err.strerror}") from None
    try:
        program = parse(source).program
    except (LexError, ParseError) as err:
        raise LoadError(f"{path}:{err.line}:{err.col}: {err.message}") from None
    analysis = analyze(program)
    if analysis.errors:
        e = analysis.errors[0]
        count = len(analysis.errors)
        more = f" (and {count - 1} more)" if count > 1 else ""
        raise LoadError(f"{path}:{e.line}:{e.col}: {e.message}{more}")
    return program, lower(program, analysis)


def qasm_files(path: Path) -> list[Path]:
    """`path` itself if it is a file, else every .qasm file under it, sorted."""
    return [path] if path.is_file() else sorted(path.rglob("*.qasm"))


def expectations(statements: tuple[ast.Statement, ...]) -> Iterator[ast.Expect]:
    """Every expect pragma, including those inside loops and if bodies."""
    for s in statements:
        if isinstance(s, (ast.For, ast.If)):
            yield from expectations(s.body)
        elif isinstance(s, _EXPECT_TYPES):
            yield s


def run_file(path: Path) -> list[Outcome]:
    """Run every expect pragma in `path`. A file with none gives no outcomes."""
    name = str(path)
    try:
        program, circuit = load(path)
    except LoadError as err:
        return [Outcome(name, 0, "load", FAIL, str(err))]
    return [
        _run(expect, name, path, circuit) for expect in expectations(program.statements)
    ]


def _run(expect: ast.Expect, name: str, path: Path, circuit: ir.Circuit) -> Outcome:
    text = describe(expect)
    match expect:
        case ast.ExpectDeterministic():
            reason = _with_detectors(circuit, check_deterministic)
        case ast.ExpectQubits(count=count):
            reason = check_qubits(circuit, count)
        case ast.ExpectGateset(gates=gates):
            reason = check_gateset(circuit, gates)
        case ast.ExpectEquivalent(path=other):
            reason = _with_detectors(
                circuit, lambda c: check_equivalent(c, path.parent / other)
            )
        case ast.ExpectDistance(distance=distance):
            reason = _with_detectors(circuit, lambda c: check_distance(c, distance))
        case ast.ExpectFt():
            try:
                circuit, _ = ensure_detectors(circuit)
            except InferenceError as err:
                return Outcome(
                    name, expect.line, text, FAIL, f"cannot infer detectors: {err}"
                )
            status, reason = check_fault_tolerance(circuit)
            return Outcome(name, expect.line, text, status, reason)
    status = PASS if reason is None else FAIL
    return Outcome(name, expect.line, text, status, reason or "")


def _with_detectors(
    circuit: ir.Circuit, check: Callable[[ir.Circuit], str | None]
) -> str | None:
    """Run `check` on the circuit, inferring its detectors first if it has none."""
    try:
        circuit, _ = ensure_detectors(circuit)
    except InferenceError as err:
        return f"cannot infer detectors: {err}"
    return check(circuit)


def describe(expect: ast.Expect) -> str:
    match expect:
        case ast.ExpectDeterministic():
            return "expect deterministic"
        case ast.ExpectQubits(count=count):
            return f"expect qubits {count}"
        case ast.ExpectGateset(gates=gates):
            return "expect gateset " + " ".join(gates)
        case ast.ExpectEquivalent(path=path):
            return f"expect equivalent {path}"
        case ast.ExpectDistance(distance=distance):
            return f"expect distance {distance}"
        case ast.ExpectFt():
            return "expect ft"
    raise TypeError(f"not an expect pragma: {expect!r}")


# --- assertions: each returns None on success, or the reason it failed ------------


def check_deterministic(circuit: ir.Circuit) -> str | None:
    """Every detector and observable is 0 in a noiseless simulation."""
    try:
        stim_circuit = to_stim(circuit)
    except StimTargetError as err:
        return "cannot simulate: " + _stim_errors(err)
    sampler = stim_circuit.compile_detector_sampler(seed=SEED)
    detectors, observables = sampler.sample(SHOTS, separate_observables=True)
    problems = []
    det_ops = [op for op in circuit.ops if isinstance(op, ir.Detector)]
    for op, fired in zip(det_ops, detectors.sum(axis=0), strict=True):
        if fired:
            problems.append(
                f"detector at line {op.origin.line} fired in {fired}/{SHOTS}"
            )
    obs_lines = _observable_lines(circuit)
    for index, flipped in enumerate(observables.sum(axis=0)):
        if flipped:
            problems.append(
                f"observable {index} (line {obs_lines.get(index, '?')}) flipped in "
                f"{flipped}/{SHOTS}"
            )
    return _listing(problems) if problems else None


def check_qubits(circuit: ir.Circuit, count: int) -> str | None:
    """The flattened program has exactly `count` qubits."""
    actual = len(circuit.qubits)
    if actual == count:
        return None
    return f"the program has {actual} qubit{'' if actual == 1 else 's'}"


def check_gateset(circuit: ir.Circuit, gates: tuple[str, ...]) -> str | None:
    """Every gate in the flattened program is one of `gates`."""
    unknown = [g for g in gates if g not in BUILTIN_GATES]
    if unknown:
        return (
            f"not built-in gate(s): {', '.join(unknown)}; the flattened program only "
            "contains built-in gates"
        )
    first_use: dict[str, int] = {}
    for op in circuit.ops:
        if isinstance(op, ir.Gate) and op.name not in gates:
            first_use.setdefault(op.name, op.origin.line)
    if not first_use:
        return None
    used = [f"{name} (line {line})" for name, line in first_use.items()]
    return "uses gates outside the set: " + _listing(used)


def check_distance(circuit: ir.Circuit, expected: int) -> str | None:
    """The circuit-level distance is exactly `expected`."""
    noisy = fault_circuit(circuit)
    if noisy.num_observables == 0:
        return "the circuit has no #pragma observable, so its distance is undefined"
    try:
        value = circuit_distance(circuit, noisy).value
    except FtCheckError as err:
        return str(err)
    if value is None:
        return "no undetectable logical error was found within the search limits"
    return None if value == expected else f"the circuit-level distance is {value}"


def check_fault_tolerance(circuit: ir.Circuit) -> tuple[str, str]:
    """No dangerous single fault. PASS notes say which checks were skipped."""
    try:
        report = check_ft(circuit)
    except FtCheckError as err:
        return FAIL, str(err)
    if report.warnings:
        found = [f"line {w.origin.line}: {w.message}" for w in report.warnings]
        return FAIL, _listing(found)
    skipped = [n for n in report.notes if n.startswith("check (b)")]
    return PASS, "; ".join(skipped)


def check_equivalent(circuit: ir.Circuit, other_path: Path) -> str | None:
    """See docs/design.md: tableaux for unitary programs, error models otherwise."""
    try:
        _, other = load(other_path)
        other, _ = ensure_detectors(other)
    except LoadError as err:
        return f"cannot load {other_path}: {err}"
    except InferenceError as err:
        return f"cannot infer detectors for {other_path}: {err}"
    try:
        mine, theirs = to_stim(circuit), to_stim(other)
    except StimTargetError as err:
        return "cannot compare: " + _stim_errors(err)
    if not (_has_measurement(circuit) or _has_measurement(other)):
        return _compare_tableaux(circuit, mine, other, theirs, other_path)
    return _compare_error_models(circuit, other, other_path)


# --- equivalence helpers ---------------------------------------------------------


def _has_measurement(circuit: ir.Circuit) -> bool:
    return any(
        isinstance(op, (ir.Measure, ir.Reset))
        or (isinstance(op, ir.Gate) and op.condition is not None)
        for op in circuit.ops
    )


def _tableau(circuit: ir.Circuit, stim_circuit: stim.Circuit) -> stim.Tableau:
    tableau = stim.Tableau.from_circuit(stim_circuit)
    # Stim only counts qubits that are used; pad with identity to the full count.
    missing = len(circuit.qubits) - len(tableau)
    return tableau + stim.Tableau(missing) if missing > 0 else tableau


def _compare_tableaux(
    circuit: ir.Circuit,
    mine: stim.Circuit,
    other: ir.Circuit,
    theirs: stim.Circuit,
    other_path: Path,
) -> str | None:
    if len(circuit.qubits) != len(other.qubits):
        return (
            f"different qubit counts: {len(circuit.qubits)} here, "
            f"{len(other.qubits)} in {other_path}"
        )
    if _tableau(circuit, mine) == _tableau(other, theirs):
        return None
    return f"the Clifford unitaries differ from {other_path}"


def _compare_error_models(
    circuit: ir.Circuit, other: ir.Circuit, other_path: Path
) -> str | None:
    mine = to_stim(circuit, REFERENCE_NOISE)
    theirs = to_stim(other, REFERENCE_NOISE)
    for what, a, b in [
        ("detectors", mine.num_detectors, theirs.num_detectors),
        ("observables", mine.num_observables, theirs.num_observables),
    ]:
        if a != b:
            return f"different numbers of {what}: {a} here, {b} in {other_path}"
    try:
        rates_a = _error_rates(mine.detector_error_model())
        rates_b = _error_rates(theirs.detector_error_model())
    except ValueError as err:
        return f"cannot build a detector error model: {err}"
    if _canonical(rates_a).approx_equals(_canonical(rates_b), atol=DEM_TOLERANCE):
        return None
    return (
        f"the detector error models differ from {other_path} under "
        f"depolarizing:{REFERENCE_NOISE.p}: {_first_difference(rates_a, rates_b)}"
    )


def _error_rates(dem: stim.DetectorErrorModel) -> dict[tuple[str, ...], float]:
    """Each error mechanism's combined probability, keyed by its sorted targets.

    Two circuits can list the same mechanisms in a different order, or split one
    mechanism into several `error` lines. Combining them makes the comparison
    independent of that.
    """
    rates: dict[tuple[str, ...], float] = {}
    for instruction in dem.flattened():
        if instruction.type != "error":
            continue
        (p,) = instruction.args_copy()
        key = tuple(sorted(str(t) for t in instruction.targets_copy()))
        q = rates.get(key, 0.0)
        rates[key] = q * (1 - p) + p * (1 - q)  # either one fires, not both
    return rates


def _canonical(rates: dict[tuple[str, ...], float]) -> stim.DetectorErrorModel:
    lines = [f"error({rates[key]!r}) {' '.join(key)}" for key in sorted(rates)]
    return stim.DetectorErrorModel("\n".join(lines))


def _first_difference(
    a: dict[tuple[str, ...], float], b: dict[tuple[str, ...], float]
) -> str:
    for key in sorted(set(a) | set(b)):
        pa, pb = a.get(key, 0.0), b.get(key, 0.0)
        if abs(pa - pb) > DEM_TOLERANCE:
            return (
                f"error {' '.join(key)} has probability {pa:.6g} here, {pb:.6g} there"
            )
    return "the error models differ"


# --- formatting helpers ----------------------------------------------------------


def _listing(items: list[str]) -> str:
    shown = ", ".join(items[:MAX_LISTED])
    return shown + (f", ... ({len(items)} in all)" if len(items) > MAX_LISTED else "")


def _observable_lines(circuit: ir.Circuit) -> dict[int, int]:
    lines: dict[int, int] = {}
    for op in circuit.ops:
        if isinstance(op, ir.Observable):
            lines.setdefault(op.index, op.origin.line)
    return lines


def _stim_errors(err: StimTargetError) -> str:
    return "; ".join(f"line {e.origin.line}: {e.message}" for e in err.errors)


_EXPECT_TYPES = (
    ast.ExpectDeterministic,
    ast.ExpectQubits,
    ast.ExpectGateset,
    ast.ExpectEquivalent,
    ast.ExpectDistance,
    ast.ExpectFt,
)
