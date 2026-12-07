"""Registry cleanups: entities a past release created that must go.

Each `CleanupRule` names the entities it would remove; one runner looks them
up and removes them, so the unique-id format and the destructive registry
calls live in one place. Every rule runs on each setup of a config entry,
lazily rather than through a CONFIG_ENTRY_VERSION bump, which would stop the
entry loading on older releases and take rollback away from every user.

Removing is destructive: it drops the user's name, area and labels. A rule
that depends on what the heat pump reports only yields an entity on positive
evidence.

A rule records the release that first shipped it. A one-off rule tidies up
after one past release and can go once no install still runs a release that
old; a permanent rule follows the live configuration or hardware and stays.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, NamedTuple

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er

from .common import entity_unique_id
from .const import CONF_HA_SENSOR_PREFIX, DOMAIN, LOGGER, SensorKey as SK

if TYPE_CHECKING:
    from .coordinator import LuxtronikCoordinator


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
    candidates: Callable[[CleanupContext], Iterable[Removal]]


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

CLEANUP_RULES: tuple[CleanupRule, ...] = (
    LEGACY_SMART_GRID_SWITCH,
    WITHDRAWN_VENTILATION_SCHEDULES,
    EFFICIENCY_PUMP_PERCENTAGE_SENSORS,
)


@callback
def async_remove_stale_entities(
    hass: HomeAssistant,
    entry: ConfigEntry,
    coordinator: LuxtronikCoordinator,
    rules: Sequence[CleanupRule] = CLEANUP_RULES,
) -> None:
    """Remove every registered entity the rules name, in table order."""
    ctx = CleanupContext(coordinator=coordinator, entry=entry)
    prefix = entry.data[CONF_HA_SENSOR_PREFIX]
    ent_reg = er.async_get(hass)
    for rule in rules:
        for platform, key, log in rule.candidates(ctx):
            entity_id = ent_reg.async_get_entity_id(
                platform, DOMAIN, entity_unique_id(platform, prefix, key)
            )
            if entity_id is not None:
                ent_reg.async_remove(entity_id)
                LOGGER.info(log, entity_id)
