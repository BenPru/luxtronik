"""Constants for the Luxtronik heatpump integration."""

# region Imports
from datetime import date, datetime, timedelta
from decimal import Decimal
from enum import Enum, StrEnum
import logging
from typing import Final

from homeassistant.const import ATTR_CONFIG_ENTRY_ID, ATTR_DEVICE_ID, Platform
import homeassistant.helpers.config_validation as cv
from homeassistant.helpers.typing import StateType

from .schema_compat import vol

# endregion Imports

# region Constants Main
DOMAIN: Final = "luxtronik2"
CONFIG_ENTRY_VERSION: Final = 10
# Oldest Home Assistant core that can set up the integration - the schemas are
# built with probatio, which Home Assistant ships from 2026.9 and types its
# flows and services with from 2026.10. (The sub-devices' `via_device_id`
# already needed 2026.8.) Mirrors `homeassistant` in hacs.json (guarded by a
# test). On an older core, setup and migration refuse existing entries and the
# config/options flows abort before building a form; schema_compat keeps the
# modules importable there so both can say so.
MIN_HA_VERSION: Final[tuple[int, int]] = (2026, 9)

LOGGER: Final[logging.Logger] = logging.getLogger(__package__)

PLATFORMS: list[str] = [
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.NUMBER,
    Platform.SWITCH,
    Platform.UPDATE,
    Platform.WATER_HEATER,
    Platform.CLIMATE,
    Platform.SELECT,
    Platform.DATE,
    Platform.TEXT,
]
CONF_UPDATE_INTERVAL: Final = "update_interval"

DEFAULT_UPDATE_INTERVAL: Final = timedelta(seconds=60)
UPDATE_INTERVAL_OPTIONS: Final = {
    "10 seconds": timedelta(seconds=10),
    "30 seconds": timedelta(seconds=30),
    "1 minute (default)": timedelta(seconds=60),
    "5 minutes": timedelta(minutes=5),
}
# The UPDATE_INTERVAL_OPTIONS key matching DEFAULT_UPDATE_INTERVAL. The options
# flow's CONF_UPDATE_INTERVAL field is a SelectSelector whose default/suggested
# value must be one of these string keys - DEFAULT_UPDATE_INTERVAL itself is a
# timedelta and isn't JSON-serializable when used there.
DEFAULT_UPDATE_INTERVAL_OPTION: Final = next(
    key
    for key, value in UPDATE_INTERVAL_OPTIONS.items()
    if value == DEFAULT_UPDATE_INTERVAL
)

# How long the status sensor keeps reporting domestic_water after a genuine DHW
# state ends, provided the DHW recirculation pump is still running. Covers the
# gap where the controller reports no_request while transitioning from normal
# DHW heating into thermal disinfection (issue #519) - observed at ~2 minutes on
# real hardware. Bounded so a permanently running recirculation pump can never
# latch the status indefinitely.
DHW_TRANSITION_HOLD: Final = timedelta(minutes=5)

# Two reads of the cooling counter closer together than this cannot tell a
# running counter from a stopped one: it counts whole seconds, and a write's
# confirming reads come 0.1 s apart. Such a read keeps the previous verdict.
COOLING_COUNTER_MIN_SPACING: Final = timedelta(seconds=2)


SECOND_TO_HOUR_FACTOR: Final = 1 / 3600

DEFAULT_DHW_MIN_TEMPERATURE: Final = 30.0
# DHW target ceiling when P0973 (BW max) is missing or unset (#900).
DEFAULT_DHW_MAX_TEMPERATURE: Final = 65.0

MAX_CAPTURED_LOG_RECORDS: Final = 1000
# endregion Constants Main

# region Conf
CONF_PARAMETERS: Final = "parameters"
CONF_CALCULATIONS: Final = "calculations"
CONF_VISIBILITIES: Final = "visibilities"

# Instance attribute set by lux_overrides.record_parsed_block_lengths() on each
# parse(): how many values the controller returned for that block.
PARSED_COUNT_ATTR: Final = "luxtronik_parsed_count"

CONF_HA_SENSOR_PREFIX: Final = "ha_sensor_prefix"
CONF_HA_SENSOR_INDOOR_TEMPERATURE: Final = "ha_sensor_indoor_temperature"
CONF_HA_SENSOR_CURRENT_POWER_CONSUMPTION: Final = "ha_sensor_current_power_consumption"
# Opt-in for plain RBE units: the heating climate target becomes a room
# temperature that is turned into the P0001 curve correction (issue #684).
CONF_RBE_CALCULATED_ROOM_TARGET: Final = "rbe_calculated_room_target"
# The entity groups the user switched off in the options dialog (#880), as a
# list of `EntityGroup` values. Absent means none: a group added in a later
# release is on for everyone without a migration.
CONF_DISABLED_ENTITY_GROUPS: Final = "disabled_entity_groups"

CONF_MAX_DATA_LENGTH: Final = "max_data_length"

# Latched into the config entry the first time a schedule register is seen
# holding LUX_SCHEDULE_TIME_24_00 - see
# LuxtronikCoordinator._detect_time_24_00_support(). Absence reads as False,
# so no config entry migration is needed.
CONF_SUPPORTS_TIME_24_00: Final = "supports_time_24_00"

# End-of-day spelling some controllers accept for a schedule end time, stored
# as 86400 seconds. Most controllers cap at "23:59" and reject it - see
# TIMER_SCHEDULES.md and issue #787.
LUX_SCHEDULE_TIME_24_00: Final = "24:00"

# What the firmware puts in a calculation it has no reading for (INT_MAX).
LUX_NO_VALUE: Final = 0x7FFFFFFF

DEFAULT_HOST: Final = ""
DEFAULT_PORT: Final = 8889
DEFAULT_TIMEOUT: Final = 60.0
DEFAULT_MAX_DATA_LENGTH: Final = 10000


SERVICE_WRITE: Final = "write"
SERVICE_RECALCULATE_EVU: Final = "recalculate_evu"
ATTR_PARAMETER: Final = "parameter"
ATTR_VALUE: Final = "value"

SERVICE_WRITE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_PARAMETER): cv.string,
        vol.Required(ATTR_VALUE): vol.Any(cv.Number, cv.string),  # pyright: ignore[reportAttributeAccessIssue]
        vol.Optional(ATTR_DEVICE_ID): cv.string,
        vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
    }
)

# Raw parameter name prefixes/names the write_parameter service accepts.
# Keep in sync with lux_overrides.parameters_to_add_update: every writable
# custom (non-"ID_"-prefixed) invented name used there needs an entry here
# too, or the service will reject writes to it.
WRITABLE_PARAMETER_PREFIXES: Final = (
    "ID_Einst_",
    "ID_Ba_",
    "ID_Soll_",
    "ID_Sollwert_",
    "ID_SU_",
    "ID_RBE_",
    "Unknown_Parameter_",
    "HEATING_TARGET_TEMP_ROOM_THERMOSTAT",
    "ELECTRICAL_POWER_LIMIT_VALUE",
    # 1146/1147, writable and entity-backed, but missing here since they were
    # invented - the number entities set them through the coordinator, so only
    # the write service was refusing them.
    "Extra_DHW_target_temp",
    "Extra_DHW_duration",
    "HEAT_ENERGY_INPUT",
    "DHW_ENERGY_INPUT",
    "COOLING_ENERGY_INPUT",
    "COOLING_HEAT_AMOUNT",
    # 1161 and the 1187-1198 "Offsets" menu: writable before as
    # Unknown_Parameter_*, so the rename keeps them reachable.
    "SHI_ENABLE",
    "OFFSET_",
    "POOL_ENERGY_INPUT",
    "SECOND_HEAT_GENERATOR_AMOUNT_COUNTER",
    "POWER_LIMIT_SWITCH",
    "THERMAL_POWER_LIMIT_SWITCH",
    "THERMAL_POWER_LIMIT_HEATING",
    "THERMAL_POWER_LIMIT_WATER",
    "THERMAL_POWER_LIMIT_COOLING",
    # 1087, the inverter silent-mode switch, named after upstream `main`.
    "SILENT_MODE",
    "SMART_GRID_HEATING_REDUCTION",
    "SMART_GRID_HEATING_INCREASE",
    "SMART_GRID_DHW_INCREASE",
)
# endregion Conf

# region Lux Definitions


class UnitOfVolumeFlowRateExt(StrEnum):
    """Volume flow rate units."""

    LITER_PER_HOUR = "L/h"


class EntityGroup(StrEnum):
    """Groups of entities the options dialog can hide (#880).

    Only features that cut across devices: the timer schedules per circuit
    and the away dates. A whole device is hidden on its device page instead.
    The program selects are in no group: they tell the controller to ignore
    its own timer.
    """

    SCHEDULES_DHW = "schedules_dhw"
    SCHEDULES_HEATING = "schedules_heating"
    SCHEDULES_CIRCULATION = "schedules_circulation"
    SCHEDULES_VENTILATION = "schedules_ventilation"
    SCHEDULES_SILENT_MODE = "schedules_silent_mode"
    AWAY_HEATING = "away_heating"
    AWAY_DHW = "away_dhw"


# The options-dialog sections, each with its groups in display order.
ENTITY_GROUP_SECTIONS: Final[dict[str, tuple[EntityGroup, ...]]] = {
    "timer_schedules": (
        EntityGroup.SCHEDULES_DHW,
        EntityGroup.SCHEDULES_HEATING,
        EntityGroup.SCHEDULES_CIRCULATION,
        EntityGroup.SCHEDULES_VENTILATION,
        EntityGroup.SCHEDULES_SILENT_MODE,
    ),
    "away_dates": (EntityGroup.AWAY_HEATING, EntityGroup.AWAY_DHW),
}


class DeviceKey(StrEnum):
    """Device keys."""

    heatpump = "heatpump"
    heating = "heating"
    domestic_water = "domestic_water"
    cooling = "cooling"
    ventilation = "ventilation"
    energy_management = "energy_management"
    mixing_circuit_1 = "mixing_circuit_1"
    mixing_circuit_2 = "mixing_circuit_2"
    mixing_circuit_3 = "mixing_circuit_3"
    circulation_pump = "circulation_pump"
    solar = "solar"


MIN_TIME_BETWEEN_UPDATES: Final = timedelta(seconds=10)
DOWNLOAD_PORTAL_URL: Final = (
    "https://www.heatpump24.com/software/fetchSoftware.php?softwareID="
)
CHANGELOG_URL: Final = (
    "https://www.heatpump24.com/software/fetchSoftware.php?changeLog="
)
FIRMWARE_UPDATE_MANUAL_EN = (
    "https://www.alpha-innotec.com/en/services/customer-support/software-center"
)
FIRMWARE_UPDATE_MANUAL_DE = (
    "https://www.alpha-innotec.com/de/services/kundendienst/software-center"
)
# endregion Constants Main

# region Conf
LANG_DE: Final = "de"


class ScopCircuit(StrEnum):
    """Which part of the heat pump a SCOP figure covers."""

    heating = "heating"
    domestic_water = "domestic_water"
    total = "total"


class LuxOperationMode(StrEnum):
    """Lux Operation modes heating, hot water etc."""

    heating = "heating"  # 0
    domestic_water = "hot_water"  # 1
    swimming_pool_solar = "swimming_pool_solar"  # 2
    evu = "evu"  # 3
    defrost = "defrost"  # 4
    no_request = "no_request"  # 5
    heating_external_source = "heating_external_source"  # 6
    cooling = "cooling"  # 7


