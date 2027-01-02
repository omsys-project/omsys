"""The closed list of dimension names used in the schema (ADR 0046, ADR 0047).

Properties holding a quantity name their expected dimension in the schema
annotation ``x-omsys-dimension``, and the physics catalog names the dimensions of
its fields and parameters. Every such name must be listed here. The units module
checks quantities against the pint dimensionality given for each name.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Dimension:
    """A physical dimension known to the schema."""

    pint: str
    """Dimensionality in pint's notation, e.g. ``[mass] / [length] ** 3``."""
    si_unit: str
    """The SI unit values are converted to, as shown in documentation."""
    absolute: bool = False
    """True for absolute temperature, where units with an offset (degC, degF) are
    converted with their offset. Everywhere else an offset unit means a difference:
    5 degC of temperature difference is 5 K (ADR 0013)."""


DIMENSIONS: dict[str, Dimension] = {
    "length": Dimension("[length]", "m"),
    "time": Dimension("[time]", "s"),
    "temperature": Dimension("[temperature]", "K", absolute=True),
    "temperature_difference": Dimension("[temperature]", "K"),
    "density": Dimension("[mass] / [length] ** 3", "kg/m^3"),
    "thermal_conductivity": Dimension("[mass] * [length] / [time] ** 3 / [temperature]", "W/(m*K)"),
    "specific_heat_capacity": Dimension("[length] ** 2 / [time] ** 2 / [temperature]", "J/(kg*K)"),
    "thermal_expansion": Dimension("1 / [temperature]", "1/K"),
    "heat_flux": Dimension("[mass] / [time] ** 3", "W/m^2"),
    "heat_transfer_coefficient": Dimension("[mass] / [time] ** 3 / [temperature]", "W/(m^2*K)"),
    "power_density": Dimension("[mass] / [length] / [time] ** 3", "W/m^3"),
    "stress": Dimension("[mass] / [length] / [time] ** 2", "Pa"),
    "force_density": Dimension("[mass] / [length] ** 2 / [time] ** 2", "N/m^3"),
    "velocity": Dimension("[length] / [time]", "m/s"),
    "acceleration": Dimension("[length] / [time] ** 2", "m/s^2"),
    "dynamic_viscosity": Dimension("[mass] / [length] / [time]", "Pa*s"),
    "angle": Dimension("dimensionless", "rad"),
    "dimensionless": Dimension("dimensionless", "1"),
}
"""Dimension names and their meaning. ``temperature`` is an absolute temperature;
``temperature_difference`` has the same dimensionality but no offset (ADR 0013)."""

OF_THE_UNKNOWN = "of_the_unknown"
"""In place of a name: the dimension a ``weak_form`` block gives its unknown (ADR 0129)."""
ANY = "any"
"""In place of a name: whatever the value's own unit has, as a coefficient of a weak form."""
