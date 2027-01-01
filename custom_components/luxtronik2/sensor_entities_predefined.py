"""Luxtronik sensors definitions."""

# region Imports
from collections.abc import Mapping
from types import MappingProxyType

from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.const import (
    PERCENTAGE,
    REVOLUTIONS_PER_MINUTE,
    EntityCategory,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfFrequency,
    UnitOfPower,
    UnitOfPressure,
    UnitOfTemperature,
    UnitOfTime,
    UnitOfVolumeFlowRate,
)
from packaging.version import Version

from .const import (
    AIR_INVERTER_MODELS,
    FIRMWARE_SERIES_3_AND_4,
    HPGEN2_BRINE_MODELS,
    HPGEN2_MODELS,
    LUX_NO_VALUE,
    MK_CONFIGURED_TYPES,
    MSW_INVERTER_MODELS,
    NON_REVERSING_BRINE_MODELS,
    OTHER_AIR_INVERTER_MODELS,
    SECOND_TO_HOUR_FACTOR,
    DeviceKey,
    LuxCalculation as LC,
    LuxOperationMode,
    LuxParameter as LP,
    LuxRoomThermostatType,
    LuxSmartGridStatus,
    LuxStatus1Option,
    LuxStatus3Option,
    LuxSwitchoffReason,
    ScopCircuit,
    SensorAttrFormat,
    SensorAttrKey as SA,
    SensorKey,
    UnitOfVolumeFlowRateExt,
)
from .model import (
    EntityActiveCondition,
    LuxtronikCopSensorDescription as cop_descr,
    LuxtronikEntityAttributeDescription as attr,
    LuxtronikIndexSensorDescription as descr_index,
    LuxtronikScopSensorDescription as scop_descr,
    LuxtronikSensorDescription as descr,
    LuxtronikSumSensorDescription as sum_descr,
    PresenceRequirement,
    RegisterPresence,
)

# endregion Imports

# What one count of the auxiliary heater's heat counters (parameters 1059 and
# 1140) is worth, per controller generation, on top of the /10 the Energy
# datatype they are registered with in lux_overrides already applies.
#
# Series 3 - 0.1 kWh per count, so nothing further. Measured, not read off a
#   unit note: energy divided by the aux heater's run time must equal the
#   rated element power in parameter 1025, which it does on five units
#   (MSW4-16, MSW2-6S, MSW2-9S, LW SEC 2; V3.79 through V3.92.3) at this
#   scale and puts them all at an impossible 0.89 kW element without it.
#   #490 applied the further /10 to everyone on one unverified display
#   comparison; #625 measured it away again.
# Series 2 - 0.01 kWh per count. An LD9 on V2.88.3 read 147140 counts against
#   1471.4 kWh on the controller's own web page, and the one earlier report
#   needing /100 also ran V2.88.3 (#752). Every unit behind the series-3
#   figure above is a series 3, so that sample could not have shown this.
#   It also puts 1059 back in line with the rest of its register family:
#   parameters 852/854/878/879, the other ID_Waermemenge_* counters, are
#   0.01 kWh on both generations (checked against calculations 151/152, which
#   are 0.1 kWh, on 21 diagnostics dumps). Series 3 is where 1059 leaves it.
#   Both series-2 readings came from V2.88.3 units, so the sample fixes the
#   series but not the minor: a change at x.88 rather than between generations
#   would fit it equally well and would leave older series-2 firmware reading
#   ten times low. Keyed on the series because a counter's scale is a property
#   of the controller line, not of a register set; a pre-x.88 series-2 dump
#   is what to look for (#752).
# Series 1 - assumed to match series 2, still not measured. Five V1.x units
#   are in the corpus now (V1.73, V1.77, V1.88.3 x2, V1.90.0) and none of
#   them settles it: 1059 reads 0 on every one that returns it, and V1.73
#   does not return it at all - its parameter block stops at 1021. The WZS
#   on V1.90.0 reads 0 against 3037 h of ZWE1 run time and a working heat
#   meter, which points at series 1 never filling the counter rather than
#   filling it in another unit. Those dumps do settle the family argument
#   above: the ID_Waermemenge_* counters are 0.01 kWh on series 1 as well
#   (P0854 6449260 against calculation 151 64492.6 on V1.73, same ratio on
#   V1.88.3 and V1.90.0), so it now rests on a measurement rather than on
#   symmetry. A controller line that used 0.01 kWh on series 1, kept it on
#   series 2 and changed to 0.1 on series 3 is a plausible history; one that
#   used 0.1, switched to 0.01, then switched back is not. Still an
#   assumption, but it can only bite on a series-1 unit that populates 1059,
#   and no such unit has been seen - tracked in #752.
# Series 4 - 0.1 kWh per count, measured the same way as series 3: the first
#   series-4 unit (#782, an LD7 on V4.81.3) read 15798 counts against 1579.8
#   kWh on its own display, over 634807 s of ZWE1 run time on a 9.0 kW
#   element (P1025 = 90) - 8.96 kW at this scale.
#
# Listed exhaustively rather than as a single series-2 exception so that every
# generation states its scale where it can be checked. A generation missing
# from the mapping falls back to the description's own `factor`; that includes
# series 0, which is what firmware_series reports when the version could not be
# read or parsed (the coordinator logs a warning about it first). Such a unit
# deliberately keeps the series-3 scale - it is what this integration applied
# before the split existed, so a controller it cannot identify never has its
# total_increasing counter silently rescaled by ten behind the user's back.
AUX_HEATER_ENERGY_FACTOR_BY_SERIES: Mapping[int, float] = MappingProxyType(
    {1: 0.1, 2: 0.1, 3: 1, 4: 1}
)

SENSORS_STATUS: list[descr] = [
    descr(
        key=SensorKey.STATUS,
        luxtronik_key=LC.C0080_STATUS,
        device_class=SensorDeviceClass.ENUM,
        extra_attributes=(
            attr(SA.EVU_FIRST_START_TIME, LC.UNSET, None, True),
            attr(SA.EVU_FIRST_END_TIME, LC.UNSET, None, True),
            attr(SA.EVU_SECOND_START_TIME, LC.UNSET, None, True),
            attr(SA.EVU_SECOND_END_TIME, LC.UNSET, None, True),
            attr(SA.EVU_DAYS, LC.UNSET, None, True),
        ),
        options=[e.value for e in LuxOperationMode],
    ),
    descr(
        key=SensorKey.SMART_GRID_STATUS,
        device_key=DeviceKey.energy_management,
        luxtronik_key=LC.UNSET,  # Calculated from EVU and EVU2 inputs
        # Every input returned, not just defined: `key_exists` says yes for
        # P1030 and C0185 on a short block that ends before them (#765). EVU2
        # may be read from another register than C0185 at runtime (#669),
        # but only on units returning both.
        required_registers=(
            PresenceRequirement(
                (LP.P1030_SMART_GRID_SWITCH, LC.C0031_EVU_UNLOCKED, LC.C0185_EVU2),
                RegisterPresence.RETURNED,
            ),
        ),
        device_class=SensorDeviceClass.ENUM,
        options=[e.value for e in LuxSmartGridStatus],
    ),
]

# The controller's detected room unit, as the coordinator derives it (RBE vs
# RBE Plus needs the RBE firmware version too, so this is not the bare P0033).
# It is what climate.py acts on, and it explains why a climate card shows no
# current temperature or why its setpoint is a heating-curve offset. No
# gate on purpose: it explains why the P0033-gated room-thermostat
# entities are missing, so it must exist whether or not they do.
SENSORS_ROOM_THERMOSTAT_TYPE: list[descr] = [
    descr(
        key=SensorKey.ROOM_THERMOSTAT_TYPE,
        luxtronik_key=LP.P0033_ROOM_THERMOSTAT_TYPE,
        device_key=DeviceKey.heating,
        entity_category=EntityCategory.DIAGNOSTIC,
        device_class=SensorDeviceClass.ENUM,
        options=[e.name for e in LuxRoomThermostatType],
    ),
]

SENSORS_INDEX: list[descr_index] = [
    descr_index(
        key=SensorKey.SWITCHOFF_REASON,
        luxtronik_key=LP.P0716_0720_SWITCHOFF_REASON,
        luxtronik_key_timestamp=LP.P0721_0725_SWITCHOFF_TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        device_class=SensorDeviceClass.ENUM,
        options=[e.value for e in LuxSwitchoffReason],  # pyright: ignore[reportArgumentType]  # int values; converting both options and native_value to str is out of scope
    ),
]

# C0184 (fan) by model code (C0078), each raw code next to its decoded name.
# Items are separated by commas only - names may hold spaces ("LW SEC 2").
# rpm confirmed on the display of an LP11V and an LW SEC 2 (#874) and an LW 8
# (#913); the LP11V is taken for its LP*V siblings, the LW 8 for its LW 12
# sibling.
_FAN_RPM_MODELS = "81,82,85,87,88,89,90,LW 8,LW 12,LW SEC 2,LP5V,LP8V,LP11V,LP16V"
# The fan's control signal in 0.1 V, as the controller display shows it.
_FAN_VOLT_MODELS = "77,LD9V"
# Liquid-line sensors TFL1/TFL2 (C0249/C0250) by model, in the same form. Seen
# reading on an LP5V (against its display, #910), LP8V, LP11V and LP16V; the
# LD9V has TFL1 only (TFL2 reads 0 on both corpus units) and the LW SEC 2
# neither (both 0 while running).
_TFL1_MODELS = "77,87,88,89,90,LD9V,LP5V,LP8V,LP11V,LP16V"
_TFL2_MODELS = "87,88,89,90,LP5V,LP8V,LP11V,LP16V"
# C0239-C0243 are filled by the MAX-IO board only (firmware V3.89.3 and
# V4.81.3). Air units and the newer brine models run on the HZIO board and read
# 0 on all five, also with the pumps running (#965). The board itself is not
# readable, so this rules out the units known to lack it. Goes with
# FIRMWARE_SERIES_3_AND_4: series 1 and 2 (V1.88.3, V2.88.3) never write these
# registers, nor C0183.
_MAX_IO_BOARD: tuple[EntityActiveCondition, ...] = (
    (LP.P0975_HEAT_SOURCE_MEDIUM, "!= 2"),
    (LC.C0078_MODEL_CODE, f"not_in {HPGEN2_BRINE_MODELS}"),
)


