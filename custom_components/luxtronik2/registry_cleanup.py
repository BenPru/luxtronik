"""Registry cleanups: entities a past release created that must go.

Each `CleanupRule` names the entities it would remove (or, rarely, re-enable);
one runner looks them up and applies that, so the unique-id format and the
registry calls live in one place. Every rule runs on each setup of a config entry,
lazily rather than through a CONFIG_ENTRY_VERSION bump, which would stop the
entry loading on older releases and take rollback away from every user.

Removing is destructive: it drops the user's name, area and labels. A rule
that depends on what the heat pump reports only yields an entity on positive
evidence.

A rule records the release that first shipped it (while it is still on a
branch: the release it is expected to ship in). A one-off rule tidies up
after one past release and can go once no install still runs a release that
old; a permanent rule follows the live configuration or hardware and stays.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from typing import TYPE_CHECKING, Final, NamedTuple

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er

from .binary_sensor_entities_predefined import BINARY_SENSORS
from .common import entity_unique_id, register_beyond_block
from .const import (
    CONF_HA_SENSOR_PREFIX,
    DOMAIN,
    LOGGER,
    MIXING_CIRCUIT_TYPE_PARAMETERS,
    MK_CONFIGURED_TYPES,
    MK_HEATING_TYPES,
    DeviceKey,
    LuxCalculation as LC,
    LuxParameter as LP,
    SensorKey as SK,
)
from .entity_groups import GROUPED_ENTITIES, disabled_entity_groups
from .model import EntityActiveCondition, LuxtronikEntityDescription
from .number_entities_predefined import NUMBER_SENSORS
from .select_entities_predefined import SELECT_ENTITIES
from .sensor_entities_predefined import SENSORS
from .switch_entities_predefined import SWITCHES
from .timer_schedule_entities_predefined import TIMER_SCHEDULE_ENTITIES

if TYPE_CHECKING:
    from .coordinator import LuxtronikCoordinator


# A one-off rule or migration step this much older than the current release
# is flagged by a test, so someone checks whether any install still needs it.
RETIREMENT_AGE_YEARS: Final = 2


def release_date(version: str) -> date:
    """The date a release version names, `YYYY.M.D` with or without padding.

    A suffix such as `-beta` is dropped: every 2025 release was tagged that
    way.
    """
    year, month, day = version.partition("-")[0].split(".")
    return date(int(year), int(month), int(day))


def retirement_due(added_in: str, current: str) -> bool:
    """Is `current` at least RETIREMENT_AGE_YEARS after `added_in`?

    Compared as (year, month, day): a 29 February release has no anniversary
    to `replace` into, and is due from 1 March.
    """
    added = release_date(added_in)
    now = release_date(current)
    return (now.year, now.month, now.day) >= (
        added.year + RETIREMENT_AGE_YEARS,
        added.month,
        added.day,
    )


class Lifetime(StrEnum):
    """How long a cleanup rule is needed."""

    ONE_OFF = "one_off"
    PERMANENT = "permanent"


class Removal(NamedTuple):
    """An entity a rule wants gone, and the log line for when it goes.

    `log` holds exactly one `%s`, which the runner fills with the entity id.
    """

    platform: Platform
    key: str
    log: str


class Enable(NamedTuple):
    """An entity a rule wants enabled, and the log line for when it is.

    Only an entry disabled by the integration's own default is touched: a user
    who disabled it, or chose "disable new entities" on the config entry
    (under which HA marks new entities INTEGRATION too), keeps it off.
    """

    platform: Platform
    key: str
    log: str


@dataclass(frozen=True, kw_only=True)
class CleanupContext:
    """What a rule may look at to decide its candidates."""

    coordinator: LuxtronikCoordinator
    entry: ConfigEntry


@dataclass(frozen=True, kw_only=True)
class CleanupRule:
    """One registry cleanup, with what it takes to retire it."""

    name: str
    issue: str | None
    added_in: str
    lifetime: Lifetime
    candidates: Callable[[CleanupContext], Iterable[Removal | Enable]]


def fixed_keys(
    platform: Platform, keys: Iterable[str], log: str
) -> Callable[[CleanupContext], Iterator[Removal]]:
    """Candidates for a rule that removes the same keys on every unit."""
    keys = tuple(keys)

    def candidates(_ctx: CleanupContext) -> Iterator[Removal]:
        for key in keys:
            yield Removal(platform, key, log)

    return candidates


# P1030 holds a four-option SmartGrid mode, not a flag: as a switch, turning
# it off and on rewrote "SG 1.1" to "+/-" and silently changed the variant
# the controller runs. The replacement select lives on another platform, so
# the old entity cannot be renamed into it - left in the registry it would
# linger as an unavailable entity with no name, and automations calling
# switch.turn_on on it would fail silently.
LEGACY_SMART_GRID_SWITCH = CleanupRule(
    name="legacy_smart_grid_switch",
    issue="#669",
    added_in="2026.08.27",
    lifetime=Lifetime.ONE_OFF,
    candidates=fixed_keys(
        Platform.SWITCH,
        ("smartgrid",),
        "Removed the legacy SmartGrid switch %s - P1030 is now the "
        "Smart Grid mode select",
    ),
)

# The ventilation schedule text entities 2026.08.15-2026.09.16 made read
# registers 896-955 as single times of day, but each holds a packed start-end
# window (#789, `lux_overrides.TimeOfDay2`), so on the only kind of unit that
# has them - one with a ventilation module - they never showed a valid state.
# Their replacements are separate day and night schedule entities under new
# unique ids (see `timer_schedule_entities_predefined`). The text platform's
# sync only manages the blocks it still describes; left alone, the old active
# block would linger as "no longer provided" and the others stay disabled by
# the integration forever.
#
# Literal keys, not `SensorKey` members: these entities no longer exist and
# their keys were dropped from the enum. Their successors carry a `_day_` /
# `_night_` infix, so no live unique id can collide with this list.
WITHDRAWN_VENTILATION_SCHEDULES = CleanupRule(
    name="withdrawn_ventilation_schedules",
    issue="#789",
    added_in="2026.09.17",
    lifetime=Lifetime.ONE_OFF,
    candidates=fixed_keys(
        Platform.TEXT,
        (
            f"timer_ventilation_schedule_{shape}"
            for shape in (
                "week",
                "weekday",
                "weekend",
                "monday",
                "tuesday",
                "wednesday",
                "thursday",
                "friday",
                "saturday",
                "sunday",
            )
        ),
        "Removed the withdrawn ventilation schedule entity %s - see "
        "TIMER_SCHEDULES.md for why it is gone",
    ),
)

# Pre-release 2026.11.30 replaced the series-3 P867/P868 percentage numbers
# with read-only sensors under the same keys. They are numbers again (#904),
# so the sensor registry entries would linger as "no longer provided". No
# unit gets the sensors any more, so this is unconditional.
EFFICIENCY_PUMP_PERCENTAGE_SENSORS = CleanupRule(
    name="efficiency_pump_percentage_sensors",
    issue="#904",
    added_in="2026.12.01",
    lifetime=Lifetime.ONE_OFF,
    candidates=fixed_keys(
        Platform.SENSOR,
        (SK.EFFICIENCY_PUMP_NOMINAL_PERCENTAGE, SK.EFFICIENCY_PUMP_MINIMAL_PERCENTAGE),
        "Removed %s - replaced by the efficiency pump percentage number entity "
        "again (disabled by default, see #904)",
    ),
)


def _undetected_solar(ctx: CleanupContext) -> Iterator[Removal]:
    if not ctx.coordinator.solar_ruled_out:
        return
    for platform, descriptions in (
        (Platform.BINARY_SENSOR, BINARY_SENSORS),
        (Platform.NUMBER, NUMBER_SENSORS),
        (Platform.SENSOR, SENSORS),
    ):
        for description in descriptions:
            if description.device_key is DeviceKey.solar:
                yield Removal(
                    platform,
                    description.key,
                    "Removed %s - solar is not present on this heat pump",
                )


# Until 2026.10 the solar heuristic detected solar on 19 of the 33 heat pumps
# in the diagnostics corpus, none of which has it. The fixed heuristic no
# longer creates those entities, but their registry entries would linger as
# "no longer provided". On a unit that does have solar they are the real
# thing, so this follows the live detection (`coordinator.solar_ruled_out`). The hot
# water device they may leave empty is handled in `__init__`.
UNDETECTED_SOLAR = CleanupRule(
    name="undetected_solar",
    issue="#820",
    added_in="2026.10.06",
    lifetime=Lifetime.ONE_OFF,
    candidates=_undetected_solar,
)


def _unconfigured_mixing_circuit(ctx: CleanupContext) -> Iterator[Removal]:
    coordinator = ctx.coordinator
    for platform, descriptions in (
        (Platform.NUMBER, NUMBER_SENSORS),
        (Platform.SELECT, SELECT_ENTITIES),
        (Platform.SENSOR, SENSORS),
    ):
        for description in descriptions:
            gates = [
                key
                for key, formula in description.exists_when
                if key in MIXING_CIRCUIT_TYPE_PARAMETERS.values()
                and formula in (MK_HEATING_TYPES, MK_CONFIGURED_TYPES)
            ]
            if not gates or any(coordinator.get_value(key) is None for key in gates):
                continue
            if coordinator.get_value(description.luxtronik_key) is None:
                continue
            if coordinator.entity_active(description):
                continue
            yield Removal(
                platform,
                description.key,
                "Removed %s - its mixing circuit is not configured",
            )


# Until 2026.11 the curves, mode selects and flow sensors of all three mixing
# circuits were created on every heat pump, though MK2 heats on only 2 of the
# 39 in the diagnostics corpus. Their `exists_when` gates on the circuit
# type now stop creating them, but existing registry entries would linger as
# "no longer provided" on the heating device. Permanent: a circuit whose type
# the user changes loses its entities the same way.
#
# An entity is left alone when the type register or its own register was not
# returned. The cooling targets, gated on the same registers since #773, are
# not touched.
UNCONFIGURED_MIXING_CIRCUIT = CleanupRule(
    name="unconfigured_mixing_circuit",
    issue="#880",
    added_in="2026.11.30",
    lifetime=Lifetime.PERMANENT,
    candidates=_unconfigured_mixing_circuit,
)


def _charging_pump_circulation_sensor(ctx: CleanupContext) -> Iterator[Removal]:
    if ctx.coordinator.gate_condition_fails(LP.P0085_DHW_CHARGING_PUMP, "!= 1"):
        yield Removal(
            Platform.BINARY_SENSOR,
            SK.DHW_CIRCULATION_PUMP,
            "Removed %s - hot water output 2 is the charging pump, "
            "not a circulation pump",
        )


# Until 2026.12 `dhw_circulation_pump` was created, disabled by default, on
# units whose output is the charging pump (P0085 = 1), as a duplicate of
# `dhw_charging_pump` on the same output. It now carries the circulation gate
# like the other circulation entities, so its registry entry would linger as
# "no longer provided". `dhw_charging_pump` stays. Only acts when P0085 was
# returned and reads charging pump.
CHARGING_PUMP_CIRCULATION_SENSOR = CleanupRule(
    name="charging_pump_circulation_sensor",
    issue="#880",
    added_in="2026.12.06",
    lifetime=Lifetime.ONE_OFF,
    candidates=_charging_pump_circulation_sensor,
)


def _unsupported_reason(
    coordinator: LuxtronikCoordinator, description: LuxtronikEntityDescription
) -> str | None:
    """Why this heat pump can never have the entity, or None if it might."""
    if register_beyond_block(coordinator.data, description.luxtronik_key):
        return "this controller does not provide its register"
    # 0 = an unreadable firmware version: no evidence either way.
    if (
        description.firmware_series
        and coordinator.firmware_series
        and coordinator.firmware_series not in description.firmware_series
    ):
        return "this controller generation does not use it"
    if any(
        key == LC.C0078_MODEL_CODE and coordinator.gate_condition_fails(key, formula)
        for key, formula in description.exists_when
    ):
        return "this heat pump model does not support it"
    return None


def _unsupported_entities(ctx: CleanupContext) -> Iterator[Removal]:
    platforms: tuple[tuple[Platform, Sequence[LuxtronikEntityDescription]], ...] = (
        (Platform.BINARY_SENSOR, BINARY_SENSORS),
        (Platform.NUMBER, NUMBER_SENSORS),
        (Platform.SELECT, SELECT_ENTITIES),
        (Platform.SENSOR, SENSORS),
        (Platform.SWITCH, SWITCHES),
        (Platform.TEXT, TIMER_SCHEDULE_ENTITIES),
    )
    for platform, descriptions in platforms:
        # A key can have several descriptions with exclusive model gates
        # (fan_speed): its entity only goes when none of them can apply.
        reasons: dict[str, list[str | None]] = {}
        for description in descriptions:
            reasons.setdefault(description.key, []).append(
                _unsupported_reason(ctx.coordinator, description)
            )
        for key, key_reasons in reasons.items():
            if None in key_reasons:
                continue
            yield Removal(platform, key, f"Removed %s - {key_reasons[0]}")


# Before 2026.08.11 every unit got the power and thermal output limitation
# entities, whose registers (P1158 and up) a controller with a shorter
# parameter block never sends; on those they sit on "unavailable" for good.
# The model-gated ones (Silent Mode outside SILENT_MODE_MODELS; the DHW
# frequency and thermal power limits outside their inverter control, #941;
# the heating pump maximum on inverters other than the MSW; the efficiency
# pump switch on inverters; the minimum heat source temperature on air units;
# and the defrost valve and suction (evaporator) sensor on models without
# them) are the same once the model rules them out, and so are the entities a
# controller generation never uses (the power limit and the pump settings on
# series 1 and 2, the extra hot water settings on series 1 and 4, the Smart
# Grid offsets on series 4). None of these can change while the integration
# runs - the block length and the series are the controller's and the model
# is the hardware's - so unlike a configuration gate there is nothing to come
# back to.
# Permanent: a new model gate applies it again, and so does adding a model
# code - until then such a unit has every model-gated entity (#983).
#
# Only acts on positive evidence: a recorded block that ends before the
# register, a model code that was read and rules the entity out, or a
# firmware version that was read and names a series the entity does not
# list (an unreadable version, series 0, removes nothing). A model
# condition is trusted as written: a model missing from a list such as
# AIR_INVERTER_MODELS (LW V4, code 84, is still unclassified for the rpm
# sensors) loses those entries
# here, and a later correction of the list brings the entities back without
# the user's customisations. The gate already keeps them off such a unit, so
# what is lost is only an entry that was "unavailable" anyway.
UNSUPPORTED_ENTITIES = CleanupRule(
    name="unsupported_entities",
    issue="#880",
    added_in="2026.12.01",
    lifetime=Lifetime.PERMANENT,
    candidates=_unsupported_entities,
)


def _disabled_entity_groups(ctx: CleanupContext) -> Iterator[Removal]:
    disabled = disabled_entity_groups(ctx.entry.options)
    if not disabled:
        return
    for platform, descriptions in GROUPED_ENTITIES:
        for description in descriptions:
            if description.entity_group in disabled:
                yield Removal(
                    platform,
                    description.key,
                    f"Removed %s - its group {description.entity_group} is "
                    "switched off",
                )


# While a group is switched off in the options dialog its entities are not
# created (`LuxtronikCoordinator.entity_active`); this removes the registry
# entries an earlier setup made, so they don't linger as "no longer
# provided". Ticking the group again creates them at the next setup. Saving
# the options reloads the entry, so this runs right after the change.
DISABLED_ENTITY_GROUPS = CleanupRule(
    name="disabled_entity_groups",
    issue="#880",
    added_in="2026.12.06",
    lifetime=Lifetime.PERMANENT,
    candidates=_disabled_entity_groups,
)


def _replaced_compressor_frequency(ctx: CleanupContext) -> Iterator[Removal]:
    def active(key: SK) -> bool:
        # A key can have several descriptions with exclusive gates (fan_speed).
        return any(ctx.coordinator.entity_active(d) for d in SENSORS if d.key == key)

    if active(SK.COMPRESSOR_SPEED) and not active(SK.PUMP_FREQUENCY):
        yield Removal(
            Platform.SENSOR,
            SK.PUMP_FREQUENCY,
            "Removed %s - an air inverter reports its compressor speed in rpm, "
            "see the new Compressor speed sensor",
        )


# 2026.11.15 created "Compressor frequency" (Hz), enabled by default, on every
# inverter. Air inverters now get "Compressor speed" (rpm) instead. Only acts
# when the live gates say the replacement is created and the replaced sensor
# is not; a unit whose gate registers are missing keeps everything.
REPLACED_COMPRESSOR_FREQUENCY = CleanupRule(
    name="replaced_compressor_frequency",
    issue="#863",
    added_in="2026.11.18",
    lifetime=Lifetime.ONE_OFF,
    candidates=_replaced_compressor_frequency,
)

# Visibility flags only ever decided whether these started enabled, and on most
# units they hid hardware that is there (corpus, 2026-12). Until 2026.12 the
# entities existed on every unit; their gates now keep them off where the
# register says the hardware is missing, and the entries would linger as "no
# longer provided". Only a returned "no" counts (`gate_condition_fails`).
# The heating and DHW energy input joined after 2026.12.11: a lifetime
# counter still at 0.0 is one the controller never fills (V4, series 1).
# The compressor 2 counters are gated that way since #957; their P1010 gate
# of 2026.12.11 removed them on units with two compressors that are no twin.
# The heat amounts joined after 2026.12.22, for series 1 without a heat meter.
# The pump spreads and the HUP PWM joined with #965: only the MAX-IO board
# fills them, so they read 0 on every unit without one. The pump PWM (C0183)
# joined for series 1 and 2, which never write it.
# The compressor 2 state joined after 2026.12.22, and the compressor heater's
# gate now also wants its temperature sensor.
# The external return temperature joined after 2026.12.22 too: without a sensor
# it reads a constant 5.0.
_NEWLY_GATED_KEYS: Final = (
    SK.COMPRESSOR2,
    SK.COMPRESSOR2_OPERATION_HOURS,
    SK.COMPRESSOR2_IMPULSES,
    SK.DHW_CHARGING_PUMP,
    SK.HIGH_PRESSURE,
    SK.LOW_PRESSURE,
    SK.SUCTION_COMPRESSOR_TEMPERATURE,
    SK.SUCTION_EVAPORATOR_TEMPERATURE,
    SK.COMPRESSOR_HEATING_TEMPERATURE,
    SK.OVERHEATING_TEMPERATURE,
    SK.OVERHEATING_TARGET_TEMPERATURE,
    SK.COMPRESSOR_HEATER,
    SK.HEAT_SOURCE_INPUT_TEMPERATURE,
    SK.HEAT_ENERGY_INPUT,
    SK.FLOW_OUT_TEMPERATURE_EXTERNAL,
    SK.DHW_ENERGY_INPUT,
    SK.PUMP_FLOW_DELTA_TARGET,
    SK.PUMP_FLOW_DELTA,
    SK.CIRCULATION_PUMP_PWM,
    SK.CIRCULATION_PUMP_DELTA_TARGET,
    SK.CIRCULATION_PUMP_DELTA,
    SK.PUMP_PWM,
    SK.HEAT_AMOUNT_HEATING,
    SK.DHW_HEAT_AMOUNT,
    SK.HEAT_AMOUNT_COUNTER,
)

# The LIN gate reads a live pressure, which a sensor fault can drop to 0.0.
# Removing wants the series 1 signature, low pressure at 0.0 as well; the
# existence gate itself stays on high pressure alone. Conditions are written
# the way a gate is, and each must also fail (a returned "no") to remove.
_REMOVAL_CONFIRMED_BY: Final[dict[LP | LC, tuple[EntityActiveCondition, ...]]] = {
    LC.C0180_HIGH_PRESSURE: ((LC.C0181_LOW_PRESSURE, "!= 0.0"),),
    # A compressor really at 0.0 degrees has its heater running.
    LC.C0177_COMPRESSOR_HEATING_TEMPERATURE: ((LC.C0182_COMPRESSOR_HEATER, "== True"),),
    # A unit that has only made hot water yet does have a heat meter.
    LC.C0151_HEAT_AMOUNT_HEATING: ((LC.C0152_DHW_HEAT_AMOUNT, "!= 0.0"),),
}


def _gate_says_no(ctx: CleanupContext, gate: Iterable[EntityActiveCondition]) -> bool:
    """Does a returned register fail the gate, confirmed where that is asked?"""
    return any(
        ctx.coordinator.gate_condition_fails(key, formula)
        and all(
            ctx.coordinator.gate_condition_fails(*confirmation)
            for confirmation in _REMOVAL_CONFIRMED_BY.get(key, ())
        )
        for key, formula in gate
    )


def _newly_gated(ctx: CleanupContext) -> Iterator[Removal]:
    for platform, descriptions in (
        (Platform.SENSOR, SENSORS),
        (Platform.BINARY_SENSOR, BINARY_SENSORS),
    ):
        # A key can have several descriptions with exclusive gates (pump_pwm):
        # its entity only goes when none of them can apply.
        ruled_out: dict[str, bool] = {}
        for description in descriptions:
            if description.key in _NEWLY_GATED_KEYS:
                ruled_out[description.key] = ruled_out.get(description.key, True) and (
                    _gate_says_no(ctx, description.exists_when)
                    or _unsupported_reason(ctx.coordinator, description) is not None
                )
        for key, gone in ruled_out.items():
            if gone:
                yield Removal(
                    platform, key, "Removed %s - this heat pump does not have it"
                )


NEWLY_GATED_ENTITIES = CleanupRule(
    name="newly_gated_entities",
    issue=None,
    added_in="2026.12.11",
    lifetime=Lifetime.ONE_OFF,
    candidates=_newly_gated,
)


def _sought_entities(ctx: CleanupContext) -> Iterator[Enable]:
    for key in (
        SK.HEAT_SOURCE_INPUT_TEMPERATURE,
        SK.HEAT_SOURCE_OUTPUT_TEMPERATURE,
        SK.CURRENT_POWER_CONSUMPTION,
        SK.CURRENT_HEAT_OUTPUT,
        SK.FLOW_OUT_TEMPERATURE_EXTERNAL,
    ):
        yield Enable(
            Platform.SENSOR, key, "Enabled %s - it now starts enabled, see #895"
        )
    # The heating pump's signal, under one key or the other depending on the
    # control board. Both keys also have a description that starts disabled
    # (the brine pump's signal, a fixed-speed brine unit); those stay off.
    for description in SENSORS:
        if (
            description.key in (SK.PUMP_PWM, SK.CIRCULATION_PUMP_PWM)
            and description.entity_registry_enabled_default
            and ctx.coordinator.entity_active(description)
        ):
            yield Enable(
                Platform.SENSOR,
                description.key,
                "Enabled %s - it now starts enabled, see #965",
            )


# Users went looking for these and found them disabled (#76, #504, #528,
# #895, #965). They now start enabled, but a new default only reaches new
# registrations, so existing installs get them enabled once.
# The external return temperature joined with its gate: a visibility flag had
# it start disabled without a sensor until 2026.12.11.
SOUGHT_ENTITIES_ENABLED = CleanupRule(
    name="sought_entities_enabled",
    issue="#895",
    added_in="2026.12.11",
    lifetime=Lifetime.ONE_OFF,
    candidates=_sought_entities,
)


def _air_source_flow_rate(ctx: CleanupContext) -> Iterator[Removal]:
    if ctx.coordinator.gate_condition_fails(LP.P0975_HEAT_SOURCE_MEDIUM, "!= 2"):
        yield Removal(
            Platform.SENSOR,
            SK.HEAT_SOURCE_FLOW_RATE,
            "Removed %s - it showed the heating flow, and an air-source heat "
            "pump has no heat source flow",
        )


# Until 2026.12.15 every unit got this sensor, reading the heating flow under
# the wrong name. Air-source units get no replacement, so the entry would
# linger as "no longer provided". Firmware without C0272 is covered by
# UNSUPPORTED_ENTITIES.
AIR_SOURCE_FLOW_RATE = CleanupRule(
    name="air_source_flow_rate",
    issue="#954",
    added_in="2026.12.20",
    lifetime=Lifetime.ONE_OFF,
    candidates=_air_source_flow_rate,
)


CLEANUP_RULES: tuple[CleanupRule, ...] = (
    LEGACY_SMART_GRID_SWITCH,
    WITHDRAWN_VENTILATION_SCHEDULES,
    EFFICIENCY_PUMP_PERCENTAGE_SENSORS,
    UNDETECTED_SOLAR,
    UNCONFIGURED_MIXING_CIRCUIT,
    CHARGING_PUMP_CIRCULATION_SENSOR,
    UNSUPPORTED_ENTITIES,
    DISABLED_ENTITY_GROUPS,
    REPLACED_COMPRESSOR_FREQUENCY,
    # Before NEWLY_GATED_ENTITIES: HA restores `disabled_by` when a removed
    # entity returns, so enable first or it comes back disabled.
    SOUGHT_ENTITIES_ENABLED,
    NEWLY_GATED_ENTITIES,
    AIR_SOURCE_FLOW_RATE,
)


@callback
def async_remove_stale_entities(
    hass: HomeAssistant,
    entry: ConfigEntry,
    coordinator: LuxtronikCoordinator,
    rules: Sequence[CleanupRule] = CLEANUP_RULES,
) -> None:
    """Apply every rule's removals and re-enables, in table order."""
    ctx = CleanupContext(coordinator=coordinator, entry=entry)
    prefix = entry.data[CONF_HA_SENSOR_PREFIX]
    ent_reg = er.async_get(hass)
    for rule in rules:
        for candidate in rule.candidates(ctx):
            platform, key, log = candidate
            entity_id = ent_reg.async_get_entity_id(
                platform, DOMAIN, entity_unique_id(platform, prefix, key)
            )
            if entity_id is None:
                continue
            if isinstance(candidate, Removal):
                ent_reg.async_remove(entity_id)
                LOGGER.info(log, entity_id)
            elif _integration_disabled(ent_reg, entity_id, entry):
                ent_reg.async_update_entity(entity_id, disabled_by=None)
                LOGGER.info(log, entity_id)


def _integration_disabled(
    ent_reg: er.EntityRegistry, entity_id: str, entry: ConfigEntry
) -> bool:
    """Is this entry off only because of the integration's own default?"""
    if entry.pref_disable_new_entities:
        return False
    registry_entry = ent_reg.async_get(entity_id)
    return (
        registry_entry is not None
        and registry_entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    )
