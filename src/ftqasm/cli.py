"""Command-line entry point: `ftqasm parse|check|compile|test`."""

import argparse
import sys
from pathlib import Path

from ftqasm import ir
from ftqasm.ast import format_ast
from ftqasm.backends.qasm3_backend import to_qasm3
from ftqasm.backends.stim_backend import StimTargetError, to_stim
from ftqasm.detectors import InferenceError, ensure_detectors
from ftqasm.ft_check import FtCheckError, FtReport, check_ft
from ftqasm.ir import format_circuit
from ftqasm.lexer import LexError
from ftqasm.lower import lower
from ftqasm.mapping import (
    MappingError,
    coupling_edges,
    route_fault_tolerantly,
    route_with_qiskit,
)
from ftqasm.noise import NoiseModel, NoiseSpecError, parse_noise
from ftqasm.parser import ParseError, ParseResult, parse
from ftqasm.semantic import Analysis, analyze
from ftqasm.testing import FAIL, PASS, SKIP, qasm_files, run_file

ERROR_EXIT_CODE = 1

SUBCOMMANDS: dict[str, str] = {
    "parse": "parse a file and pretty-print its AST",
    "check": "check a file for errors (and fault tolerance with --ft)",
    "compile": "compile a file to a target (ir, stim, qasm3)",
    "test": "run the '#pragma expect' assertions in .qasm files",
}

