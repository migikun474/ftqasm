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

The minimum viable product (Phases 0–5) is complete:
- parsing and checking (`ftqasm check`);
- lowering to IR;
- Stim output with `none`, `depolarizing` and `si1000` noise;
- flat OpenQASM 3 output for hardware.

Phase 6 adds `ftqasm test`, which runs the `#pragma expect` assertions written inside
circuit files. Phase 7 infers detectors for circuits that declare none. Phase 8 adds
`ftqasm check --ft`, which finds single faults that break fault tolerance, such as
hook errors, and computes the circuit-level distance. All are described in
[docs/design.md](docs/design.md).

```bash
ftqasm check --ft examples/bad_hook_order.qasm
```

reports warnings at the CNOTs whose hook errors line up with a logical operator,
and `distance: 2 (expected 3)`.

Phase 9 (complete) maps circuits onto hardware connectivity. With `pip install -e ".[mapping]"`:

```bash
ftqasm check --ft --device fake_sherbrooke --router qiskit examples/surface_d3.qasm
ftqasm check --ft --device fake_sherbrooke examples/surface_d3.qasm
```

The first routes the surface code onto a fake IBM heavy-hex device with Qiskit, and
the distance drops from 3 to 2. The second uses ftqasm's router, which only keeps
SWAPs that do not lower the distance, so it stays 3, at the cost of more SWAPs. See
[docs/report.md](docs/report.md).

See [IMPLEMENTATION_LOG.md](IMPLEMENTATION_LOG.md) for progress.

## How to run

```bash
pip install -e ".[dev]"
ftqasm check examples/rep_code_d3.qasm
ftqasm compile examples/rep_code_d3.qasm --target stim --noise depolarizing:0.001
ftqasm test examples/
```

The `compile` command prints a Stim circuit. Its first lines:

```
R 3
X_ERROR(0.001) 3
R 4
X_ERROR(0.001) 4
TICK
CX 0 3
DEPOLARIZE2(0.001) 0 3
...
```

Other targets: `--target qasm3`, a flat OpenQASM 3 program that Qiskit can load,
and `--target ir`, the intermediate representation. The language is described in
[docs/language.md](docs/language.md) and the compiler in
[docs/design.md](docs/design.md).
