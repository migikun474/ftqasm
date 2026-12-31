import pytest

from ftqasm.noise import (
    SI1000,
    Depolarizing,
    Layer,
    NoiseModel,
    NoiseSpecError,
    parse_noise,
)


def test_parse_none() -> None:
    assert type(parse_noise("none")) is NoiseModel


def test_parse_models() -> None:
    assert parse_noise("depolarizing:0.001") == Depolarizing(0.001)
    assert parse_noise("si1000:1e-3") == SI1000(0.001)
    assert parse_noise("depolarizing:0") == Depolarizing(0.0)


@pytest.mark.parametrize(
    ("spec", "message"),
    [
        (
            "loud:0.1",
            "unknown noise model 'loud'; expected none, depolarizing:p or si1000:p",
        ),
        ("depolarizing", "'depolarizing' needs a strength, e.g. depolarizing:0.001"),
        ("depolarizing:abc", "noise strength 'abc' is not a number"),
        (
            "depolarizing:-0.1",
            "noise strength -0.1 for depolarizing must be between 0 and 0.75",
        ),
        (
            "depolarizing:0.8",
            "noise strength 0.8 for depolarizing must be between 0 and 0.75",
        ),
        ("si1000:0.3", "noise strength 0.3 for si1000 must be between 0 and 0.2"),
        ("si1000:nan", "noise strength nan for si1000 must be between 0 and 0.2"),
    ],
)
def test_bad_specs(spec: str, message: str) -> None:
    with pytest.raises(NoiseSpecError) as exc:
        parse_noise(spec)
    assert str(exc.value) == message


def test_noiseless_adds_nothing() -> None:
    model = NoiseModel()
    assert model.after_gate("H", (0,)) == []
    assert model.before_measure(0) == []
    assert model.after_reset(0) == []
    assert model.after_layer(Layer(frozenset(), frozenset()), 3) == []


def test_depolarizing() -> None:
    model = Depolarizing(0.01)
    assert model.after_gate("H", (2,)) == ["DEPOLARIZE1(0.01) 2"]
    assert model.after_gate("CX", (0, 1)) == ["DEPOLARIZE2(0.01) 0 1"]
    assert model.before_measure(3) == ["X_ERROR(0.01) 3"]
    assert model.after_reset(3) == ["X_ERROR(0.01) 3"]
    # No idle noise in this model.
    assert model.after_layer(Layer(frozenset({0}), frozenset()), 4) == []


# --- si1000 (Gidney et al. 2021, Table 2) ----------------------------------------


def test_si1000_gate_measure_and_reset_rates() -> None:
    model = SI1000(0.001)
    assert model.after_gate("CZ", (0, 1)) == ["DEPOLARIZE2(0.001) 0 1"]  # CZ(p)
    assert model.after_gate("H", (0,)) == [
        "DEPOLARIZE1(0.0001) 0"
    ]  # AnyClifford1(p/10)
    assert model.before_measure(2) == ["X_ERROR(0.005) 2"]  # MZ(5p)
    assert model.after_reset(2) == ["X_ERROR(0.002) 2"]  # InitZ(2p)


def test_si1000_idle_noise() -> None:
    # Idle(p/10) on qubits not used in a time step without measurement or reset.
    layer = Layer(frozenset({0, 1}), frozenset())
    assert SI1000(0.001).after_layer(layer, 4) == ["DEPOLARIZE1(0.0001) 2 3"]


def test_si1000_resonator_idle_stacks_with_idle() -> None:
    # Qubit 0 is measured. Qubit 1 does a gate meanwhile: ResonatorIdle(2p).
    # Qubit 2 is unused: Idle(p/10) and ResonatorIdle(2p) both apply.
    layer = Layer(frozenset({0, 1}), frozenset({0}))
    assert SI1000(0.001).after_layer(layer, 3) == [
        "DEPOLARIZE1(0.0001) 2",
        "DEPOLARIZE1(0.002) 1 2",
    ]


def test_si1000_native_gates() -> None:
    model = SI1000(0.001)
    assert model.native_gates("CX", (0, 1)) == [
        ("H", (1,)),
        ("CZ", (0, 1)),
        ("H", (1,)),
    ]
    assert model.native_gates("SWAP", (0, 1)) == [
        ("H", (1,)),
        ("CZ", (0, 1)),
        ("H", (1,)),
        ("H", (0,)),
        ("CZ", (1, 0)),
        ("H", (0,)),
        ("H", (1,)),
        ("CZ", (0, 1)),
        ("H", (1,)),
    ]
    assert model.native_gates("CZ", (0, 1)) == [("CZ", (0, 1))]
    assert model.native_gates("S", (0,)) == [("S", (0,))]


def test_other_models_keep_gates() -> None:
    assert NoiseModel().native_gates("CX", (0, 1)) == [("CX", (0, 1))]
    assert Depolarizing(0.1).native_gates("SWAP", (0, 1)) == [("SWAP", (0, 1))]