TARGETS = ("ir", "stim", "qasm3")
DEVICE_HELP = (
    "route onto a device first, with Qiskit: grid (the smallest square grid that "
    "fits), grid:<n>, or a fake IBM device such as fake_sherbrooke"
)
ROUTED_SKIP_B = "SWAPs move the data qubits during routing, so it is not run yet"
ROUTERS = ("ftqasm", "qiskit")
ROUTER_HELP = (
    "ftqasm (default): SWAPs only, never lowering the circuit-level distance; "
    "qiskit: Qiskit's transpile, the baseline"
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ftqasm",
        description="Fault-tolerance-aware compiler and circuit tester for OpenQASM 3.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    for name, help_text in SUBCOMMANDS.items():
        sub = subparsers.add_parser(name, help=help_text)
        sub.add_argument("path", help="a .qasm file (or a directory, for 'test')")
    subparsers.choices["check"].add_argument(
        "--ft",
        action="store_true",
        help="also check fault tolerance and compute the circuit-level distance",
    )
    for name in ("check", "compile"):
        sub = subparsers.choices[name]
        suffix = " (needs --ft)" if name == "check" else ""
        sub.add_argument("--device", metavar="DEVICE", help=DEVICE_HELP + suffix)
        sub.add_argument(
            "--router", choices=ROUTERS, default="ftqasm", help=ROUTER_HELP
        )
    compile_parser = subparsers.choices["compile"]
    compile_parser.add_argument(
        "--target", choices=TARGETS, required=True, help="output format"
    )
    compile_parser.add_argument(
        "--noise",
        type=noise_argument,
        default=NoiseModel(),
        metavar="MODEL",
        help="none (default), depolarizing:p or si1000:p; --target stim only",
    )
    return parser


def noise_argument(text: str) -> NoiseModel:
    try:
        return parse_noise(text)
    except NoiseSpecError as err:
        raise argparse.ArgumentTypeError(str(err)) from None


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "compile":
        noisy = type(args.noise) is not NoiseModel
        if noisy and args.target != "stim":
            parser.error("--noise only applies to --target stim")
        return run_compile(args.path, args.target, args.noise, args.device, args.router)
    if args.command == "parse":
        return run_parse(args.path)
    if args.command == "check":
        if args.device and not args.ft:
            parser.error("--device only applies to check with --ft")
        return run_check(args.path, args.ft, args.device, args.router)
    return run_test(args.path)


def run_parse(path: str) -> int:
    result = read_and_parse(path)
    if result is None:
        return ERROR_EXIT_CODE
    print(format_ast(result.program))
    return 0


def run_check(
    path: str, ft: bool = False, device: str | None = None, router: str = "ftqasm"
) -> int:
    result = read_and_parse(path)
    if result is None:
        return ERROR_EXIT_CODE
    analysis = analyze_and_report(path, result)
    if analysis is None:
        return ERROR_EXIT_CODE
    if not ft:
        print(f"{path}: no errors")
        return 0
    try:
        circuit, inferred = ensure_detectors(lower(result.program, analysis))
    except InferenceError as err:
        print(f"{path}: error: cannot check fault tolerance: {err}", file=sys.stderr)
        return ERROR_EXIT_CODE
    if inferred:
        print(f"{path}: note: inferred {inferred} detectors", file=sys.stderr)
    skip_b = None
    if device:
        circuit = route(path, circuit, device, router)
        if circuit is None:
            return ERROR_EXIT_CODE
        skip_b = ROUTED_SKIP_B
    try:
        report = check_ft(circuit, skip_b)
    except FtCheckError as err:
        print(f"{path}: error: cannot check fault tolerance: {err}", file=sys.stderr)
        return ERROR_EXIT_CODE
    return print_ft_report(path, report, circuit.code_distance)


def route(
    path: str, circuit: ir.Circuit, device: str, router: str = "ftqasm"
) -> ir.Circuit | None:
    """Route onto `device` with `router`, printing a note. None after an error."""
    try:
        edges = coupling_edges(device, len(circuit.qubits))
        if router == "qiskit":
            routed = route_with_qiskit(circuit, edges)
        else:
            routed = route_fault_tolerantly(circuit, edges)
    except ImportError as err:
        print(
            f"{path}: error: routing needs Qiskit ({err.name}); install the "
            "mapping extra: pip install -e '.[mapping]'",
            file=sys.stderr,
        )
        return None
    except MappingError as err:
        print(f"{path}: error: {err}", file=sys.stderr)
        return None
    who = "Qiskit" if router == "qiskit" else "the ftqasm router"
    print(
        f"{path}: note: routed onto {device} with {who}: {routed.swaps} SWAPs, "
        f"depth {routed.depth}",
        file=sys.stderr,
    )
    return routed.circuit


def print_ft_report(path: str, report: FtReport, expected: int | None) -> int:
    """Print the warnings, notes and distance; 1 if a problem was found."""
    for w in report.warnings:
        print(
            f"{path}:{w.origin.line}:{w.origin.col}: warning: {w.message}",
            file=sys.stderr,
        )
    for note in report.notes:
        print(f"{path}: note: {note}", file=sys.stderr)
    too_short = False
    if report.distance is not None:
        value = report.distance.value
        if value is None:
            print("distance: no undetectable logical error found within the limits")
        else:
            too_short = expected is not None and value < expected
            shown = f" (expected {expected})" if expected not in (None, value) else ""
            print(f"distance: {value}{shown}")
    if not report.warnings:
        print(f"{path}: no dangerous single faults")
    return ERROR_EXIT_CODE if report.warnings or too_short else 0


def run_compile(
    path: str,
    target: str,
    noise: NoiseModel,
    device: str | None = None,
    router: str = "ftqasm",
) -> int:
    result = read_and_parse(path)
    if result is None:
        return ERROR_EXIT_CODE
    analysis = analyze_and_report(path, result)
    if analysis is None:
        return ERROR_EXIT_CODE
    circuit = lower(result.program, analysis)
    if target != "qasm3":
        # Hardware output does not use detectors, so only the other targets infer.
        try:
            circuit, inferred = ensure_detectors(circuit)
        except InferenceError as err:
            print(f"{path}: error: cannot infer detectors: {err}", file=sys.stderr)
            return ERROR_EXIT_CODE
        if inferred:
            print(
                f"{path}: note: no #pragma detector lines; inferred {inferred} "
                "detectors",
                file=sys.stderr,
            )
    if device:
        circuit = route(path, circuit, device, router)
        if circuit is None:
            return ERROR_EXIT_CODE
    if target == "ir":
        print(format_circuit(circuit))
    elif target == "qasm3":
        print(to_qasm3(circuit), end="")
    else:
        try:
            print(to_stim(circuit, noise))
        except StimTargetError as err:
            for e in err.errors:
                o = e.origin
                print(f"{path}:{o.line}:{o.col}: error: {e.message}", file=sys.stderr)
            return ERROR_EXIT_CODE
    return 0


def run_test(path: str) -> int:
    files = qasm_files(Path(path))
    if not files:
        print(f"{path}: error: no .qasm files found", file=sys.stderr)
        return ERROR_EXIT_CODE
    outcomes = [outcome for f in files for outcome in run_file(f)]
    for outcome in outcomes:
        print(outcome.format())
    counts = {s: sum(o.status == s for o in outcomes) for s in (PASS, FAIL, SKIP)}
    print(f"{counts[PASS]} passed, {counts[FAIL]} failed, {counts[SKIP]} skipped")
    return ERROR_EXIT_CODE if counts[FAIL] else 0


def analyze_and_report(path: str, result: ParseResult) -> Analysis | None:
    """Run semantic analysis. None after printing every error."""
    analysis = analyze(result.program)
    for e in analysis.errors:
        print(f"{path}:{e.line}:{e.col}: error: {e.message}", file=sys.stderr)
    return None if analysis.errors else analysis


def read_and_parse(path: str) -> ParseResult | None:
    """Read and parse `path`, printing warnings. None after printing an error."""
    try:
        source = Path(path).read_text()
    except OSError as err:
        print(f"{path}: error: cannot read file: {err.strerror}", file=sys.stderr)
        return None
    try:
        result = parse(source)
    except (LexError, ParseError) as err:
        print(f"{path}:{err.line}:{err.col}: error: {err.message}", file=sys.stderr)
        return None
    for w in result.warnings:
        print(f"{path}:{w.line}:{w.col}: warning: {w.message}", file=sys.stderr)
    return result


if __name__ == "__main__":
    sys.exit(main())