class LuxMode(StrEnum):
    """Luxmodes off etc."""

    off = "Off"
    automatic = "Automatic"
    second_heatsource = "Second heatsource"
    party = "Party"
    holidays = "Holidays"


class LuxPoolPVMode(StrEnum):
    """Luxmodes off etc."""

    automatic = "Automatic"
    pv_off = "PV_Off"
    pool_off = "Pool_Off"
    pool_party = "Pool_Party"
    pool_holidays = "Pool_Holidays"


class LuxSmartGridStatus(StrEnum):
    """SmartGrid status based on EVU and EVU2 inputs."""

    locked = "evu_locked"  # EVU-Sperre
    reduced = "reduced_operation"  # abgesenkte Betriebsweise
    normal = "normal_operation"  # Normalbetrieb
    increased = "increased_operation"  # erhoehte Betriebsweise
    power_limitation = "power_limitation"  # Leistungsbegrenzung aktiv - SG 1.1 only
    start_command = "start_command"  # Anlaufbefehl - SG 1.0 only

    # Which input pair produces which state depends on the SmartGrid mode
    # selected at the controller (P1030), so the numbering above is
    # deliberately not part of these names - see SMART_GRID_STATE_TABLES.


class LuxStatus1Option(StrEnum):
    """LuxStatus1 option defrost etc."""

    # HA-state : Heatpump_state

    heatpump_running = "heatpump_running"
    heatpump_idle = "heatpump_idle"
    heatpump_coming = "heatpump_coming"
    heatpump_shutdown = "heatpump_shutdown"
    errorcode_slot_zero = "errorcode_slot_0"
    defrost = "defrost"
    waiting_on_lin_connection = "waiting_on_lin_connection"
    compressor_heating_up = "compressor_heating_up"
    # Neither is produced any more: the firmware's own table replaced the
    # library's (raw 7 is "compressor heating up"), and compressor_heater came
    # from a workaround for that mislabel. Kept so recorded history stays valid.
    pump_forerun = "pump_forerun"
    compressor_heater = "compressor_heater"


class LuxStatus3Option(StrEnum):
    """LuxStatus3 option heating etc."""

    unknown = "unknown"
    none = "none"
    heating = "heating"
    no_request = "no_request"
    grid_switch_on_delay = "grid_switch_on_delay"
    cycle_lock = "cycle_lock"
    lock_time = "lock_time"
    domestic_water = "domestic_water"
    info_bake_out_program = "info_bake_out_program"
    defrost = "defrost"
    pump_forerun = "pump_forerun"
    thermal_desinfection = "thermal_desinfection"
    cooling = "cooling"
    swimming_pool_solar = "swimming_pool_solar"
    heating_external_energy_source = "heating_external_energy_source"
    domestic_water_external_energy_source = "domestic_water_external_energy_source"
    flow_monitoring = "flow_monitoring"
    second_heat_generator_1_active = "second_heat_generator_1_active"
    # Codes 15 and 18-20, which the library does not know (firmware V3.89.3).
    fault = "fault"
    compressor_heater = "compressor_heater"
    domestic_water_post_heating = "domestic_water_post_heating"
    pressure_compensation = "pressure_compensation"


class LuxMkTypes(Enum):
    """LuxMkTypes etc."""

    off = 0
    discharge = 1
    load = 2
    cooling = 3
    heating_cooling = 4


# `exists_when` formulas on a mixing circuit's type register (P0042 / P0130 /
# P0780), which the installer sets. Codes and names side by side, so the gates
# keep working if the register ever decodes to a LuxMkTypes name (#773).
# A circuit that heats has a heating curve and a heating mode.
MK_HEATING_TYPES: Final = "in 1,2,4,discharge,load,heating_cooling"
# Any configured circuit - cooling-only included - has a flow sensor. Unused,
# it reads 75.0 (open) or 0.0 on every unit in the diagnostics corpus.
MK_CONFIGURED_TYPES: Final = "in 1,2,3,4,discharge,load,cooling,heating_cooling"


class LuxHeatingControlModeTypes(StrEnum):
    """How the heating circuit derives its flow setpoint (P0103)."""

    heating_curve_control = "heating_curve_control"
    fixed_temperature = "fixed_temperature"
    analog_in = "analog_in"


# Raw values P0103 stores for the modes above. lux_overrides turns these into
# the HeatingCircuitControlMode datatype, so the register reads and writes as
# a name rather than a bare digit.
HEATING_CONTROL_MODE_CODES: Final[dict[int, str]] = {
    0: LuxHeatingControlModeTypes.heating_curve_control,
    1: LuxHeatingControlModeTypes.fixed_temperature,
    2: LuxHeatingControlModeTypes.analog_in,
}


class LuxRoomThermostatType(Enum):
    """LuxMkTypes etc."""

    none = 0
    rfv = 1
    rfv_k = 2
    rfv_dk = 3
    rbe = 4
    smart = 5
    rbe_plus = 90


class LuxSwitchoffReason(Enum):
    """Reasons the heat pump logs when it stops running.

    Only the values are used (to build the `switchoff_reason` sensor's
    `options`); the display strings come from the translation files. Keep the
    names in step with `lux_overrides.update_Luxtronik_SwitchoffCodes()` and
    those translations - see that function for where the numbering comes from.
    """

    heatpump_error = 0
    system_error = 1
    operation_mode_second_heat_generator = 2
    evu_lock = 3
    undefined_4 = 4  # left unassigned upstream
    air_defrost = 5
    maximal_usage_temperature = 6
    minimal_usage_temperature = 7
    lower_usage_limit = 8
    no_request = 9
    external_energy_source = 10
    flow_rate = 11  # Durchfluss
    low_pressure_pause = 12
    superheating_pause = 13
    inverter_pause = 14
    desuperheater_pause = 15
    operation_mode_for_switching_over = 16
    other_shutdown = 17
    min_flow_cooling = 18
    PV_max = 19
    hot_gas_pause = 20
    overheating_hot_gas_pause = 21
    no_request_alt = 22  # same meaning as 9; both occur in the wild
    min_heat_source_out_cooling = 23
    LPC = 24  # upstream's guess: possibly "limit power consumption"
    restart = 25
    maximum_return_temperature_increase = 26
    maximum_flow_temperature = 27
    undefined_28 = 28  # ???
    undefined_29 = 29  # ???
    undefined_30 = 30  # ???
    undefined_31 = 31  # ???


LUX_STATE_ICON_MAP: Final[dict[StateType | date | datetime | Decimal, str]] = {
    LuxOperationMode.heating: "mdi:radiator",
    LuxOperationMode.domestic_water: "mdi:waves",
    LuxOperationMode.swimming_pool_solar: "mdi:pool",
    LuxOperationMode.evu: "mdi:power-plug-off",
    LuxOperationMode.defrost: "mdi:car-defrost-rear",
    LuxOperationMode.no_request: "mdi:hvac-off",  # "mdi:heat-pump-outline",  # "mdi:radiator-disabled",
    LuxOperationMode.heating_external_source: "mdi:patio-heater",
    LuxOperationMode.cooling: "mdi:air-conditioner",
}

LUX_STATE_ICON_MAP_COOL: Final[dict[StateType | date | datetime | Decimal, str]] = {
    LuxOperationMode.swimming_pool_solar: "mdi:pool",
    LuxOperationMode.evu: "mdi:power-plug-off",
    LuxOperationMode.defrost: "mdi:car-defrost-rear",
    LuxOperationMode.no_request: "mdi:snowflake-off",
    LuxOperationMode.cooling: "mdi:air-conditioner",
}

LUX_MODELS_ALPHA_INNOTEC = ["LP", "LWC", "LWP", "LWV", "MSW", "SWC", "SWP", "WZS"]
LUX_MODELS_NOVELAN = ["BW", "E-LD", "LA", "LD", "LI", "SI", "ZLW"]
LUX_MODELS_OTHER = ["CB", "CI", "CN", "CS"]
# Air-source inverters by model code (C0078), each raw code next to its
# decoded name, for an `exists_when` "in" gate. Items are separated by
# commas only - names may hold spaces ("LW SEC 2"). Gates the rpm compressor
# sensor (C0238 cannot tell them while idle - an LP8V drops it to 0, #881)
# and the fan sensors; SILENT_MODE_MODELS builds on it (#882). rpm is
# confirmed on the LD9V, LW SEC 2, LP8V, LP11V, LP16V and LW 8 (#913, which
# drops C0238 to 0 while idle too and has a silent mode menu). The LW 12 is the LW 8's sibling in the firmware's type
# table. The other LP models are air inverters in that table (V3.92.3: codes
# 91-96, 101-102); their names match once lux_overrides decodes those codes.
AIR_INVERTER_MODELS: Final = (
    "77,81,82,85,87,88,89,90,LD9V,LW 8,LW 12,LW SEC 2,LP5V,LP8V,LP11V,LP16V,"
    "LP21V,LP24V,LP31V,LPI4V,LPI7V,LPI10V,LP5V_SE,LP8V_SE"
)
# The other air inverters: marked as inverter in the firmware (see
# HZIO_INVERTER_MODELS), but no rpm reading confirmed yet. They get the speed
# sensors once C0238 is read above 0.
OTHER_AIR_INVERTER_MODELS: Final = "55,84,LW SEC,LW V4"
# Models whose compressor control applies the silent mode (P1087). Firmware
# V3.92.3 checks it in a helper shared by the LD9V control and both variants
# of the second inverter generation (air and brine), so on top of the air
# inverters this takes the LW V4 (84) and the SP...V brine inverters (97-100).
# The MSW brine inverters never read it.
SILENT_MODE_MODELS: Final = (
    f"{AIR_INVERTER_MODELS},84,97,98,99,100,LW V4,SP4V,SP6V,SP12V,SP16V"
)
# MSW brine inverters, the only models whose compressor control reads the
# manual DHW frequency (P1045, #941). Firmware V3.89.3: only
# MSW_InverterControl reads it, for isMSW_Inverter = codes 74, 75, 78-80 and
# 86; the LD9V (77) charges DHW at a fixed heating power instead. V3.92.3
# reads it in the same control only, run by the MSW's MAX-IO board.
MSW_INVERTER_MODELS: Final = (
    "74,75,78,79,80,86,MSW2-6S,MSW4-16,MSW3-12,MSW3-12S,MSW2-9S,MSW1-4S"
)
# Controller generations (firmware major digit) from series 3 on. Settings no
# series 1 or 2 code reads (V1.88.3, V1.90.1, V2.88.3, V2.90.1) gate on this;
# V4.81.3 reads them (the pump settings in its HZ-IO pump control). Buderus
# B1.xx parses as series 1.
FIRMWARE_SERIES_3_AND_4: Final = (3, 4)
# Controller generations 2 and 3. Settings neither series 1 (V1.88.3, V1.90.1)
# nor series 4 (V4.81.3) code reads gate on this; V2.90.1 reads them.
FIRMWARE_SERIES_2_AND_3: Final = (2, 3)
# Controller generations 1 to 3. Settings no series 4 code reads (V4.81.3, a
# separate code line) gate on this; series 1-3 code reads or writes them.
FIRMWARE_SERIES_1_TO_3: Final = (1, 2, 3)
# The firmware's second inverter generation ("hpgen2", P200 control): LW 8,
# LW 12, LW V4, the LP…V air inverters (sold as Hybrox: a Hybrox 16 reports
# LP16V, #819) and the SP…V brine inverters. Only this control applies the
# thermal power limitation (P1175-P1179, #941): firmware V3.92.3 reads those
# registers in its compressor speed limits alone, and its board detection
# assigns exactly these codes. LPI4V-LPI10V (94-96) are assigned nowhere;
# they are listed as LP models.
HPGEN2_MODELS: Final = (
    "81,82,84,87,88,89,90,91,92,93,94,95,96,97,98,99,100,101,102,"
    "LW 8,LW 12,LW V4,LP5V,LP8V,LP11V,LP16V,LP21V,LP24V,LP31V,LPI4V,LPI7V,"
    "LPI10V,SP4V,SP6V,SP12V,SP16V,LP5V_SE,LP8V_SE"
)
# The brine models of that generation. They run on the HZIO board like the air
# units, not on the MAX-IO board of the MSW brine inverters (#965).
HPGEN2_BRINE_MODELS: Final = "97,98,99,100,SP4V,SP6V,SP12V,SP16V"
# The inverters whose heating pump the MAX-IO board does not run: every model
# the firmware marks as inverter (V3.89.3, V3.92.3: `setIsInverter`) except
# the MSW. Their pump control replaces the pump maximum (P1032) by 100 %.
HZIO_INVERTER_MODELS: Final = f"55,77,85,LW SEC,LD9V,LW SEC 2,{HPGEN2_MODELS}"
# Brine and water source models whose refrigerant cycle never reverses: every
# such model in the firmware's type table (V3.92.3) except the SP...V. They
# don't defrost, and firmware V3.89.3 switches the reversing valve for active
# cooling only on units it marks reversible, which these never are. The SP...V
# were not traced, so they are left out. P0975 cannot stand in for this
# list: the SWC and WZS read "air" there, and a Buderus LWC407 reads "brine".
NON_REVERSING_BRINE_MODELS: Final = (
    "1,2,3,4,9,11,14,23,24,26,30,43,44,45,54,57,58,59,60,61,62,63,64,65,66,67,68,"
    "69,70,71,72,73,74,75,78,79,80,86,SW1,SW2,WW1,WW2,KSW,SWC,WZS,WWC1,WWC2,WZW,"
    "WZWD,SW 37_45,SW 58_69,SW 29_56,SW 291,MSW 4,MSW 6,MSW 8,MSW 10,MSW 12,MSW 14,"
    "MSW 17,MSW 19,MSW 23,MSW 26,MSW 30,MSW 4S,MSW 6S,MSW 8S,MSW 10S,MSW 12S,"
    "MSW 16S,MSW2-6S,MSW4-16,MSW3-12,MSW3-12S,MSW2-9S,MSW1-4S"
)
# endregion Lux Definitions


