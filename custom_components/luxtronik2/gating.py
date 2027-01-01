"""Gating: does an entity or a device exist on this heat pump?

Every function takes the coordinator first and reads through its public
surface (`get_value`, the firmware properties, `config_entry`,
`mixing_circuit_type`). Inside this module the functions call each other
directly; the coordinator keeps one-line delegates only for the names code
elsewhere calls.
"""

from __future__ import annotations

from collections.abc import Callable
import operator
from typing import TYPE_CHECKING, Any, Final

from .const import (
    LOGGER,
    LUX_PARAMETER_MK_SENSORS,
    MIXING_CIRCUIT_TYPE_PARAMETERS,
    DeviceKey,
    LuxCalculation as LC,
    LuxMkTypes,
    LuxParameter as LP,
)
from .devices import parent_of
from .entity_groups import disabled_entity_groups

if TYPE_CHECKING:
    from .coordinator import LuxtronikCoordinator
    from .model import LuxtronikEntityDescription

# Values a temperature register reports when nothing is wired to it. 0.0 is
# the absent-hardware reading; 5.0 and 75.0 are the controller's placeholders,
# observed on unconnected TRL_ext / TEE / TFB1-3 channels (issue #729).
# _detect_solar_present() keeps its own buffer pair (0.0 / 150.0): 150.0 is
# buffer-specific and deliberately not in this set.
LUX_TEMPERATURE_SENTINELS: Final[frozenset[float]] = frozenset({0.0, 5.0, 75.0})


_FORMULA_OPERATORS: Final[dict[str, Callable[[Any, Any], bool]]] = {
    ">": operator.gt,
    ">=": operator.ge,
    "<": operator.lt,
    "<=": operator.le,
    "==": operator.eq,
    "!=": operator.ne,
}


def evaluate_formula(value: Any, formula: str) -> bool | None:
    if formula.strip() == "exists":
        # The controller returned the register, whatever it reads. Meant
        # for a register below UPSTREAM_MAX_DEFINED_INDEX, where
        # `key_exists` cannot tell a short block from a full one (#765).
        # Inside `entity_active` a None value has already failed the
        # gate, so this only has to pass everything else.
        return value is not None
    # Split off the operator only: a decoded name may hold spaces
    # ("LW SEC 2", "LD7 (230 V)").
    parts = formula.strip().split(maxsplit=1)
    if len(parts) != 2:
        LOGGER.warning("Invalid gate formula: %s", formula)
        return None
    op_str, threshold_str = parts
    if op_str in ("in", "not_in"):
        # `in a,b,c` - equal to any item, each compared exactly as `==`
        # would, so a raw code and its decoded name can share one list.
        # Items are separated by commas only. `not_in a,b,c` is the
        # negation.
        found = any(
            evaluate_formula(value, f"== {item.strip()}")
            for item in threshold_str.split(",")
        )
        return found if op_str == "in" else not found
    op_func = _FORMULA_OPERATORS.get(op_str)
    if op_func is None:
        LOGGER.warning("Unsupported operator in gate formula: %s", formula)
        return None
    try:
        threshold = float(threshold_str)
        return op_func(float(value), threshold)
    except (ValueError, TypeError):
        pass
    try:
        if threshold_str.lower() == "true":
            threshold = True
        elif threshold_str.lower() == "false":
            threshold = False
        else:
            raise ValueError
        bool_value = value.lower() == "true" if isinstance(value, str) else bool(value)
        return op_func(bool_value, threshold)
    except Exception:
        try:
            threshold = str(threshold_str)
            return op_func(str(value), threshold)
        except Exception:
            LOGGER.warning(
                "Could not evaluate gate formula %s with value %s",
                formula,
                value,
            )
            return None