# Series 1 controllers read 0.0 on every LIN (refrigerant circuit) register,
# and a refrigerant circuit never reads 0 bar high pressure, so the pressure
# tells whether the controller has the LIN sensors (corpus, 2026-12). A faulted
# sensor can still read 0.0, so the one-off registry cleanup also wants low
# pressure at 0.0 before it removes anything.
_LIN_GATE = ((LC.C0180_HIGH_PRESSURE, "!= 0.0"),)
# The controller only runs the compressor heater with its temperature sensor
# fitted. Units without one (MSW 10-30, LW SEC 2) read 0.0; a compressor
# hardly ever stands at exactly that, since the heater comes on well above it.
# The `compressor_heater` binary sensor declares the same gate.
_COMPRESSOR_HEATER_GATE = (
    *_LIN_GATE,
    (LC.C0177_COMPRESSOR_HEATING_TEMPERATURE, "!= 0.0"),
)

# Series 1 counts no heat without a heat meter: four such units in the
# diagnostics read 0.0 in every heat amount. The heating counter decides for
# all of them, since the "since" total can be reset and a unit may never make
# hot water. The heat meter setting (P0870) can't decide: V1.88.3 also counts
# on some models with it off. The later series (and an unreadable version,
# series 0) stay ungated, so a new unit has the sensors before it has heated.
_HEAT_AMOUNT_GATES: tuple[tuple[tuple[int, ...], tuple[tuple[LC, str], ...]], ...] = (
    ((0, 2, 3, 4), ()),
    ((1,), ((LC.C0151_HEAT_AMOUNT_HEATING, "!= 0.0"),)),
)