class LuxDaySelectorParameter(StrEnum):
    """Luxtronik parameters for day selector (TDI activation per weekday)."""

    MONDAY = "parameters.ID_Einst_BwTDI_akt_MO"
    TUESDAY = "parameters.ID_Einst_BwTDI_akt_DI"
    WEDNESDAY = "parameters.ID_Einst_BwTDI_akt_MI"
    THURSDAY = "parameters.ID_Einst_BwTDI_akt_DO"
    FRIDAY = "parameters.ID_Einst_BwTDI_akt_FR"
    SATURDAY = "parameters.ID_Einst_BwTDI_akt_SA"
    SUNDAY = "parameters.ID_Einst_BwTDI_akt_SO"
    CONTINUOUS = "parameters.ID_Einst_BwTDI_akt_AL"


DAY_NAME_TO_PARAM: Final[dict[str, LuxDaySelectorParameter]] = {
    "monday": LuxDaySelectorParameter.MONDAY,
    "tuesday": LuxDaySelectorParameter.TUESDAY,
    "wednesday": LuxDaySelectorParameter.WEDNESDAY,
    "thursday": LuxDaySelectorParameter.THURSDAY,
    "friday": LuxDaySelectorParameter.FRIDAY,
    "saturday": LuxDaySelectorParameter.SATURDAY,
    "sunday": LuxDaySelectorParameter.SUNDAY,
    "continuous": LuxDaySelectorParameter.CONTINUOUS,
}

# The SmartGrid variant selected at Service > Einstellungen > System
# Einstellung > Smart Grid (P1030), mapping the raw value the controller
# stores onto the menu entry it shows: 0 Nein, 1 "+/-", 2 "SG 1.0", 3 "SG 1.1"
# (Luxtronik 2.0 part 2 manual, revision k, 83055300kDE p29). Each on-mode has
# its own state table, so this is a mode and never a flag. lux_overrides turns
# these into the SmartGridMode datatype, which is what makes the register
# readable and writable as a name rather than a bare int.
SMART_GRID_MODE_CODES: Final[dict[int, str]] = {
    0: "off",
    1: "plus_minus",
    2: "sg_1_0",
    3: "sg_1_1",
}

# Models whose SG2 contact no register reports, so the SmartGrid status reads
# EVU2 from a switch the user sets instead (#500). On these units calc 185
# ID_WEB_HZIO_EVU2 stays 0 whatever the contact does - confirmed by two owners,
# one with SG2 wired permanently closed and one switching it through a relay -
# and the RFV terminal Luxtronik 2.0 uses for SG2 reads 0.0 as well.
#
# Deliberately a list of confirmed models rather than a data test: C0185 reads 0
# in every dump collected so far, SG-enabled or not, so no value in the data
# separates "contact open" from "contact not reported". Add a model here only on
# an owner's confirmation that closing SG2 leaves calc 185 at 0.
EVU2_MANUAL_INPUT_MODELS: Final[tuple[str, ...]] = ("MSW2-9S",)

DAY_SELECTOR_OPTIONS: Final[list[str]] = [
    "none",
    *DAY_NAME_TO_PARAM.keys(),
]

# region Lux parameters


