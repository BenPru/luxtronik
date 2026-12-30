"""Luxtronik switch definitions."""

from homeassistant.const import EntityCategory

from .const import (
    FIRMWARE_SERIES_3_AND_4,
    HPGEN2_MODELS,
    HZIO_INVERTER_MODELS,
    MSW_INVERTER_MODELS,
    SILENT_MODE_MODELS,
    DeviceKey,
    LuxCalculation as LC,
    LuxMode,
    LuxParameter as LP,
    SensorKey,
)
from .model import LuxtronikSwitchDescription

SWITCHES: list[LuxtronikSwitchDescription] = [
    # Switch
    # ...
    # region Main heatpump
    LuxtronikSwitchDescription(
        luxtronik_key=LP.P0860_REMOTE_MAINTENANCE,
        key=SensorKey.REMOTE_MAINTENANCE,
        entity_category=EntityCategory.CONFIG,
    ),
    LuxtronikSwitchDescription(
        luxtronik_key=LP.P0869_EFFICIENCY_PUMP,
        key=SensorKey.EFFICIENCY_PUMP,
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,
        # Series 3 and 4 read it only without an expansion board (V3.89.3,
        # V3.92.3, V4.81.3), and every inverter has one. Fixed-speed units
        # can run on the base board alone, so they keep it. Series 1 and 2
        # always read it, but no inverter is known to run them.
        exists_when=(
            (
                LC.C0078_MODEL_CODE,
                f"not_in {HZIO_INVERTER_MODELS},{MSW_INVERTER_MODELS}",
            ),
        ),
    ),
    LuxtronikSwitchDescription(
        luxtronik_key=LP.P1033_PUMP_HEAT_CONTROL,
        key=SensorKey.PUMP_HEAT_CONTROL,
        exists_when=((LP.P1033_PUMP_HEAT_CONTROL, "exists"),),
        # Series 1 and 2 firmware only shows the pump settings in a menu; no
        # control code reads them (V1.88.3, V1.90.1, V2.88.3, V2.90.1).
        firmware_series=FIRMWARE_SERIES_3_AND_4,
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,
    ),
    LuxtronikSwitchDescription(
        key=SensorKey.ELECTRICAL_POWER_LIMITATION_SWITCH,
        device_key=DeviceKey.energy_management,
        luxtronik_key=LP.P1158_POWER_LIMIT_SWITCH,
        # V1.88.3, V1.90.x and V2.90.x return the register, but no series 1 or 2
        # code reads it.
        firmware_series=FIRMWARE_SERIES_3_AND_4,
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,
    ),
    LuxtronikSwitchDescription(
        key=SensorKey.THERMAL_POWER_LIMITATION_SWITCH,
        device_key=DeviceKey.energy_management,
        luxtronik_key=LP.P1175_THERMAL_POWER_LIMIT_SWITCH,
        # Only the second inverter generation applies it (#941).
        exists_when=((LC.C0078_MODEL_CODE, f"in {HPGEN2_MODELS}"),),
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,
    ),
    # Inverter silent mode (#882). Every unit with a long enough block
    # returns P1087 (off on brine and fixed-speed units too), so the model
    # decides. OnOffMode decodes the register to "on"/"off".
    LuxtronikSwitchDescription(
        key=SensorKey.SILENT_MODE,
        luxtronik_key=LP.P1087_SILENT_MODE,
        entity_category=EntityCategory.CONFIG,
        on_state="on",
        off_state="off",
        exists_when=((LC.C0078_MODEL_CODE, f"in {SILENT_MODE_MODELS}"),),
    ),
    # endregion Main heatpump
    # region Heating
    LuxtronikSwitchDescription(
        device_key=DeviceKey.heating,
        luxtronik_key=LP.P0003_MODE_HEATING,
        key=SensorKey.HEATING,
        device_class=None,
        on_state=LuxMode.automatic,
        off_state=LuxMode.off,
    ),
    LuxtronikSwitchDescription(
        device_key=DeviceKey.heating,
        luxtronik_key=LP.P0049_PUMP_OPTIMIZATION,
        key=SensorKey.PUMP_OPTIMIZATION,
        entity_category=EntityCategory.CONFIG,
    ),
    LuxtronikSwitchDescription(
        device_key=DeviceKey.heating,
        luxtronik_key=LP.P0699_HEATING_THRESHOLD,
        key=SensorKey.HEATING_THRESHOLD,
        entity_category=EntityCategory.CONFIG,
    ),
    LuxtronikSwitchDescription(
        device_key=DeviceKey.heating,
        luxtronik_key=LP.P0678_VENTING_HUP_ACTIVE,
        key=SensorKey.PUMP_VENT_HUP,
        entity_category=EntityCategory.CONFIG,
    ),
    # No visibility gate: ID_Visi_Enlt_ZUP reads 1 on every known unit, with
    # or without a ZUP fitted, so it cannot tell the two apart (#802).
    LuxtronikSwitchDescription(
        device_key=DeviceKey.heating,
        luxtronik_key=LP.P0679_VENTING_ZUP_ACTIVE,
        key=SensorKey.PUMP_VENT_ZUP,
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,
    ),
    LuxtronikSwitchDescription(
        device_key=DeviceKey.heating,
        luxtronik_key=LP.P0158_VENTING_ACTIVE,
        key=SensorKey.PUMP_VENT_ACTIVE,
        entity_category=EntityCategory.CONFIG,
    ),
    # endregion Heating
    # region Domestic water
    LuxtronikSwitchDescription(
        device_key=DeviceKey.domestic_water,
        luxtronik_key=LP.P0004_MODE_DHW,
        key=SensorKey.DOMESTIC_WATER,
        device_class=None,
        on_state=LuxMode.automatic,
        on_states=[
            LuxMode.automatic,
            LuxMode.second_heatsource,
            LuxMode.party,
            LuxMode.holidays,
        ],
        off_state=LuxMode.off,
    ),
    # endregion Domestic water
    # region Cooling
    LuxtronikSwitchDescription(
        device_key=DeviceKey.cooling,
        luxtronik_key=LP.P0108_MODE_COOLING,
        key=SensorKey.COOLING,
        device_class=None,
        on_state=LuxMode.automatic,
        off_state=LuxMode.off,
    ),
    # endregion Cooling
]

# The SG2 contact of the SmartGrid interface, set by the user on the models
# whose controller does not report it (#500). Not in SWITCHES: no register sits
# behind it, so the generic register-presence filter would always drop it.
# switch.py adds it on EVU2_MANUAL_INPUT_MODELS only, and only while SmartGrid
# is on - which is also why it can be enabled by default.
EVU2_MANUAL_SWITCH = LuxtronikSwitchDescription(
    key=SensorKey.EVU2_MANUAL,
    device_key=DeviceKey.energy_management,
    entity_category=EntityCategory.CONFIG,
    entity_registry_enabled_default=True,
)
