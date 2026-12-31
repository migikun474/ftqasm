"""Noise models inserted while emitting Stim, chosen with `--noise`.

A model is asked for extra Stim instructions at four points: after a gate, before a
measurement, after a reset, and at the end of each time step (layer), for idle
noise. The rules and their sources are written up in docs/design.md.

- `none`: no noise.
- `depolarizing:p`: DEPOLARIZE1(p) / DEPOLARIZE2(p) after 1- and 2-qubit gates,
  X_ERROR(p) before each measurement and after each reset. No idle noise.
- `si1000:p`: the superconducting-inspired model of Gidney, Newman, Fowler and
  Broughton, "A Fault-Tolerant Honeycomb Memory", Quantum 5, 605 (2021), Table 2.
"""

from dataclasses import dataclass


class NoiseSpecError(Exception):
    """A `--noise` value that cannot be used."""


class UnsupportedByNoiseModel(Exception):
    """An operation the chosen noise model does not define noise for."""


@dataclass(frozen=True)
class Layer:
    """One time step: the qubits it uses, and those it measures or resets."""

    used: frozenset[int]
    measured_or_reset: frozenset[int]


class NoiseModel:
    """The noiseless model. Subclasses override the hooks they need."""

    def after_gate(self, gate: str, qubits: tuple[int, ...]) -> list[str]:
        return []

    def before_measure(self, qubit: int) -> list[str]:
        return []

    def after_reset(self, qubit: int) -> list[str]:
        return []

    def after_layer(self, layer: Layer, num_qubits: int) -> list[str]:
        return []


def _channel(name: str, p: float, qubits: tuple[int, ...] | list[int]) -> str:
    return f"{name}({p!r}) " + " ".join(str(q) for q in qubits)


@dataclass(frozen=True)
class Depolarizing(NoiseModel):
    p: float
    # DEPOLARIZE1(p) is only defined in Stim for p <= 3/4.
    max_p = 0.75

    def after_gate(self, gate: str, qubits: tuple[int, ...]) -> list[str]:
        name = "DEPOLARIZE1" if len(qubits) == 1 else "DEPOLARIZE2"
        return [_channel(name, self.p, qubits)]

    def before_measure(self, qubit: int) -> list[str]:
        return [_channel("X_ERROR", self.p, [qubit])]

    def after_reset(self, qubit: int) -> list[str]:
        return [_channel("X_ERROR", self.p, [qubit])]


@dataclass(frozen=True)
class SI1000(NoiseModel):
    """Gidney et al. (2021), Table 2, column SI1000, with Table 1's definitions.

    CZ(p), AnyClifford1(p/10), InitZ(2p), MZ(5p), Idle(p/10), ResonatorIdle(2p).
    Idle and ResonatorIdle stack: a qubit can get both in one time step.
    """

    p: float
    # MZ(5p) is a bit flip of strength 5p, which must be at most 1.
    max_p = 0.2

    def after_gate(self, gate: str, qubits: tuple[int, ...]) -> list[str]:
        if len(qubits) == 1:
            return [_channel("DEPOLARIZE1", self.p / 10, qubits)]
        if gate == "CZ":
            return [_channel("DEPOLARIZE2", self.p, qubits)]
        raise UnsupportedByNoiseModel(
            f"the si1000 noise model defines two-qubit noise only for CZ, not "
            f"{gate}; how to apply it to other two-qubit gates is not decided yet"
        )

    def before_measure(self, qubit: int) -> list[str]:
        return [_channel("X_ERROR", 5 * self.p, [qubit])]

    def after_reset(self, qubit: int) -> list[str]:
        return [_channel("X_ERROR", 2 * self.p, [qubit])]

    def after_layer(self, layer: Layer, num_qubits: int) -> list[str]:
        lines = []
        idle = [q for q in range(num_qubits) if q not in layer.used]
        if idle:
            lines.append(_channel("DEPOLARIZE1", self.p / 10, idle))
        if layer.measured_or_reset:
            waiting = [q for q in range(num_qubits) if q not in layer.measured_or_reset]
            if waiting:
                lines.append(_channel("DEPOLARIZE1", 2 * self.p, waiting))
        return lines


_MODELS: dict[str, type[Depolarizing] | type[SI1000]] = {
    "depolarizing": Depolarizing,
    "si1000": SI1000,
}


def parse_noise(spec: str) -> NoiseModel:
    """Parse `none`, `depolarizing:p` or `si1000:p`."""
    if spec == "none":
        return NoiseModel()
    name, sep, value = spec.partition(":")
    if name not in _MODELS:
        raise NoiseSpecError(
            f"unknown noise model '{name}'; expected none, depolarizing:p or si1000:p"
        )
    model = _MODELS[name]
    if not sep:
        raise NoiseSpecError(f"'{name}' needs a strength, e.g. {name}:0.001")
    try:
        p = float(value)
    except ValueError:
        raise NoiseSpecError(f"noise strength '{value}' is not a number") from None
    if not 0 <= p <= model.max_p:
        raise NoiseSpecError(
            f"noise strength {value} for {name} must be between 0 and {model.max_p}"
        )
    return model(p)
