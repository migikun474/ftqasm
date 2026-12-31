"""Command-line entry point: `ftqasm parse|check|compile|test`."""

import argparse
import sys
from pathlib import Path

from ftqasm.ast import format_ast
from ftqasm.lexer import LexError
from ftqasm.parser import ParseError, parse

ERROR_EXIT_CODE = 1
NOT_IMPLEMENTED_EXIT_CODE = 2

SUBCOMMANDS: dict[str, str] = {
    "parse": "parse a file and pretty-print its AST",
    "check": "check a file for errors (and fault tolerance with --ft)",
    "compile": "compile a file to a target (ir, stim, qasm3)",
    "test": "run the '#pragma expect' assertions in .qasm files",
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ftqasm",
        description="Fault-tolerance-aware compiler and circuit tester for OpenQASM 3.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    for name, help_text in SUBCOMMANDS.items():
        sub = subparsers.add_parser(name, help=help_text)
        sub.add_argument("path", help="a .qasm file (or a directory, for 'test')")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "parse":
        return run_parse(args.path)
    print(f"ftqasm {args.command}: not implemented yet", file=sys.stderr)
    return NOT_IMPLEMENTED_EXIT_CODE


def run_parse(path: str) -> int:
    try:
        source = Path(path).read_text()
    except OSError as err:
        print(f"{path}: error: cannot read file: {err.strerror}", file=sys.stderr)
        return ERROR_EXIT_CODE
    try:
        result = parse(source)
    except (LexError, ParseError) as err:
        print(f"{path}:{err.line}:{err.col}: error: {err.message}", file=sys.stderr)
        return ERROR_EXIT_CODE
    for w in result.warnings:
        print(f"{path}:{w.line}:{w.col}: warning: {w.message}", file=sys.stderr)
    print(format_ast(result.program))
    return 0


if __name__ == "__main__":
    sys.exit(main())