def firmware_incompatible(
    coordinator: LuxtronikCoordinator, description: LuxtronikEntityDescription
) -> bool:
    """Check if the current firmware version is NOT compatible with the entity description."""

    if (
        description.firmware_series
        and coordinator.firmware_series not in description.firmware_series
    ):
        return True

    # Check minimum minor version if specified
    if (
        description.min_firmware_version_minor is not None
        and coordinator.firmware_version_minor < description.min_firmware_version_minor
    ):
        return True

    # Check maximum minor version if specified
    return (
        description.max_firmware_version_minor is not None
        and coordinator.firmware_version_minor > description.max_firmware_version_minor
    )


def entity_active(
    coordinator: LuxtronikCoordinator, description: LuxtronikEntityDescription
) -> bool:
    """Does the entity exist at all?

    Not while the user has its group switched off in the options dialog
    (#880): that is part of "does it exist", never the enable flag, so
    `text.py`'s per-poll sync and every platform setup skip the entity
    without a check of their own. Otherwise `entity_supported` decides.
    """
    entry = coordinator.config_entry
    if entry is not None and description.entity_group in disabled_entity_groups(
        entry.options
    ):
        return False
    return entity_supported(coordinator, description)


def entity_supported(
    coordinator: LuxtronikCoordinator, description: LuxtronikEntityDescription
) -> bool:
    """Can the entity exist on this heat pump?

    Register-based gates are declared on the description through
    `exists_when`, not special-cased here.
    What remains here cannot be declared: firmware compatibility and the
    device gates (solar's heuristic over several registers is the solar
    device's gate).
    """
    if firmware_incompatible(coordinator, description):
        return False
    if not device_key_active(coordinator, description.device_key):
        return False
    if description.device_gate is not None and not device_key_active(
        coordinator, description.device_gate
    ):
        return False
    if not description.exists_when:
        return True
    # A derived entity has no register of its own (UNSET): its gate alone
    # decides, and `required_registers` says what it reads.
    if (
        description.luxtronik_key != LP.UNSET
        and coordinator.get_value(description.luxtronik_key) is None
    ):
        # The gate may say yes, but the controller never sent the
        # entity's own register, so it would sit on unknown forever
        # (#738). `key_exists` cannot stand in for this: its
        # `_register_returned` only infers absence above
        # UPSTREAM_MAX_DEFINED_INDEX (1125) - one corpus unit returns
        # P1030 but ends its parameter block before 1120.
        return False
    for key, formula in description.exists_when:
        value = coordinator.get_value(key)
        if value is None and key == LC.C0078_MODEL_CODE:
            # A model code missing from `lux_overrides` rules nothing out.
            # An entity too many is removed once the code is added; a missing
            # one breaks a dashboard until then (#983).
            continue
        if value is None:
            # The controller did not return this register, so the formula
            # has nothing to decide on. Creating the entity anyway leaves
            # it permanently unavailable (#738).
            return False
        # An unparsable formula (None) does not decide; the others do.
        if evaluate_formula(value, formula) is False:
            return False
    return True


def gate_condition_fails(
    coordinator: LuxtronikCoordinator, key: LP | LC, formula: str
) -> bool:
    """Does one `exists_when` condition read, and read False?

    A register the controller did not return, or a formula that does not
    parse, does not count: only a decided "no" is evidence.
    """
    value = coordinator.get_value(key)
    if value is None:
        return False
    return evaluate_formula(value, formula) is False


def device_key_active(coordinator: LuxtronikCoordinator, device_key: DeviceKey) -> bool:
    """Is device key activated."""
    if device_key in (DeviceKey.heatpump, DeviceKey.heating):
        return True
    if device_key == DeviceKey.domestic_water:
        return has_domestic_water(coordinator)
    if device_key == DeviceKey.cooling:
        return has_cooling(coordinator)
    if device_key == DeviceKey.ventilation:
        return has_ventilation(coordinator)
    if device_key == DeviceKey.energy_management:
        # Every entity on it keeps its own gate.
        return True
    if device_key in MIXING_CIRCUIT_TYPE_PARAMETERS:
        # Configured, and the device it hangs under is there too.
        parent_key = parent_of(coordinator, device_key)
        return parent_key is not None and device_key_active(coordinator, parent_key)
    if device_key == DeviceKey.circulation_pump:
        # P0085 only tells ZIP from BLP; whether a pump is fitted cannot
        # be read, so a user without one disables the device.
        return has_domestic_water(coordinator) and _detect_dhw_circulation_pump_present(
            coordinator
        )
    if device_key == DeviceKey.solar:
        return has_solar(coordinator)
    raise NotImplementedError


