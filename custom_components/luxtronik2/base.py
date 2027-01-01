"""Luxtronik Home Assistant Base Device Model."""

# region Imports
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
from datetime import datetime
from enum import StrEnum
from typing import Any, ClassVar

from homeassistant.const import (
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .common import get_sensor_data, key_exists
from .const import (
    CONF_CALCULATIONS,
    CONF_PARAMETERS,
    LOGGER,
    DeviceKey,
    LuxCalculation as LC,
    LuxMode,
    LuxOperationMode,
    LuxParameter as LP,
    SensorAttrFormat,
    SensorAttrKey as SA,
)
from .coordinator import LuxtronikCoordinator
from .model import (
    LuxtronikCoordinatorData,
    LuxtronikEntityAttributeDescription,
    LuxtronikEntityDescription,
    PresenceRequirement,
    RegisterPresence,
    presence_requirements,
)

# endregion Imports

_UNSET = LP.UNSET.value


def _requirement_met(
    coordinator: LuxtronikCoordinator, requirement: PresenceRequirement
) -> bool:
    if requirement.presence is RegisterPresence.RETURNED:
        present = [coordinator.get_value(key) is not None for key in requirement.keys]
    else:
        present = [key_exists(coordinator.data, key) for key in requirement.keys]
    return any(present) if requirement.any_of else all(present)


def _registers_present(
    coordinator: LuxtronikCoordinator, description: LuxtronikEntityDescription
) -> bool:
    return all(
        _requirement_met(coordinator, requirement)
        for requirement in presence_requirements(description)
    )


def entity_exists(
    coordinator: LuxtronikCoordinator, description: LuxtronikEntityDescription
) -> bool:
    """Should setup create this entity?

    `coordinator.entity_active` (gates, firmware, devices, the options
    dialog's groups) plus the registers the description declares it needs
    (`presence_requirements`). The one answer every platform asks; a derived
    entity declares what it reads on its description, never in its setup.

    Not for the registry cleanups: they delete only on positive evidence and
    stay on `entity_active`, which a missing register does not turn False.
    """
    return coordinator.entity_active(description) and _registers_present(
        coordinator, description
    )


def active_descriptions[D: LuxtronikEntityDescription](
    coordinator: LuxtronikCoordinator, descriptions: Iterable[D]
) -> list[D]:
    """The descriptions a platform's setup creates entities for, in order.

    Nothing before the first successful read. Active descriptions whose
    registers this unit lacks are debug-logged: not every model and firmware
    has every register, so that is expected rather than an error.

    One per key, the first that applies. Descriptions sharing a key tell
    models apart, so an unknown model matches several: list the one for the
    recent models first, as a new code most likely is one.
    """
    if not coordinator.last_update_success:
        return []
    present: list[D] = []
    missing: list[str] = []
    seen: set[str] = set()
    for description in descriptions:
        if description.key in seen:
            continue
        if entity_exists(coordinator, description):
            seen.add(description.key)
            present.append(description)
        elif coordinator.entity_active(description):
            # Active, so the registers are what failed: worth the log line.
            missing.append(
                str(description.luxtronik_key)
                if description.luxtronik_key != LP.UNSET
                else str(description.key)
            )
    if missing:
        LOGGER.debug("Not present in Luxtronik data, skipping: %s", missing)
    return present


def entity_blocks(description: LuxtronikEntityDescription) -> frozenset[str]:
    """The data blocks an entity reads, from the registers it declares.

    Its own `luxtronik_key`, the `luxtronik_key_*` fields and
    `required_registers`; registers in `extra_attributes` don't count, so a
    setting stays available while only its attributes are stale. A
    description that declares no register (derived sensors) reads in code,
    so it counts as reading both. Decides availability while a block is
    stale (#906).
    """
    keys: list[Any] = [description.luxtronik_key]
    keys += [
        getattr(description, field)
        for field in description.__dataclass_fields__
        if field.startswith("luxtronik_key_")
    ]
    for requirement in description.required_registers or ():
        keys += requirement.keys
    # By the "group.name" value, not the enum class: the day selector names
    # its parameters in an enum of its own, and climate's current
    # temperature can be a room sensor's entity id ("sensor.x").
    blocks = {
        block
        for key in keys
        if isinstance(key, str)
        for block in (CONF_PARAMETERS, CONF_CALCULATIONS)
        if key.startswith(f"{block}.")
    }
    return frozenset(blocks or (CONF_PARAMETERS, CONF_CALCULATIONS))


class LuxtronikEntity[DescriptionT: LuxtronikEntityDescription](  # type: ignore  # pyright: ignore[reportIncompatibleVariableOverride]
    CoordinatorEntity[LuxtronikCoordinator],
    RestoreEntity,
):
    """Luxtronik base device."""

    entity_description: DescriptionT
    _attr_state: Any = None  # Any: values come from luxtronik library (untyped)
    # Extra restore data keys renamed since they were stored: old -> new.
    _restore_renames: ClassVar[dict[str, str]] = {}

    _entity_component_unrecorded_attributes = frozenset(
        {
            SA.LUXTRONIK_KEY,
        }
    )

    def __init__(
        self,
        coordinator: LuxtronikCoordinator,
        description: DescriptionT,
        device_info_ident: DeviceKey,
    ) -> None:
        super().__init__(coordinator=coordinator)

        # ✅ Build final description FIRST
        translation_key = (
            description.key.value  # pyright: ignore[reportAttributeAccessIssue]
            if description.translation_key_name is None
            else description.translation_key_name
        )

        description = replace(
            description,
            translation_key=translation_key,
        )

        # ✅ Now assign once
        self.entity_description = description

        # --- everything below uses the FINAL description ---
        self._attr_translation_key = description.translation_key
        self._attr_cache = {}
        self._attr_device_info = coordinator.get_device(device_info_ident)

        self._attr_extra_state_attributes = {}
        self._set_luxtronik_key_attributes()

        self._attr_state = self._get_value(description.luxtronik_key)

    @property
    def available(self) -> bool:
        """Unavailable while a data block the entity reads is stale.

        A stale block holds the last good values, and showing those as
        current is what the quality scale rule entity-unavailable forbids
        (#906). From the live description: climate swaps a key in after
        `__init__`.
        """
        return super().available and not self._reads_stale_block()

    def _data_blocks(self) -> frozenset[str]:
        """The data blocks this entity reads; see `entity_blocks`.

        An entity whose description can't say it overrides this: one that
        holds no controller data, or reads one block in code.
        """
        return entity_blocks(self.entity_description)

    def _reads_stale_block(self) -> bool:
        """Does this poll hold only last good values for a block it reads?"""
        data = self.coordinator.data
        return data is not None and bool(self._data_blocks() & data.stale_blocks)

    def _set_luxtronik_key_attributes(self) -> None:
        """Name the registers this entity reads in its attributes.

        From `self.entity_description`, so a subclass that swaps a key in
        after `__init__` (climate's current temperature) calls this again.

        UNSET (value "UNSET" in all three key enums) means no register -
        derived sensors, the manual EVU2 switch - so there is nothing to point
        at; slicing the name gave "NSET UNSET".
        """
        description = self.entity_description
        attrs = self._attr_extra_state_attributes
        for name in [
            k for k in attrs if k == SA.LUXTRONIK_KEY or k.startswith("luxtronik_key_")
        ]:
            del attrs[name]

        if description.luxtronik_key != _UNSET:
            attrs[SA.LUXTRONIK_KEY] = (
                f"{description.luxtronik_key.name[1:5]} "
                f"{description.luxtronik_key.value}"
            )

        for field in description.__dataclass_fields__:
            if field.startswith("luxtronik_key_"):
                value = getattr(description, field)
                if value is None or value == _UNSET:
                    continue
                if isinstance(value, StrEnum):
                    attrs[field] = f"{value.name[1:5]} {value.value}"
                else:
                    attrs[field] = value

    async def async_added_to_hass(self) -> None:
        """When entity is added to hass."""
        await super().async_added_to_hass()

        try:
            last_state = await self.async_get_last_state()
            if last_state is not None and last_state.state not in (
                STATE_UNAVAILABLE,
                STATE_UNKNOWN,
            ):
                self._attr_state = last_state.state

                for attr in self.entity_description.extra_attributes:
                    if (
                        not attr.restore_on_startup
                        or attr.key not in last_state.attributes
                    ):
                        continue
                    self._attr_cache[attr.key] = self._restore_attr_value(
                        last_state.attributes[attr.key]
                    )

            last_extra_data = await self.async_get_last_extra_data()
            if last_extra_data is not None:
                data: dict[str, Any] = last_extra_data.as_dict()
                for attr, value in data.items():
                    setattr(self, self._restore_renames.get(attr, attr), value)

            data_updated = f"{self.entity_id}_data_updated"
            self.async_on_remove(
                async_dispatcher_connect(
                    self.hass, data_updated, self._schedule_immediate_update
                )
            )

            """Run when entity is added to Home Assistant."""
            if self.coordinator.data:
                self._handle_coordinator_update(self.coordinator.data)

        except Exception as err:
            LOGGER.error(
                "Could not restore latest data (async_added_to_hass)",
                exc_info=err,
            )

    def _restore_attr_value(self, value: Any | None) -> Any:
        return value

    async def _data_update(self, event):
        self._handle_coordinator_update()

    @callback
    def _handle_coordinator_update(
        self, data: LuxtronikCoordinatorData | None = None
    ) -> None:
        """Handle updated data from the coordinator.

        The data parameter is used by subclass overrides to pass freshly
        written coordinator data (e.g. after async_write). The base
        implementation always reads from self.coordinator.data via
        _get_value. Subclasses may call super() with or without data.
        """
        descr = self.entity_description
        value = self._get_value(descr.luxtronik_key)

        if isinstance(value, datetime) and value.tzinfo is None:
            time_zone = dt_util.get_time_zone(self.hass.config.time_zone)
            value = value.replace(tzinfo=time_zone)

        self._attr_state = value

        if descr.icon_by_state:
            icon_state = getattr(
                self,
                "_attr_is_on",
                getattr(self, "_attr_current_lux_operation", self._attr_state),
            )
            if icon_state in descr.icon_by_state:
                self._attr_icon = descr.icon_by_state.get(icon_state)
            else:
                self._attr_icon = descr.icon

        self._enrich_extra_attributes()

        self.async_write_ha_state()

    def compute_is_on(self, state: Any) -> bool:
        descr = self.entity_description

        if isinstance(descr.on_state, bool) and state is not None:  # pyright: ignore[reportAttributeAccessIssue]
            state = bool(state)

        is_on = bool(
            state == descr.on_state or (descr.on_states and state in descr.on_states)  # pyright: ignore[reportAttributeAccessIssue]
        )

        return not is_on if getattr(descr, "inverted", False) else is_on

    def _enrich_extra_attributes(self) -> None:
        for attr in self.entity_description.extra_attributes:
            if attr.format is None and (
                attr.luxtronik_key is None or attr.luxtronik_key == LP.UNSET
            ):
                continue
            self._attr_extra_state_attributes[attr.key.value] = self.formatted_data(
                attr
            )

    @callback
    def _schedule_immediate_update(self):
        self.async_schedule_update_ha_state(True)

    def formatted_data(self, attr: LuxtronikEntityAttributeDescription) -> str:
        """Calculate the attribute value."""
        value = self._get_value(attr.luxtronik_key)
        if value is None:
            return ""
        if isinstance(value, datetime) and value.tzinfo is None:
            # Ensure timezone:
            time_zone = dt_util.get_time_zone(self.hass.config.time_zone)
            value = value.replace(tzinfo=time_zone)
        if isinstance(value, datetime):
            return str(value)
        if attr.format is None:
            return str(value)
        if attr.format == SensorAttrFormat.HOUR_MINUTE:
            minutes: int = 0
            minutes, _ = divmod(int(value), 60)
            hours, minutes = divmod(minutes, 60)
            return f"{hours:01.0f}:{minutes:02.0f} {UnitOfTime.HOURS}"
        if attr.format == SensorAttrFormat.CELSIUS_TENTH:
            return f"{value / 10:.1f} {UnitOfTemperature.CELSIUS}"
        if attr.format == SensorAttrFormat.SWITCH_GAP:
            flow_out_target = float(
                self._get_value(LC.C0012_FLOW_OUT_TEMPERATURE_TARGET)
            )
            flow_out = float(value)
            hyst = float(self._get_value(LP.P0088_HEATING_HYSTERESIS)) * 0.1

            if self._get_value(LC.C0080_STATUS) == LuxOperationMode.heating:
                return f"{flow_out + hyst - flow_out_target:.1f} {UnitOfTemperature.KELVIN}"
            if self._get_value(LP.P0003_MODE_HEATING) != LuxMode.off:
                return f"{flow_out - hyst - flow_out_target:.1f} {UnitOfTemperature.KELVIN}"
            return ""

        return str(value)

    def _get_value(self, key: LC | LP) -> Any:
        return get_sensor_data(self.coordinator.data, key)


class LuxtronikTemperatureEntity:
    """Serve climate / water heater temperatures under both API names.

    Home Assistant 2026.11 renamed temperature_unit, current_temperature and
    target_temperature to native_*, and reports the old names (they stop
    working in 2027.11). The 2026.9 minimum this integration supports reads
    only the old names. A class providing both is served the native one by
    2026.11, which then reports nothing. Mix in before the HA entity class,
    and override only the native_* names in subclasses: one providing just an
    old name is reported again. Drop the old names once the minimum Home
    Assistant is 2026.11.
    """

    _temperature_unit: str = UnitOfTemperature.CELSIUS
    _current_temperature: float | None = None
    _target_temperature: float | None = None

    @property
    def native_temperature_unit(self) -> str:
        return self._temperature_unit

    @property
    def native_current_temperature(self) -> float | None:
        return self._current_temperature

    @property
    def native_target_temperature(self) -> float | None:
        return self._target_temperature

    @property
    def temperature_unit(self) -> str:
        return self.native_temperature_unit

    @property
    def current_temperature(self) -> float | None:
        return self.native_current_temperature

    @property
    def target_temperature(self) -> float | None:
        return self.native_target_temperature