SENSORS: list[descr] = [
    # region Main heatpump
    descr(
        key=SensorKey.STATUS_TIME,
        luxtronik_key=LC.C0120_STATUS_TIME,
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        entity_registry_visible_default=False,
        native_precision=0,
        extra_attributes=(
            attr(SA.STATUS_TEXT, LC.C0120_STATUS_TIME, SensorAttrFormat.HOUR_MINUTE),
            attr(SA.TIMER_HEATPUMP_ON, LC.C0067_TIMER_HEATPUMP_ON),
            attr(SA.TIMER_ADD_HEAT_GENERATOR_ON, LC.C0068_TIMER_ADD_HEAT_GENERATOR_ON),
            attr(SA.TIMER_SEC_HEAT_GENERATOR_ON, LC.C0069_TIMER_SEC_HEAT_GENERATOR_ON),
            attr(SA.TIMER_NET_INPUT_DELAY, LC.C0070_TIMER_NET_INPUT_DELAY),
            attr(SA.TIMER_SCB_OFF, LC.C0071_TIMER_SCB_OFF),
            attr(SA.TIMER_SCB_ON, LC.C0072_TIMER_SCB_ON),
            attr(SA.TIMER_COMPRESSOR_OFF, LC.C0073_TIMER_COMPRESSOR_OFF),
            attr(SA.TIMER_HC_ADD, LC.C0074_TIMER_HC_ADD),
            attr(SA.TIMER_HC_LESS, LC.C0075_TIMER_HC_LESS),
            attr(SA.TIMER_TDI, LC.C0076_TIMER_TDI),
            attr(SA.TIMER_BLOCK_DHW, LC.C0077_TIMER_BLOCK_DHW),
            attr(SA.TIMER_DEFROST, LC.C0141_TIMER_DEFROST),
            attr(SA.TIMER_HOT_GAS, LC.C0158_TIMER_HOT_GAS),
        ),
    ),
    descr(
        key=SensorKey.STATUS_LINE_1,
        luxtronik_key=LC.C0117_STATUS_LINE_1,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_visible_default=False,
        device_class=SensorDeviceClass.ENUM,
        options=[e.value for e in LuxStatus1Option],
    ),
    descr(
        key=SensorKey.STATUS_LINE_2,
        luxtronik_key=LC.C0118_STATUS_LINE_2,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_visible_default=False,
        device_class=SensorDeviceClass.ENUM,
        # 2: the second line of the error text while in a fault.
        options=["since", "in", "fault"],
    ),
    descr(
        key=SensorKey.STATUS_LINE_3,
        luxtronik_key=LC.C0119_STATUS_LINE_3,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_visible_default=False,
        device_class=SensorDeviceClass.ENUM,
        options=[e.value for e in LuxStatus3Option],
    ),
    descr(
        key=SensorKey.HEAT_SOURCE_INPUT_TEMPERATURE,
        luxtronik_key=LC.C0019_HEAT_SOURCE_INPUT_TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        # -50 is the unwired-sensor reading (a V1.77 L1A without it).
        exists_when=((LC.C0019_HEAT_SOURCE_INPUT_TEMPERATURE, "!= -50.0"),),
    ),
    descr(
        key=SensorKey.OUTDOOR_TEMPERATURE,
        luxtronik_key=LC.C0015_OUTDOOR_TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
    ),
    descr(
        key=SensorKey.OUTDOOR_TEMPERATURE_AVERAGE,
        luxtronik_key=LC.C0016_OUTDOOR_TEMPERATURE_AVERAGE,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        entity_registry_enabled_default=False,
    ),
    descr(
        key=SensorKey.COMPRESSOR1_IMPULSES,
        luxtronik_key=LC.C0057_COMPRESSOR1_IMPULSES,
        state_class=SensorStateClass.TOTAL,
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement="\u2211",
        entity_registry_enabled_default=False,
    ),
    descr(
        key=SensorKey.COMPRESSOR1_OPERATION_HOURS,
        luxtronik_key=LC.C0056_COMPRESSOR1_OPERATION_HOURS,
        state_class=SensorStateClass.TOTAL,
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfTime.HOURS,
        factor=SECOND_TO_HOUR_FACTOR,
        native_precision=2,
    ),
    descr(
        key=SensorKey.COMPRESSOR2_IMPULSES,
        luxtronik_key=LC.C0059_COMPRESSOR2_IMPULSES,
        # Its own counter, not P1010: a single unit with two compressors
        # (L2A407) is no twin but counts here (#957); a single compressor
        # never leaves 0. The hours below are gated the same way.
        exists_when=((LC.C0059_COMPRESSOR2_IMPULSES, "!= 0"),),
        state_class=SensorStateClass.TOTAL,
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement="\u2211",
        entity_registry_enabled_default=False,
    ),
    descr(
        key=SensorKey.COMPRESSOR2_OPERATION_HOURS,
        luxtronik_key=LC.C0058_COMPRESSOR2_OPERATION_HOURS,
        exists_when=((LC.C0058_COMPRESSOR2_OPERATION_HOURS, "!= 0"),),
        state_class=SensorStateClass.TOTAL,
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfTime.HOURS,
        factor=SECOND_TO_HOUR_FACTOR,
        native_precision=2,
    ),
    descr(
        key=SensorKey.OPERATION_HOURS,
        luxtronik_key=LC.C0063_OPERATION_HOURS,
        state_class=SensorStateClass.TOTAL,
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfTime.HOURS,
        factor=SECOND_TO_HOUR_FACTOR,
        native_precision=2,
    ),
    *(
        descr(
            key=SensorKey.HEAT_AMOUNT_COUNTER,
            luxtronik_key=LC.C0154_HEAT_AMOUNT_COUNTER,
            # One of the two counters the user can zero (P1018 is its twin copy):
            # the controller's "since" line
            # resets it and stamps the date (HMD2 manual 83055600, "Wärmemenge
            # abrufen"). TOTAL_INCREASING books that reset as a new meter cycle;
            # the lifetime counters are TOTAL, where a drop is counted as a drop
            # and a brief false reading cancels out instead of re-adding the
            # whole meter to the statistics (#862).
            state_class=SensorStateClass.TOTAL_INCREASING,
            device_class=SensorDeviceClass.ENERGY,
            entity_category=EntityCategory.DIAGNOSTIC,
            native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
            native_precision=1,
            firmware_series=series,
            exists_when=gate,
        )
        for series, gate in _HEAT_AMOUNT_GATES
    ),
    # The firmware copies the heating flow into both C0155 and C0173 (#954).
    # Older series 3 firmware (V3.79, V3.86.1) leaves C0155 at 0, so C0173 is
    # the one to read. Series 1 keeps C0155: a Buderus on B1.52 returns no
    # C0173. So does an unreadable version (series 0).
    descr(
        key=SensorKey.HEAT_AMOUNT_FLOW_RATE,
        luxtronik_key=LC.C0173_HEATING_FLOW_RATE,
        firmware_series=(2, 3, 4),
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.VOLUME_FLOW_RATE,
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfVolumeFlowRateExt.LITER_PER_HOUR,
        native_precision=1,
    ),
    descr(
        key=SensorKey.HEAT_AMOUNT_FLOW_RATE,
        luxtronik_key=LC.C0155_HEAT_AMOUNT_FLOW_RATE,
        firmware_series=(0, 1),
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.VOLUME_FLOW_RATE,
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfVolumeFlowRateExt.LITER_PER_HOUR,
        native_precision=1,
    ),
    descr(
        key=SensorKey.HEAT_SOURCE_FLOW_RATE,
        # Measured, on the newer brine models only. Other brine units get
        # SENSORS_SOURCE_FLOW_ESTIMATE under the same key.
        luxtronik_key=LC.C0272_HEAT_SOURCE_FLOW_RATE,
        exists_when=((LC.C0272_HEAT_SOURCE_FLOW_RATE, f"!= {LUX_NO_VALUE}"),),
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.VOLUME_FLOW_RATE,
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfVolumeFlowRateExt.LITER_PER_HOUR,
        native_precision=1,
    ),
    descr(
        key=SensorKey.HOT_GAS_TEMPERATURE,
        luxtronik_key=LC.C0014_HOT_GAS_TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
    ),
    descr(
        key=SensorKey.SUCTION_COMPRESSOR_TEMPERATURE,
        luxtronik_key=LC.C0176_SUCTION_COMPRESSOR_TEMPERATURE,
        exists_when=_LIN_GATE,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
    ),
    descr(
        key=SensorKey.SUCTION_EVAPORATOR_TEMPERATURE,
        luxtronik_key=LC.C0175_SUCTION_EVAPORATOR_TEMPERATURE,
        # 0 on every brine and second generation inverter unit in the corpus.
        # By model, not by value: outdoors 0.0 is a normal reading. Not seen,
        # taken for their siblings: LW 12, LW V4, LP21V-LP31V, LPI, LP..V_SE.
        exists_when=(
            *_LIN_GATE,
            (
                LC.C0078_MODEL_CODE,
                f"not_in {NON_REVERSING_BRINE_MODELS},{HPGEN2_MODELS}",
            ),
        ),
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
    ),
    descr(
        key=SensorKey.COMPRESSOR_HEATING_TEMPERATURE,
        luxtronik_key=LC.C0177_COMPRESSOR_HEATING_TEMPERATURE,
        exists_when=_COMPRESSOR_HEATER_GATE,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
    ),
    descr(
        key=SensorKey.OVERHEATING_TEMPERATURE,
        luxtronik_key=LC.C0178_OVERHEATING_TEMPERATURE,
        exists_when=_LIN_GATE,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.KELVIN,
    ),
    descr(
        key=SensorKey.OVERHEATING_TARGET_TEMPERATURE,
        luxtronik_key=LC.C0179_OVERHEATING_TARGET_TEMPERATURE,
        exists_when=_LIN_GATE,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.KELVIN,
    ),
    descr(
        key=SensorKey.HIGH_PRESSURE,
        luxtronik_key=LC.C0180_HIGH_PRESSURE,
        exists_when=_LIN_GATE,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.PRESSURE,
        native_unit_of_measurement=UnitOfPressure.BAR,
    ),
    descr(
        key=SensorKey.LOW_PRESSURE,
        luxtronik_key=LC.C0181_LOW_PRESSURE,
        exists_when=_LIN_GATE,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.PRESSURE,
        native_unit_of_measurement=UnitOfPressure.BAR,
    ),
    descr(
        key=SensorKey.ADDITIONAL_HEAT_GENERATOR_OPERATION_HOURS,
        luxtronik_key=LC.C0060_ADDITIONAL_HEAT_GENERATOR_OPERATION_HOURS,
        state_class=SensorStateClass.TOTAL,
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfTime.HOURS,
        factor=SECOND_TO_HOUR_FACTOR,
        native_precision=2,
    ),
    descr(
        key=SensorKey.ADDITIONAL_HEAT_GENERATOR2_OPERATION_HOURS,
        luxtronik_key=LC.C0061_ADDITIONAL_HEAT_GENERATOR2_OPERATION_HOURS,
        state_class=SensorStateClass.TOTAL,
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfTime.HOURS,
        factor=SECOND_TO_HOUR_FACTOR,
        native_precision=2,
    ),
    descr(
        key=SensorKey.ADDITIONAL_HEAT_GENERATOR_ENERGY_P1059,
        luxtronik_key=LP.P1059_ADDITIONAL_HEAT_GENERATOR_AMOUNT_COUNTER,
        state_class=SensorStateClass.TOTAL,
        device_class=SensorDeviceClass.ENERGY,
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        exists_when=((LP.P1059_ADDITIONAL_HEAT_GENERATOR_AMOUNT_COUNTER, "!= 0.0"),),
        # Register unit differs by controller generation - see
        # AUX_HEATER_ENERGY_FACTOR_BY_SERIES for the measurements behind each.
        factor_by_firmware_series=AUX_HEATER_ENERGY_FACTOR_BY_SERIES,
        native_precision=1,
    ),
    descr(
        key=SensorKey.ADDITIONAL_HEAT_GENERATOR_ENERGY_P1140,
        luxtronik_key=LP.P1140_SECOND_HEAT_GENERATOR_AMOUNT_COUNTER,
        state_class=SensorStateClass.TOTAL,
        device_class=SensorDeviceClass.ENERGY,
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        exists_when=((LP.P1140_SECOND_HEAT_GENERATOR_AMOUNT_COUNTER, "!= 0.0"),),
        # Shares 1059's scale, by analogy rather than by measurement: it is
        # the same physical element on the same controller. Giving it its own
        # scale would make a unit's total jump at the handover between the
        # two.
        #
        # The analogy is not worth chasing further: across the diagnostics
        # corpus 1140 counts only on series 3 (six units, V3.88.0 through
        # V3.92.3) and reads exactly 0 on every series-1 and series-2 unit,
        # while the handover itself was watched happening on one MSW4-16
        # during V3.92.1 (0 -> 330 -> 841). So the register starting to count
        # looks like series-3 firmware behaviour rather than something the
        # older lines have yet to do, and `exists_when` keeps the
        # entity from existing at all while it reads 0 - a wrong series-1 or
        # series-2 factor here cannot reach a user unless a generation that
        # has never counted starts to.
        factor_by_firmware_series=AUX_HEATER_ENERGY_FACTOR_BY_SERIES,
        native_precision=1,
        # Despite the name this is not the second heat generator (ZWE2) - it
        # counts the same element as 1059, which stops advancing once this
        # one starts. Neither raw register is the figure a user wants, so
        # both defer to the total below rather than being enabled by
        # default. The key itself must not change: unique_id derives from it,
        # and renaming would orphan existing history. #733
        entity_registry_enabled_default=False,
    ),
    # The analog outputs are per mille of a 10 V full scale, so the library's
    # Voltage datatype (raw / 10) lands on 0-100 and `factor` supplies the
    # remaining tenth: raw 1000 -> 100.0 -> 10.0 V. Removing the factor (as
    # 2026.08.11 briefly did) reports an impossible 100 V; across 45
    # diagnostics dumps AnalogOut1-4 never exceed 100.0 and pile up on
    # 0.0 / 50.0 / 100.0. The analog *inputs* differ - AnalogIn3 reads 3.3 for
    # 3.3 V - which is what made this look like a scaling bug from either
    # side (#729).
    #
    # 0/50/100 is equally round read as percent, so the dumps cannot tell
    # volts from percent here; volts is kept because the controller
    # configures and displays these outputs as a 0-10 V signal. The
    # ventilation fan outputs below share the encoding but not that
    # reasoning, and are percent.
    descr(
        key=SensorKey.ANALOG_OUT1,
        luxtronik_key=LC.C0156_ANALOG_OUT1,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.VOLTAGE,
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        entity_registry_enabled_default=False,
        factor=0.1,
    ),
    descr(
        key=SensorKey.ANALOG_OUT2,
        luxtronik_key=LC.C0157_ANALOG_OUT2,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.VOLTAGE,
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        entity_registry_enabled_default=False,
        factor=0.1,
    ),
    descr(
        key=SensorKey.VENTILATION_SUPPLY_AIR_TEMPERATURE,
        device_key=DeviceKey.ventilation,
        luxtronik_key=LC.C0159_VENTILATION_SUPPLY_AIR_TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
    ),
    # A module can run without an exhaust sensor: two LWC407s (#729, #807)
    # hold this register on the controller's unwired-sensor placeholder 5.0
    # for days while supply air drifts, and the controller's own display
    # never shows the value. The gate is only 5.0 - the formula grammar is
    # one comparison, 0.0 on both channels already means no ventilation
    # device (has_ventilation), and 75.0 has not been seen on this channel.
    # Supply air is not gated: it can genuinely pass through 5.0 after heat
    # recovery on a cold morning, and no unwired supply channel is known.
    descr(
        key=SensorKey.VENTILATION_EXHAUST_AIR_TEMPERATURE,
        device_key=DeviceKey.ventilation,
        luxtronik_key=LC.C0160_VENTILATION_EXHAUST_AIR_TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        exists_when=((LC.C0160_VENTILATION_EXHAUST_AIR_TEMPERATURE, "!= 5.0"),),
    ),
    # VZU/VAB are analog fan outputs, so they carry the modulation level a
    # binary sensor would discard. Same per-mille encoding as the analog
    # outputs above, but reported as percent rather than volts, and without
    # the factor: the value handed out is the undivided register, and #729's
    # controller displays 3.25 V for the 32.5 this integration shows. Labelled
    # V that would read as 32.5 volts - ten times the real output - while as
    # percent it is right, since the same point is 32.5 % of the 10 V scale.
    # Confirmed against that controller's web UI at three operating points
    # (32.5 / 50.0 / 62.5), each matching a configured stage below divided by
    # the unit size. Percent also keeps the number free of an assumed full
    # scale, which volts would not.
    descr(
        key=SensorKey.VENTILATION_SUPPLY_FAN,
        device_key=DeviceKey.ventilation,
        luxtronik_key=LC.C0164_VENTILATION_SUPPLY_FAN,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
    ),
    descr(
        key=SensorKey.VENTILATION_EXHAUST_FAN,
        device_key=DeviceKey.ventilation,
        luxtronik_key=LC.C0165_VENTILATION_EXHAUST_FAN,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
    ),
    # The four configured ventilation stages (DIN 1946-6: humidity
    # protection, reduced, nominal, intensive). The register is the airflow
    # in m3/h with no conversion - both the pinned library and upstream's
    # rewrite type these as Unknown/UINT32, so the raw value is what arrives.
    # #729's LWC407, configured for a 400 m3/h unit, reported 130 / 200 / 250
    # against fan outputs of 32.5 % / 50.0 % / 62.5 % at the same moments:
    # three operating points where stage / unit size lands exactly on the fan
    # output, which per mille of the fan setpoint would not do. Intensive was
    # never observed - that stage is not reachable through the mode parameter
    # on that controller - so it rides on the other three.
    #
    # Still read-only. That is one system, and a `number` entity would have to
    # commit to the scale before writing real airflow into someone's house;
    # a wrong unit on a sensor is a label, a wrong unit on a write is not.
    #
    # Gated on the ventilation device rather than the ID_Visi_Einst_Luf_*
    # flags: those are the same flag family that reads 0 on a working module,
    # which is why gating.has_ventilation ignores them.
    descr(
        key=SensorKey.VENTILATION_STAGE_HUMIDITY_PROTECTION,
        device_key=DeviceKey.ventilation,
        luxtronik_key=LP.P0960_VENTILATION_STAGE_HUMIDITY_PROTECTION,
        entity_category=EntityCategory.DIAGNOSTIC,
        device_class=SensorDeviceClass.VOLUME_FLOW_RATE,
        native_unit_of_measurement=UnitOfVolumeFlowRate.CUBIC_METERS_PER_HOUR,
    ),
    descr(
        key=SensorKey.VENTILATION_STAGE_REDUCED,
        device_key=DeviceKey.ventilation,
        luxtronik_key=LP.P0961_VENTILATION_STAGE_REDUCED,
        entity_category=EntityCategory.DIAGNOSTIC,
        device_class=SensorDeviceClass.VOLUME_FLOW_RATE,
        native_unit_of_measurement=UnitOfVolumeFlowRate.CUBIC_METERS_PER_HOUR,
    ),
    descr(
        key=SensorKey.VENTILATION_STAGE_NOMINAL,
        device_key=DeviceKey.ventilation,
        luxtronik_key=LP.P0962_VENTILATION_STAGE_NOMINAL,
        entity_category=EntityCategory.DIAGNOSTIC,
        device_class=SensorDeviceClass.VOLUME_FLOW_RATE,
        native_unit_of_measurement=UnitOfVolumeFlowRate.CUBIC_METERS_PER_HOUR,
    ),
    descr(
        key=SensorKey.VENTILATION_STAGE_INTENSIVE,
        device_key=DeviceKey.ventilation,
        luxtronik_key=LP.P0963_VENTILATION_STAGE_INTENSIVE,
        entity_category=EntityCategory.DIAGNOSTIC,
        device_class=SensorDeviceClass.VOLUME_FLOW_RATE,
        native_unit_of_measurement=UnitOfVolumeFlowRate.CUBIC_METERS_PER_HOUR,
    ),
    descr(
        key=SensorKey.CURRENT_HEAT_OUTPUT,
        luxtronik_key=LC.C0257_CURRENT_HEAT_OUTPUT,
        exists_when=((LC.C0257_CURRENT_HEAT_OUTPUT, "exists"),),
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.POWER,
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfPower.WATT,
        native_precision=0,
    ),
    descr(
        key=SensorKey.PUMP_FREQUENCY,
        luxtronik_key=LC.C0231_PUMP_FREQUENCY,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.FREQUENCY,
        native_unit_of_measurement=UnitOfFrequency.HERTZ,
        # The compressor speed: Hz on MSW brine inverters, rpm on air-source
        # ones, which get the rpm sensor below instead. A reading in rpm is
        # still converted, so an inverter of unknown kind keeps one unit (#863).
        rpm_above=300,
        native_precision=1,
        # Inverters that are not air-source: C0238 (maximum compressor
        # frequency) is 0 on every fixed-speed unit in the corpus and stays
        # set while its brine inverters idle; P0975 reads 0 on every brine
        # inverter, 2 on every air one. `!= 2` rather than `== 0`, so an
        # unseen P0975 value still gets this sensor.
        exists_when=(
            (LC.C0238_COMPRESSOR_FREQUENCY_MAX, "> 0"),
            (LP.P0975_HEAT_SOURCE_MEDIUM, "!= 2"),
        ),
    ),
    descr(
        key=SensorKey.COMPRESSOR_SPEED,
        luxtronik_key=LC.C0231_PUMP_FREQUENCY,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=REVOLUTIONS_PER_MINUTE,
        # The same register as read on air-source inverters: rpm, as their
        # display shows it (#863). No conversion - the gate decides the unit,
        # and a low reading on a start ramp must not be taken for Hz.
        native_precision=0,
        # Known air inverters by model, whatever the compressor is doing: an
        # idle LP8V reads C0238 = 0, so a start while idle used to miss the
        # sensor for the whole session (#881). P0975 is a setting, not a
        # state, and keeps this exclusive with the frequency sensor.
        exists_when=(
            (LC.C0078_MODEL_CODE, f"in {AIR_INVERTER_MODELS}"),
            (LP.P0975_HEAT_SOURCE_MEDIUM, "== 2"),
        ),
    ),
    descr(
        key=SensorKey.COMPRESSOR_SPEED,
        luxtronik_key=LC.C0231_PUMP_FREQUENCY,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=REVOLUTIONS_PER_MINUTE,
        native_precision=0,
        # The air inverters not confirmed yet. Listed rather than "any other
        # model", so the cleanup can remove the sensor from a brine or
        # fixed-speed unit that had it while its model code was unknown. Shares
        # the key with the one above: a known model must match only one.
        exists_when=(
            (LC.C0078_MODEL_CODE, f"in {OTHER_AIR_INVERTER_MODELS}"),
            (LC.C0238_COMPRESSOR_FREQUENCY_MAX, "> 0"),
            (LP.P0975_HEAT_SOURCE_MEDIUM, "== 2"),
        ),
    ),
    # The compressor speed target, C0236 (#910): the same unit as C0231, so
    # rpm on air inverters, gated like the rpm sensor above. The firmware
    # fills 236-238 from the same compressor-speed converter.
    descr(
        key=SensorKey.COMPRESSOR_SPEED_TARGET,
        luxtronik_key=LC.C0236_COMPRESSOR_SPEED_TARGET,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=REVOLUTIONS_PER_MINUTE,
        native_precision=0,
        exists_when=((LC.C0078_MODEL_CODE, f"in {AIR_INVERTER_MODELS}"),),
    ),
    # The refrigerant circuit of an air inverter (#910). 232/233 are the
    # saturation temperatures at low and high pressure (firmware
    # LIN_Temperatur_ND / _HD): R290 at the gauge pressures C0181/C0180 give
    # them on an LP5V and an LP11V. They are filled while the compressor runs,
    # so an idle unit shows the last or an unrelated value. 249/250 are the
    # liquid-line sensors TFL1/TFL2, fitted per model. All in tenths.
    descr(
        key=SensorKey.EVAPORATION_TEMPERATURE,
        luxtronik_key=LC.C0232_EVAPORATION_TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        factor=0.1,
        native_precision=1,
        entity_category=EntityCategory.DIAGNOSTIC,
        exists_when=((LC.C0078_MODEL_CODE, f"in {AIR_INVERTER_MODELS}"),),
    ),
    descr(
        key=SensorKey.CONDENSATION_TEMPERATURE,
        luxtronik_key=LC.C0233_CONDENSATION_TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        factor=0.1,
        native_precision=1,
        entity_category=EntityCategory.DIAGNOSTIC,
        exists_when=((LC.C0078_MODEL_CODE, f"in {AIR_INVERTER_MODELS}"),),
    ),
    descr(
        key=SensorKey.LIQUID_LINE_TEMPERATURE_1,
        luxtronik_key=LC.C0249_LIQUID_LINE_TEMPERATURE_1,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        factor=0.1,
        native_precision=1,
        entity_category=EntityCategory.DIAGNOSTIC,
        exists_when=((LC.C0078_MODEL_CODE, f"in {_TFL1_MODELS}"),),
    ),
    descr(
        key=SensorKey.LIQUID_LINE_TEMPERATURE_2,
        luxtronik_key=LC.C0250_LIQUID_LINE_TEMPERATURE_2,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        factor=0.1,
        native_precision=1,
        entity_category=EntityCategory.DIAGNOSTIC,
        exists_when=((LC.C0078_MODEL_CODE, f"in {_TFL2_MODELS}"),),
    ),
    # The flow (Vorlauf) target the controller steers for, firmware global
    # TVL_Soll (#910). It reads on series-3 brine units too; air inverters
    # only for now, like the rest of #910.
    descr(
        key=SensorKey.FLOW_IN_TEMPERATURE_TARGET,
        luxtronik_key=LC.C0189_FLOW_IN_TEMPERATURE_TARGET,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        native_precision=1,
        exists_when=((LC.C0078_MODEL_CODE, f"in {AIR_INVERTER_MODELS}"),),
    ),
    # The heat-source fan of an air unit (#874), C0184. Non-zero in the corpus
    # only on air inverters, 0 on every brine and fixed-speed unit, hence the
    # compressor-speed gate. The library types it rpm, but what it holds
    # depends on the fan, so it is split by model (C0078):
    # - rpm, confirmed against the display on an LP11V (311 vs 310 rpm) and an
    #   LW SEC 2 (600 vs 600 rpm) and an LW 8 (490 vs 489 rpm), the LP11V
    #   taken for its LP*V siblings and the LW 8 for the LW 12: enabled by
    #   default.
    # - LD9V: the fan's 2-10 V control signal in 0.1 V, as its display shows
    #   it (59 = 5.9 V running, 5 = 0.5 V idle or defrosting): own sensor.
    # - any other air inverter: rpm as the library says, unconfirmed, so
    #   disabled by default. It shares the `fan_speed` key with
    #   the confirmed one - the gates exclude each other - so confirming a model
    #   only adds its code and name to _FAN_RPM_MODELS and keeps the entity ID.
    #   Listed air inverters get it by model alone, as an idle LW 8 reads
    #   C0238 = 0 (#913); only OTHER_AIR_INVERTER_MODELS need C0238 as well.
    # An unknown code (C0078 None) matches them all: it gets the first rpm one
    # (`active_descriptions` keeps one per key) next to the control signal.
    descr(
        key=SensorKey.FAN_SPEED,
        luxtronik_key=LC.C0184_FAN_SPEED,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=REVOLUTIONS_PER_MINUTE,
        native_precision=0,
        exists_when=((LC.C0078_MODEL_CODE, f"in {_FAN_RPM_MODELS}"),),
    ),
    descr(
        key=SensorKey.FAN_SPEED,
        luxtronik_key=LC.C0184_FAN_SPEED,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=REVOLUTIONS_PER_MINUTE,
        native_precision=0,
        entity_registry_enabled_default=False,
        # A listed model is an air inverter, so unlike the compressor speed
        # no P0975 check: there is no Hz counterpart to stay exclusive with.
        exists_when=(
            (LC.C0078_MODEL_CODE, f"in {AIR_INVERTER_MODELS}"),
            (LC.C0078_MODEL_CODE, f"not_in {_FAN_RPM_MODELS},{_FAN_VOLT_MODELS}"),
        ),
    ),
    descr(
        key=SensorKey.FAN_SPEED,
        luxtronik_key=LC.C0184_FAN_SPEED,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=REVOLUTIONS_PER_MINUTE,
        native_precision=0,
        entity_registry_enabled_default=False,
        exists_when=(
            (LC.C0078_MODEL_CODE, f"in {OTHER_AIR_INVERTER_MODELS}"),
            (LC.C0238_COMPRESSOR_FREQUENCY_MAX, "> 0"),
            (LP.P0975_HEAT_SOURCE_MEDIUM, "== 2"),
        ),
    ),
    descr(
        key=SensorKey.FAN_CONTROL_SIGNAL,
        luxtronik_key=LC.C0184_FAN_SPEED,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.VOLTAGE,
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        factor=0.1,
        native_precision=1,
        entity_registry_enabled_default=False,
        exists_when=((LC.C0078_MODEL_CODE, f"in {_FAN_VOLT_MODELS}"),),
    ),
    descr(
        key=SensorKey.PUMP_FLOW_DELTA_TARGET,
        luxtronik_key=LC.C0239_PUMP_FLOW_DELTA_TARGET,
        firmware_series=FIRMWARE_SERIES_3_AND_4,
        exists_when=_MAX_IO_BOARD,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.KELVIN,
        factor=0.1,
        entity_registry_enabled_default=False,
    ),
    descr(
        key=SensorKey.PUMP_FLOW_DELTA,
        luxtronik_key=LC.C0240_PUMP_FLOW_DELTA,
        firmware_series=FIRMWARE_SERIES_3_AND_4,
        exists_when=_MAX_IO_BOARD,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.KELVIN,
        factor=0.1,
        entity_registry_enabled_default=False,
    ),
    # The two pump PWM signals (#510), both typed Percent2 (a pass-through).
    # C0183 comes from one of two boards (firmware collectCurrentValues): the
    # HZIO board, in tenths of a percent, or - overwriting it - the MAX-IO
    # board, in percent, which then also fills C0241. On series 3 the air
    # units have the HZIO board (up to 708 with C0241 = 0; an LP5V read 309
    # while its display showed 30.9 %, #910) and so do the newer brine models
    # (an SP6V read 608 against 61.2 % on its display, #965); the other brine
    # units stay within 0-100 alongside C0241. So `pump_pwm` is three
    # descriptions with exclusive gates. Series 4 computes it the same way
    # (V4.81.3); series 1 and 2 never write it and get none.
    # The pump differs too: the MAX-IO value is the brine pump's (next to the
    # VBO spread), the HZIO one the heating pump's ("Heizungspumpe" on the
    # LP5V's display, "Steuerung HUP" on the SP6V's), so the HZIO
    # descriptions carry their own name. Those two start enabled: a user
    # looked for this value and missed the disabled sensor (#965).
    descr(
        key=SensorKey.PUMP_PWM,
        luxtronik_key=LC.C0183_PUMP_PWM,
        translation_key_name="heating_pump_pwm",
        firmware_series=FIRMWARE_SERIES_3_AND_4,
        exists_when=((LP.P0975_HEAT_SOURCE_MEDIUM, "== 2"),),
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        factor=0.1,
        native_precision=1,
    ),
    descr(
        key=SensorKey.PUMP_PWM,
        luxtronik_key=LC.C0183_PUMP_PWM,
        translation_key_name="heating_pump_pwm",
        firmware_series=FIRMWARE_SERIES_3_AND_4,
        exists_when=(
            (LP.P0975_HEAT_SOURCE_MEDIUM, "!= 2"),
            (LC.C0078_MODEL_CODE, f"in {HPGEN2_BRINE_MODELS}"),
        ),
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        factor=0.1,
        native_precision=1,
    ),
    descr(
        key=SensorKey.PUMP_PWM,
        luxtronik_key=LC.C0183_PUMP_PWM,
        firmware_series=FIRMWARE_SERIES_3_AND_4,
        exists_when=_MAX_IO_BOARD,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        entity_registry_enabled_default=False,
    ),
    # The heating pump's signal on a MAX-IO unit. On the MSW inverters it
    # starts enabled, like its HZIO counterpart above. On the other brine units
    # it starts disabled: an MSW 12, 14 and 30 read 0 with the pump running, an
    # MSW 10 read 100 (one dump each, #965).
    descr(
        key=SensorKey.CIRCULATION_PUMP_PWM,
        luxtronik_key=LC.C0241_CIRCULATION_PUMP_PWM,
        firmware_series=FIRMWARE_SERIES_3_AND_4,
        exists_when=(
            *_MAX_IO_BOARD,
            (LC.C0078_MODEL_CODE, f"in {MSW_INVERTER_MODELS}"),
        ),
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
    ),
    descr(
        key=SensorKey.CIRCULATION_PUMP_PWM,
        luxtronik_key=LC.C0241_CIRCULATION_PUMP_PWM,
        firmware_series=FIRMWARE_SERIES_3_AND_4,
        exists_when=(
            *_MAX_IO_BOARD,
            (LC.C0078_MODEL_CODE, f"not_in {MSW_INVERTER_MODELS}"),
        ),
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        entity_registry_enabled_default=False,
    ),
    descr(
        key=SensorKey.CIRCULATION_PUMP_DELTA_TARGET,
        luxtronik_key=LC.C0242_CIRCULATION_PUMP_DELTA_TARGET,
        firmware_series=FIRMWARE_SERIES_3_AND_4,
        exists_when=_MAX_IO_BOARD,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.KELVIN,
        factor=0.1,
        entity_registry_enabled_default=False,
    ),
    descr(
        key=SensorKey.CIRCULATION_PUMP_DELTA,
        luxtronik_key=LC.C0243_CIRCULATION_PUMP_DELTA,
        firmware_series=FIRMWARE_SERIES_3_AND_4,
        exists_when=_MAX_IO_BOARD,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.KELVIN,
        factor=0.1,
        entity_registry_enabled_default=False,
    ),
    descr(
        key=SensorKey.HEAT_SOURCE_OUTPUT_TEMPERATURE,
        luxtronik_key=LC.C0020_HEAT_SOURCE_OUTPUT_TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        exists_when=((LC.C0020_HEAT_SOURCE_OUTPUT_TEMPERATURE, "!= -50.0"),),
    ),
    descr(
        key=SensorKey.ERROR_REASON,
        luxtronik_key=LC.C0100_ERROR_REASON,
        extra_attributes=(
            attr(SA.TIMESTAMP, LC.C0095_ERROR_TIME),
            attr(SA.CODE, LC.C0100_ERROR_REASON),
            attr(SA.CAUSE, LC.C0100_ERROR_REASON),
            attr(SA.REMEDY, LC.C0100_ERROR_REASON),
        ),
    ),
    descr(
        key=SensorKey.CURRENT_POWER_CONSUMPTION,
        luxtronik_key=LC.C0268_CURRENT_POWER_CONSUMPTION,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.POWER,
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfPower.WATT,
        native_precision=0,
    ),
    descr(
        key=SensorKey.LAST_DEFROST,
        luxtronik_key=LP.P1119_LAST_DEFROST_TIMESTAMP,
        device_class=SensorDeviceClass.TIMESTAMP,
        # The gate is the None check in `entity_active`: the datatype decodes a raw
        # 0 (never defrosted, brine unit, pre-V3 firmware) to None, the same as a
        # register the controller did not return. The formula's only job is
        # to route through that branch - the comparison itself never runs
        # numerically on a datetime and is always True there.
        exists_when=((LP.P1119_LAST_DEFROST_TIMESTAMP, "!= 0"),),
    ),
    # C0141 counts down to the next defrost; the web interface shows it as a
    # "defrost demand" percentage (#882). It idles at 10800 s (3 h) on every
    # series-3 air inverter in the corpus, but at 2700 s on series-1 LWC/L2A
    # units, so the span is only known on series 3. Whether the web
    # interface reaches 100 % exactly at 0 is unconfirmed.
    descr(
        key=SensorKey.DEFROST_DEMAND,
        luxtronik_key=LC.C0141_TIMER_DEFROST,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        countdown_percent_of=10800,
        native_precision=0,
        extra_attributes=(
            attr(
                SA.REMAINING_TIME, LC.C0141_TIMER_DEFROST, SensorAttrFormat.HOUR_MINUTE
            ),
        ),
        firmware_series=(3,),
        exists_when=((LC.C0078_MODEL_CODE, f"in {AIR_INVERTER_MODELS}"),),
    ),
    # endregion Main heatpump
    # region Heating
    descr(
        key=SensorKey.FLOW_IN_TEMPERATURE,
        luxtronik_key=LC.C0010_FLOW_IN_TEMPERATURE,
        device_key=DeviceKey.heating,
        entity_category=None,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        extra_attributes=(
            attr(
                SA.MAX_ALLOWED,
                LP.P0149_FLOW_IN_TEMPERATURE_MAX_ALLOWED,
                SensorAttrFormat.CELSIUS_TENTH,
            ),
        ),
    ),
    descr(
        key=SensorKey.FLOW_IN_CIRCUIT1_TEMPERATURE,
        luxtronik_key=LC.C0021_FLOW_IN_CIRCUIT1_TEMPERATURE,
        device_key=DeviceKey.mixing_circuit_1,
        entity_category=None,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        exists_when=((LP.P0042_MIXING_CIRCUIT1_TYPE, MK_CONFIGURED_TYPES),),
    ),
    descr(
        key=SensorKey.FLOW_IN_CIRCUIT2_TEMPERATURE,
        luxtronik_key=LC.C0024_FLOW_IN_CIRCUIT2_TEMPERATURE,
        device_key=DeviceKey.mixing_circuit_2,
        entity_category=None,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        exists_when=((LP.P0130_MIXING_CIRCUIT2_TYPE, MK_CONFIGURED_TYPES),),
    ),
    descr(
        key=SensorKey.FLOW_IN_CIRCUIT3_TEMPERATURE,
        luxtronik_key=LC.C0137_FLOW_IN_CIRCUIT3_TEMPERATURE,
        device_key=DeviceKey.mixing_circuit_3,
        entity_category=None,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        exists_when=((LP.P0780_MIXING_CIRCUIT3_TYPE, MK_CONFIGURED_TYPES),),
    ),
    descr(
        key=SensorKey.FLOW_IN_CIRCUIT1_TARGET_TEMPERATURE,
        luxtronik_key=LC.C0022_FLOW_IN_CIRCUIT1_TARGET_TEMPERATURE,
        device_key=DeviceKey.mixing_circuit_1,
        entity_category=None,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        exists_when=((LP.P0042_MIXING_CIRCUIT1_TYPE, MK_CONFIGURED_TYPES),),
    ),
    descr(
        key=SensorKey.FLOW_IN_CIRCUIT2_TARGET_TEMPERATURE,
        luxtronik_key=LC.C0025_FLOW_IN_CIRCUIT2_TARGET_TEMPERATURE,
        device_key=DeviceKey.mixing_circuit_2,
        entity_category=None,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        exists_when=((LP.P0130_MIXING_CIRCUIT2_TYPE, MK_CONFIGURED_TYPES),),
    ),
    descr(
        key=SensorKey.FLOW_IN_CIRCUIT3_TARGET_TEMPERATURE,
        luxtronik_key=LC.C0136_FLOW_IN_CIRCUIT3_TARGET_TEMPERATURE,
        device_key=DeviceKey.mixing_circuit_3,
        entity_category=None,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        exists_when=((LP.P0780_MIXING_CIRCUIT3_TYPE, MK_CONFIGURED_TYPES),),
    ),
    descr(
        key=SensorKey.FLOW_OUT_TEMPERATURE,
        luxtronik_key=LC.C0011_FLOW_OUT_TEMPERATURE,
        device_key=DeviceKey.heating,
        entity_category=None,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
    ),
    descr(
        key=SensorKey.FLOW_OUT_TEMPERATURE_TARGET,
        luxtronik_key=LC.C0012_FLOW_OUT_TEMPERATURE_TARGET,
        device_key=DeviceKey.heating,
        entity_category=None,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        extra_attributes=(
            attr(
                SA.SWITCH_GAP,
                LC.C0011_FLOW_OUT_TEMPERATURE,
                SensorAttrFormat.SWITCH_GAP,
            ),
        ),
    ),
    descr(
        key=SensorKey.OPERATION_HOURS_HEATING,
        luxtronik_key=LC.C0064_OPERATION_HOURS_HEATING,
        device_key=DeviceKey.heating,
        state_class=SensorStateClass.TOTAL,
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfTime.HOURS,
        factor=SECOND_TO_HOUR_FACTOR,
        native_precision=2,
    ),
    *(
        descr(
            key=SensorKey.HEAT_AMOUNT_HEATING,
            luxtronik_key=LC.C0151_HEAT_AMOUNT_HEATING,
            device_key=DeviceKey.heating,
            state_class=SensorStateClass.TOTAL,
            device_class=SensorDeviceClass.ENERGY,
            entity_category=EntityCategory.DIAGNOSTIC,
            native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
            native_precision=1,
            firmware_series=series,
            exists_when=gate,
        )
        for series, gate in _HEAT_AMOUNT_GATES
    ),
    descr(
        key=SensorKey.HEAT_ENERGY_INPUT,
        luxtronik_key=LP.P1136_HEAT_ENERGY_INPUT,
        device_key=DeviceKey.heating,
        state_class=SensorStateClass.TOTAL,
        device_class=SensorDeviceClass.ENERGY,
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        native_precision=2,
        # 0.01 kWh raw unit, applied by the Energy2 datatype this parameter is
        # registered with in lux_overrides - hence no factor. Scale measured
        # against the heat-quantity calculations in #734.
        # A lifetime counter: 0.0 means the controller never counts it. No
        # V4.81.3 code fills it, and the series 1 units seen run the save
        # routine but stay at 0.0 (their electricity model gives nothing).
        exists_when=((LP.P1136_HEAT_ENERGY_INPUT, "!= 0.0"),),
    ),
    descr(
        key=SensorKey.FLOW_OUT_TEMPERATURE_EXTERNAL,
        luxtronik_key=LC.C0013_FLOW_OUT_TEMPERATURE_EXTERNAL,
        device_key=DeviceKey.heating,
        entity_category=None,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        # 5.0 is the reading with no sensor connected (26 of 43 corpus units;
        # the other 17 read a real temperature). 0.0 was never seen here.
        exists_when=((LC.C0013_FLOW_OUT_TEMPERATURE_EXTERNAL, "!= 5.0"),),
    ),
    descr(
        key=SensorKey.EXTERNAL_ENERGY_SOURCE_TEMPERATURE,
        luxtronik_key=LC.C0028_EXTERNAL_ENERGY_SOURCE_TEMPERATURE,
        device_key=DeviceKey.heating,
        entity_category=None,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        # 0.0 and 5.0 are what every corpus unit reads with no sensor
        # connected. 75.0, a placeholder on other channels, was never seen here
        # and is a plausible buffer tank temperature (#977).
        exists_when=((LC.C0028_EXTERNAL_ENERGY_SOURCE_TEMPERATURE, "not_in 0.0,5.0"),),
    ),
    descr(
        key=SensorKey.ROOM_THERMOSTAT_TEMPERATURE,
        luxtronik_key=LC.C0227_ROOM_THERMOSTAT_TEMPERATURE,
        device_key=DeviceKey.heating,
        entity_category=None,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        # Only with a room thermostat fitted (P0033 != 0 = none). V0122 is no
        # use here: it gates the settings-menu entry, not the device, and
        # reads 1 on all 29 corpus units, including the 24 with P0033 = 0
        # whose C0227/C0228 then sit at 0.0 forever. The RFV types (1-3) are
        # analogue dials that may read 0.0 too; no RFV unit to confirm it.
        exists_when=((LP.P0033_ROOM_THERMOSTAT_TYPE, "!= 0"),),
    ),
    descr(
        key=SensorKey.ROOM_THERMOSTAT_TEMPERATURE_TARGET,
        luxtronik_key=LC.C0228_ROOM_THERMOSTAT_TEMPERATURE_TARGET,
        device_key=DeviceKey.heating,
        entity_category=None,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        exists_when=((LP.P0033_ROOM_THERMOSTAT_TYPE, "!= 0"),),
    ),
    # endregion Heating
    # region Domestic water
    descr(
        key=SensorKey.DHW_TEMPERATURE,
        luxtronik_key=LC.C0017_DHW_TEMPERATURE,
        device_key=DeviceKey.domestic_water,
        entity_category=None,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
    ),
    # The controller's own "Warmwasser-Soll": the target it heats to, including
    # any Smart Grid / PV raise on top of the setpoint (#850). How the firmware
    # gets there depends on the series, not only the version:
    # - series 3 from minor 90.1: min(P0002, P0105) plus that raise;
    # - series 1 and 2, 90.1 included: the applied P0002 plus that raise
    #   (series 2 tested on V2.90.1, 2026-12-02; series 1 is the same build,
    #   untested).
    # Both are, per the firmware analysis, the target the compressor works
    # towards, so the sensor stays on for every series from 90.1 (decided in
    # the review of #911). Both differ from the P0105 the DHW entities show
    # whenever Deckung WP has dropped. On series 1 and 2 the 90.1 gate is where
    # the sensor started, not a known change in meaning; whether to extend it
    # to older firmware is open. See DHW_TARGET_REGISTERS.md.
    descr(
        key=SensorKey.DHW_TARGET_TEMPERATURE_CONTROLLER,
        luxtronik_key=LC.C0018_DHW_TARGET_TEMPERATURE_CONTROLLER,
        device_key=DeviceKey.domestic_water,
        entity_category=None,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        min_firmware_version_minor=Version("90.1"),
    ),
    descr(
        key=SensorKey.DHW_OPERATION_HOURS,
        luxtronik_key=LC.C0065_OPERATION_HOURS_DHW,
        device_key=DeviceKey.domestic_water,
        entity_category=EntityCategory.DIAGNOSTIC,
        state_class=SensorStateClass.TOTAL,
        native_unit_of_measurement=UnitOfTime.HOURS,
        factor=SECOND_TO_HOUR_FACTOR,
        native_precision=2,
    ),
    *(
        descr(
            key=SensorKey.DHW_HEAT_AMOUNT,
            luxtronik_key=LC.C0152_DHW_HEAT_AMOUNT,
            device_key=DeviceKey.domestic_water,
            state_class=SensorStateClass.TOTAL,
            device_class=SensorDeviceClass.ENERGY,
            entity_category=EntityCategory.DIAGNOSTIC,
            native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
            native_precision=1,
            firmware_series=series,
            exists_when=gate,
        )
        for series, gate in _HEAT_AMOUNT_GATES
    ),
    descr(
        key=SensorKey.DHW_ENERGY_INPUT,
        luxtronik_key=LP.P1137_DHW_ENERGY_INPUT,
        device_key=DeviceKey.domestic_water,
        state_class=SensorStateClass.TOTAL,
        device_class=SensorDeviceClass.ENERGY,
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        native_precision=2,
        # 0.01 kWh raw unit, applied by the Energy2 datatype (see 1136 above).
        # Only once it counts, as P1136 above.
        exists_when=((LP.P1137_DHW_ENERGY_INPUT, "!= 0.0"),),
    ),
    descr(
        key=SensorKey.SOLAR_COLLECTOR_TEMPERATURE,
        luxtronik_key=LC.C0026_SOLAR_COLLECTOR_TEMPERATURE,
        device_key=DeviceKey.solar,
        entity_category=None,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
    ),
    descr(
        key=SensorKey.SOLAR_BUFFER_TEMPERATURE,
        luxtronik_key=LC.C0027_SOLAR_BUFFER_TEMPERATURE,
        device_key=DeviceKey.solar,
        entity_category=None,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
    ),
    descr(
        key=SensorKey.OPERATION_HOURS_SOLAR,
        luxtronik_key=LP.P0882_SOLAR_OPERATION_HOURS,
        device_key=DeviceKey.solar,
        state_class=SensorStateClass.TOTAL,
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfTime.HOURS,
        factor=SECOND_TO_HOUR_FACTOR,
        native_precision=2,
    ),
    # endregion Domestic water
    # region Cooling
    descr(
        key=SensorKey.OPERATION_HOURS_COOLING,
        luxtronik_key=LC.C0066_OPERATION_HOURS_COOLING,
        device_key=DeviceKey.cooling,
        state_class=SensorStateClass.TOTAL,
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfTime.HOURS,
        factor=SECOND_TO_HOUR_FACTOR,
        native_precision=2,
    ),
    descr(
        key=SensorKey.COOLING_ENERGY_INPUT,
        luxtronik_key=LP.P1139_COOLING_ENERGY_INPUT,
        device_key=DeviceKey.cooling,
        state_class=SensorStateClass.TOTAL,
        device_class=SensorDeviceClass.ENERGY,
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        native_precision=2,
        # 0.01 kWh raw unit, applied by the Energy2 datatype (see 1136 above).
        # It read 0.0 on every unit examined in #734, so its scale rested on
        # its three siblings until #752 measured it: 83272 counts against
        # 832.7 kWh on the controller's own page.
        #
        # Gated for the same reason as 1135 below - the two move together, and
        # on most cooling units neither one does.
        exists_when=((LP.P1139_COOLING_ENERGY_INPUT, "!= 0.0"),),
    ),
    descr(
        key=SensorKey.COOLING_HEAT_AMOUNT,
        luxtronik_key=LP.P1135_COOLING_HEAT_AMOUNT,
        device_key=DeviceKey.cooling,
        state_class=SensorStateClass.TOTAL,
        device_class=SensorDeviceClass.ENERGY,
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        native_precision=2,
        # The cooling half of the heat-quantity family, and the counterpart of
        # 1139 above: the controller carries one on each of its Energie and
        # Gebruikte energie pages. 0.01 kWh raw unit, applied by the Energy2
        # datatype and measured on the #752 LD5, whose Energie page read
        # 4103.8 kWh against 410381 counts at the moment of the dump. Two
        # series-3 units in the diagnostics corpus put the same scale beyond a
        # factor of ten - see test_implied_cooling_power_is_physical - which is
        # why this register, unlike 1059, needs no per-series split.
        #
        # It sat as Unknown_Parameter_1135 because a unit that never cools
        # reads 0 there.
        #
        # Having the cooling device is not enough to have these counters: of
        # the 11 units in the diagnostics corpus with cooling operating hours,
        # 8 read exactly 0 in both 1135 and 1139, one of them after 10647
        # hours of cooling. Only units whose heat-source outlet sensor is
        # absent (TWA -50, so no passive-cooling circuit) were seen counting,
        # which fits the two registers measuring active cooling only - though
        # the dumps cannot prove that mechanism, only the pattern. Without the
        # formula most cooling installations gain two permanently-zero
        # entities.
        #
        # The cost is that a unit which starts cooling later needs a reload
        # before the entities appear, since entity_active is evaluated at
        # setup. That is the same trade the pool counters make, and it buys
        # the majority case.
        exists_when=((LP.P1135_COOLING_HEAT_AMOUNT, "!= 0.0"),),
    ),
    # endregion Cooling
    # region Pool
    #
    # The controller reports pool heat and pool energy the same way it reports
    # them for heating and DHW, but neither half was ever exposed: a unit
    # without a pool reads 0.0 in both registers, and no diagnostics dump from
    # a unit with one had been examined until #752.
    descr(
        key=SensorKey.POOL_HEAT_AMOUNT,
        luxtronik_key=LC.C0153_POOL_HEAT_AMOUNT,
        device_key=DeviceKey.heatpump,
        state_class=SensorStateClass.TOTAL,
        device_class=SensorDeviceClass.ENERGY,
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        native_precision=1,
        # 0.1 kWh, like its siblings 151 and 152 - the library's Energy
        # datatype is the whole conversion. Confirmed on the #752 unit, whose
        # controller page read 4364.1 kWh at the moment of the dump.
        exists_when=((LC.C0153_POOL_HEAT_AMOUNT, "!= 0.0"),),
    ),
    # Compressor 2 of a twin (master/slave) unit. Calculations 151-154 above
    # count compressor 1 only - on the #782 LD7 they equal 854/878/852 / 100
    # exactly, and the controller shows each compressor on its own page - so
    # these are not part of the figures above. Every single unit returns
    # 1015-1018 reading 0, the two-compressor L2A407 too (#957), so they
    # exist only where P1010 says twin. Two decimals, as for the other
    # 0.01 kWh counters (1135-1139). #815
    descr(
        key=SensorKey.HEAT_AMOUNT_HEATING_COMPRESSOR_2,
        luxtronik_key=LP.P1015_HEAT_AMOUNT_HEATING_2,
        device_key=DeviceKey.heating,
        state_class=SensorStateClass.TOTAL,
        device_class=SensorDeviceClass.ENERGY,
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        native_precision=2,
        exists_when=((LP.P1010_IS_TWIN, "!= 0"),),
    ),
    descr(
        key=SensorKey.DHW_HEAT_AMOUNT_COMPRESSOR_2,
        luxtronik_key=LP.P1016_DHW_HEAT_AMOUNT_2,
        device_key=DeviceKey.domestic_water,
        state_class=SensorStateClass.TOTAL,
        device_class=SensorDeviceClass.ENERGY,
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        native_precision=2,
        exists_when=((LP.P1010_IS_TWIN, "!= 0"),),
    ),
    descr(
        key=SensorKey.POOL_HEAT_AMOUNT_COMPRESSOR_2,
        luxtronik_key=LP.P1017_POOL_HEAT_AMOUNT_2,
        device_key=DeviceKey.heatpump,
        state_class=SensorStateClass.TOTAL,
        device_class=SensorDeviceClass.ENERGY,
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        native_precision=2,
        # Its own register, like 153: a twin without a pool reads 0 here, and
        # so does every single unit, so this one gate covers both. Unmeasured -
        # the only twin seen has no pool - but it is the same family as 1015.
        exists_when=((LP.P1017_POOL_HEAT_AMOUNT_2, "!= 0.0"),),
    ),
    descr(
        key=SensorKey.HEAT_AMOUNT_COUNTER_COMPRESSOR_2,
        luxtronik_key=LP.P1018_HEAT_AMOUNT_COUNTER_2,
        # Resettable like calculation 154: see the note there.
        state_class=SensorStateClass.TOTAL_INCREASING,
        device_class=SensorDeviceClass.ENERGY,
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        native_precision=2,
        exists_when=((LP.P1010_IS_TWIN, "!= 0"),),
    ),
    descr(
        key=SensorKey.POOL_ENERGY_INPUT,
        luxtronik_key=LP.P1138_POOL_ENERGY_INPUT,
        # There is no pool device, so this sits on the heat pump itself
        # alongside the other whole-unit counters.
        device_key=DeviceKey.heatpump,
        state_class=SensorStateClass.TOTAL,
        device_class=SensorDeviceClass.ENERGY,
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        native_precision=2,
        # 0.01 kWh raw unit, applied by the Energy2 datatype (see 1136 above),
        # measured on the unit in #752: 113191 counts against 1131.9 kWh on
        # the controller's own page, read at the same moment.
        #
        # Deliberately not gated on ID_Visi_Schwimmbad: that flag reads 0 on
        # the very unit whose pool counter is populated, so it would hide the
        # sensor from exactly the installations that have one. A machine
        # without a pool reads 0.0 here, which is also why the register went
        # unidentified for so long.
        exists_when=((LP.P1138_POOL_ENERGY_INPUT, "!= 0.0"),),
    ),
    # endregion Pool
]