def has_domestic_water(coordinator: LuxtronikCoordinator) -> bool:
    """Is domestic water activated.

    DHW operating hours prove it, but a freshly commissioned pump has
    none until its first DHW run (#820), so a wired DHW sensor counts
    too. The three heating-only units in the diagnostics corpus read
    75.0 on it; 0.0 and 5.0, the other unwired placeholders, are treated
    the same since no unit with hot water reads them. A wired sensor does
    not prove DHW is configured, but the corpus holds no counterexample.
    """
    val = coordinator.get_value(LC.C0065_OPERATION_HOURS_DHW)
    if val is not None and val > 0:
        return True
    dhw_temp = coordinator.get_value(LC.C0017_DHW_TEMPERATURE)
    return dhw_temp is not None and float(dhw_temp) not in LUX_TEMPERATURE_SENTINELS


def has_solar(coordinator: LuxtronikCoordinator) -> bool:
    """Is solar present - see _detect_solar_present."""
    return _detect_solar_present(coordinator)


def solar_ruled_out(coordinator: LuxtronikCoordinator) -> bool:
    """Is it established that this heat pump has no solar?

    Not when the controller did not return the solar operating hours
    (P0882), the detection's main evidence: then "no solar" rests on
    nothing, and a false negative would strip a real solar install.
    """
    return coordinator.get_value(
        LP.P0882_SOLAR_OPERATION_HOURS
    ) is not None and not has_solar(coordinator)


def has_cooling(coordinator: LuxtronikCoordinator) -> bool:
    """Is cooling activated."""
    val = coordinator.get_value(LC.C0066_OPERATION_HOURS_COOLING)
    if val is not None and val > 0:
        return True
    return detect_cooling_present(coordinator)


def has_ventilation(coordinator: LuxtronikCoordinator) -> bool:
    """Is an integrated ventilation module present.

    Detected from the air temperatures, not from the ventilation
    visibility flags, which are unreliable: issue #729's reporter runs a
    working ventilation module while ID_Visi_Lueftung reads 0, so those
    flags cannot be trusted in either direction and are deliberately not
    consulted anywhere for ventilation.

    Only one channel has to read plausibly. Requiring both was wrong:
    #729's reporter has a module with no exhaust sensor, whose channel
    sits on the controller's unwired-sensor sentinel (5.0, unchanged
    across 18 h of recorder history while supply drifted realistically
    through 229 states). A unit without a module reports a flat 0.0 on
    both channels (measured on an Alpha Innotec MSW4-16), so demanding
    two live channels would hide the device from exactly the
    installations that asked for it.

    Sentinels are therefore treated as absent readings rather than as
    values, the same shape as _detect_solar_present()'s 0.0 / 150.0
    buffer check.

    Latched on: once a plausible reading has been seen, this stays True
    for the lifetime of the config entry. The evidence is a live
    temperature, so it can legitimately land on a sentinel later -- a
    supply-air channel genuinely passing through 0.0 or 5.0 C while the
    exhaust channel is an unwired 5.0 makes both look absent for that
    poll. Without the latch the device would come and go across polls,
    and `text.py` (the only per-poll caller of `entity_active`) would
    tear its schedule entities down and rebuild them each time. The
    other capability gates do not need this. `has_cooling` reads a
    cumulative operating-hour counter, which cannot decrease.
    `has_domestic_water` falls back to the live DHW temperature only
    until the first DHW run, and a tank reading exactly a sentinel in
    that window is too unlikely to be worth a latch.

    Not persisted, so a restart re-detects from scratch. That also
    clears the latch if the module is genuinely removed.
    """
    if coordinator.ventilation_detected:
        return True
    coordinator.ventilation_detected = any(
        _is_plausible_reading(coordinator.get_value(key))
        for key in (
            LC.C0159_VENTILATION_SUPPLY_AIR_TEMPERATURE,
            LC.C0160_VENTILATION_EXHAUST_AIR_TEMPERATURE,
        )
    )
    return coordinator.ventilation_detected


