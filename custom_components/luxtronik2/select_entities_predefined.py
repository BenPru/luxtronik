"""Predefined Select entity descriptions for Luxtronik."""

from __future__ import annotations

from homeassistant.const import EntityCategory

from .const import (
    AIR_INVERTER_MODELS,
    DAY_SELECTOR_OPTIONS,
    MK_HEATING_TYPES,
    SMART_GRID_MODE_CODES,
    DeviceKey,
    LuxCalculation,
    LuxDaySelectorParameter,
    LuxHeatingControlModeTypes,
    LuxMode,
    LuxParameter,
    LuxPoolPVMode,
    SensorKey as SK,
)
from .model import LuxtronikSelectEntityDescription

# ---- Options (always strings!) ------------------------------------
mode_options: list[str] = [
    m.value
    for m in (
        LuxMode.off,
        LuxMode.automatic,
        LuxMode.second_heatsource,
        LuxMode.party,
        LuxMode.holidays,
    )
]

mode_mk_options: list[str] = [
    m.value
    for m in (
        LuxMode.off,
        LuxMode.automatic,
        LuxMode.party,
        LuxMode.holidays,
    )
]

mode_pv_pool_options: list[str] = [
    m.value
    for m in (
        LuxPoolPVMode.automatic,
        LuxPoolPVMode.pv_off,
        LuxPoolPVMode.pool_party,
        LuxPoolPVMode.pool_holidays,
        LuxPoolPVMode.pool_off,
    )
]

heating_control_mode_options: list[str] = [m.value for m in LuxHeatingControlModeTypes]

# The device's raw values ("5+2") are not usable as HA option names, so the
# HA-facing names are mapped explicitly onto them.
TIMER_PROGRAM_RAW_OPTIONS: dict[str, str] = {
    "week": "week",
    "weekday_weekend": "5+2",
    "daily": "days",
}
timer_program_options: list[str] = list(TIMER_PROGRAM_RAW_OPTIONS)

smart_grid_mode_options: list[str] = list(SMART_GRID_MODE_CODES.values())