# region Heat source flow, estimated
# For brine and water units without a flow sensor in the source circuit. It
# shares its key, so its entity id, with the measured sensor in SENSORS: the
# C0272 gates exclude each other, and dashboards find either one. The name
# says which of the two it is. Firmware before V3.92 has no C0272 and gets
# neither (#954).
SENSORS_SOURCE_FLOW_ESTIMATE: list[descr] = [
    descr(
        key=SensorKey.HEAT_SOURCE_FLOW_RATE,
        translation_key_name="heat_source_flow_rate_estimated",
        exists_when=(
            (LC.C0272_HEAT_SOURCE_FLOW_RATE, f"== {LUX_NO_VALUE}"),
            (LP.P0975_HEAT_SOURCE_MEDIUM, "!= 2"),
            (LC.C0019_HEAT_SOURCE_INPUT_TEMPERATURE, "!= -50.0"),
            (LC.C0020_HEAT_SOURCE_OUTPUT_TEMPERATURE, "!= -50.0"),
        ),
        required_registers=(
            PresenceRequirement(
                (
                    LC.C0019_HEAT_SOURCE_INPUT_TEMPERATURE,
                    LC.C0020_HEAT_SOURCE_OUTPUT_TEMPERATURE,
                    LC.C0257_CURRENT_HEAT_OUTPUT,
                    LC.C0268_CURRENT_POWER_CONSUMPTION,
                )
            ),
        ),
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.VOLUME_FLOW_RATE,
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfVolumeFlowRateExt.LITER_PER_HOUR,
        native_precision=0,
    ),
]
# endregion Heat source flow, estimated