def detect_cooling_present(coordinator: LuxtronikCoordinator) -> bool:
    """Detect and returns True if Cooling is present."""
    cooling_present = len(_detect_cooling_mk(coordinator)) > 0
    return cooling_present


def _is_plausible_reading(value: Any) -> bool:
    """Is this air temperature a measurement rather than a sentinel.

    0.0 is the missing-module reading, 5.0 and 75.0 are the controller's
    unwired-sensor placeholders - the same values unconnected TRL_ext,
    TEE and TFB1-3 channels report on the #729 reporter's LWC407.
    Whether 5.0 / 75.0 hold across controller generations is unverified,
    but treating them as readings is the worse failure: it fabricates a
    room temperature that never moves.
    """
    if value is None:
        return False
    try:
        return float(value) not in LUX_TEMPERATURE_SENTINELS
    except (TypeError, ValueError):
        return False


def _detect_cooling_mk(coordinator: LuxtronikCoordinator) -> list[LP]:
    """We iterate over the mk sensors, detect cooling and return a list of parameters that are may show cooling is enabled."""
    cooling_mk = []
    for mk_sensor in LUX_PARAMETER_MK_SENSORS:
        if _mk_type_can_cool(coordinator.get_value(mk_sensor)):
            cooling_mk = cooling_mk + [mk_sensor]

    return cooling_mk


def _detect_solar_present(coordinator: LuxtronikCoordinator) -> bool:
    """Detect and returns True if solar is present.

    A solar run decides first. Of the temperatures only the buffer
    reading is consulted, and only as a fallback for a fresh install that
    has not run yet. The visibility flags are no evidence: V0038/V0039 read
    1 on units without solar, and V0250 only ever matched the solar hours
    (43 of 43 corpus units). The collector reading is no evidence
    either way: the one unit in the diagnostics corpus with solar reads
    5.0 on its collector and 150.0 on its buffer. An unwired buffer sensor
    reads 150.0 on some units and 0.0 on others - the 0.0 ones all
    detected phantom solar (#820).

    Known false positive: a unit that copies its DHW sensor into the
    buffer register (an LWC407 on V1.90.0 does). Treating that mirror as
    "no solar" would also hide a real buffer sensor in the DHW tank that
    happens to read the same, so it is accepted.
    """
    if (coordinator.get_value(LP.P0882_SOLAR_OPERATION_HOURS) or 0) > 0.01:
        return True
    buffer_temp = coordinator.get_value(LC.C0027_SOLAR_BUFFER_TEMPERATURE)
    return buffer_temp is not None and float(buffer_temp) not in (0.0, 150.0)


def _detect_dhw_circulation_pump_present(coordinator: LuxtronikCoordinator) -> bool:
    """Detect and returns True if DHW circulation pump is present."""
    try:
        value = coordinator.get_value(LP.P0085_DHW_CHARGING_PUMP)
        if value is None:
            return False
        return int(value) != 1
    except Exception:  # pylint: disable=broad-except
        return False


def _mk_type_can_cool(value: Any) -> bool:
    """Does a mixing-circuit type register say the circuit can cool?

    It reads a raw code today, but `lux_overrides` gives parameters
    selection datatypes as their codes become known, and the register
    would then read "cooling" rather than 3. Unlike the gate that raised
    in #773, this comparison fails silently: it evaluates
    False and, through `_detect_cooling_mk`, takes the whole cooling
    device away from every affected user, with nothing in the log to
    say so. Accepting both spellings of the same answer costs a tuple.
    The cooling-target entities gate on the same two answers through
    their declared `in` formula.
    """
    return any(
        value == mk_type.value or value == mk_type.name
        for mk_type in (LuxMkTypes.cooling, LuxMkTypes.heating_cooling)
    )
