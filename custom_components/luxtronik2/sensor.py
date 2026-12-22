"""Support for Luxtronik sensors."""

# region Imports
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.history import state_changes_during_period
from homeassistant.components.sensor import (
    SensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import ExtraStoredData
from homeassistant.helpers.translation import async_get_cached_translations
from homeassistant.util import dt as dt_util

from . import LuxtronikConfigEntry
from .base import LuxtronikEntity, active_descriptions
from .common import (
    entity_unique_id,
    get_sensor_data,
    read_smart_grid_inputs,
    smart_grid_enabled,
    smart_grid_mode,
    smart_grid_status,
    state_as_number_or_none,
)
from .const import (
    CONF_HA_SENSOR_CURRENT_POWER_CONSUMPTION,
    CONF_HA_SENSOR_PREFIX,
    DOMAIN,
    LOGGER,
    LUX_NO_VALUE,
    DeviceKey,
    LuxCalculation as LC,
    LuxOperationMode,
    LuxRoomThermostatType,
    SensorAttrFormat,
    SensorAttrKey as SA,
    SensorKey,
)
from .coordinator import LuxtronikCoordinator, LuxtronikCoordinatorData
from .evu_helper import LuxtronikEVUTracker
from .model import (
    LuxtronikCopSensorDescription,
    LuxtronikEntityAttributeDescription,
    LuxtronikIndexSensorDescription,
    LuxtronikScopSensorDescription,
    LuxtronikSensorDescription,
    LuxtronikSumSensorDescription,
)
from .scop import ScopTracker
from .sensor_entities_predefined import (
    SENSORS,
    SENSORS_COP,
    SENSORS_INDEX,
    SENSORS_ROOM_THERMOSTAT_TYPE,
    SENSORS_SCOP,
    SENSORS_SOURCE_FLOW_ESTIMATE,
    SENSORS_STATUS,
    SENSORS_SUM,
)

# endregion Imports

PARALLEL_UPDATES = 0

# Heat a litre of source fluid carries per kelvin, in Wh. Between the common
# glycol mixes (about 1.05) and plain water (1.16); the controller does not
# report which one is in the circuit.
_SOURCE_FLUID_WH_PER_LITRE_KELVIN = 1.1
# Below this spread a sensor error of a few tenths dominates the estimate.
_SOURCE_MIN_SPREAD_KELVIN = 1.0
# Rounded to this many l/h, so the estimate does not look like a measurement.
_SOURCE_FLOW_STEP = 50


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LuxtronikConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Luxtronik sensors dynamically through Luxtronik discovery."""

    coordinator = entry.runtime_data

    async_add_entities(
        [
            LuxtronikSensorEntity(
                hass, entry, coordinator, description, description.device_key
            )
            for description in active_descriptions(coordinator, SENSORS)
        ]
    )

    async_add_entities(
        [
            LuxtronikStatusSensorEntity(
                hass, entry, coordinator, description, description.device_key
            )
            for description in active_descriptions(coordinator, SENSORS_STATUS)
        ]
    )

    async_add_entities(
        [
            LuxtronikIndexSensor(
                hass, entry, coordinator, description, description.device_key
            )
            for description in active_descriptions(coordinator, SENSORS_INDEX)
        ]
    )

    async_add_entities(
        [
            LuxtronikRoomThermostatTypeSensor(
                hass, entry, coordinator, description, description.device_key
            )
            for description in active_descriptions(
                coordinator, SENSORS_ROOM_THERMOSTAT_TYPE
            )
        ]
    )

    async_add_entities(
        [
            LuxtronikCopSensorEntity(
                hass, entry, coordinator, description, description.device_key
            )
            for description in active_descriptions(coordinator, SENSORS_COP)
        ]
    )

    async_add_entities(
        [
            LuxtronikSumSensorEntity(
                hass, entry, coordinator, description, description.device_key
            )
            for description in active_descriptions(coordinator, SENSORS_SUM)
        ]
    )

    async_add_entities(
        [
            LuxtronikSourceFlowEstimateSensorEntity(
                hass, entry, coordinator, description, description.device_key
            )
            for description in active_descriptions(
                coordinator, SENSORS_SOURCE_FLOW_ESTIMATE
            )
        ]
    )

    # SCOP reads the recorder's long-term statistics; without a recorder
    # there is no history to compute it from.
    if "recorder" in hass.config.components:
        tracker = ScopTracker(hass, entry)
        scop_entities = [
            LuxtronikScopSensorEntity(
                hass, entry, coordinator, description, description.device_key, tracker
            )
            for description in active_descriptions(coordinator, SENSORS_SCOP)
        ]
        if scop_entities:
            async_add_entities(scop_entities)
            tracker.async_start()


class LuxtronikSensorEntity(LuxtronikEntity[LuxtronikSensorDescription], SensorEntity):  # type: ignore  # pyright: ignore[reportIncompatibleVariableOverride]
    """Luxtronik Sensor Entity."""

    _coordinator: LuxtronikCoordinator

    _unrecorded_attributes = frozenset(
        {
            SA.SWITCH_GAP,
            SA.CODE,
            SA.CAUSE,
            SA.REMEDY,
            SA.TIMER_HEATPUMP_ON,
            SA.TIMER_ADD_HEAT_GENERATOR_ON,
            SA.TIMER_SEC_HEAT_GENERATOR_ON,
            SA.TIMER_NET_INPUT_DELAY,
            SA.TIMER_SCB_OFF,
            SA.TIMER_SCB_ON,
            SA.TIMER_COMPRESSOR_OFF,
            SA.TIMER_HC_ADD,
            SA.TIMER_HC_LESS,
            SA.TIMER_TDI,
            SA.TIMER_BLOCK_DHW,
            SA.TIMER_DEFROST,
            SA.TIMER_HOT_GAS,
            SA.REMAINING_TIME,
        }
    )

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        coordinator: LuxtronikCoordinator,
        description: LuxtronikSensorDescription,
        device_info_ident: DeviceKey,
    ) -> None:
        """Init Luxtronik Sensor"""
        super().__init__(
            coordinator=coordinator,
            description=description,
            device_info_ident=device_info_ident,
        )

        self._sensor_prefix = prefix = entry.data[CONF_HA_SENSOR_PREFIX]
        self.entity_id = entity_unique_id(Platform.SENSOR, prefix, description.key)
        self._attr_unique_id = self.entity_id
        # round(x, 0) still yields a float, which HA shows as "311.0" unless
        # it is told how many decimals to display (#874).
        if (
            description.suggested_display_precision is None
            and description.native_precision is not None
        ):
            self._attr_suggested_display_precision = description.native_precision

    @property
    def _value_factor(self) -> float:
        """Factor to apply to the decoded register value.

        Normally the description's own `factor`, unless it declares a
        different one for this controller generation - a handful of registers
        hold the same quantity in a different unit per generation (#752).
        """
        descr = self.entity_description
        by_series = descr.factor_by_firmware_series
        if by_series is not None:
            factor = by_series.get(self.coordinator.firmware_series)
            if factor is not None:
                return factor
        return descr.factor or 1

    @callback
    def _handle_coordinator_update(
        self, data: LuxtronikCoordinatorData | None = None
    ) -> None:
        """Handle updated data from the coordinator."""
        data = self.coordinator.data if data is None else data
        if data is None:
            return

        value = get_sensor_data(data, self.entity_description.luxtronik_key)

        if value is None or value == LUX_NO_VALUE:
            self._attr_native_value = None
        elif self.entity_description.key == SensorKey.ERROR_REASON:
            self._attr_native_value = value
        elif isinstance(value, float | int):
            factor = self._value_factor
            precision = self.entity_description.native_precision
            rpm_above = self.entity_description.rpm_above
            span = self.entity_description.countdown_percent_of
            if rpm_above is not None and value > rpm_above:
                value = value / 60
            if span is not None:
                value = min(max(100 * (1 - value / span), 0.0), 100.0)
            else:
                value = float(value) * factor
            if precision is not None:
                value = round(value, precision)
            self._attr_native_value = value
        else:
            self._attr_native_value = value

        super()._handle_coordinator_update()


@dataclass
class LuxtronikStatusExtraStoredData(ExtraStoredData):
    """Keep the EVU tracker outside recorder-excluded state attributes."""

    _evu_tracker_state: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        """Return JSON-serializable restore data."""
        return {"_evu_tracker_state": self._evu_tracker_state}


class LuxtronikStatusSensorEntity(LuxtronikSensorEntity):
    """Luxtronik Status Sensor with extended attr."""

    _coordinator: LuxtronikCoordinator

    _unrecorded_attributes = frozenset(
        LuxtronikSensorEntity._unrecorded_attributes
        | {
            SA.STATUS_TEXT,
            SA.STATUS_RAW,
            SA.EVU_FIRST_START_TIME,
            SA.EVU_FIRST_END_TIME,
            SA.EVU_SECOND_START_TIME,
            SA.EVU_SECOND_END_TIME,
            SA.EVU_MINUTES_UNTIL_NEXT_EVENT,
            SA.EVU_DAYS,
        }
    )

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        coordinator: LuxtronikCoordinator,
        description: LuxtronikSensorDescription,
        device_info_ident: DeviceKey,
    ) -> None:
        """Init Luxtronik Status Sensor."""
        super().__init__(hass, entry, coordinator, description, device_info_ident)
        self._evu_tracker = LuxtronikEVUTracker()
        self._smart_grid_available: bool = True

    @property
    def extra_restore_state_data(self) -> LuxtronikStatusExtraStoredData:
        """Persist the schedule and any active EVU interval across HA restarts."""
        return LuxtronikStatusExtraStoredData(self._evu_tracker_state)

    @property
    def _evu_tracker_state(self) -> dict[str, Any]:
        return self._evu_tracker.as_dict()

    @_evu_tracker_state.setter
    def _evu_tracker_state(self, value: dict[str, Any]) -> None:
        self._evu_tracker.restore(value)

    async def async_added_to_hass(self) -> None:
        """Migrate old schedule attributes before the first coordinator update."""
        if (last_state := await self.async_get_last_state()) is not None:
            self._evu_tracker.restore_attributes(last_state.attributes)
        await super().async_added_to_hass()

    async def async_recalculate_evu(self) -> None:
        """Replace the EVU schedule by replaying the last seven days of status."""
        if "recorder" not in self.hass.config.components:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="evu_recorder_required"
            )
        end = dt_util.utcnow()
        start = end - timedelta(days=7)
        history = await get_instance(self.hass).async_add_executor_job(
            partial(
                state_changes_during_period,
                self.hass,
                start,
                end,
                entity_id=self.entity_id,
                no_attributes=True,
                include_start_time_state=True,
            )
        )
        states = history.get(self.entity_id, [])
        if not any(state.state in LuxOperationMode for state in states):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="evu_history_empty"
            )
        tracker = LuxtronikEVUTracker()
        for state in states:
            tracker.update(state.state, dt_util.as_local(state.last_changed))
        tracker.resume(
            str(self._attr_native_value)
            if self._attr_native_value is not None
            else None
        )
        self._evu_tracker = tracker
        self._attr_extra_state_attributes.update(tracker.get_attributes())
        self._attr_extra_state_attributes[SA.STATUS_TEXT] = self._build_status_text()
        self.async_write_ha_state()
        LOGGER.info(
            "Recalculated EVU schedule for %s from %s status states since %s",
            self.entity_id,
            len(states),
            start,
        )

    @property
    def available(self) -> bool:
        """SmartGrid status sensor is unavailable when SmartGrid is disabled."""
        if self.entity_description.key == SensorKey.SMART_GRID_STATUS:
            return super().available and self._smart_grid_available
        return super().available

    @callback
    def _handle_coordinator_update(
        self, data: LuxtronikCoordinatorData | None = None
    ) -> None:
        """Handle updated data from the coordinator."""
        if self.entity_description.key == SensorKey.SMART_GRID_STATUS:
            self._update_smart_grid_status()
            return

        # For normal status sensors, use the parent's update logic
        super()._handle_coordinator_update(data)

        # A stale block is a glitch, not the end of an EVU window: the
        # tracker would drop a window in progress on "no state" (#906).
        if not self._reads_stale_block():
            self._evu_tracker.update(
                str(self._attr_native_value)
                if self.available and self._attr_native_value is not None
                else None
            )

        attr = self._attr_extra_state_attributes
        attr[SA.STATUS_RAW] = self._attr_native_value
        attr[SA.STATUS_TEXT] = self._build_status_text()
        attr.update(self._evu_tracker.get_attributes())
        self._enrich_extra_attributes()
        self.async_write_ha_state()

    def _get_entity_translations(self) -> dict[str, str]:
        return async_get_cached_translations(
            self.hass, self.hass.config.language, "entity", DOMAIN
        )

    def _build_status_text(self) -> str:
        status_time_raw = self._get_value(LC.C0120_STATUS_TIME)
        line_1_state = self._get_value(LC.C0117_STATUS_LINE_1)
        line_2_state = self._get_value(LC.C0118_STATUS_LINE_2)
        # In a fault line 2 carries the error text, so there is no time span.
        if (
            status_time_raw is None
            or line_1_state is None
            or line_2_state in (None, "fault")
        ):
            return ""
        status_time = self.formatted_data(
            LuxtronikEntityAttributeDescription(
                key=SA.STATUS_TEXT,
                luxtronik_key=LC.C0120_STATUS_TIME,
                format=SensorAttrFormat.HOUR_MINUTE,
            )
        )
        translations = self._get_entity_translations()
        line_1 = translations.get(
            f"component.{DOMAIN}.entity.sensor.status_line_1.state.{line_1_state}"
        )
        line_2 = translations.get(
            f"component.{DOMAIN}.entity.sensor.status_line_2.state.{line_2_state}"
        )
        # Show evu end time if available
        suffix = self._evu_tracker.get_evu_status_suffix(
            str(self._attr_native_value)
            if self._attr_native_value is not None
            else None
        )
        return (
            f"{line_1} {line_2} {status_time}. {suffix}"
            if suffix
            else f"{line_1} {line_2} {status_time}."
        )

    def _update_smart_grid_status(self) -> None:
        """Calculate and update SmartGrid status based on EVU and EVU2 inputs."""
        # If SmartGrid is disabled (P1030), set sensor to unavailable
        if not smart_grid_enabled(self.coordinator.data):
            self._smart_grid_available = False
            self._attr_native_value = None
        else:
            self._smart_grid_available = True

            # Which terminal carries SG1/SG2 depends on the controller
            # generation, so the inputs are derived rather than read (#669).
            evu_on, evu2_on = read_smart_grid_inputs(self.coordinator.data)

            # Which state a contact pair means depends on the SmartGrid
            # variant selected at the controller: "+/-", "SG 1.0" and
            # "SG 1.1" each have their own table (see SMART_GRID_STATE_TABLES).
            self._attr_native_value = smart_grid_status(
                smart_grid_mode(self.coordinator.data), evu_on, evu2_on
            )

        # Don't call super() to avoid setting value to None (luxtronik_key=UNSET)
        self._enrich_extra_attributes()
        self.async_write_ha_state()


class LuxtronikIndexSensor(LuxtronikSensorEntity):
    _min_index = 0
    _max_index = 4

    entity_description: LuxtronikIndexSensorDescription  # type: ignore  # pyright: ignore[reportIncompatibleVariableOverride]

    @callback
    def _handle_coordinator_update(
        self, data: LuxtronikCoordinatorData | None = None
    ) -> None:
        """Handle updated data from the coordinator."""

        values = dict()
        for i in range(self._min_index, self._max_index + 1):
            luxtronik_key_timestamp = str(
                self.entity_description.luxtronik_key_timestamp
            ).format(ID=i)
            luxtronik_key = str(self.entity_description.luxtronik_key).format(ID=i)
            key = self.coordinator.get_value(luxtronik_key_timestamp)
            values[key] = self.coordinator.get_value(luxtronik_key)

        values = dict(sorted(values.items()))
        attr = self._attr_extra_state_attributes

        item = values.popitem()
        self._attr_native_value = attr[SA.CODE] = item[1]
        attr[SA.TIMESTAMP] = self.format_time(item[0])

        i = 1
        while len(values) > 0:
            item = values.popitem()
            attr[SA.CODE + f"_{i}"] = item[1]
            attr[SA.TIMESTAMP + f"_{i}"] = self.format_time(item[0])
            i += 1

        self.async_write_ha_state()

    def format_time(self, value_timestamp: int | None) -> datetime | None:
        if value_timestamp is None:
            return None
        return datetime.fromtimestamp(value_timestamp, UTC)


class LuxtronikRoomThermostatTypeSensor(LuxtronikSensorEntity):
    """The room unit the controller has detected, as the coordinator derives it.

    Reads `coordinator.room_thermostat_type` rather than the register so the
    RBE / RBE Plus split (which needs the RBE firmware version) matches what
    climate.py acts on. P0033 keeps its integer datatype on purpose: giving
    it a selection datatype would break that property's `int(raw)` (#773).
    """

    _unknown_code_logged = False

    @callback
    def _handle_coordinator_update(
        self, data: LuxtronikCoordinatorData | None = None
    ) -> None:
        """Handle updated data from the coordinator."""
        thermostat_type = self.coordinator.room_thermostat_type
        if isinstance(thermostat_type, LuxRoomThermostatType):
            self._attr_native_value = thermostat_type.name
        else:
            if thermostat_type is not None and not self._unknown_code_logged:
                # An ENUM sensor cannot report a code it has no option for;
                # log it once so the new code can be added from an issue.
                LOGGER.warning(
                    "Room thermostat type %s is not known to this integration; "
                    "the room thermostat type sensor shows unknown - please "
                    "open an issue with a diagnostics download",
                    thermostat_type,
                )
                self._unknown_code_logged = True
            self._attr_native_value = None
        self.async_write_ha_state()


class LuxtronikCopSensorEntity(LuxtronikSensorEntity):
    """Instantaneous COP: current heat output divided by current power consumption.

    Only meaningful while the heat pump is actively serving the circuit this
    entity represents, so it goes unavailable outside that operating status
    rather than showing a stale or misleading ratio from a different mode.

    Reads C0080_STATUS through the normal (non-raw) get_sensor_data path,
    same as base.py's SWITCH_GAP formatter - this applies
    normalize_sensor_value()'s existing "heating but neither compressor
    actually running -> no_request" reclassification
    (common._derive_operation_mode),
    which is exactly the condition under which a COP reading would be
    meaningless anyway, so it's a useful extra gate, not just incidental.

    The denominator (power consumption) can be sourced from an external HA
    sensor instead of the heat pump's own (sometimes inaccurate)
    current_power_consumption reading, if the user configured one via
    CONF_HA_SENSOR_CURRENT_POWER_CONSUMPTION in the options flow - same
    pattern climate.py already uses for the indoor-temperature override.
    Only the denominator is overridable this way; the numerator
    (current_heat_output) always comes from the heat pump.
    """

    entity_description: LuxtronikCopSensorDescription  # type: ignore  # pyright: ignore[reportIncompatibleVariableOverride]

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        coordinator: LuxtronikCoordinator,
        description: LuxtronikCopSensorDescription,
        device_info_ident: DeviceKey,
    ) -> None:
        """Init Luxtronik COP Sensor."""
        super().__init__(hass, entry, coordinator, description, device_info_ident)
        self._external_power_sensor_entity_id: str | None = entry.options.get(
            CONF_HA_SENSOR_CURRENT_POWER_CONSUMPTION,
            entry.data.get(CONF_HA_SENSOR_CURRENT_POWER_CONSUMPTION),
        )

    @callback
    def _handle_coordinator_update(
        self, data: LuxtronikCoordinatorData | None = None
    ) -> None:
        """Handle updated data from the coordinator."""
        data = self.coordinator.data if data is None else data
        if data is None:
            return

        descr = self.entity_description
        status = get_sensor_data(data, LC.C0080_STATUS)
        numerator = get_sensor_data(data, descr.numerator_key)

        if self._external_power_sensor_entity_id:
            external_state = self.hass.states.get(self._external_power_sensor_entity_id)
            denominator = (
                state_as_number_or_none(external_state)
                if external_state is not None
                else None
            )
        else:
            denominator = get_sensor_data(data, descr.denominator_key)

        if (descr.required_status is not None and status != descr.required_status) or (
            not isinstance(numerator, (float, int))
            or not isinstance(denominator, (float, int))
            or denominator <= 0
            or numerator < 0
        ):
            self._attr_available = False
            self._attr_native_value = None
        else:
            self._attr_available = True
            self._attr_native_value = round(numerator / denominator, 2)

        self.async_write_ha_state()


_SCOP_RESULT_ATTRS = (
    SA.COVERAGE_DAYS,
    SA.HEAT_KWH,
    SA.ELECTRICITY_KWH,
    SA.ELECTRICITY_SOURCE,
    SA.WINDOW_START,
)


class LuxtronikScopSensorEntity(LuxtronikSensorEntity):
    """Heat over electricity across a rolling window (1 year = SCOP).

    The value comes from the config entry's ScopTracker, which reads the
    energy counters' hourly long-term statistics once an hour - the
    coordinator poll carries nothing for it, so a poll only re-writes the
    state. The attributes say how much history the figure actually rests
    on, because a young install's "1 year" covers far less, and name any
    counter it needs that is disabled (the figure stays unknown until it is
    enabled again).
    """

    entity_description: LuxtronikScopSensorDescription  # type: ignore  # pyright: ignore[reportIncompatibleVariableOverride]

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        coordinator: LuxtronikCoordinator,
        description: LuxtronikScopSensorDescription,
        device_info_ident: DeviceKey,
        tracker: ScopTracker,
    ) -> None:
        """Init Luxtronik SCOP Sensor."""
        super().__init__(hass, entry, coordinator, description, device_info_ident)
        self._tracker = tracker
        self._attr_native_value = None

    async def async_added_to_hass(self) -> None:
        """Follow the tracker's refreshes."""
        await super().async_added_to_hass()
        self.async_on_remove(self._tracker.async_add_listener(self._handle_scop_update))
        self._handle_scop_update()

    def _data_blocks(self) -> frozenset[str]:
        """None: the figure comes from long-term statistics (#906)."""
        return frozenset()

    @callback
    def _handle_coordinator_update(
        self, data: LuxtronikCoordinatorData | None = None
    ) -> None:
        """The poll carries no SCOP data; keep the last tracker value."""
        self.async_write_ha_state()

    @callback
    def _handle_scop_update(self) -> None:
        """Take this entity's circuit and window from the tracker."""
        descr = self.entity_description
        result = self._tracker.results.get((descr.circuit, descr.window_days))
        attr = self._attr_extra_state_attributes
        if disabled := self._tracker.disabled_counters(descr.circuit):
            attr[SA.DISABLED_COUNTERS] = disabled
            for key in _SCOP_RESULT_ATTRS:
                attr.pop(key, None)
        else:
            attr.pop(SA.DISABLED_COUNTERS, None)
        if result is None or disabled:
            self._attr_native_value = None
        else:
            self._attr_native_value = result.value
            self._attr_extra_state_attributes.update(
                {
                    SA.COVERAGE_DAYS: round(result.coverage_days, 1),
                    SA.HEAT_KWH: round(result.heat_kwh, 1),
                    SA.ELECTRICITY_KWH: round(result.electricity_kwh, 1),
                    SA.ELECTRICITY_SOURCE: result.electricity_source,
                    SA.WINDOW_START: (
                        None
                        if result.window_start is None
                        else result.window_start.isoformat()
                    ),
                }
            )
        self.async_write_ha_state()


class LuxtronikSumSensorEntity(LuxtronikSensorEntity):
    """A total across several registers holding one split quantity.

    Its only current use is the additional heat generator's lifetime energy,
    which the controller splits across parameters 1059 and 1140: 1059 stops
    advancing at a firmware change and 1140 resumes counting from there, so
    neither register alone is the lifetime figure on a unit that spans the
    handover. Summing them reproduces the constant kWh-per-ZWE-hour rate the
    unit held before the change, which is the evidence the split is a clean
    handover with no gap or overlap (#733).

    Registers this controller does not expose read None and are skipped, so
    firmware predating 1140 still gets a correct total from 1059 alone. That
    differs from LuxtronikCopSensorEntity, where a missing input makes the
    ratio meaningless and the entity goes unavailable. Only an entirely
    absent set - which async_setup_entry already refuses to create an entity
    for - yields no value.
    """

    entity_description: LuxtronikSumSensorDescription  # type: ignore  # pyright: ignore[reportIncompatibleVariableOverride]

    @callback
    def _handle_coordinator_update(
        self, data: LuxtronikCoordinatorData | None = None
    ) -> None:
        """Handle updated data from the coordinator."""
        data = self.coordinator.data if data is None else data
        if data is None:
            return

        descr = self.entity_description
        summands: list[float] = []
        for key in descr.summand_keys:
            value = get_sensor_data(data, key)
            if isinstance(value, float | int):
                summands.append(float(value))

        if not summands:
            self._attr_available = False
            self._attr_native_value = None
        else:
            self._attr_available = True
            total = sum(summands) * self._value_factor
            if descr.native_precision is not None:
                total = round(total, descr.native_precision)
            self._attr_native_value = total

        self.async_write_ha_state()


class LuxtronikSourceFlowEstimateSensorEntity(LuxtronikSensorEntity):
    """Heat source flow on a unit that does not measure it (#954).

    The heat taken from the source is the heat output minus the electrical
    input; divided by the spread of the source circuit it gives the flow.
    Only holds while the compressor moves heat from the source to the house,
    so it reads unknown when idle and during passive or active cooling.
    """

    @callback
    def _handle_coordinator_update(
        self, data: LuxtronikCoordinatorData | None = None
    ) -> None:
        """Handle updated data from the coordinator."""
        data = self.coordinator.data if data is None else data
        if data is None:
            return
        self._attr_native_value = self._estimate(data)
        self.async_write_ha_state()

    @staticmethod
    def _estimate(data: LuxtronikCoordinatorData) -> int | None:
        if not (
            get_sensor_data(data, LC.C0044_COMPRESSOR)
            or get_sensor_data(data, LC.C0045_COMPRESSOR2)
        ):
            return None
        readings = [
            get_sensor_data(data, key)
            for key in (
                LC.C0257_CURRENT_HEAT_OUTPUT,
                LC.C0268_CURRENT_POWER_CONSUMPTION,
                LC.C0019_HEAT_SOURCE_INPUT_TEMPERATURE,
                LC.C0020_HEAT_SOURCE_OUTPUT_TEMPERATURE,
            )
        ]
        if any(
            not isinstance(value, float | int) or value == LUX_NO_VALUE
            for value in readings
        ):
            return None
        heat_output, power, source_in, source_out = readings
        source_heat = heat_output - power
        spread = source_in - source_out
        if source_heat <= 0 or spread < _SOURCE_MIN_SPREAD_KELVIN:
            return None
        flow = source_heat / (spread * _SOURCE_FLUID_WH_PER_LITRE_KELVIN)
        return round(flow / _SOURCE_FLOW_STEP) * _SOURCE_FLOW_STEP