# region COP (instantaneous, no external meter)
# Both sides of the ratio, DEFINED. Declared, not derived from numerator_key /
# denominator_key: HA's descriptions carry data only (see presence_requirements).
_COP_REGISTERS = (
    PresenceRequirement(
        (LC.C0257_CURRENT_HEAT_OUTPUT, LC.C0268_CURRENT_POWER_CONSUMPTION)
    ),
)
SENSORS_COP: list[cop_descr] = [
    cop_descr(
        key=SensorKey.COP_HEATING,
        device_key=DeviceKey.heating,
        state_class=SensorStateClass.MEASUREMENT,
        numerator_key=LC.C0257_CURRENT_HEAT_OUTPUT,
        denominator_key=LC.C0268_CURRENT_POWER_CONSUMPTION,
        required_registers=_COP_REGISTERS,
        required_status=LuxOperationMode.heating,
        suggested_display_precision=2,
    ),
    cop_descr(
        key=SensorKey.COP_DHW,
        device_key=DeviceKey.domestic_water,
        state_class=SensorStateClass.MEASUREMENT,
        numerator_key=LC.C0257_CURRENT_HEAT_OUTPUT,
        denominator_key=LC.C0268_CURRENT_POWER_CONSUMPTION,
        required_registers=_COP_REGISTERS,
        required_status=LuxOperationMode.domestic_water,
        suggested_display_precision=2,
    ),
]
# endregion COP

