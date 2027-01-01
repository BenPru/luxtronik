"""The Luxtronik models."""

# region Imports
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

from homeassistant.components.binary_sensor import BinarySensorEntityDescription
from homeassistant.components.climate import (
    ClimateEntityDescription,
    ClimateEntityFeature,
    HVACMode,
)
from homeassistant.components.date import DateEntityDescription
from homeassistant.components.number import NumberEntityDescription, NumberMode
from homeassistant.components.select import SelectEntityDescription
from homeassistant.components.sensor import SensorEntityDescription
from homeassistant.components.switch import SwitchEntityDescription
from homeassistant.components.text import TextEntityDescription
from homeassistant.components.update import UpdateDeviceClass, UpdateEntityDescription
from homeassistant.components.water_heater import (
    WaterHeaterEntityDescription,
    WaterHeaterEntityFeature,
)
from homeassistant.const import Platform, UnitOfTemperature
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.typing import StateType
from luxtronik import Calculations, Parameters, Visibilities
from packaging.version import Version

from .const import (
    DeviceKey,
    EntityGroup,
    LuxCalculation,
    LuxOperationMode,
    LuxParameter,
    ScopCircuit,
    SensorAttrFormat,
    SensorAttrKey,
)

# endregion Imports

type EntityActiveCondition = tuple[LuxParameter | LuxCalculation, str]
"""One `exists_when` condition: a register and the formula it must meet."""


class RegisterPresence(StrEnum):
    """How strongly a register must be present for an entity to exist.

    DEFINED is `key_exists`: yes for any register up to upstream's defined
    index (1125), even on a short block that did not reach it (#765). A
    returned register whose value did not decode (`SelectionBase` stores None
    for a code it does not know) still counts, so the entity is created and
    the unknown-code warning asks for a report.

    RETURNED is `get_value(...) is not None`: the controller sent the register
    and it decoded. For an entity that computes from the value and would
    otherwise sit unavailable forever.
    """

    DEFINED = "defined"
    RETURNED = "returned"


@dataclass(frozen=True)
class PresenceRequirement:
    """Registers an entity needs from the controller to exist.

    Every key must be present, or with `any_of` at least one. Evaluated by
    `base.entity_exists`; declared here as data so the model stays free of
    the coordinator.
    """

    keys: tuple[LuxParameter | LuxCalculation, ...]
    presence: RegisterPresence = RegisterPresence.DEFINED
    any_of: bool = False


@dataclass
class LuxtronikCoordinatorData:
    """Data Type of LuxtronikCoordinator's data."""

    parameters: Parameters
    calculations: Calculations
    visibilities: Visibilities

    # Derived once per poll by LuxtronikCoordinator._update_dhw_transition_hold().
    # Defaulted so every other construction site (tests, diagnostics) is unaffected.
    dhw_transition_hold: bool = False

    # The SG2 state the user set on a model that does not report it (#500), put
    # here each poll by LuxtronikCoordinator._apply_evu2_manual(). None on every
    # other model, which tells read_smart_grid_inputs to keep reading calc 185.
    evu2_manual: bool | None = None

    # Whether the controller's cooling counter (C0066) rose since the previous
    # poll, put here each poll by LuxtronikCoordinator._update_cooling_counter().
    # Tells passive cooling apart from an idle heat pump (#404, #826).
    cooling_counter_running: bool = False

    # The blocks this poll got no usable data for, by label ("parameters",
    # "calculations", "visibilities"); their values are the last good ones.
    # Put here each poll from the client; the entities that read a stale
    # block are unavailable for that poll (#906).
    stale_blocks: frozenset[str] = frozenset()


@dataclass
class LuxtronikEntityAttributeDescription:
    """A class that describes Home Assistant Luxtronik entity attributes."""

    # This is the key identifier for this entity
    key: SensorAttrKey
    luxtronik_key: LuxParameter | LuxCalculation = LuxParameter.UNSET
    format: SensorAttrFormat | None = None
    restore_on_startup: bool = False