class LuxParameter(StrEnum):
    """Luxtronik parameter ids."""

    UNSET = "UNSET"
    P0001_HEATING_TARGET_CORRECTION = "parameters.ID_Einst_WK_akt"
    P0002_DHW_TARGET_TEMPERATURE = "parameters.ID_Einst_BWS_akt"
    P0003_MODE_HEATING = "parameters.ID_Ba_Hz_akt"
    P0004_MODE_DHW = "parameters.ID_Ba_Bw_akt"
    P0222_TIMER_PROGRAM_HEATING = "parameters.ID_Einst_SuHkr_akt"
    P0405_TIMER_PROGRAM_DHW = "parameters.ID_Einst_SUBW_akt2"
    P0506_TIMER_PROGRAM_CIRCULATION = "parameters.ID_Einst_SuZIP_akt"
    # luxtronik*_heating_curve*
    P0011_HEATING_CURVE_END_TEMPERATURE = "parameters.ID_Einst_HzHwHKE_akt"
    P0012_HEATING_CURVE_PARALLEL_SHIFT_TEMPERATURE = "parameters.ID_Einst_HzHKRANH_akt"
    P0013_HEATING_CURVE_NIGHT_TEMPERATURE = "parameters.ID_Einst_HzHKRABS_akt"
    # luxtronik*_heating_curve_circuit1*
    P0014_HEATING_CURVE_CIRCUIT1_END_TEMPERATURE = (
        "parameters.ID_Einst_HzMK1E_akt"  # 260
    )
    P0015_HEATING_CURVE_CIRCUIT1_PARALLEL_SHIFT_TEMPERATURE = (
        "parameters.ID_Einst_HzMK1ANH_akt"  # 290
    )
    P0016_HEATING_CURVE_CIRCUIT1_NIGHT_TEMPERATURE = (
        "parameters.ID_Einst_HzMK1ABS_akt"  # 0
    )
    # luxtronik*_heating_curve_circuit2*
    P0141_HEATING_CURVE_CIRCUIT2_END_TEMPERATURE = (
        "parameters.ID_Einst_HzMK2E_akt"  # 260
    )
    P0142_HEATING_CURVE_CIRCUIT2_PARALLEL_SHIFT_TEMPERATURE = (
        "parameters.ID_Einst_HzMK2ANH_akt"  # 290
    )
    P0143_HEATING_CURVE_CIRCUIT2_NIGHT_TEMPERATURE = (
        "parameters.ID_Einst_HzMK2ABS_akt"  # 0
    )
    # luxtronik*_heating_curve_circuit3*
    P0774_HEATING_CURVE_CIRCUIT3_END_TEMPERATURE = (
        "parameters.ID_Einst_HzMK3E_akt"  # 270
    )
    P0775_HEATING_CURVE_CIRCUIT3_PARALLEL_SHIFT_TEMPERATURE = (
        "parameters.ID_Einst_HzMK3ANH_akt"  # 290
    )
    P0776_HEATING_CURVE_CIRCUIT3_NIGHT_TEMPERATURE = (
        "parameters.ID_Einst_HzMK3ABS_akt"  # 0
    )
    P0017_HEATING_FLOW_OUT_TEMPERATURE_TARGET = "parameters.ID_Einst_HzFtRl_akt"  # Heizung feste Temperature Rücklauf Soll --> Einstellung 103
    P0033_ROOM_THERMOSTAT_TYPE = "parameters.ID_Einst_RFVEinb_akt"  # 0 = none, 1=RFV, 2=RFV-K, 3=RFV-DK, 4=RBE, 5=Smart
    # P0036_SECOND_HEAT_GENERATOR: Final = "parameters.ID_Einst_ZWE1Art_akt"  #  = 1 --> Heating and domestic water - Is second heat generator activated 1=electrical heater
    P0042_MIXING_CIRCUIT1_TYPE = "parameters.ID_Einst_MK1Typ_akt"
    P0047_DHW_THERMAL_DESINFECTION_TARGET = "parameters.ID_Einst_LGST_akt"
    P0049_PUMP_OPTIMIZATION = "parameters.ID_Einst_Popt_akt"
    P0074_DHW_HYSTERESIS = "parameters.ID_Einst_BWS_Hyst_akt"
    P0085_DHW_CHARGING_PUMP = "parameters.ID_Einst_BWZIP_akt"  # has_domestic_water_circulation_pump int() != 1
    P0088_HEATING_HYSTERESIS = "parameters.ID_Einst_HRHyst_akt"
    P0089_HEATING_MAX_FLOW_OUT_INCREASE_TEMPERATURE = "parameters.ID_Einst_TRErhmax_akt"
    P0090_RELEASE_SECOND_HEAT_GENERATOR = "parameters.ID_Einst_ZWEFreig_akt"
    P0093_HEAT_SOURCE_INPUT_TEMPERATURE_MIN = "parameters.ID_Einst_TWQmin_akt"
    P0103_HEATING_CONTROL_CIRCUIT_MODE = "parameters.ID_Einst_RTyp_akt"
    P0105_DHW_TARGET_TEMPERATURE = "parameters.ID_Soll_BWS_akt"
    # MODE_COOLING: Automatic or Off
    P0108_MODE_COOLING = "parameters.ID_Einst_BA_Kuehl_akt"
    P0110_COOLING_OUTDOOR_TEMP_THRESHOLD = "parameters.ID_Einst_KuehlFreig_akt"
    P0111_HEATING_NIGHT_LOWERING_TO_TEMPERATURE = "parameters.ID_Einst_TAbsMin_akt"
    P0119_MODE_PV = "parameters.ID_Ba_Sw_akt"
    P0122_SOLAR_PUMP_ON_DIFFERENCE_TEMPERATURE = "parameters.ID_Einst_TDC_Ein_akt"
    P0123_SOLAR_PUMP_OFF_DIFFERENCE_TEMPERATURE = "parameters.ID_Einst_TDC_Aus_akt"
    P0130_MIXING_CIRCUIT2_TYPE = "parameters.ID_Einst_MK2Typ_akt"
    P0132_COOLING_TARGET_TEMPERATURE_MK1 = "parameters.ID_Sollwert_KuCft1_akt"
    P0133_COOLING_TARGET_TEMPERATURE_MK2 = "parameters.ID_Sollwert_KuCft2_akt"
    P0149_FLOW_IN_TEMPERATURE_MAX_ALLOWED = "parameters.ID_Einst_TVLmax_akt"
    P0155_VENTING_TIME_HOURS = "parameters.ID_Einst_Entl_time_akt"
    P0158_VENTING_ACTIVE = "parameters.ID_Einst_Entl_akt"
    P0124_SOLAR_PUMP_OFF_MAX_DIFFERENCE_TEMPERATURE_BOILER = (
        "parameters.ID_Einst_TDC_Max_akt"
    )
    P0678_VENTING_HUP_ACTIVE = "parameters.ID_Einst_Entl_Typ_0"
    P0679_VENTING_ZUP_ACTIVE = "parameters.ID_Einst_Entl_Typ_1"
    P0695_MODE_HZ_MK1 = "parameters.ID_Ba_Hz_MK1_akt"
    P0696_MODE_HZ_MK2 = "parameters.ID_Ba_Hz_MK2_akt"
    # Circulation pump "Taktzeiten": minutes on / off within a release window.
    P0697_CIRCULATION_ON_TIME = "parameters.ID_Einst_Zirk_Ein_akt"
    P0698_CIRCULATION_OFF_TIME = "parameters.ID_Einst_Zirk_Aus_akt"
    P0779_MODE_HZ_MK3 = "parameters.ID_Ba_Hz_MK3_akt"
    P0699_HEATING_THRESHOLD = "parameters.ID_Einst_Heizgrenze"
    P0700_HEATING_THRESHOLD_TEMPERATURE = "parameters.ID_Einst_Heizgrenze_Temp"
    P0716_0720_SWITCHOFF_REASON = "parameters.ID_Switchoff_file_{ID}_0"  # e.g. ID_Switchoff_file_0_0 - ID_Switchoff_file_4_0
    P0721_0725_SWITCHOFF_TIMESTAMP = "parameters.ID_Switchoff_file_{ID}_1"  # e.g. ID_Switchoff_file_0_1 - ID_Switchoff_file_4_1
    P0780_MIXING_CIRCUIT3_TYPE = "parameters.ID_Einst_MK3Typ_akt"
    P0850_COOLING_START_DELAY_HOURS = "parameters.ID_Einst_Kuhl_Zeit_Ein_akt"
    P0851_COOLING_STOP_DELAY_HOURS = "parameters.ID_Einst_Kuhl_Zeit_Aus_akt"
    P0860_REMOTE_MAINTENANCE = "parameters.ID_Einst_Fernwartung_akt"
    P0864_PUMP_OPTIMIZATION_TIME = "parameters.ID_Einst_Popt_Nachlauf_akt"
    P0867_EFFICIENCY_PUMP_NOMINAL = "parameters.ID_Einst_Effizienzpumpe_Nominal_akt"
    P0868_EFFICIENCY_PUMP_MINIMAL = "parameters.ID_Einst_Effizienzpumpe_Minimal_akt"
    P0869_EFFICIENCY_PUMP = "parameters.ID_Einst_Effizienzpumpe_akt"
    # P0870_AMOUNT_COUNTER_ACTIVE: Final = "parameters.ID_Einst_Waermemenge_akt"
    P0874_SERIAL_NUMBER = "parameters.ID_WP_SerienNummer_DATUM"
    P0875_SERIAL_NUMBER_MODEL = "parameters.ID_WP_SerienNummer_HEX"

    # "852  ID_Waermemenge_Seit                                         ": "2566896",
    # "853  ID_Waermemenge_WQ                                           ": "0",
    # "854  ID_Waermemenge_Hz                                           ": "3317260",
    # "855  ID_Waermemenge_WQ_ges                                       ": "0",
    #  "878  ID_Waermemenge_BW                                           ": "448200",
    #  "879  ID_Waermemenge_SW                                           ": "0",
    #  "880  ID_Waermemenge_Datum                                        ": "1483648906", <-- Unix timestamp!  5.1.2017

    P0881_MODE_SOLAR = "parameters.ID_Einst_Solar_akt"
    P0882_SOLAR_OPERATION_HOURS = "parameters.ID_BSTD_Solar"
    P0883_SOLAR_PUMP_MAX_TEMPERATURE_COLLECTOR = "parameters.ID_Einst_TDC_Koll_Max_akt"
    # Codes are 0=Automatic, 1=Party, 2=Holidays, 3=Off - note this differs
    # from the heating/DHW mode numbering, which also has second_heatsource.
    # Irrelevant to the select, which works on the library's decoded strings.
    P0894_VENTILATION_MODE = "parameters.ID_Einst_BA_Lueftung_akt"
    P0895_TIMER_PROGRAM_VENTILATION = "parameters.ID_Einst_SuLuf_akt"
    # The four DIN 1946-6 ventilation stages. Both the pinned library and
    # upstream's rewrite type these as Unknown/UINT32 and non-writeable, so
    # the value is the raw register with no conversion and the unit is
    # unconfirmed - see the sensor descriptions for why they are exposed
    # read-only and unitless for now (#729).
    P0960_VENTILATION_STAGE_HUMIDITY_PROTECTION = (
        "parameters.ID_Einst_Luf_Feuchteschutz_akt"
    )
    P0961_VENTILATION_STAGE_REDUCED = "parameters.ID_Einst_Luf_Reduziert_akt"
    P0962_VENTILATION_STAGE_NOMINAL = "parameters.ID_Einst_Luf_Nennlueftung_akt"
    P0963_VENTILATION_STAGE_INTENSIVE = "parameters.ID_Einst_Luf_Intensivlueftung_akt"
    P0966_COOLING_TARGET_TEMPERATURE_MK3 = "parameters.ID_Sollwert_KuCft3_akt"
    P0973_MAX_DHW_TEMPERATURE = "parameters.ID_Einst_BW_max"
    # Heat-source medium: 2 on every air inverter in the corpus, 0 on every
    # brine one. Not a general air/brine flag - fixed-speed brine units on
    # series 1 (SWC, WZS) read 2 as well (#863). Its gates compare raw codes:
    # give it a selection datatype and they must become `in` code,name lists.
    P0975_HEAT_SOURCE_MEDIUM = "parameters.ID_Einst_Medium_Waermequelle"
    P0979_HEATING_MIN_FLOW_OUT_TEMPERATURE = (
        "parameters.ID_Einst_Minimale_Ruecklaufsolltemperatur"
    )
    P0993_COOLING_MIN_FLOW_OUT_TEMPERATURE = "parameters.ID_Einst_min_VL_Kuehl"
    P0980_HEATING_ROOM_TEMPERATURE_IMPACT_FACTOR = (
        "parameters.ID_RBE_Einflussfaktor_RT_akt"
    )
    P0992_RELEASE_TIME_SECOND_HEAT_GENERATOR = "parameters.ID_Einst_Freigabe_Zeit_ZWE"
    P1032_HEATING_MAXIMUM_CIRCULATION_PUMP_SPEED = (
        "parameters.ID_Einst_P155_PumpHeat_Max"
    )
    P1030_SMART_GRID_SWITCH = "parameters.ID_Einst_SmartGrid"
    P1033_PUMP_HEAT_CONTROL = "parameters.ID_Einst_P155_PumpHeatCtrl"
    P1045_DHW_FREQUENCY_CONTROL = "parameters.ID_Einst_P155_DHW_Freq"
    # P1010 flags a twin (master/slave) installation, not a second
    # compressor: a single unit with two compressors reads 0 (#957).
    # 1015-1018 are the twin's copy of the 854/878/879/852 counters. Every
    # single unit returns the block too, reading 0, hence the gate on P1010.
    # #815
    P1010_IS_TWIN = "parameters.ID_Einst_isTwin"
    P1015_HEAT_AMOUNT_HEATING_2 = "parameters.ID_Waermemenge_Hz_2"
    P1016_DHW_HEAT_AMOUNT_2 = "parameters.ID_Waermemenge_BW_2"
    P1017_POOL_HEAT_AMOUNT_2 = "parameters.ID_Waermemenge_SW_2"
    P1018_HEAT_AMOUNT_COUNTER_2 = "parameters.ID_Waermemenge_Seit_2"
    P1059_ADDITIONAL_HEAT_GENERATOR_AMOUNT_COUNTER = "parameters.ID_Waermemenge_ZWE"
    # "1060 ID_Waermemenge_Reset                                        ": "535051",
    # "1061 ID_Waermemenge_Reset_2                                      ": "0",
    # Inverter silent mode (#882), named by lux_overrides after upstream `main`.
    # Returned by every unit with a long enough block, so gate on the model.
    P1087_SILENT_MODE = "parameters.SILENT_MODE"
    P1092_TIMER_PROGRAM_SILENT_MODE = "parameters.ID_Einst_SuSilence"
    # Named by lux_overrides (upstream: Unknown_Parameter_1119). Unix epoch,
    # 0 = never; populated on V3-series air units only.
    P1119_LAST_DEFROST_TIMESTAMP = "parameters.LAST_DEFROST_TIMESTAMP"
    # Smart Grid offsets, only reachable on the controller while P1030 is on
    # (HMD2 manual 83055600 rev d, p.43). Kelvin deltas in tenths - see
    # lux_overrides.parameters_to_add_update for the evidence. #765
    P1120_SMART_GRID_HEATING_REDUCTION = "parameters.SMART_GRID_HEATING_REDUCTION"
    P1121_SMART_GRID_HEATING_INCREASE = "parameters.SMART_GRID_HEATING_INCREASE"
    P1122_SMART_GRID_DHW_INCREASE = "parameters.SMART_GRID_DHW_INCREASE"
    P1135_COOLING_HEAT_AMOUNT = "parameters.COOLING_HEAT_AMOUNT"
    P1136_HEAT_ENERGY_INPUT = "parameters.HEAT_ENERGY_INPUT"
    P1137_DHW_ENERGY_INPUT = "parameters.DHW_ENERGY_INPUT"
    P1138_POOL_ENERGY_INPUT = "parameters.POOL_ENERGY_INPUT"
    P1139_COOLING_ENERGY_INPUT = "parameters.COOLING_ENERGY_INPUT"
    P1140_SECOND_HEAT_GENERATOR_AMOUNT_COUNTER = (
        "parameters.SECOND_HEAT_GENERATOR_AMOUNT_COUNTER"
    )
    P1146_EXTRA_DHW_TARGET_TEMPERATURE = "parameters.Extra_DHW_target_temp"
    P1147_EXTRA_DHW_DURATION = "parameters.Extra_DHW_duration"
    P1148_HEATING_TARGET_TEMP_ROOM_THERMOSTAT = (
        "parameters.HEATING_TARGET_TEMP_ROOM_THERMOSTAT"
    )
    P1158_POWER_LIMIT_SWITCH = "parameters.POWER_LIMIT_SWITCH"
    P1159_POWER_LIMIT_VALUE = "parameters.ELECTRICAL_POWER_LIMIT_VALUE"
    P1175_THERMAL_POWER_LIMIT_SWITCH = "parameters.THERMAL_POWER_LIMIT_SWITCH"
    P1176_THERMAL_POWER_LIMIT_HEATING = "parameters.THERMAL_POWER_LIMIT_HEATING"
    P1177_THERMAL_POWER_LIMIT_WATER = "parameters.THERMAL_POWER_LIMIT_WATER"
    # ? P1178_UNKNOWN: Final = "parameters.Unknown_Parameter_1178" -->
    P1179_THERMAL_POWER_LIMIT_COOLING = "parameters.THERMAL_POWER_LIMIT_COOLING"

    P0731_AWAY_HEATING_STARTDATE = "parameters.ID_SU_FstdHz"
    P0006_AWAY_HEATING_ENDDATE = "parameters.ID_SU_FrkdHz"
    P0732_AWAY_DHW_STARTDATE = "parameters.ID_SU_FstdBw"
    P0007_AWAY_DHW_ENDDATE = "parameters.ID_SU_FrkdBw"