# region SCOP (windowed, from long-term statistics)
# C0151/C0152 count compressor 1 only on twin units (#815), and whether
# P1136/P1137 cover both compressors is unknown, so twin units get none.
# A zero electricity counter means series 1 (P1136/P1137 always 0) or a
# circuit that never ran since the firmware started counting.
_SCOP_HEATING_GATE = (
    (LP.P1010_IS_TWIN, "== 0"),
    (LP.P1136_HEAT_ENERGY_INPUT, "!= 0.0"),
)
_SCOP_DHW_GATE = ((LP.P1010_IS_TWIN, "== 0"), (LP.P1137_DHW_ENERGY_INPUT, "!= 0.0"))
_SCOP_TOTAL_GATE = (
    (LP.P1010_IS_TWIN, "== 0"),
    (LP.P1136_HEAT_ENERGY_INPUT, "!= 0.0"),
    (LP.P1137_DHW_ENERGY_INPUT, "!= 0.0"),
)
SENSORS_SCOP: list[scop_descr] = [
    scop_descr(
        key=key,
        luxtronik_key=luxtronik_key,
        device_key=device_key,
        circuit=circuit,
        window_days=window_days,
        exists_when=gate,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
    )
    for key, window_days, circuit, device_key, luxtronik_key, gate in (
        (
            SensorKey.SCOP_HEATING,
            365,
            ScopCircuit.heating,
            DeviceKey.heating,
            LP.P1136_HEAT_ENERGY_INPUT,
            _SCOP_HEATING_GATE,
        ),
        (
            SensorKey.COP_30D_HEATING,
            30,
            ScopCircuit.heating,
            DeviceKey.heating,
            LP.P1136_HEAT_ENERGY_INPUT,
            _SCOP_HEATING_GATE,
        ),
        (
            SensorKey.SCOP_DHW,
            365,
            ScopCircuit.domestic_water,
            DeviceKey.domestic_water,
            LP.P1137_DHW_ENERGY_INPUT,
            _SCOP_DHW_GATE,
        ),
        (
            SensorKey.COP_30D_DHW,
            30,
            ScopCircuit.domestic_water,
            DeviceKey.domestic_water,
            LP.P1137_DHW_ENERGY_INPUT,
            _SCOP_DHW_GATE,
        ),
        (
            SensorKey.SCOP,
            365,
            ScopCircuit.total,
            DeviceKey.heatpump,
            LP.P1136_HEAT_ENERGY_INPUT,
            _SCOP_TOTAL_GATE,
        ),
        (
            SensorKey.COP_30D,
            30,
            ScopCircuit.total,
            DeviceKey.heatpump,
            LP.P1136_HEAT_ENERGY_INPUT,
            _SCOP_TOTAL_GATE,
        ),
    )
]
# endregion SCOP

