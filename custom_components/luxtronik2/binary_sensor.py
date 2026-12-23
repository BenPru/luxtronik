"""Support for Luxtronik binary sensors."""

# region Imports
from __future__ import annotations

from dataclasses import replace
from typing import Any

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import LuxtronikConfigEntry
from .base import LuxtronikEntity, active_descriptions
from .binary_sensor_entities_predefined import BINARY_SENSORS
from .common import (
    entity_unique_id,
    get_sensor_data,
    read_smart_grid_inputs,
    smart_grid_enabled,
)
from .const import CONF_HA_SENSOR_PREFIX, LOGGER, DeviceKey, SensorKey
from .coordinator import LuxtronikCoordinator, LuxtronikCoordinatorData
from .model import LuxtronikBinarySensorEntityDescription

# endregion Imports

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LuxtronikConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Luxtronik binary sensors dynamically through Luxtronik discovery."""

    coordinator = entry.runtime_data

    async_add_entities(
        [
            LuxtronikBinarySensorEntity(
                hass, entry, coordinator, description, description.device_key
            )
            for description in active_descriptions(coordinator, BINARY_SENSORS)
        ]
    )


class LuxtronikBinarySensorEntity(  # type: ignore  # pyright: ignore[reportIncompatibleVariableOverride]
    LuxtronikEntity[LuxtronikBinarySensorEntityDescription], BinarySensorEntity
):
    """Luxtronik Binary Sensor Entity."""

    _coordinator: LuxtronikCoordinator

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        coordinator: LuxtronikCoordinator,
        description: LuxtronikBinarySensorEntityDescription,
        device_info_ident: DeviceKey,
    ) -> None:
        """Init Luxtronik binary sensor."""
        if description.key == SensorKey.EVU_UNLOCKED and smart_grid_enabled(
            coordinator.data
        ):
            # "Released"/"Locked" only holds for a plain EVU contact. As SG1 its
            # effect depends on the mode and SG2, so show the contact instead.
            description = replace(description, translation_key_name="evu1_smart_grid")
        super().__init__(
            coordinator=coordinator,
            description=description,
            device_info_ident=device_info_ident,
        )

        prefix = entry.data[CONF_HA_SENSOR_PREFIX]
        self.entity_id = entity_unique_id(
            Platform.BINARY_SENSOR, prefix, description.key
        )
        self._attr_unique_id = self.entity_id

    @callback
    def _handle_coordinator_update(
        self, data: LuxtronikCoordinatorData | None = None
    ) -> None:
        """Handle updated data from the coordinator."""
        data = self.coordinator.data if data is None else data
        if data is None:
            return

        descr = self.entity_description
        if descr.key == SensorKey.EVU2:
            # SG2 is not wired to the HZIO input on every controller
            # generation, so derive it the same way the SmartGrid status
            # sensor does - the two must never disagree (#669).
            _, state = read_smart_grid_inputs(data)
        else:
            state = get_sensor_data(data, descr.luxtronik_key.value)
        self._attr_is_on = self.compute_is_on(state)

        super()._handle_coordinator_update()

    def compute_is_on(self, state: Any) -> bool:  # type: ignore  # pyright: ignore[reportIncompatibleVariableOverride]
        """Compute the is_on state, with special handling for shared registers.

        Special handling for DISTURBANCE_OUTPUT (C0049 / ID_WEB_ZW2SSTout):
        This register is shared between ZWE2 (Additional Heat Generator 2) activation
        and SST (Collective Fault Signal). To disambiguate:
        - If disturbance_output is ON and error_reason changed at the same time or after,
          it's a real fault
        - If disturbance_output is ON but error_reason hasn't changed, it's just ZWE2
          activation noise (e.g., during thermal disinfection cycles)

        See: https://github.com/BenPru/luxtronik/issues/532
        """
        descr = self.entity_description

        # Special handling for DISTURBANCE_OUTPUT (C0049 / ID_WEB_ZW2SSTout)
        if descr.key == SensorKey.DISTURBANCE_OUTPUT and state is True:
            LOGGER.debug("Entering special handling for DISTURBANCE_OUTPUT")
            # Get entity IDs for cross-reference checks
            disturbance_entity_id = self.entity_id
            # Construct error_reason entity ID using same prefix pattern
            error_reason_entity_id = disturbance_entity_id.replace(
                f"_{SensorKey.DISTURBANCE_OUTPUT.value}",
                f"_{SensorKey.ERROR_REASON.value}",
            )

            # Get state objects to check last_changed timestamps
            disturbance_state = self.hass.states.get(disturbance_entity_id)
            error_state = self.hass.states.get(error_reason_entity_id)
            LOGGER.debug(
                "Disturbance state: %s, Error state: %s", disturbance_state, error_state
            )

            if disturbance_state and error_state:
                LOGGER.debug("Both states are available for DISTURBANCE_OUTPUT")
                try:
                    disturbance_changed = disturbance_state.last_changed
                    error_changed = error_state.last_changed
                    LOGGER.debug(
                        "Disturbance changed: %s, Error changed: %s",
                        disturbance_changed,
                        error_changed,
                    )

                    # If error_reason changed BEFORE disturbance_output,
                    # then the disturbance output is just ZWE2 noise, not a fault
                    if (
                        disturbance_changed
                        and error_changed
                        and error_changed < disturbance_changed
                    ):
                        LOGGER.debug(
                            "DISTURBANCE_OUTPUT active but error_reason hasn't changed "
                            "since output activation (error: %s, disturbance: %s), "
                            "treating as ZWE2 operation, not a fault",
                            error_changed,
                            disturbance_changed,
                        )
                        return False
                except (AttributeError, TypeError) as e:
                    LOGGER.debug(
                        "Could not compare timestamps for DISTURBANCE_OUTPUT fault detection: %s",
                        e,
                    )

        # Default computation
        if isinstance(descr.on_state, bool) and state is not None:  # pyright: ignore[reportAttributeAccessIssue]
            state = bool(state)

        is_on = bool(
            state == descr.on_state or (descr.on_states and state in descr.on_states)  # pyright: ignore[reportAttributeAccessIssue]
        )

        return not is_on if getattr(descr, "inverted", False) else is_on