# endregion Lux parameters

LUX_PARAMETER_MK_SENSORS: Final = [
    LuxParameter.P0042_MIXING_CIRCUIT1_TYPE,
    LuxParameter.P0130_MIXING_CIRCUIT2_TYPE,
    LuxParameter.P0780_MIXING_CIRCUIT3_TYPE,
]

# The register that says whether each mixing circuit is configured.
MIXING_CIRCUIT_TYPE_PARAMETERS: Final[dict[DeviceKey, LuxParameter]] = {
    DeviceKey.mixing_circuit_1: LuxParameter.P0042_MIXING_CIRCUIT1_TYPE,
    DeviceKey.mixing_circuit_2: LuxParameter.P0130_MIXING_CIRCUIT2_TYPE,
    DeviceKey.mixing_circuit_3: LuxParameter.P0780_MIXING_CIRCUIT3_TYPE,
}


# region Lux calculations
class LuxCalculation(StrEnum):
    """Luxtronik calculation ids."""

    UNSET = "UNSET"
    C0010_FLOW_IN_TEMPERATURE = "calculations.ID_WEB_Temperatur_TVL"
    C0011_FLOW_OUT_TEMPERATURE = "calculations.ID_WEB_Temperatur_TRL"
    C0012_FLOW_OUT_TEMPERATURE_TARGET = "calculations.ID_WEB_Sollwert_TRL_HZ"
    C0013_FLOW_OUT_TEMPERATURE_EXTERNAL = "calculations.ID_WEB_Temperatur_TRL_ext"
    C0014_HOT_GAS_TEMPERATURE = "calculations.ID_WEB_Temperatur_THG"
    C0015_OUTDOOR_TEMPERATURE = "calculations.ID_WEB_Temperatur_TA"
    C0016_OUTDOOR_TEMPERATURE_AVERAGE = "calculations.ID_WEB_Mitteltemperatur"
    C0017_DHW_TEMPERATURE = "calculations.ID_WEB_Temperatur_TBW"
    C0018_DHW_TARGET_TEMPERATURE_CONTROLLER = "calculations.ID_WEB_Einst_BWS_akt"
    C0019_HEAT_SOURCE_INPUT_TEMPERATURE = "calculations.ID_WEB_Temperatur_TWE"
    C0020_HEAT_SOURCE_OUTPUT_TEMPERATURE = "calculations.ID_WEB_Temperatur_TWA"
    C0021_FLOW_IN_CIRCUIT1_TEMPERATURE = "calculations.ID_WEB_Temperatur_TFB1"
    C0022_FLOW_IN_CIRCUIT1_TARGET_TEMPERATURE = "calculations.ID_WEB_Sollwert_TVL_MK1"
    # Room station (Raumfernversteller) adjuster, +/-5 K. Doubles as the
    # SmartGrid SG2 input on Luxtronik 2.0 controllers, where the reading
    # flips between the two rails with the contact, see #669.
    C0023_ROOM_STATION_RFV = "calculations.ID_WEB_Temperatur_RFV"
    C0024_FLOW_IN_CIRCUIT2_TEMPERATURE = "calculations.ID_WEB_Temperatur_TFB2"
    C0025_FLOW_IN_CIRCUIT2_TARGET_TEMPERATURE = "calculations.ID_WEB_Sollwert_TVL_MK2"
    C0026_SOLAR_COLLECTOR_TEMPERATURE = "calculations.ID_WEB_Temperatur_TSK"
    C0027_SOLAR_BUFFER_TEMPERATURE = "calculations.ID_WEB_Temperatur_TSS"
    C0028_EXTERNAL_ENERGY_SOURCE_TEMPERATURE = "calculations.ID_WEB_Temperatur_TEE"
    C0029_DEFROST_END_FLOW_OKAY = "calculations.ID_WEB_ASDin"
    # The raw EVU contact. With Smart Grid off, True means released (manual:
    # "Off = Off-time"; units heat with it True). With Smart Grid on it is the
    # SG1 contact, where True meant locked on the #669 unit, see
    # read_smart_grid_inputs. The binary sensor's labels follow that.
    C0031_EVU_UNLOCKED = "calculations.ID_WEB_EVUin"
    # C0032_HIGH_PRESSURE_OKAY: Final = "calculations.ID_WEB_HDin"  # True/False -> Hochdruck OK
    C0033_MOTOR_PROTECTION = "calculations.ID_WEB_MOTin"
    C0037_DEFROST_VALVE = "calculations.ID_WEB_AVout"
    C0038_DHW_RECIRCULATION_PUMP = "calculations.ID_WEB_BUPout"
    C0039_CIRCULATION_PUMP_HEATING = "calculations.ID_WEB_HUPout"
    # C0040_MIXER1_OPENED: Final = "calculations.ID_WEB_MA1out"  # True/False -> Mischer 1 auf
    # C0041_MIXER1_CLOSED: Final = "calculations.ID_WEB_MZ1out"  # True/False -> Mischer 1 zu
    C0043_PUMP_FLOW = "calculations.ID_WEB_VBOout"
    C0044_COMPRESSOR = "calculations.ID_WEB_VD1out"
    C0045_COMPRESSOR2 = "calculations.ID_WEB_VD2out"
    C0046_DHW_CIRCULATION_PUMP = "calculations.ID_WEB_ZIPout"
    C0047_ADDITIONAL_CIRCULATION_PUMP = "calculations.ID_WEB_ZUPout"
    C0048_ADDITIONAL_HEAT_GENERATOR = "calculations.ID_WEB_ZW1out"
    C0049_DISTURBANCE_OUTPUT = "calculations.ID_WEB_ZW2SSTout"
    # C0051: Final = "calculations.ID_WEB_FP2out"  # True/False -> FBH Umwälzpumpe 2
    C0052_SOLAR_PUMP = "calculations.ID_WEB_SLPout"
    # C0054_MIXER2_CLOSED: Final = "calculations.ID_WEB_MZ2out"  # True/False -> Mischer 2 zu
    # C0055_MIXER2_OPENED: Final = "calculations.ID_WEB_MA2out"  # True/False -> Mischer 2 auf
    C0056_COMPRESSOR1_OPERATION_HOURS = "calculations.ID_WEB_Zaehler_BetrZeitVD1"
    C0057_COMPRESSOR1_IMPULSES = "calculations.ID_WEB_Zaehler_BetrZeitImpVD1"
    C0058_COMPRESSOR2_OPERATION_HOURS = "calculations.ID_WEB_Zaehler_BetrZeitVD2"
    C0059_COMPRESSOR2_IMPULSES = "calculations.ID_WEB_Zaehler_BetrZeitImpVD2"
    C0060_ADDITIONAL_HEAT_GENERATOR_OPERATION_HOURS = (
        "calculations.ID_WEB_Zaehler_BetrZeitZWE1"
    )
    C0061_ADDITIONAL_HEAT_GENERATOR2_OPERATION_HOURS = (
        "calculations.ID_WEB_Zaehler_BetrZeitZWE2"
    )
    C0063_OPERATION_HOURS = "calculations.ID_WEB_Zaehler_BetrZeitWP"
    C0064_OPERATION_HOURS_HEATING = "calculations.ID_WEB_Zaehler_BetrZeitHz"
    C0065_OPERATION_HOURS_DHW = "calculations.ID_WEB_Zaehler_BetrZeitBW"
    C0066_OPERATION_HOURS_COOLING = "calculations.ID_WEB_Zaehler_BetrZeitKue"
    C0067_TIMER_HEATPUMP_ON = "calculations.ID_WEB_Time_WPein_akt"
    C0068_TIMER_ADD_HEAT_GENERATOR_ON = "calculations.ID_WEB_Time_ZWE1_akt"
    C0069_TIMER_SEC_HEAT_GENERATOR_ON = "calculations.ID_WEB_Time_ZWE2_akt"
    C0070_TIMER_NET_INPUT_DELAY = "calculations.ID_WEB_Timer_EinschVerz"
    C0071_TIMER_SCB_OFF = "calculations.ID_WEB_Time_SSPAUS_akt"
    C0072_TIMER_SCB_ON = "calculations.ID_WEB_Time_SSPEIN_akt"
    C0073_TIMER_COMPRESSOR_OFF = "calculations.ID_WEB_Time_VDStd_akt"
    C0074_TIMER_HC_ADD = "calculations.ID_WEB_Time_HRM_akt"
    C0075_TIMER_HC_LESS = "calculations.ID_WEB_Time_HRW_akt"
    C0076_TIMER_TDI = "calculations.ID_WEB_Time_LGS_akt"
    C0077_TIMER_BLOCK_DHW = "calculations.ID_WEB_Time_SBW_akt"
    C0078_MODEL_CODE = "calculations.ID_WEB_Code_WP_akt"
    C0080_STATUS = "calculations.ID_WEB_WP_BZ_akt"
    C0081_FIRMWARE_VERSION = "calculations.ID_WEB_SoftStand"
    C0095_ERROR_TIME = "calculations.ID_WEB_ERROR_Time0"
    C0100_ERROR_REASON = "calculations.ID_WEB_ERROR_Nr0"
    # TODO: !
    # C0105_ERROR_COUNTER: Final = "calculations.ID_WEB_AnzahlFehlerInSpeicher"
    C0117_STATUS_LINE_1 = "calculations.ID_WEB_HauptMenuStatus_Zeile1"
    C0118_STATUS_LINE_2 = "calculations.ID_WEB_HauptMenuStatus_Zeile2"
    C0119_STATUS_LINE_3 = "calculations.ID_WEB_HauptMenuStatus_Zeile3"
    C0120_STATUS_TIME = "calculations.ID_WEB_HauptMenuStatus_Zeit"
    C0136_FLOW_IN_CIRCUIT3_TARGET_TEMPERATURE = "calculations.ID_WEB_Sollwert_TVL_MK3"
    C0137_FLOW_IN_CIRCUIT3_TEMPERATURE = "calculations.ID_WEB_Temperatur_TFB3"
    C0141_TIMER_DEFROST = "calculations.ID_WEB_Time_AbtIn"
    C0146_APPROVAL_COOLING = "calculations.ID_WEB_FreigabKuehl"
    C0151_HEAT_AMOUNT_HEATING = "calculations.ID_WEB_WMZ_Heizung"
    C0152_DHW_HEAT_AMOUNT = "calculations.ID_WEB_WMZ_Brauchwasser"
    C0153_POOL_HEAT_AMOUNT = "calculations.ID_WEB_WMZ_Schwimmbad"
    C0154_HEAT_AMOUNT_COUNTER = "calculations.ID_WEB_WMZ_Seit"  # 25668.9
    C0155_HEAT_AMOUNT_FLOW_RATE = "calculations.ID_WEB_WMZ_Durchfluss"
    C0156_ANALOG_OUT1 = "calculations.ID_WEB_AnalogOut1"
    C0157_ANALOG_OUT2 = "calculations.ID_WEB_AnalogOut2"
    C0158_TIMER_HOT_GAS = "calculations.ID_WEB_Time_Heissgas"
    C0173_HEATING_FLOW_RATE = "calculations.ID_WEB_Durchfluss_WQ"
    # The heating flow, despite upstream's name: the firmware fills C0155,
    # C0173 and C0254 from one variable (#954). The source flow is C0272.
    C0159_VENTILATION_SUPPLY_AIR_TEMPERATURE = (
        "calculations.ID_WEB_Temp_Lueftung_Zuluft"
    )
    C0160_VENTILATION_EXHAUST_AIR_TEMPERATURE = (
        "calculations.ID_WEB_Temp_Lueftung_Abluft"
    )
    # Analog 0-10 V fan-speed outputs, not on/off signals.
    C0164_VENTILATION_SUPPLY_FAN = "calculations.ID_WEB_Out_VZU"
    C0165_VENTILATION_EXHAUST_FAN = "calculations.ID_WEB_Out_VAB"
    C0175_SUCTION_EVAPORATOR_TEMPERATURE = "calculations.ID_WEB_LIN_ANSAUG_VERDAMPFER"
    C0176_SUCTION_COMPRESSOR_TEMPERATURE = "calculations.ID_WEB_LIN_ANSAUG_VERDICHTER"
    C0177_COMPRESSOR_HEATING_TEMPERATURE = "calculations.ID_WEB_LIN_VDH"
    C0178_OVERHEATING_TEMPERATURE = "calculations.ID_WEB_LIN_UH"
    C0179_OVERHEATING_TARGET_TEMPERATURE = "calculations.ID_WEB_LIN_UH_Soll"
    C0180_HIGH_PRESSURE = "calculations.ID_WEB_LIN_HD"
    C0181_LOW_PRESSURE = "calculations.ID_WEB_LIN_ND"
    C0182_COMPRESSOR_HEATER = "calculations.ID_WEB_LIN_VDH_out"
    C0183_PUMP_PWM = "calculations.ID_WEB_HZIO_PWM"
    C0184_FAN_SPEED = "calculations.ID_WEB_HZIO_VEN"
    C0185_EVU2 = "calculations.ID_WEB_HZIO_EVU2"
    # C0187_CURRENT_OUTPUT: Final = "calculations.ID_WEB_SEC_Qh_Soll"
    # C0188_CURRENT_OUTPUT: Final = "calculations.ID_WEB_SEC_Qh_Ist"
    C0189_FLOW_IN_TEMPERATURE_TARGET = "calculations.ID_WEB_SEC_TVL_Soll"
    # The controller's flow (Vorlauf) target, firmware global TVL_Soll. The
    # library's Celsius datatype already divides by ten.
    C0227_ROOM_THERMOSTAT_TEMPERATURE = "calculations.ID_WEB_RBE_RT_Ist"
    C0228_ROOM_THERMOSTAT_TEMPERATURE_TARGET = "calculations.ID_WEB_RBE_RT_Soll"
    C0231_PUMP_FREQUENCY = "calculations.ID_WEB_Freq_VD"
    # The compressor speed, despite the name. rpm on air-source inverters,
    # Hz on MSW brine inverters - the sensor normalises it to Hz (#863).
    C0232_EVAPORATION_TEMPERATURE = "calculations.Vapourisation_Temperature"
    C0233_CONDENSATION_TEMPERATURE = "calculations.Liquefaction_Temperature"
    # Upstream main's names, applied by lux_overrides. The firmware fills them
    # from LIN_Temperatur_ND / _HD, the refrigerant's saturation temperatures
    # at low and high pressure. Tenths of a degree (#910).
    C0236_COMPRESSOR_SPEED_TARGET = "calculations.ID_WEB_Freq_VD_Soll"
    # The speed asked of the compressor, in C0231's unit: rpm on air inverters.
    C0238_COMPRESSOR_FREQUENCY_MAX = "calculations.ID_WEB_Freq_VD_Max"
    # Upstream main's name, applied by lux_overrides. In rps (Hz) on both
    # kinds of inverter, and 0 on every fixed-speed unit in the corpus.

    # 239-243 carry upstream main's names, applied by lux_overrides: the
    # pinned 0.3.14 still ships 239/240/242/243 as Unknown_Calculation_* and
    # 241 as Circulation_Pump (an alias of HUP_PWM upstream).
    C0239_PUMP_FLOW_DELTA_TARGET = "calculations.VBO_Temp_Spread_Soll"
    # Kelvin upstream, / 10 - the factor is applied by the description. Known
    # in the wild as ait_hup_vbo_calculated.
    C0240_PUMP_FLOW_DELTA = "calculations.VBO_Temp_Spread_Ist"
    # Kelvin upstream, / 10 by the description - ait_vbo_delta.
    C0241_CIRCULATION_PUMP_PWM = "calculations.HUP_PWM"
    # Percent2 - already a percentage, so no factor.
    C0242_CIRCULATION_PUMP_DELTA_TARGET = "calculations.HUP_Temp_Spread_Soll"
    # Kelvin upstream, / 10 by the description - ait_hup_delta_calculated.
    C0243_CIRCULATION_PUMP_DELTA = "calculations.HUP_Temp_Spread_Ist"
    # Kelvin upstream, / 10 by the description - ait_hup_delta.
    C0249_LIQUID_LINE_TEMPERATURE_1 = "calculations.LIN_Temperatur_TFL1"
    C0250_LIQUID_LINE_TEMPERATURE_2 = "calculations.LIN_Temperatur_TFL2"
    # Unnamed upstream; lux_overrides applies the firmware's own names. The
    # liquid-line sensors TFL1/TFL2, in tenths of a degree (#910).
    # 254 Flow Rate
    C0257_CURRENT_HEAT_OUTPUT = "calculations.Heat_Output"
    C0258_RBE_VERSION = "calculations.RBE_Version"
    C0268_CURRENT_POWER_CONSUMPTION = "calculations.Unknown_Calculation_268"
    C0272_HEAT_SOURCE_FLOW_RATE = "calculations.Durchfluss_WQ"
    # Unnamed upstream; lux_overrides applies the controller's own label.