# ---- Descriptions directly in SELECT_ENTITIES ---------------------
SELECT_ENTITIES: list[LuxtronikSelectEntityDescription] = [
    LuxtronikSelectEntityDescription(
        key=SK.THERMAL_DESINFECTION_DAY,
        device_key=DeviceKey.domestic_water,
        luxtronik_key=LuxDaySelectorParameter.MONDAY,  # pyright: ignore[reportArgumentType]
        entity_category=EntityCategory.CONFIG,
        options=DAY_SELECTOR_OPTIONS,
    ),
    LuxtronikSelectEntityDescription(
        key=SK.DOMESTIC_WATER_MODE_SELECTOR,
        device_key=DeviceKey.domestic_water,
        luxtronik_key=LuxParameter.P0004_MODE_DHW,
        options=mode_options,
    ),
    LuxtronikSelectEntityDescription(
        key=SK.TIMER_DHW_PROGRAM,
        device_key=DeviceKey.domestic_water,
        luxtronik_key=LuxParameter.P0405_TIMER_PROGRAM_DHW,
        entity_category=EntityCategory.CONFIG,
        options=timer_program_options,
        raw_option_map=TIMER_PROGRAM_RAW_OPTIONS,
    ),
    LuxtronikSelectEntityDescription(
        key=SK.TIMER_HEATING_PROGRAM,
        device_key=DeviceKey.heating,
        luxtronik_key=LuxParameter.P0222_TIMER_PROGRAM_HEATING,
        entity_category=EntityCategory.CONFIG,
        options=timer_program_options,
        raw_option_map=TIMER_PROGRAM_RAW_OPTIONS,
    ),
    LuxtronikSelectEntityDescription(
        key=SK.TIMER_VENTILATION_PROGRAM,
        device_key=DeviceKey.ventilation,
        luxtronik_key=LuxParameter.P0895_TIMER_PROGRAM_VENTILATION,
        entity_category=EntityCategory.CONFIG,
        options=timer_program_options,
        raw_option_map=TIMER_PROGRAM_RAW_OPTIONS,
    ),
    # Only while "Warmwasser 2" (P0085) drives the output as a circulation
    # pump (ZIP); on BLP it charges the DHW tank and has no program (#310).
    LuxtronikSelectEntityDescription(
        key=SK.TIMER_CIRCULATION_PROGRAM,
        device_key=DeviceKey.circulation_pump,
        luxtronik_key=LuxParameter.P0506_TIMER_PROGRAM_CIRCULATION,
        entity_category=EntityCategory.CONFIG,
        options=timer_program_options,
        raw_option_map=TIMER_PROGRAM_RAW_OPTIONS,
        entity_active=((LuxParameter.P0085_DHW_CHARGING_PUMP, "!= 1"),),
    ),
    # Which shape the inverter silent-mode schedule follows (#882); gated on
    # the model like the silent-mode switch.
    LuxtronikSelectEntityDescription(
        key=SK.TIMER_SILENT_MODE_PROGRAM,
        device_key=DeviceKey.heatpump,
        luxtronik_key=LuxParameter.P1092_TIMER_PROGRAM_SILENT_MODE,
        entity_category=EntityCategory.CONFIG,
        options=timer_program_options,
        raw_option_map=TIMER_PROGRAM_RAW_OPTIONS,
        entity_active=((LuxCalculation.C0078_MODEL_CODE, f"in {AIR_INVERTER_MODELS}"),),
    ),
    LuxtronikSelectEntityDescription(
        key=SK.HEATING_MODE_SELECTOR,
        device_key=DeviceKey.heating,
        luxtronik_key=LuxParameter.P0003_MODE_HEATING,
        options=mode_options,
    ),
    LuxtronikSelectEntityDescription(
        key=SK.HEATING_MODE_MK1,
        device_key=DeviceKey.mixing_circuit_1,
        luxtronik_key=LuxParameter.P0695_MODE_HZ_MK1,
        entity_active=((LuxParameter.P0042_MIXING_CIRCUIT1_TYPE, MK_HEATING_TYPES),),
        options=mode_mk_options,
    ),
    LuxtronikSelectEntityDescription(
        key=SK.HEATING_MODE_MK2,
        device_key=DeviceKey.mixing_circuit_2,
        luxtronik_key=LuxParameter.P0696_MODE_HZ_MK2,
        entity_active=((LuxParameter.P0130_MIXING_CIRCUIT2_TYPE, MK_HEATING_TYPES),),
        options=mode_mk_options,
    ),
    LuxtronikSelectEntityDescription(
        key=SK.HEATING_MODE_MK3,
        device_key=DeviceKey.mixing_circuit_3,
        luxtronik_key=LuxParameter.P0779_MODE_HZ_MK3,
        entity_active=((LuxParameter.P0780_MIXING_CIRCUIT3_TYPE, MK_HEATING_TYPES),),
        options=mode_mk_options,
    ),
    LuxtronikSelectEntityDescription(
        key=SK.HEATING_CONTROL_CIRCUIT_MODE,
        device_key=DeviceKey.heating,
        luxtronik_key=LuxParameter.P0103_HEATING_CONTROL_CIRCUIT_MODE,
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,
        options=heating_control_mode_options,
    ),
    LuxtronikSelectEntityDescription(
        key=SK.VENTILATION_MODE,
        device_key=DeviceKey.ventilation,
        luxtronik_key=LuxParameter.P0894_VENTILATION_MODE,
        # VentilationMode has the same four states as the mixing-circuit modes
        # (no second_heatsource), so the existing option list fits as-is.
        # No visibility gate: there is no per-parameter flag for the
        # ventilation mode, and the ventilation device itself is already
        # gated on has_ventilation.
        options=mode_mk_options,
    ),
    LuxtronikSelectEntityDescription(
        key=SK.SMART_GRID_MODE,
        device_key=DeviceKey.energy_management,
        luxtronik_key=LuxParameter.P1030_SMART_GRID_SWITCH,
        entity_category=EntityCategory.CONFIG,
        options=smart_grid_mode_options,
        entity_active=((LuxParameter.P1030_SMART_GRID_SWITCH, "exists"),),
    ),
    LuxtronikSelectEntityDescription(
        key=SK.PV_MODE_SELECTOR,
        device_key=DeviceKey.heatpump,
        luxtronik_key=LuxParameter.P0119_MODE_PV,
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,
        options=mode_pv_pool_options,
    ),
]