class LuxtronikEntityDescription(EntityDescription, frozen_or_thawed=True):
    """Class describing Luxtronik entities."""

    has_entity_name: bool = True

    icon_by_state: dict[StateType | date | datetime | Decimal, str] | None = None
    device_key: DeviceKey = DeviceKey.heatpump
    # Another device that must also be present, for an entity whose own
    # device has no gate of its own: the Smart Grid DHW offset sits on energy
    # management but only exists with hot water. Checked through
    # `device_key_active`, like `device_key`.
    device_gate: DeviceKey | None = None
    # The options-dialog group this entity belongs to (#880). While the user
    # has the group switched off, `coordinator.entity_active` treats the
    # entity as not existing and setup removes its registry entry.
    entity_group: EntityGroup | None = None
    luxtronik_key: LuxParameter | LuxCalculation = LuxParameter.UNSET
    # The registers the entity needs from the controller to exist, read by
    # `presence_requirements`. None: its own `luxtronik_key`, DEFINED. A
    # derived entity (no register of its own, or one computing from others)
    # declares what it reads here rather than in its platform's setup.
    required_registers: tuple[PresenceRequirement, ...] | None = None
    translation_key: str | None = None
    translation_key_name: str | None = None
    # Whether the entity exists at all: (register, formula) conditions that
    # must all hold, e.g. ((LP.P1010_IS_TWIN, "!= 0"),). The register is named
    # even when it is the entity's own `luxtronik_key`. This decides existence,
    # so a niche feature keeps its entities off every other install by
    # declaring its gate here, without a special case in the coordinator.
    # Never name an ID_Visi_* register: those flags read 0 with the hardware
    # present and 1 without it (corpus, 2026-12). A register the controller
    # does not return fails the gate, and so does the entity's own register
    # (#738, #815). Formulas:
    # `== != < <= > >=`, `in a,b,c`, `not_in a,b,c`, or `exists` alone, which
    # holds for any value: the gate then only asks for the register itself,
    # for a register `key_exists` cannot rule out because it lies within
    # upstream's definition range, which a short block may not reach (#765).
    # On the entity's own register the own-register check in
    # `coordinator.entity_supported` does that work, and `exists` is what
    # switches it on: a description without any gate skips that check.
    # The model code (C0078) is the exception: an unknown code skips its
    # conditions (#983).
    exists_when: tuple[EntityActiveCondition, ...] = ()
    # Both are compared against a Version with `<` / `>`, so they must be
    # Version instances - a bare int or an Enum member raises TypeError at
    # entity setup, because Version.__lt__ returns NotImplemented and neither
    # int nor Enum defines the reflected operator against it.
    #
    # The `_minor` pair carries <minor>.<patch> (V3.90.1 -> Version("90.1")),
    # which is why a whole-number type cannot express the thresholds actually
    # in use - see water_heater.py, where 88.2 and 88.3 split the DHW target
    # parameter pair. Prefer testing whether the register is present at all
    # (`.value is None`) over any version gate; reserve these for registers
    # present on both sides of a change whose *meaning* moves.
    # There is no whole-version bound: the major digit is the controller
    # series, not a threshold, so it would read every V1.x and V2.x unit as
    # older than any "3.x" value. Per-generation code reads `firmware_series`.
    min_firmware_version_minor: Version | None = None
    max_firmware_version_minor: Version | None = None
    # Controller series (firmware major) the entity exists on; empty = all.
    # A hardware fact, not a version threshold - for a register whose meaning
    # is only known on some generations. An unparsable firmware is series 0.
    firmware_series: tuple[int, ...] = ()

    extra_attributes: tuple[LuxtronikEntityAttributeDescription, ...] = ()
    # A plain constant: users find disabled-by-default entities hard to find
    # (#895), so only disable one for a concrete reason. Whether an entity
    # belongs on a unit at all is `entity_active`'s job.
    entity_registry_enabled_default: bool = True
    state_class: str | None = None


def presence_requirements(
    description: LuxtronikEntityDescription,
) -> tuple[PresenceRequirement, ...]:
    """The registers a description needs from the controller to exist.

    Its declared `required_registers`, else its own register, DEFINED. An
    UNSET own key with nothing declared stays a requirement no controller
    meets, so a description without a data source is never created.

    A function, not a method: HA's `frozen_or_thawed` descriptions are
    instances of a generated dataclass that carries the fields only.
    """
    if description.required_registers is not None:
        return description.required_registers
    return (PresenceRequirement((description.luxtronik_key,)),)


class LuxtronikSensorDescription(  # type: ignore  # pyright: ignore[reportIncompatibleVariableOverride]
    LuxtronikEntityDescription,
    SensorEntityDescription,
    frozen_or_thawed=True,
):
    """Class describing Luxtronik sensor entities."""

    platform = Platform.SENSOR
    factor: float | None = None
    native_precision: int | None = None
    factor_by_firmware_series: Mapping[int, float] | None = None
    """Per-controller-generation override of `factor`, keyed by firmware major.

    For the few registers whose *unit* differs between controller
    generations rather than their presence - see the auxiliary heater energy
    counters, 0.1 kWh on a series-3 controller and 0.01 kWh on a series-2 one
    (#752). A series absent from the mapping falls back to `factor`, which
    includes series 0 - a firmware version that could not be read or parsed.

    This cannot live in the datatype the register is registered with: the
    library overrides are applied once per process, while one process can
    serve two config entries whose heat pumps are different generations.
    """
    rpm_above: float | None = None
    """Read a value above this as rpm and convert it to Hz (rps).

    The compressor speed register is rpm on air-source inverters and Hz on
    MSW brine inverters (#863). The two ranges never meet - Hz stays at or
    below ~120, rpm starts at ~1300 - so the reading itself says which it is.
    Applied before `factor`.
    """
    countdown_percent_of: float | None = None
    """Show a countdown from this value as the percentage elapsed.

    0 % at the full span, 100 % when the countdown reaches 0, clamped to
    that range; replaces `factor`. The defrost countdown (C0141) is shown
    this way as "defrost demand" in the controller's web interface (#882).
    """


