# ftqasm

A fault-tolerance-aware compiler and circuit-testing tool for a subset of OpenQASM 3.

`ftqasm` reads small quantum error correction (QEC) circuits written in OpenQASM 3,
checks them (syntax, meaning, and fault tolerance), compiles them to
[Stim](https://github.com/quantumlib/Stim) for noisy simulation and to flattened
OpenQASM 3 for IBM hardware, and runs circuit tests written as `#pragma expect` lines.

Plain conversion to Stim is not new: Qiskit QEC (`get_stim_circuits`) and Qrisp
(`to_stim`, `find_detectors`) already do it. The new parts of this project are
fault-tolerance checking as a compiler pass, a circuit test runner, and routing
that keeps fault tolerance.

## Status

Phase 0 (scaffold). Nothing is implemented yet; see
[IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md) and
[IMPLEMENTATION_LOG.md](IMPLEMENTATION_LOG.md).

## How to run

```bash
pip install -e ".[dev]"
ftqasm --help
```

A working compile example will be added in Phase 5.
