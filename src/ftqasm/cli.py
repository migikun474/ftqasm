"""Command-line entry point: `ftqasm parse|check|compile|test`."""

import argparse
import sys
from pathlib import Path

from ftqasm.ast import format_ast
from ftqasm.ir import format_circuit
from ftqasm.lexer import LexError
from ftqasm.lower import lower
from ftqasm.parser import ParseError, ParseResult, parse
from ftqasm.semantic import Analysis, analyze

ERROR_EXIT_CODE = 1
NOT_IMPLEMENTED_EXIT_CODE = 2

SUBCOMMANDS: dict[str, str] = {
    "parse": "parse a file and pretty-print its AST",
    "check": "check a file for errors (and fault tolerance with --ft)",
    "compile": "compile a file to a target (ir, stim, qasm3)",
    "test": "run the '#pragma expect' assertions in .qasm files",
}

TARGETS = ("ir",)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ftqasm",
        description="Fault-tolerance-aware compiler and circuit tester for OpenQASM 3.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    for name, help_text in SUBCOMMANDS.items():
        sub = subparsers.add_parser(name, help=help_text)
        sub.add_argument("path", help="a .qasm file (or a directory, for 'test')")
    subparsers.choices["compile"].add_argument(
        "--target", choices=TARGETS, required=True, help="output format"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "parse":
        return run_parse(args.path)
    if args.command == "check":
        return run_check(args.path)
    if args.command == "compile":
        return run_compile(args.path, args.target)
    print(f"ftqasm {args.command}: not implemented yet", file=sys.stderr)
    return NOT_IMPLEMENTED_EXIT_CODE


def run_parse(path: str) -> int:
    result = read_and_parse(path)
    if result is None:
        return ERROR_EXIT_CODE
    print(format_ast(result.program))
    return 0


def run_check(path: str) -> int:
    result = read_and_parse(path)
    if result is None or analyze_and_report(path, result) is None:
        return ERROR_EXIT_CODE
    print(f"{path}: no errors")
    return 0


def run_compile(path: str, target: str) -> int:
    result = read_and_parse(path)
    if result is None:
        return ERROR_EXIT_CODE
    analysis = analyze_and_report(path, result)
    if analysis is None:
        return ERROR_EXIT_CODE
    circuit = lower(result.program, analysis)
    assert target == "ir"
    print(format_circuit(circuit))
    return 0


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
