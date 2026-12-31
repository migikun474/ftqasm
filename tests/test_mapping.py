from collections.abc import Callable
from pathlib import Path

import pytest

from ftqasm import ir
from ftqasm.backends.stim_backend import to_stim
from ftqasm.cli import ERROR_EXIT_CODE, main
from ftqasm.ft_check import check_ft
from ftqasm.mapping import (
    MappingError,
    coupling_edges,
    device_edges,
    grid_edges,
    route_with_qiskit,
    undirected,
)

EXAMPLES = Path(__file__).parent.parent / "examples"
ToIR = Callable[[str], ir.Circuit]


def example(to_ir: ToIR, name: str) -> ir.Circuit:
    return to_ir((EXAMPLES / f"{name}.qasm").read_text())


# --- coupling maps ---------------------------------------------------------------


def test_grid_edges() -> None:
    assert grid_edges(2) == [(0, 1), (0, 2), (1, 3), (2, 3)]
    assert len(grid_edges(5)) == 2 * 5 * 4


def test_undirected() -> None:
    assert undirected([(1, 0), (0, 1), (2, 1), (3, 3)]) == [(0, 1), (1, 2)]


def test_heavy_hex_device() -> None:
    edges = device_edges("fake_sherbrooke")
    assert len(edges) == 144
    degree: dict[int, int] = {}
    for a, b in edges:
        degree[a] = degree.get(a, 0) + 1
        degree[b] = degree.get(b, 0) + 1
    assert max(degree.values()) == 3  # heavy-hex: no qubit has more than 3 neighbours
    assert len(device_edges("fake_torino")) == 150


def test_coupling_edges() -> None:
    assert coupling_edges("grid", 17) == grid_edges(5)
    assert coupling_edges("grid", 16) == grid_edges(4)
    assert coupling_edges("grid:6", 17) == grid_edges(6)


@pytest.mark.parametrize(
    ("spec", "message"),
    [
        ("grid:3", "device 'grid:3' has 9 qubits, but the circuit needs 17"),
        (
            "fake_nowhere",
            "unknown device 'fake_nowhere'; use grid, grid:<n>, or a fake IBM device "
            "such as fake_sherbrooke or fake_torino",
        ),
    ],
)
def test_bad_devices(spec: str, message: str) -> None:
    with pytest.raises(MappingError) as exc:
        coupling_edges(spec, 17)
    assert str(exc.value) == message


# --- routing with Qiskit and reading back ----------------------------------------


def test_rep_code_needs_no_swaps(to_ir: ToIR) -> None:
    circuit = example(to_ir, "rep_code_d3")
    routed = route_with_qiskit(circuit, coupling_edges("fake_sherbrooke", 5))
    assert routed.swaps == 0
    assert len(routed.physical) == 5
    report = check_ft(routed.circuit)
    assert report.distance is not None and report.distance.value == 3


def test_routed_circuit_keeps_detectors_and_is_deterministic(to_ir: ToIR) -> None:
    circuit = example(to_ir, "surface_d3")
    routed = route_with_qiskit(circuit, coupling_edges("grid", 17))
    assert routed.swaps > 0
    kinds = [ir.Detector, ir.Observable]
    for kind in kinds:
        before = [op for op in circuit.ops if isinstance(op, kind)]
        after = [op for op in routed.circuit.ops if isinstance(op, kind)]
        assert len(after) == len(before)
        assert [op.origin for op in after] == [op.origin for op in before]
    stim_circuit = to_stim(routed.circuit)
    assert not stim_circuit.compile_detector_sampler().sample(500).any()
    assert routed.circuit.qubits == tuple(f"${p}" for p in routed.physical)


def test_every_routed_operation_keeps_a_source_position(to_ir: ToIR) -> None:
    circuit = example(to_ir, "surface_d3")
    routed = route_with_qiskit(circuit, coupling_edges("fake_torino", 17))
    assert all(op.origin.line > 0 for op in routed.circuit.ops)
    # Apart from SWAPs, routing only moves operations between qubits.
    names = [op.name for op in routed.circuit.ops if isinstance(op, ir.Gate)]
    assert names.count("swap") == routed.swaps
    original = [op.name for op in circuit.ops if isinstance(op, ir.Gate)]
    assert sorted(n for n in names if n != "swap") == sorted(original)


def test_qiskit_routing_breaks_the_surface_code_distance(to_ir: ToIR) -> None:
    # The Phase 9 baseline: Qiskit's SWAPs let two faults cause a logical error.
    circuit = example(to_ir, "surface_d3")
    for device in ["grid", "fake_sherbrooke", "fake_torino"]:
        routed = route_with_qiskit(circuit, coupling_edges(device, 17))
        report = check_ft(routed.circuit)
        assert report.distance is not None and report.distance.value == 2, device


def test_conditional_gates_survive_routing(to_ir: ToIR) -> None:
    src = (
        "qubit[3] q; bit[2] c;\n"
        "h q[0];\ncx q[0], q[2];\nc[0] = measure q[0];\nif (c[0]) x q[2];\n"
        "c[1] = measure q[2];\n#pragma detector c[1]\n"
    )
    routed = route_with_qiskit(to_ir(src), [(0, 1), (1, 2)])
    gates = [op for op in routed.circuit.ops if isinstance(op, ir.Gate)]
    feedback = [g for g in gates if g.condition is not None]
    assert [(g.name, g.condition, g.origin.line) for g in feedback] == [("x", 0, 5)]
    assert not to_stim(routed.circuit).compile_detector_sampler().sample(200).any()


# --- the CLI ---------------------------------------------------------------------


def test_check_ft_with_device(capsys: pytest.CaptureFixture[str]) -> None:
    path = EXAMPLES / "surface_d3.qasm"
    assert main(["check", "--ft", "--device", "grid", str(path)]) == ERROR_EXIT_CODE
    captured = capsys.readouterr()
    assert "distance: 2 (expected 3)" in captured.out
    assert f"{path}: note: routed onto grid with Qiskit: " in captured.err
    assert "check (b) skipped: SWAPs move the data qubits" in captured.err


def test_compile_with_device(capsys: pytest.CaptureFixture[str]) -> None:
    path = EXAMPLES / "rep_code_d3.qasm"
    assert main(["compile", str(path), "--target", "qasm3", "--device", "grid"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("OPENQASM 3.0;\n")
    assert "Qubit map: q[0] = $" in out


def test_unknown_device(capsys: pytest.CaptureFixture[str]) -> None:
    path = EXAMPLES / "bell.qasm"
    code = main(["compile", str(path), "--target", "stim", "--device", "fake_mars"])
    assert code == ERROR_EXIT_CODE
    assert "unknown device 'fake_mars'" in capsys.readouterr().err


def test_device_on_check_needs_ft(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["check", "--device", "grid", str(EXAMPLES / "bell.qasm")])
    assert exc.value.code == 2
    assert "--device only applies to check with --ft" in capsys.readouterr().err