# endregion Lux calculations


# region Keys
class SensorKey(StrEnum):
    """Sensor keys."""

    STATUS = "status"
    STATUS_TIME = "status_time"
    STATUS_LINE_1 = "status_line_1"
    STATUS_LINE_2 = "status_line_2"
    STATUS_LINE_3 = "status_line_3"
    HEAT_SOURCE_INPUT_TEMPERATURE = "heat_source_input_temperature"
    LAST_DEFROST = "last_defrost"
    DEFROST_DEMAND = "defrost_demand"
    HEAT_SOURCE_INPUT_TEMPERATURE_MIN = "heat_source_input_temperature_min"
    OUTDOOR_TEMPERATURE = "outdoor_temperature"
    OUTDOOR_TEMPERATURE_AVERAGE = "outdoor_temperature_average"
    COMPRESSOR1_IMPULSES = "compressor1_impulses"
    COMPRESSOR1_OPERATION_HOURS = "compressor1_operation_hours"
    COMPRESSOR2_IMPULSES = "compressor2_impulses"
    COMPRESSOR2_OPERATION_HOURS = "compressor2_operation_hours"
    OPERATION_HOURS = "operation_hours"
    HEAT_AMOUNT_COUNTER = "heat_amount_counter"
    HOT_GAS_TEMPERATURE = "hot_gas_temperature"
    SUCTION_COMPRESSOR_TEMPERATURE = "suction_compressor_temperature"
    SUCTION_EVAPORATOR_TEMPERATURE = "suction_evaporator_temperature"
    COMPRESSOR_HEATING_TEMPERATURE = "compressor_heating_temperature"
    OVERHEATING_TEMPERATURE = "overheating_temperature"
    OVERHEATING_TARGET_TEMPERATURE = "overheating_target_temperature"
    HIGH_PRESSURE = "high_pressure"
    LOW_PRESSURE = "low_pressure"
    ADDITIONAL_HEAT_GENERATOR_OPERATION_HOURS = (
        "additional_heat_generator_operation_hours"
    )
    ADDITIONAL_HEAT_GENERATOR2_OPERATION_HOURS = (
        "additional_heat_generator2_operation_hours"
    )
    # The aux heater's energy, which the controller splits across two
    # registers: it stops advancing 1059 and starts 1140 at a firmware
    # change, so only their sum is the lifetime figure on a unit spanning
    # the handover. Despite its old name 1140 is not the second heat
    # generator (ZWE2) - it counts the same element as 1059.
    #
    # The keys name the register rather than the firmware era on purpose.
    # unique_id derives from these values, so a key can only be changed via
    # an entity-registry migration; the register index is an immutable fact
    # while the exact firmware boundary is still inferred, and lives in the
    # translated names where revising it costs nothing. #733
    ADDITIONAL_HEAT_GENERATOR_ENERGY_P1059 = "additional_heat_generator_energy_p1059"
    ADDITIONAL_HEAT_GENERATOR_ENERGY_P1140 = "additional_heat_generator_energy_p1140"
    ADDITIONAL_HEAT_GENERATOR_ENERGY = "additional_heat_generator_energy"
    ANALOG_OUT1 = "analog_out1"
    ANALOG_OUT2 = "analog_out2"
    VENTILATION_MODE = "ventilation_mode"
    VENTILATION_SUPPLY_AIR_TEMPERATURE = "ventilation_supply_air_temperature"
    VENTILATION_EXHAUST_AIR_TEMPERATURE = "ventilation_exhaust_air_temperature"
    VENTILATION_SUPPLY_FAN = "ventilation_supply_fan"
    VENTILATION_EXHAUST_FAN = "ventilation_exhaust_fan"
    VENTILATION_STAGE_HUMIDITY_PROTECTION = "ventilation_stage_humidity_protection"
    VENTILATION_STAGE_REDUCED = "ventilation_stage_reduced"
    VENTILATION_STAGE_NOMINAL = "ventilation_stage_nominal"
    VENTILATION_STAGE_INTENSIVE = "ventilation_stage_intensive"
    CURRENT_HEAT_OUTPUT = "current_heat_output"
    CURRENT_POWER_CONSUMPTION = "current_power_consumption"
    PUMP_FREQUENCY = "pump_frequency"
    COMPRESSOR_SPEED = "compressor_speed"
    COMPRESSOR_SPEED_TARGET = "compressor_speed_target"
    EVAPORATION_TEMPERATURE = "evaporation_temperature"
    CONDENSATION_TEMPERATURE = "condensation_temperature"
    LIQUID_LINE_TEMPERATURE_1 = "liquid_line_temperature_1"
    LIQUID_LINE_TEMPERATURE_2 = "liquid_line_temperature_2"
    FLOW_IN_TEMPERATURE_TARGET = "flow_in_temperature_target"
    FAN_SPEED = "fan_speed"
    FAN_CONTROL_SIGNAL = "fan_control_signal"
    PUMP_FLOW_DELTA_TARGET = "pump_flow_delta_target"
    PUMP_FLOW_DELTA = "pump_flow_delta"
    CIRCULATION_PUMP_DELTA_TARGET = "circulation_pump_delta_target"
    CIRCULATION_PUMP_DELTA = "circulation_pump_delta"
    PUMP_PWM = "pump_pwm"
    CIRCULATION_PUMP_PWM = "circulation_pump_pwm"
    HEAT_SOURCE_OUTPUT_TEMPERATURE = "heat_source_output_temperature"
    ERROR_REASON = "error_reason"
    FLOW_IN_TEMPERATURE = "flow_in_temperature"
    FLOW_IN_CIRCUIT1_TEMPERATURE = "flow_in_circuit1_temperature"
    FLOW_IN_CIRCUIT2_TEMPERATURE = "flow_in_circuit2_temperature"
    FLOW_IN_CIRCUIT3_TEMPERATURE = "flow_in_circuit3_temperature"
    FLOW_IN_CIRCUIT1_TARGET_TEMPERATURE = "flow_in_circuit1_target_temperature"
    FLOW_IN_CIRCUIT2_TARGET_TEMPERATURE = "flow_in_circuit2_target_temperature"
    FLOW_IN_CIRCUIT3_TARGET_TEMPERATURE = "flow_in_circuit3_target_temperature"
    FLOW_OUT_TEMPERATURE = "flow_out_temperature"
    FLOW_OUT_TEMPERATURE_TARGET = "flow_out_temperature_target"
    FLOW_OUT_TEMPERATURE_EXTERNAL = "flow_out_temperature_external"
    EXTERNAL_ENERGY_SOURCE_TEMPERATURE = "external_energy_source_temperature"
    OPERATION_HOURS_HEATING = "operation_hours_heating"
    OPERATION_HOURS_COOLING = "operation_hours_cooling"
    HEAT_AMOUNT_HEATING = "heat_amount_heating"
    HEAT_AMOUNT_FLOW_RATE = "heat_amount_flow_rate"
    HEAT_SOURCE_FLOW_RATE = "heat_source_flow_rate"
    DHW_HEAT_AMOUNT = "dhw_heat_amount"
    HEAT_ENERGY_INPUT = "heat_energy_input"
    DHW_ENERGY_INPUT = "dhw_energy_input"
    COOLING_ENERGY_INPUT = "cooling_energy_input"
    COOLING_HEAT_AMOUNT = "cooling_heat_amount"
    POOL_HEAT_AMOUNT = "pool_heat_amount"
    POOL_ENERGY_INPUT = "pool_energy_input"
    HEAT_AMOUNT_HEATING_COMPRESSOR_2 = "heat_amount_heating_compressor_2"
    DHW_HEAT_AMOUNT_COMPRESSOR_2 = "dhw_heat_amount_compressor_2"
    POOL_HEAT_AMOUNT_COMPRESSOR_2 = "pool_heat_amount_compressor_2"
    HEAT_AMOUNT_COUNTER_COMPRESSOR_2 = "heat_amount_counter_compressor_2"
    COP_HEATING = "cop_heating"
    COP_DHW = "cop_dhw"
    SCOP_HEATING = "scop_heating"
    SCOP_DHW = "scop_dhw"
    SCOP = "scop"
    COP_30D_HEATING = "cop_30d_heating"
    COP_30D_DHW = "cop_30d_dhw"
    COP_30D = "cop_30d"
    DHW_TEMPERATURE = "dhw_temperature"
    DHW_TARGET_TEMPERATURE_CONTROLLER = "dhw_target_temperature_controller"
    SOLAR_COLLECTOR_TEMPERATURE = "solar_collector_temperature"
    SOLAR_BUFFER_TEMPERATURE = "solar_buffer_temperature"
    OPERATION_HOURS_SOLAR = "operation_hours_solar"
    DHW_OPERATION_HOURS = "dhw_operation_hours"
    REMOTE_MAINTENANCE = "remote_maintenance"

    EFFICIENCY_PUMP = "efficiency_pump"
    EFFICIENCY_PUMP_NOMINAL_VOLTAGE = "efficiency_pump_nominal_voltage"
    EFFICIENCY_PUMP_MINIMAL_VOLTAGE = "efficiency_pump_minimal_voltage"
    EFFICIENCY_PUMP_NOMINAL_PERCENTAGE = "efficiency_pump_nominal_percentage"
    EFFICIENCY_PUMP_MINIMAL_PERCENTAGE = "efficiency_pump_minimal_percentage"

    ELECTRICAL_POWER_LIMITATION_SWITCH = "electrical_power_limitation_switch"
    ELECTRICAL_POWER_LIMITATION_VALUE = "electrical_power_limitation_value"
    THERMAL_POWER_LIMITATION_SWITCH = "thermal_power_limitation_switch"
    THERMAL_POWER_LIMIT_HEATING = "thermal_power_limitation_heating"
    THERMAL_POWER_LIMIT_WATER = "thermal_power_limitation_water"
    THERMAL_POWER_LIMIT_COOLING = "thermal_power_limitation_cooling"
    PUMP_HEAT_CONTROL = "pump_heat_control"
    HEATING = "heating"
    HEATING_MODE_SELECTOR = "heating_mode"
    PUMP_OPTIMIZATION = "pump_optimization"
    HEATING_THRESHOLD = "heating_threshold"
    DOMESTIC_WATER = "domestic_water"
    DOMESTIC_WATER_MODE_SELECTOR = "dhw_mode"
    COOLING = "cooling"
    RELEASE_SECOND_HEAT_GENERATOR = "release_second_heat_generator"
    RELEASE_TIME_SECOND_HEAT_GENERATOR = "release_time_second_heat_generator"
    HEATING_TARGET_CORRECTION = "heating_target_correction"
    PUMP_OPTIMIZATION_TIME = "pump_optimization_time"
    CIRCULATION_ON_TIME = "circulation_on_time"
    CIRCULATION_OFF_TIME = "circulation_off_time"
    HEATING_THRESHOLD_TEMPERATURE = "heating_threshold_temperature"
    HEATING_MIN_FLOW_OUT_TEMPERATURE = "heating_min_flow_out_temperature"
    HEATING_CONTROL_CIRCUIT_MODE = "heating_control_circuit_mode"
    HEATING_CURVE_END_TEMPERATURE = "heating_curve_end_temperature"
    HEATING_CURVE_PARALLEL_SHIFT_TEMPERATURE = (
        "heating_curve_parallel_shift_temperature"
    )
    HEATING_CURVE_NIGHT_TEMPERATURE = "heating_curve_night_temperature"
    HEATING_CURVE_CIRCUIT1_END_TEMPERATURE = "heating_curve_circuit1_end_temperature"
    HEATING_CURVE_CIRCUIT1_PARALLEL_SHIFT_TEMPERATURE = (
        "heating_curve_circuit1_parallel_shift_temperature"
    )
    HEATING_CURVE_CIRCUIT1_NIGHT_TEMPERATURE = (
        "heating_curve_circuit1_night_temperature"
    )
    HEATING_CURVE_CIRCUIT2_END_TEMPERATURE = "heating_curve_circuit2_end_temperature"
    HEATING_CURVE_CIRCUIT2_PARALLEL_SHIFT_TEMPERATURE = (
        "heating_curve_circuit2_parallel_shift_temperature"
    )
    HEATING_CURVE_CIRCUIT2_NIGHT_TEMPERATURE = (
        "heating_curve_circuit2_night_temperature"
    )
    HEATING_CURVE_CIRCUIT3_END_TEMPERATURE = "heating_curve_circuit3_end_temperature"
    HEATING_CURVE_CIRCUIT3_PARALLEL_SHIFT_TEMPERATURE = (
        "heating_curve_circuit3_parallel_shift_temperature"
    )
    HEATING_CURVE_CIRCUIT3_NIGHT_TEMPERATURE = (
        "heating_curve_circuit3_night_temperature"
    )
    HEATING_FLOW_OUT_TEMPERATURE_TARGET = "heating_flow_out_temperature_target"
    HEATING_NIGHT_LOWERING_TO_TEMPERATURE = "heating_night_lowering_to_temperature"
    HEATING_HYSTERESIS = "heating_hysteresis"
    HEATING_MAX_FLOW_OUT_INCREASE_TEMPERATURE = (
        "heating_max_flow_out_increase_temperature"
    )
    HEATING_MAXIMUM_CIRCULATION_PUMP_SPEED = "heating_maximum_circulation_pump_speed"
    HEATING_ROOM_TEMPERATURE_IMPACT_FACTOR = "heating_room_temperature_impact_factor"
    HEATING_MODE_MK1 = "heating_mode_mk1"
    HEATING_MODE_MK2 = "heating_mode_mk2"
    HEATING_MODE_MK3 = "heating_mode_mk3"
    DHW_TARGET_TEMPERATURE = "dhw_target_temperature"
    DHW_HYSTERESIS = "dhw_hysteresis"
    DHW_THERMAL_DESINFECTION_TARGET = "dhw_thermal_desinfection_target"
    SOLAR_PUMP_ON_DIFFERENCE_TEMPERATURE = "solar_pump_on_difference_temperature"
    SOLAR_PUMP_OFF_DIFFERENCE_TEMPERATURE = "solar_pump_off_difference_temperature"
    SOLAR_PUMP_OFF_MAX_DIFFERENCE_TEMPERATURE_BOILER = (
        "solar_pump_off_max_difference_temperature_boiler"
    )
    SOLAR_PUMP_MAX_TEMPERATURE_COLLECTOR = "solar_pump_max_temperature_collector"
    EVU_UNLOCKED = "evu_unlocked"
    EVU2 = "evu2"
    EVU2_MANUAL = "evu2_manual"
    SMART_GRID_STATUS = "smart_grid_status"
    COMPRESSOR = "compressor"
    COMPRESSOR2 = "compressor2"
    PUMP_FLOW = "pump_flow"
    CIRCULATION_PUMP_HEATING = "circulation_pump_heating"
    ADDITIONAL_CIRCULATION_PUMP = "additional_circulation_pump"
    DHW_RECIRCULATION_PUMP = "dhw_recirculation_pump"
    DHW_CIRCULATION_PUMP = "dhw_circulation_pump"
    DHW_CHARGING_PUMP = "dhw_charging_pump"
    DHW_MANUAL_FREQUENCY = "dhw_manual_frequency"
    SOLAR_PUMP = "solar_pump"
    SILENT_MODE = "silent_mode"
    COMPRESSOR_HEATER = "compressor_heater"
    DEFROST_VALVE = "defrost_valve"
    ADDITIONAL_HEAT_GENERATOR = "additional_heat_generator"
    DISTURBANCE_OUTPUT = "disturbance_output"
    DEFROST_END_FLOW_OKAY = "defrost_end_flow_okay"
    MOTOR_PROTECTION = "motor_protection"
    FIRMWARE = "firmware"
    APPROVAL_COOLING = "approval_cooling"
    ROOM_THERMOSTAT_TEMPERATURE = "room_thermostat_temperature"
    ROOM_THERMOSTAT_TEMPERATURE_TARGET = "room_thermostat_temperature_target"
    ROOM_THERMOSTAT_TYPE = "room_thermostat_type"
    COOLING_START_DELAY_HOURS = "cooling_start_delay_hours"
    COOLING_STOP_DELAY_HOURS = "cooling_stop_delay_hours"
    COOLING_OUTDOOR_TEMP_THRESHOLD = "cooling_threshold_temperature"
    COOLING_TARGET_TEMPERATURE_MK1 = "cooling_target_temperature_mk1"
    COOLING_TARGET_TEMPERATURE_MK2 = "cooling_target_temperature_mk2"
    COOLING_TARGET_TEMPERATURE_MK3 = "cooling_target_temperature_mk3"
    COOLING_MIN_FLOW_OUT_TEMPERATURE = "cooling_min_flow_out_temperature"
    SMART_GRID_MODE = "smart_grid_mode"
    SMART_GRID_HEATING_REDUCTION = "smart_grid_heating_reduction"
    SMART_GRID_HEATING_INCREASE = "smart_grid_heating_increase"
    SMART_GRID_DHW_INCREASE = "smart_grid_dhw_increase"
    SWITCHOFF_REASON = "switchoff_reason"
    PUMP_VENT_HUP = "pump_vent_hup"
    PUMP_VENT_ZUP = "pump_vent_zup"
    PUMP_VENT_TIMER_H = "pump_vent_timer_h"
    PUMP_VENT_ACTIVE = "pump_vent_active"
    THERMAL_DESINFECTION_DAY = "thermal_desinfection_day"
    PV_MODE_SELECTOR = "pv_mode_selector"

    AWAY_HEATING_STARTDATE = "away_heating_startdate"
    AWAY_HEATING_ENDDATE = "away_heating_enddate"
    AWAY_DHW_STARTDATE = "away_dhw_startdate"
    AWAY_DHW_ENDDATE = "away_dhw_enddate"

    EXTRA_DHW_TARGET_TEMPERATURE = "extra_dhw_target_temperature"
    EXTRA_DHW_DURATION = "extra_dhw_duration"

    TIMER_DHW_PROGRAM = "timer_dhw_program"
    TIMER_HEATING_PROGRAM = "timer_heating_program"
    TIMER_VENTILATION_PROGRAM = "timer_ventilation_program"
    TIMER_CIRCULATION_PROGRAM = "timer_circulation_program"
    TIMER_SILENT_MODE_PROGRAM = "timer_silent_mode_program"
    TIMER_DHW_SCHEDULE_WEEK = "timer_dhw_schedule_week"
    TIMER_DHW_SCHEDULE_WEEKDAY = "timer_dhw_schedule_weekday"
    TIMER_DHW_SCHEDULE_WEEKEND = "timer_dhw_schedule_weekend"
    TIMER_DHW_SCHEDULE_MONDAY = "timer_dhw_schedule_monday"
    TIMER_DHW_SCHEDULE_TUESDAY = "timer_dhw_schedule_tuesday"
    TIMER_DHW_SCHEDULE_WEDNESDAY = "timer_dhw_schedule_wednesday"
    TIMER_DHW_SCHEDULE_THURSDAY = "timer_dhw_schedule_thursday"
    TIMER_DHW_SCHEDULE_FRIDAY = "timer_dhw_schedule_friday"
    TIMER_DHW_SCHEDULE_SATURDAY = "timer_dhw_schedule_saturday"
    TIMER_DHW_SCHEDULE_SUNDAY = "timer_dhw_schedule_sunday"

    TIMER_HEATING_SCHEDULE_WEEK = "timer_heating_schedule_week"
    TIMER_HEATING_SCHEDULE_WEEKDAY = "timer_heating_schedule_weekday"
    TIMER_HEATING_SCHEDULE_WEEKEND = "timer_heating_schedule_weekend"
    TIMER_HEATING_SCHEDULE_MONDAY = "timer_heating_schedule_monday"
    TIMER_HEATING_SCHEDULE_TUESDAY = "timer_heating_schedule_tuesday"
    TIMER_HEATING_SCHEDULE_WEDNESDAY = "timer_heating_schedule_wednesday"
    TIMER_HEATING_SCHEDULE_THURSDAY = "timer_heating_schedule_thursday"
    TIMER_HEATING_SCHEDULE_FRIDAY = "timer_heating_schedule_friday"
    TIMER_HEATING_SCHEDULE_SATURDAY = "timer_heating_schedule_saturday"
    TIMER_HEATING_SCHEDULE_SUNDAY = "timer_heating_schedule_sunday"

    # Ventilation windows come in a day (sun) and a night (moon) block per
    # shape, hence two key families (#789).
    TIMER_VENTILATION_DAY_SCHEDULE_WEEK = "timer_ventilation_day_schedule_week"
    TIMER_VENTILATION_DAY_SCHEDULE_WEEKDAY = "timer_ventilation_day_schedule_weekday"
    TIMER_VENTILATION_DAY_SCHEDULE_WEEKEND = "timer_ventilation_day_schedule_weekend"
    TIMER_VENTILATION_DAY_SCHEDULE_MONDAY = "timer_ventilation_day_schedule_monday"
    TIMER_VENTILATION_DAY_SCHEDULE_TUESDAY = "timer_ventilation_day_schedule_tuesday"
    TIMER_VENTILATION_DAY_SCHEDULE_WEDNESDAY = (
        "timer_ventilation_day_schedule_wednesday"
    )
    TIMER_VENTILATION_DAY_SCHEDULE_THURSDAY = "timer_ventilation_day_schedule_thursday"
    TIMER_VENTILATION_DAY_SCHEDULE_FRIDAY = "timer_ventilation_day_schedule_friday"
    TIMER_VENTILATION_DAY_SCHEDULE_SATURDAY = "timer_ventilation_day_schedule_saturday"
    TIMER_VENTILATION_DAY_SCHEDULE_SUNDAY = "timer_ventilation_day_schedule_sunday"
    TIMER_VENTILATION_NIGHT_SCHEDULE_WEEK = "timer_ventilation_night_schedule_week"
    TIMER_VENTILATION_NIGHT_SCHEDULE_WEEKDAY = (
        "timer_ventilation_night_schedule_weekday"
    )
    TIMER_VENTILATION_NIGHT_SCHEDULE_WEEKEND = (
        "timer_ventilation_night_schedule_weekend"
    )
    TIMER_VENTILATION_NIGHT_SCHEDULE_MONDAY = "timer_ventilation_night_schedule_monday"
    TIMER_VENTILATION_NIGHT_SCHEDULE_TUESDAY = (
        "timer_ventilation_night_schedule_tuesday"
    )
    TIMER_VENTILATION_NIGHT_SCHEDULE_WEDNESDAY = (
        "timer_ventilation_night_schedule_wednesday"
    )
    TIMER_VENTILATION_NIGHT_SCHEDULE_THURSDAY = (
        "timer_ventilation_night_schedule_thursday"
    )
    TIMER_VENTILATION_NIGHT_SCHEDULE_FRIDAY = "timer_ventilation_night_schedule_friday"
    TIMER_VENTILATION_NIGHT_SCHEDULE_SATURDAY = (
        "timer_ventilation_night_schedule_saturday"
    )
    TIMER_VENTILATION_NIGHT_SCHEDULE_SUNDAY = "timer_ventilation_night_schedule_sunday"

    TIMER_CIRCULATION_SCHEDULE_WEEK = "timer_circulation_schedule_week"
    TIMER_CIRCULATION_SCHEDULE_WEEKDAY = "timer_circulation_schedule_weekday"
    TIMER_CIRCULATION_SCHEDULE_WEEKEND = "timer_circulation_schedule_weekend"
    TIMER_CIRCULATION_SCHEDULE_MONDAY = "timer_circulation_schedule_monday"
    TIMER_CIRCULATION_SCHEDULE_TUESDAY = "timer_circulation_schedule_tuesday"
    TIMER_CIRCULATION_SCHEDULE_WEDNESDAY = "timer_circulation_schedule_wednesday"
    TIMER_CIRCULATION_SCHEDULE_THURSDAY = "timer_circulation_schedule_thursday"
    TIMER_CIRCULATION_SCHEDULE_FRIDAY = "timer_circulation_schedule_friday"
    TIMER_CIRCULATION_SCHEDULE_SATURDAY = "timer_circulation_schedule_saturday"
    TIMER_CIRCULATION_SCHEDULE_SUNDAY = "timer_circulation_schedule_sunday"

    TIMER_SILENT_MODE_SCHEDULE_WEEK = "timer_silent_mode_schedule_week"
    TIMER_SILENT_MODE_SCHEDULE_WEEKDAY = "timer_silent_mode_schedule_weekday"
    TIMER_SILENT_MODE_SCHEDULE_WEEKEND = "timer_silent_mode_schedule_weekend"
    TIMER_SILENT_MODE_SCHEDULE_MONDAY = "timer_silent_mode_schedule_monday"
    TIMER_SILENT_MODE_SCHEDULE_TUESDAY = "timer_silent_mode_schedule_tuesday"
    TIMER_SILENT_MODE_SCHEDULE_WEDNESDAY = "timer_silent_mode_schedule_wednesday"
    TIMER_SILENT_MODE_SCHEDULE_THURSDAY = "timer_silent_mode_schedule_thursday"
    TIMER_SILENT_MODE_SCHEDULE_FRIDAY = "timer_silent_mode_schedule_friday"
    TIMER_SILENT_MODE_SCHEDULE_SATURDAY = "timer_silent_mode_schedule_saturday"
    TIMER_SILENT_MODE_SCHEDULE_SUNDAY = "timer_silent_mode_schedule_sunday"