class LuxtronikIndexSensorDescription(  # type: ignore  # pyright: ignore[reportIncompatibleVariableOverride]
    LuxtronikSensorDescription,
    SensorEntityDescription,
    frozen_or_thawed=True,
):
    """Class describing Luxtronik index sensor entities."""

    luxtronik_key_timestamp: LuxParameter | LuxCalculation = LuxParameter.UNSET
    # Created on `entity_active` alone.
    required_registers: tuple[PresenceRequirement, ...] | None = ()


class LuxtronikCopSensorDescription(  # type: ignore  # pyright: ignore[reportIncompatibleVariableOverride]
    LuxtronikSensorDescription,
    SensorEntityDescription,
    frozen_or_thawed=True,
):
    """Class describing Luxtronik instantaneous COP sensor entities.

    Unlike a plain sensor, the displayed value is a ratio of two other
    coordinator values (numerator_key / denominator_key), only considered
    valid while the heat pump's live operating status equals
    required_status. luxtronik_key is intentionally left at its UNSET
    default, same convention as LuxtronikTimerScheduleTextDescription.
    """

    numerator_key: LuxCalculation = LuxCalculation.UNSET
    denominator_key: LuxCalculation = LuxCalculation.UNSET
    required_status: LuxOperationMode | None = None


class LuxtronikScopSensorDescription(  # type: ignore  # pyright: ignore[reportIncompatibleVariableOverride]
    LuxtronikSensorDescription,
    SensorEntityDescription,
    frozen_or_thawed=True,
):
    """Class describing Luxtronik windowed SCOP sensor entities.

    The value is heat over electricity for `circuit` across the last
    `window_days`, computed by scop.ScopTracker from long-term statistics -
    not from the poll. luxtronik_key names the electricity counter the
    ratio rests on, so a declared exists_when gate has its own register.
    """

    circuit: ScopCircuit = ScopCircuit.total
    window_days: int = 365
    # The value comes from long-term statistics, not the poll.
    required_registers: tuple[PresenceRequirement, ...] | None = ()


class LuxtronikSumSensorDescription(  # type: ignore  # pyright: ignore[reportIncompatibleVariableOverride]
    LuxtronikSensorDescription,
    SensorEntityDescription,
    frozen_or_thawed=True,
):
    """Class describing Luxtronik sensor entities that total several registers.

    The displayed value is the sum of the coordinator values behind
    summand_keys. It exists for quantities the controller splits across
    more than one register over its firmware history, where no single
    register holds the whole total on every unit - see the additional heat
    generator energy counters (1059 / 1140, #733).

    Summands absent from this controller contribute nothing rather than
    invalidating the total, so a unit exposing only one of them still gets
    a correct figure. luxtronik_key is intentionally left at its UNSET
    default, same convention as LuxtronikCopSensorDescription.
    """

    summand_keys: tuple[LuxParameter | LuxCalculation, ...] = ()


class LuxtronikNumberDescription(
    LuxtronikEntityDescription,
    NumberEntityDescription,
    frozen_or_thawed=True,
):
    """Class describing Luxtronik number sensor entities."""

    platform = Platform.NUMBER
    factor: float | None = None
    native_precision: int | None = None
    mode: NumberMode = NumberMode.AUTO
    min_value_luxtronik_key: LuxParameter | None = None
    max_value_luxtronik_key: LuxParameter | None = None
    # Added to the value (and its range) on Buderus firmware, whose menu
    # shows some registers relative to a reference; subtracted on write.
    buderus_display_offset: float = 0.0


class LuxtronikBinarySensorEntityDescription(
    LuxtronikEntityDescription,
    BinarySensorEntityDescription,
    frozen_or_thawed=True,
):
    """Class describing Luxtronik binary sensor entities."""

    platform = Platform.BINARY_SENSOR
    on_state: str | bool = True
    on_states: list[str] | None = None
    off_state: str | bool = False
    inverted: bool = False


class LuxtronikSwitchDescription(
    LuxtronikEntityDescription,
    SwitchEntityDescription,
    frozen_or_thawed=True,
):
    """Class describing Luxtronik switch entities."""

    platform = Platform.SWITCH
    on_state: str | bool = True
    on_states: list[str] | None = None
    off_state: str | bool = False
    inverted: bool = False