# region Totals
_AUX_HEATER_ENERGY_SUMMANDS = (
    LP.P1059_ADDITIONAL_HEAT_GENERATOR_AMOUNT_COUNTER,
    LP.P1140_SECOND_HEAT_GENERATOR_AMOUNT_COUNTER,
)
SENSORS_SUM: list[sum_descr] = [
    sum_descr(
        key=SensorKey.ADDITIONAL_HEAT_GENERATOR_ENERGY,
        summand_keys=_AUX_HEATER_ENERGY_SUMMANDS,
        # One returned summand is enough: a controller predating the second
        # register still has a valid total from the first alone. RETURNED,
        # not DEFINED: P1059 lies in the range where `key_exists` says yes on
        # a short block that ends before it (#765), leaving the total
        # permanently unavailable.
        required_registers=(
            PresenceRequirement(
                _AUX_HEATER_ENERGY_SUMMANDS, RegisterPresence.RETURNED, any_of=True
            ),
        ),
        state_class=SensorStateClass.TOTAL,
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        # Deliberately not EntityCategory.DIAGNOSTIC: diagnostic entities
        # cannot be selected in the energy dashboard, which is the main thing
        # a lifetime kWh counter is for.
        #
        # Both summands share one scale, so the same mapping covers the total.
        factor_by_firmware_series=AUX_HEATER_ENERGY_FACTOR_BY_SERIES,
        native_precision=1,
    ),
]
# endregion Totals