# endregion Keys


# region Attr Keys
class SensorAttrFormat(Enum):
    """Luxtronik sensor attribute format."""

    HOUR_MINUTE = 1
    CELSIUS_TENTH = 2
    SWITCH_GAP = 3
    TIMESTAMP_LAST_OVER = 4


class SensorAttrKey(StrEnum):
    """Luxtronik sensor attribute keys."""

    LUXTRONIK_KEY = "Luxtronik_Key"

    STATUS_TEXT = "status_text"
    LAST_THERMAL_DESINFECTION = "last_thermal_desinfection"
    SWITCH_GAP = "switch_gap"
    STATUS_RAW = "status_raw"
    EVU_FIRST_START_TIME = "EVU_first_start_time"
    EVU_FIRST_END_TIME = "EVU_first_end_time"
    EVU_SECOND_START_TIME = "EVU_second_start_time"
    EVU_SECOND_END_TIME = "EVU_second_end_time"
    EVU_MINUTES_UNTIL_NEXT_EVENT = "EVU_minutes_until_next_event"
    EVU_DAYS = "EVU_days"
    TIMESTAMP = "timestamp"
    CODE = "code"
    CAUSE = "cause"
    REMEDY = "remedy"
    MAX_ALLOWED = "max_allowed"
    COVERAGE_DAYS = "coverage_days"
    HEAT_KWH = "heat_kwh"
    ELECTRICITY_KWH = "electricity_kwh"
    ELECTRICITY_SOURCE = "electricity_source"
    WINDOW_START = "window_start"
    DISABLED_COUNTERS = "disabled_counters"
    REMAINING_TIME = "remaining_time"

    TIMER_HEATPUMP_ON = "WP Seit (ID_WEB_Time_WPein_akt)"
    TIMER_ADD_HEAT_GENERATOR_ON = "ZWE1 seit (ID_WEB_Time_ZWE1_akt)"
    TIMER_SEC_HEAT_GENERATOR_ON = "ZWE2 seit (ID_WEB_Time_ZWE2_akt)"
    TIMER_NET_INPUT_DELAY = "Netzeinschaltverzögerung (ID_WEB_Timer_EinschVerz)"
    TIMER_SCB_OFF = "Schaltspielsperre Aus-Zeit (ID_WEB_Time_SSPAUS_akt)"
    TIMER_SCB_ON = "Schaltspielsperre Ein-Zeit (ID_WEB_Time_SSPEIN_akt)"
    TIMER_COMPRESSOR_OFF = "VD-Stand (ID_WEB_Time_VDStd_akt)"
    TIMER_HC_ADD = "Heizungsregler Mehr-Zeit HRM-Zeit (ID_WEB_Time_HRM_akt)"
    TIMER_HC_LESS = "Heizungsregler Weniger-Zeit HRW-Stand (ID_WEB_Time_HRW_akt)"
    TIMER_TDI = "ID_WEB_Time_LGS_akt"
    TIMER_BLOCK_DHW = "Sperre WW? ID_WEB_Time_SBW_akt"
    TIMER_DEFROST = "Abtauen in ID_WEB_Time_AbtIn"
    TIMER_HOT_GAS = "ID_WEB_Time_Heissgas"


# endregion Attr Keys
