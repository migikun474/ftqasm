"""Command-line entry point: `ftqasm parse|check|compile|test`."""

import argparse
import sys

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
    print(f"ftqasm {args.command}: not implemented yet", file=sys.stderr)
    return NOT_IMPLEMENTED_EXIT_CODE


if __name__ == "__main__":
    sys.exit(main())