class LuxtronikClimateDescription(
    LuxtronikEntityDescription,
    ClimateEntityDescription,
    frozen_or_thawed=True,
):
    """Class describing Luxtronik climate entities."""

    platform = Platform.CLIMATE
    hvac_modes: list[HVACMode] = field(default_factory=list)
    hvac_mode_mapping: dict[str, str] = field(default_factory=dict[str, str])
    hvac_action_mapping: dict[str, str] = field(default_factory=dict[str, str])
    preset_modes: list[str] | None = None
    supported_features: ClimateEntityFeature = ClimateEntityFeature(0)
    luxtronik_key_current_temperature: LuxCalculation | str = LuxCalculation.UNSET
    luxtronik_key_current_action: LuxCalculation = LuxCalculation.UNSET
    luxtronik_action_active: str | None = None
    luxtronik_key_target_temperature: LuxParameter | LuxCalculation = LuxParameter.UNSET
    luxtronik_key_correction_factor: LuxParameter = LuxParameter.UNSET
    luxtronik_key_correction_target: LuxParameter = LuxParameter.UNSET
    # The room target the correction is computed against (C0228 on a plain
    # RBE). Set only on the calculated-room-target heating description (#684).
    luxtronik_key_room_target: LuxCalculation = LuxCalculation.UNSET
    min_temp: float | None = None
    max_temp: float | None = None
    temperature_unit: str = UnitOfTemperature.CELSIUS


class LuxtronikWaterHeaterDescription(
    LuxtronikEntityDescription,
    WaterHeaterEntityDescription,
    frozen_or_thawed=True,
):
    """Class describing Luxtronik water heater entities."""

    platform = Platform.WATER_HEATER
    operation_list: list[str] = field(default_factory=list)
    supported_features: WaterHeaterEntityFeature = WaterHeaterEntityFeature(0)
    luxtronik_key_current_temperature: LuxCalculation = LuxCalculation.UNSET
    luxtronik_key_current_action: LuxCalculation = LuxCalculation.UNSET
    luxtronik_action_heating: LuxOperationMode | None = None
    luxtronik_key_target_temperature: LuxParameter = LuxParameter.UNSET
    luxtronik_key_target_temperature_high: LuxParameter = LuxParameter.UNSET
    luxtronik_key_target_temperature_low: LuxParameter = LuxParameter.UNSET
    temperature_unit: str = UnitOfTemperature.CELSIUS


class LuxtronikUpdateEntityDescription(
    LuxtronikEntityDescription,
    UpdateEntityDescription,
    frozen_or_thawed=True,
):
    """Class describing Luxtronik update entities."""

    device_class = UpdateDeviceClass.FIRMWARE
    platform = Platform.UPDATE


class LuxtronikDateEntityDescription(
    LuxtronikEntityDescription,
    DateEntityDescription,
    frozen_or_thawed=True,
):
    """Class describing Luxtronik date entities."""

    platform = Platform.DATE


class LuxtronikSelectEntityDescription(
    LuxtronikEntityDescription,
    SelectEntityDescription,
    frozen_or_thawed=True,
):
    """Class describing Luxtronik select entities."""

    platform = Platform.SELECT
    #: Maps the HA-facing option name to the raw value the device expects,
    #: for parameters whose raw values are not usable as HA options (e.g.
    #: the timer program's "5+2"). When unset, options are derived from the
    #: raw values as before.
    raw_option_map: dict[str, str] | None = None


class LuxtronikTimerScheduleTextDescription(
    LuxtronikEntityDescription,
    TextEntityDescription,
    frozen_or_thawed=True,
):
    """Class describing a single timer-program schedule block as an editable text entity.

    Reads/writes multiple raw Luxtronik parameters (one row per window) as a
    delimited "start-end/start-end/..." string, so ``luxtronik_key`` is not
    read for state. It stays at its ``LuxParameter.UNSET`` default, except on
    a circuit gated through ``exists_when``, which names its mode selector
    there for `entity_active`'s own-register check (#738, #310).

    Each ``row_names`` entry is one window of the block, in one of two
    register layouts:

    - ``(start_name, end_name)``: two ``TimeOfDay`` registers, one per half
      (DHW, heating).
    - ``(name,)``: a single ``TimeOfDay2`` register that packs the whole
      window and already reads/writes as ``"HH:MM-HH:MM"`` (ventilation,
      #789).
    """

    platform = Platform.TEXT
    mode_selector_name: str = ""
    active_mode: str = ""
    row_names: tuple[tuple[str] | tuple[str, str], ...] = ()
    #: Further blocks, laid out like ``row_names``, that every write gives the
    #: same windows row for row; the state is still read from ``row_names``
    #: alone. For a program shape the controller stores as copies in several
    #: blocks: silent mode has no block of its own for "week" and keeps it in
    #: all seven day blocks (#882).
    mirror_row_names: tuple[tuple[tuple[str] | tuple[str, str], ...], ...] = ()
