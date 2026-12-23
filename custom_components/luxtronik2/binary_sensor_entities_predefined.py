"""Luxtronik binary sensors definitions."""

from homeassistant.components.binary_sensor import BinarySensorDeviceClass
from homeassistant.const import EntityCategory

from .const import (
    NON_REVERSING_BRINE_MODELS,
    DeviceKey,
    LuxCalculation as LC,
    LuxParameter as LP,
    SensorKey,
)
from .model import LuxtronikBinarySensorEntityDescription

BINARY_SENSORS: list[LuxtronikBinarySensorEntityDescription] = [
    # region Main heatpump
    LuxtronikBinarySensorEntityDescription(
        key=SensorKey.EVU_UNLOCKED,
        device_key=DeviceKey.energy_management,
        luxtronik_key=LC.C0031_EVU_UNLOCKED,
    ),
    LuxtronikBinarySensorEntityDescription(
        key=SensorKey.EVU2,
        device_key=DeviceKey.energy_management,
        luxtronik_key=LC.C0185_EVU2,
        # The state may come from another register at runtime (#669), but
        # only while Smart Grid is on, and every unit returning P1030 in the
        # diagnostics corpus also returns C0185.
        exists_when=((LC.C0185_EVU2, "exists"),),
    ),
    LuxtronikBinarySensorEntityDescription(
        key=SensorKey.COMPRESSOR,
        luxtronik_key=LC.C0044_COMPRESSOR,
        device_class=BinarySensorDeviceClass.RUNNING,
    ),
    LuxtronikBinarySensorEntityDescription(
        key=SensorKey.COMPRESSOR2,
        luxtronik_key=LC.C0045_COMPRESSOR2,
        # As its counters (#957): a compressor 2 that never ran is not there.
        exists_when=((LC.C0058_COMPRESSOR2_OPERATION_HOURS, "!= 0"),),
        device_class=BinarySensorDeviceClass.RUNNING,
    ),
    LuxtronikBinarySensorEntityDescription(
        key=SensorKey.PUMP_FLOW,
        luxtronik_key=LC.C0043_PUMP_FLOW,
        device_class=BinarySensorDeviceClass.RUNNING,
    ),
    LuxtronikBinarySensorEntityDescription(
        key=SensorKey.COMPRESSOR_HEATER,
        luxtronik_key=LC.C0182_COMPRESSOR_HEATER,
        # As the heater's temperature, see `_COMPRESSOR_HEATER_GATE` in
        # sensor_entities_predefined. Not air-only: the MSW inverters have it.
        exists_when=(
            (LC.C0180_HIGH_PRESSURE, "!= 0.0"),
            (LC.C0177_COMPRESSOR_HEATING_TEMPERATURE, "!= 0.0"),
        ),
        device_class=BinarySensorDeviceClass.RUNNING,
    ),
    LuxtronikBinarySensorEntityDescription(
        key=SensorKey.DEFROST_VALVE,
        luxtronik_key=LC.C0037_DEFROST_VALVE,
        # A model code missing from lux_overrides (C0078 None) gets none, as
        # with every model gate, until the code is added there.
        exists_when=((LC.C0078_MODEL_CODE, f"not_in {NON_REVERSING_BRINE_MODELS}"),),
        device_class=BinarySensorDeviceClass.OPENING,
    ),
    LuxtronikBinarySensorEntityDescription(
        key=SensorKey.ADDITIONAL_HEAT_GENERATOR,
        luxtronik_key=LC.C0048_ADDITIONAL_HEAT_GENERATOR,
        device_class=BinarySensorDeviceClass.RUNNING,
    ),
    LuxtronikBinarySensorEntityDescription(
        key=SensorKey.DISTURBANCE_OUTPUT,
        luxtronik_key=LC.C0049_DISTURBANCE_OUTPUT,
        device_class=BinarySensorDeviceClass.PROBLEM,
    ),
    LuxtronikBinarySensorEntityDescription(
        key=SensorKey.DEFROST_END_FLOW_OKAY,
        luxtronik_key=LC.C0029_DEFROST_END_FLOW_OKAY,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    LuxtronikBinarySensorEntityDescription(
        key=SensorKey.MOTOR_PROTECTION,
        luxtronik_key=LC.C0033_MOTOR_PROTECTION,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    # endregion Main heatpump
    # region Heating
    LuxtronikBinarySensorEntityDescription(
        key=SensorKey.CIRCULATION_PUMP_HEATING,
        luxtronik_key=LC.C0039_CIRCULATION_PUMP_HEATING,
        device_key=DeviceKey.heating,
        device_class=BinarySensorDeviceClass.RUNNING,
    ),
    LuxtronikBinarySensorEntityDescription(
        key=SensorKey.ADDITIONAL_CIRCULATION_PUMP,
        luxtronik_key=LC.C0047_ADDITIONAL_CIRCULATION_PUMP,
        device_key=DeviceKey.heating,
        device_class=BinarySensorDeviceClass.RUNNING,
    ),
    # endregion Heating
    # region Domestic water
    LuxtronikBinarySensorEntityDescription(
        key=SensorKey.DHW_RECIRCULATION_PUMP,
        luxtronik_key=LC.C0038_DHW_RECIRCULATION_PUMP,
        device_key=DeviceKey.domestic_water,
        device_class=BinarySensorDeviceClass.RUNNING,
    ),
    # Special case: Same underlying sensor with different ha sensor!
    LuxtronikBinarySensorEntityDescription(
        key=SensorKey.DHW_CIRCULATION_PUMP,
        luxtronik_key=LC.C0046_DHW_CIRCULATION_PUMP,
        device_key=DeviceKey.circulation_pump,
        device_class=BinarySensorDeviceClass.RUNNING,
        exists_when=((LP.P0085_DHW_CHARGING_PUMP, "!= 1"),),
    ),
    LuxtronikBinarySensorEntityDescription(
        key=SensorKey.DHW_CHARGING_PUMP,
        luxtronik_key=LC.C0046_DHW_CIRCULATION_PUMP,
        device_key=DeviceKey.domestic_water,
        # Output 2 is the charging pump only where P0085 says so (#880).
        exists_when=((LP.P0085_DHW_CHARGING_PUMP, "== 1"),),
        device_class=BinarySensorDeviceClass.RUNNING,
    ),
    LuxtronikBinarySensorEntityDescription(
        key=SensorKey.SOLAR_PUMP,
        luxtronik_key=LC.C0052_SOLAR_PUMP,
        device_key=DeviceKey.solar,
        device_class=BinarySensorDeviceClass.RUNNING,
    ),
    # endregion Domestic water
    # region Cooling
    LuxtronikBinarySensorEntityDescription(
        key=SensorKey.APPROVAL_COOLING,
        luxtronik_key=LC.C0146_APPROVAL_COOLING,
        device_key=DeviceKey.cooling,
        device_class=None,
    ),
    # endregion Cooling
]
