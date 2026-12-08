"""Support for Luxtronik classes."""

# region Imports
from functools import partial
from ipaddress import IPv6Address, ip_address
import math
from typing import Any

from getmac import get_mac_address
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import device_registry
from homeassistant.helpers.state import state_as_number

from .const import (
    CONF_CALCULATIONS,
    CONF_PARAMETERS,
    CONF_VISIBILITIES,
    EVU2_MANUAL_INPUT_MODELS,
    LOGGER,
    PARSED_COUNT_ATTR,
    SMART_GRID_MODE_CODES,
    LuxCalculation as LC,
    LuxOperationMode,
    LuxParameter as LP,
    LuxSmartGridStatus,
    LuxStatus1Option,
    LuxStatus3Option,
    LuxVisibility as LV,
)
from .lux_overrides import UPSTREAM_MAX_DEFINED_INDEX
from .model import LuxtronikCoordinatorData

# endregion Imports

# Rail of the room station's +/-5 K adjuster. Mains voltage on that terminal
# pins the reading to one end or the other, which is how an SG2 contact shows
# up there on a Luxtronik 2.0 controller (#669).
SMART_GRID_RFV_RAIL = 5.0


def entity_unique_id(platform: str, prefix: str, key: str) -> str:
    """Return the unique id of an entity, `<platform>.<prefix>_<key>`.

    It is also the entity's default entity id. The format lives here only;
    the config-entry migrations keep their own literal strings, because they
    describe the format as it was at each version.
    """
    return f"{platform}.{prefix}_{key}"


def _register_returned(group_data: Any, group: str, index: int) -> bool:
    """Did the controller actually return this register in its last read?

    The library's definition dict is static, so a definition existing proves
    nothing about the connected unit.  The recorded block length does: the
    controller returned indices 0..count-1 and nothing else, the block being
    positional and always dense.

    The conclusion is drawn only above upstream's own definition range, which
    is where every register this can affect lives.  Inside that range the
    pre-existing behaviour is kept, so a controller returning a shorter block
    than any we have seen - an old 1.x unit, or a read truncated mid-transfer,
    which the library swallows silently - cannot make entities disappear
    wholesale.

    Absence is deliberately not inferred from ``.value is None`` - a register
    that IS present reads ``None`` too when its datatype cannot decode the raw
    value (``SelectionBase`` returns ``None`` for an unrecognised code).
    """
    upstream_max = UPSTREAM_MAX_DEFINED_INDEX.get(group)
    if upstream_max is None or index <= upstream_max:
        return True
    parsed_count = getattr(group_data, PARSED_COUNT_ATTR, None)
    if not isinstance(parsed_count, int):
        # No count recorded: the object was built directly rather than through
        # a patched parse() (tests, diagnostics). Definition presence is all
        # we have, which is the behaviour this function replaced.
        return True
    if index >= parsed_count:
        LOGGER.debug(
            "Register %s index %d is beyond the %d values this controller "
            "returned - not creating its entity",
            group,
            index,
            parsed_count,
        )
        return False
    return True


def _locate_register(
    coordinator: LuxtronikCoordinatorData, luxtronik_key: str | LP | LC | LV
) -> tuple[Any, str, int] | None:
    """Find a key's block, group and index in the library's definitions."""
    if luxtronik_key == LC.UNSET:
        return None
    key_str = str(luxtronik_key)
    if not key_str or "." not in key_str or "{" in key_str:
        return None

    group, sensor_id = key_str.split(".", 1)
    LOGGER.debug(
        "Checking key existence: %s (group: %s, sensor_id: %s)",
        key_str,
        group,
        sensor_id,
    )

    if group == CONF_PARAMETERS:
        group_data = coordinator.parameters
        items = group_data.parameters.items()
    elif group == CONF_CALCULATIONS:
        group_data = coordinator.calculations
        items = group_data.calculations.items()
    elif group == CONF_VISIBILITIES:
        group_data = coordinator.visibilities
        items = group_data.visibilities.items()
    else:
        return None

    index = next((i for i, item in items if item.name == sensor_id), None)
    if index is None:
        return None
    return group_data, group, index


def key_exists(
    coordinator: LuxtronikCoordinatorData, luxtronik_key: str | LP | LC | LV
) -> bool:
    """Check if the given Luxtronik key exists in the coordinator's data by matching item.name."""
    try:
        located = _locate_register(coordinator, luxtronik_key)
        if located is None:
            return False
        return _register_returned(*located)
    except Exception as e:
        LOGGER.error("Error checking key existence: %s", e)
        return False


def register_beyond_block(
    coordinator: LuxtronikCoordinatorData, luxtronik_key: str | LP | LC | LV
) -> bool:
    """Is this register defined, but past the end of the block the controller sent?

    Positive evidence only, unlike `not key_exists(...)`: an unknown key, a
    data object without a recorded block length, or a register inside
    upstream's definition range all answer False. That makes it safe to act
    on destructively - the registry cleanup removes an entity's entry on it.
    """
    try:
        located = _locate_register(coordinator, luxtronik_key)
    except Exception:  # pylint: disable=broad-except
        return False
    # `_register_returned` only answers False on that evidence: past
    # upstream's range, with a recorded block length the index lies beyond.
    return located is not None and not _register_returned(*located)


def get_sensor_data(
    coordinator: LuxtronikCoordinatorData,
    luxtronik_key: str | LP | LC | LV,
    warn_unset=True,
    raw_value=False,
) -> Any:
    """Get sensor data."""
    if coordinator is None:
        return None
    if luxtronik_key == LC.UNSET:
        return None
    if luxtronik_key is None or "." not in luxtronik_key:
        if warn_unset:
            LOGGER.warning(
                "Function get_sensor_data luxtronik_key %s is None", luxtronik_key
            )
        return None
    elif "{" in luxtronik_key:
        return None

    group, sensor_id = luxtronik_key.split(".", 1)

    if group == CONF_PARAMETERS:
        sensor = coordinator.parameters.get(sensor_id)
    elif group == CONF_CALCULATIONS:
        sensor = coordinator.calculations.get(sensor_id)
    elif group == CONF_VISIBILITIES:
        sensor = coordinator.visibilities.get(sensor_id)
    else:
        raise NotImplementedError
    if sensor is None:
        LOGGER.warning("Get_sensor %s (%s) returns None", sensor_id, luxtronik_key)
        return None
    value = sensor.value  # pyright: ignore[reportAttributeAccessIssue]
    return (
        value
        if raw_value
        else normalize_sensor_value(value, coordinator, luxtronik_key)
    )


def _as_bool(value: Any) -> bool:
    """Coerce a Luxtronik input register to a bool (True/1/"true"/"True")."""
    return value in [True, 1, "1", "true", "True"]


SMART_GRID_OFF = SMART_GRID_MODE_CODES[0]
SMART_GRID_PLUS_MINUS = SMART_GRID_MODE_CODES[1]
SMART_GRID_SG_1_0 = SMART_GRID_MODE_CODES[2]
SMART_GRID_SG_1_1 = SMART_GRID_MODE_CODES[3]

# The controller's own state tables, keyed by the mode selected at
# Service > Einstellungen > System Einstellung > Smart Grid (P1030) and then by
# the (EVU1, EVU2) contact pair. Transcribed from the Luxtronik 2.0 part 2
# manual, revision k (83055300kDE p32-33), which is the first revision to
# document the modes at all - up to revision h the setting reads "Nein / Ja"
# and only the "+/-" table is printed.
#
# The differences are not cosmetic. Under "SG 1.1" both contacts closed means
# power limitation, which on a unit without a speed-controlled compressor the
# manual warns can shut the machine down - exactly what the #669 unit reported
# where the "+/-" table promises increased operation.
SMART_GRID_STATE_TABLES: dict[str, dict[tuple[bool, bool], LuxSmartGridStatus]] = {
    SMART_GRID_PLUS_MINUS: {
        (True, False): LuxSmartGridStatus.locked,
        (False, False): LuxSmartGridStatus.reduced,
        (False, True): LuxSmartGridStatus.normal,
        (True, True): LuxSmartGridStatus.increased,
    },
    SMART_GRID_SG_1_0: {
        (True, False): LuxSmartGridStatus.locked,
        (False, False): LuxSmartGridStatus.normal,
        (False, True): LuxSmartGridStatus.increased,
        (True, True): LuxSmartGridStatus.start_command,
    },
    SMART_GRID_SG_1_1: {
        (True, False): LuxSmartGridStatus.power_limitation,
        (False, False): LuxSmartGridStatus.normal,
        (False, True): LuxSmartGridStatus.increased,
        (True, True): LuxSmartGridStatus.power_limitation,
    },
}

# Values meaning "off" that the raw-code decoding above does not already
# cover. It handles 0 - and, by hash equality, False - so what is left is the
# string forms a firmware can report when the register never reached the
# SmartGridMode datatype.
_SMART_GRID_OFF_VALUES = [SMART_GRID_OFF, "0", "", "false", "False"]


def smart_grid_mode(coordinator: LuxtronikCoordinatorData) -> str:
    """Which SmartGrid variant is selected at the controller?

    P1030 is a four-option mode - "off", "plus_minus", "sg_1_0", "sg_1_1" -
    and each of the three on-modes has its own state table. The SmartGridMode
    datatype decodes it, so this reads names rather than raw values.

    Two fallbacks matter. A register the controller never returned reads None
    and means off, as it always has. A value that is neither off nor a mode we
    know - an undocumented fifth mode passed through by the datatype, or a
    firmware reporting the register as a plain flag - means on, and gets the
    "+/-" table: that is what this integration shipped before the modes were
    known, so an unrecognised controller keeps its previous behaviour rather
    than losing the sensor. The select entity deliberately does not guess the
    same way - an unknown mode there is left unselected and warned about once,
    because offering a guess invites the user to write it back.
    """
    value = get_sensor_data(coordinator, LP.P1030_SMART_GRID_SWITCH)
    if value in SMART_GRID_MODE_CODES:
        # Still a raw code: the datatype was bypassed (a diagnostics dump
        # replayed straight into the coordinator, say). Decode it here so the
        # helper does not depend on where its input came from.
        value = SMART_GRID_MODE_CODES[value]
    if value is None or value in _SMART_GRID_OFF_VALUES:
        return SMART_GRID_OFF
    if value in SMART_GRID_STATE_TABLES:
        return str(value)
    return SMART_GRID_PLUS_MINUS


def smart_grid_status(mode: str, evu1: bool, evu2: bool) -> LuxSmartGridStatus:
    """Map the EVU1/EVU2 contact pair onto the state table of `mode`.

    `smart_grid_mode` already narrows its result to a known mode, so the
    fallback here only covers direct callers passing something else.
    """
    table = SMART_GRID_STATE_TABLES.get(
        mode, SMART_GRID_STATE_TABLES[SMART_GRID_PLUS_MINUS]
    )
    return table[(evu1, evu2)]


def smart_grid_enabled(coordinator: LuxtronikCoordinatorData) -> bool:
    """Is SmartGrid switched on at the controller?

    P1030 holds a mode rather than a flag, so this must not be coerced through
    a boolean-ish comparison - see `smart_grid_mode`.
    """
    return smart_grid_mode(coordinator) != SMART_GRID_OFF


def evu2_manual_model(coordinator: LuxtronikCoordinatorData) -> bool:
    """Is this a model whose controller does not report its SG2 contact (#500)?"""
    model = get_sensor_data(coordinator, LC.C0078_MODEL_CODE, warn_unset=False)
    return model in EVU2_MANUAL_INPUT_MODELS


def evu2_manual_input_required(coordinator: LuxtronikCoordinatorData) -> bool:
    """Does the user have to supply this unit's SG2 contact (#500)?

    Only on the models whose controller does not report it, and only while
    SmartGrid is on - with it off nothing reads SG2, the same reason the SG
    offset numbers only exist then.

    Read off the data rather than the coordinator so the switch platform can
    gate on it at setup with the same answer the coordinator applies per poll.
    """
    return evu2_manual_model(coordinator) and smart_grid_enabled(coordinator)


def read_smart_grid_inputs(
    coordinator: LuxtronikCoordinatorData,
) -> tuple[bool, bool]:
    """Read the EVU1/EVU2 inputs of the SmartGrid state table.

    The SG contacts are wired to different terminals per controller
    generation (see the "Klemmenplan Smart Grid" in the part-2 manuals):
    Luxtronik 2.1 and HMD2 put SG2 on a dedicated input reported through the
    HZIO board, but Luxtronik 2.0 puts it on the RFV room station terminal,
    where the HZIO register stays 0 forever and the status sensor sticks on
    evu_locked / reduced_operation (#669).

    That wiring identifies itself in the data, so no firmware gate is needed.
    It requires SmartGrid to be switched on at all - with it off the terminal
    is not an SG contact by definition - no room station to be configured,
    since otherwise the terminal is taken, and an RFV reading at one of the
    adjuster's rails, which a real station never parks at. Every unit in the
    diagnostics corpus without a station reads exactly 0.0; the only exception
    was the SG2-wired 2.0 unit in #669, whose reading flipped +5.0 / -5.0 with
    the contact.

    The rail test is a band rather than an exact match: the register may not be
    clamped at the rail on every unit, so reading slightly past it must still
    count. It is bounded above because a signed Celsius register can also
    report something implausible, and treating that as SG2 would read a 2.1
    unit's SG2 off a temperature.

    Only SG2 moves. EVU1 is read off calc 31 unchanged on every generation.
    The table these inputs feed is generation-independent but *mode*-dependent:
    see SMART_GRID_STATE_TABLES.

    Releases 2026.08.17 through 2026.08.23 inverted EVU1 on this branch, fitted
    to two dumps in #669 that had SG1 closed in both and so could not tell an
    inverted input from a misread controller display. What settles it without
    relying on anyone's reading of the display is C0080, the controller's own
    operating state: across all seven dumps from that unit it reports `evu`
    (EVU lock active) in exactly the dumps where calc 31 is True, and
    `no request` in exactly those where it is False. So True means locked, the
    EVU1=1 row of the table, and the register is passed through as-is.

    The EVU1=1 + EVU2=1 corner used to look wrong here: the two dumps sitting
    there report C0080 `evu` rather than the increased operation the "+/-"
    table promises. That is the mode, not the inputs - the unit runs "SG 1.1",
    where that pair means power limitation, and the user confirmed it locks
    up there and stops doing so under "SG 1.0".

    Where neither register carries SG2 (the models in EVU2_MANUAL_INPUT_MODELS),
    the user supplies it through a switch and `coordinator.evu2_manual` holds
    that value in place of calc 185 (#500). It ranks below the RFV reading on
    purpose: something the controller reports beats something typed in.
    """
    evu1 = _as_bool(get_sensor_data(coordinator, LC.C0031_EVU_UNLOCKED))
    rfv = get_sensor_data(coordinator, LC.C0023_ROOM_STATION_RFV)
    room_station = get_sensor_data(coordinator, LP.P0033_ROOM_THERMOSTAT_TYPE)

    rfv_value: float | None = None
    if rfv is not None and room_station is not None and smart_grid_enabled(coordinator):
        try:
            if int(room_station) == 0:
                rfv_value = float(rfv)
        except (TypeError, ValueError):
            # Both registers are Unknown/Celsius datatypes, so a firmware that
            # reports something unparsable must fall back, not raise.
            rfv_value = None

    if rfv_value is not None and SMART_GRID_RFV_RAIL <= abs(rfv_value) <= (
        SMART_GRID_RFV_RAIL * 2
    ):
        LOGGER.debug(
            "SmartGrid SG2 read from the RFV terminal (%s), EVU1 %s",
            rfv_value,
            evu1,
        )
        return evu1, rfv_value < 0

    if coordinator.evu2_manual is not None:
        return evu1, coordinator.evu2_manual

    return evu1, _as_bool(get_sensor_data(coordinator, LC.C0185_EVU2))


def _derive_operation_mode(value: Any, coordinator: LuxtronikCoordinatorData) -> Any:
    """Derive the effective operation mode for C0080_STATUS.

    The Luxtronik controller's raw status word is unreliable in several
    documented cases (passive/active cooling reported as no_request, thermal
    disinfection reported as heating, heating reported while the compressor is
    off). Each ``if`` below is one such workaround. Returns ``value`` unchanged
    when no workaround applies.
    """
    # Normalised ("thermal_desinfection"), like the options it is compared to.
    # The raw library string has spaces, which matched only one-word names.
    status_line3 = get_sensor_data(coordinator, LC.C0119_STATUS_LINE_3)

    if status_line3 == LuxStatus3Option.thermal_desinfection:
        return LuxOperationMode.domestic_water

    status_line1 = get_sensor_data(coordinator, LC.C0117_STATUS_LINE_1)
    add_circ_pump = get_sensor_data(coordinator, LC.C0047_ADDITIONAL_CIRCULATION_PUMP)
    s1_workaround: list[str] = [
        LuxStatus1Option.heatpump_idle,
        # Raw 7, which the library called "pump forerun".
        LuxStatus1Option.compressor_heating_up,
        LuxStatus1Option.heatpump_coming,
    ]
    s3_workaround: list[str | None] = [
        LuxStatus3Option.no_request,
        LuxStatus3Option.unknown,
        LuxStatus3Option.none,
        LuxStatus3Option.grid_switch_on_delay,
        None,
        # Codes 15 and 18-20 decoded to None until the firmware table named
        # them; listed so naming them does not change the derived mode.
        LuxStatus3Option.fault,
        LuxStatus3Option.compressor_heater,
        LuxStatus3Option.domestic_water_post_heating,
        LuxStatus3Option.pressure_compensation,
    ]
    # With the compressor heater on, raw 7 used to be renamed compressor_heater,
    # which this check never matched; keep it that way.
    preheating = status_line1 == LuxStatus1Option.compressor_heating_up and bool(
        get_sensor_data(coordinator, LC.C0182_COMPRESSOR_HEATER)
    )
    if (
        status_line1 in s1_workaround
        and not preheating
        and status_line3 in s3_workaround
        and not add_circ_pump
    ):
        return LuxOperationMode.no_request

    if (
        status_line3
        in [
            LuxStatus3Option.no_request,
            LuxStatus3Option.cycle_lock,
            LuxStatus3Option.heating,
        ]
        and get_sensor_data(coordinator, LC.C0038_DHW_RECIRCULATION_PUMP)
        and get_sensor_data(coordinator, LC.C0048_ADDITIONAL_HEAT_GENERATOR)
    ):
        return LuxOperationMode.domestic_water

    if value == LuxOperationMode.no_request:
        if status_line3 == LuxStatus3Option.cooling:
            return LuxOperationMode.cooling

        # Passive cooling reads as no_request + heating, exactly like an idle
        # heat pump (#404). Only the controller's cooling counter running
        # tells them apart; temperatures cannot (#826). See
        # LuxtronikCoordinator._update_cooling_counter().
        if (
            status_line3 == LuxStatus3Option.heating
            and coordinator.cooling_counter_running
        ):
            return LuxOperationMode.cooling

    # A twin unit alternates its compressors, so compressor 2 running alone is
    # a normal heating run (#836). VD2out reads False on single-compressor
    # units, so checking it there changes nothing.
    if (
        value == LuxOperationMode.heating
        and not get_sensor_data(coordinator, LC.C0044_COMPRESSOR)
        and not get_sensor_data(coordinator, LC.C0045_COMPRESSOR2)
        and not get_sensor_data(coordinator, LC.C0048_ADDITIONAL_HEAT_GENERATOR)
    ):
        return LuxOperationMode.no_request

    return value


def normalize_sensor_value(
    value: Any,
    coordinator: LuxtronikCoordinatorData | None,
    sensor_id: str | LP | LC | LV,
) -> Any:
    """Normalize special Luxtronik sensor values."""
    # prevent dealing with None value, and skip unnecessary processing
    if value is None or coordinator is None or sensor_id is None:
        return value

    # Normalize all string values for translation safety across sensors.
    # Replace spaces and slashes and lower-case the value so Home Assistant
    # translations remain valid regardless of the originating sensor.
    if sensor_id in [
        LC.C0080_STATUS,
        LC.C0117_STATUS_LINE_1,
        LC.C0119_STATUS_LINE_3,
    ]:
        value = value.replace(" ", "_").replace("/", "_").lower()

    if sensor_id in [
        LC.C0100_ERROR_REASON,
        # LP.P0716_0720_SWITCHOFF_REASON,
    ] and ((value == -1) or (value == "-1")):
        value = "minus_1"

    # region Workaround Luxtronik Bug: Line 1 shows 'heatpump coming' on shutdown!
    if (
        sensor_id == LC.C0117_STATUS_LINE_1
        and value == LuxStatus1Option.heatpump_coming
        and int(get_sensor_data(coordinator, LC.C0072_TIMER_SCB_ON)) < 10
        and int(get_sensor_data(coordinator, LC.C0071_TIMER_SCB_OFF)) > 0
    ):
        return LuxStatus1Option.heatpump_shutdown
    # endregion Workaround Luxtronik Bug: Line 1 shows 'heatpump coming' on shutdown!

    if sensor_id == LC.C0080_STATUS:
        mode = _derive_operation_mode(value, coordinator)
        # Transition hold: the controller briefly reports no_request while
        # moving from normal DHW heating into thermal disinfection, even though
        # the DHW recirculation pump keeps running (issue #519). The coordinator
        # decides once per poll whether we are inside such a window; here we
        # only honour that decision. Scoped to no_request so a genuine switch to
        # cooling or heating is never masked.
        if mode == LuxOperationMode.no_request and coordinator.dhw_transition_hold:
            return LuxOperationMode.domestic_water
        return mode

    # no changes needed, return sensor value
    return value


def state_as_number_or_none(state: State, default: float | None = None) -> float | None:
    """Try to coerce our state to a number, returning default if not possible."""
    if state is None:
        return default
    if state.state == STATE_UNAVAILABLE:
        return default  # state.state
    try:
        result = state_as_number(state)
    except ValueError:
        return default
    return default if not isinstance(result, float) or result is None else result


async def async_get_mac_address(hass: HomeAssistant, host: str) -> str | None:
    """Get mac address from host name, IPv4 address, or IPv6 address."""
    # Help mypy, which has trouble with the async_add_executor_job + partial call
    mac_address: str | None
    # getmac has trouble using IPv6 addresses as the "hostname" parameter so
    # assume host is an IP address, then handle the case it's not.
    try:
        ip_addr = ip_address(host)
    except ValueError:
        mac_address = await hass.async_add_executor_job(
            partial(get_mac_address, hostname=host)
        )
    else:
        if ip_addr.version == 4:
            mac_address = await hass.async_add_executor_job(
                partial(get_mac_address, ip=host)
            )
        else:
            # Drop scope_id from IPv6 address by converting via int
            ip_addr = IPv6Address(int(ip_addr))
            mac_address = await hass.async_add_executor_job(
                partial(get_mac_address, ip6=str(ip_addr))
            )

    if not mac_address:
        return None

    return device_registry.format_mac(mac_address)


def normalize_write_value(value: Any) -> Any:
    """Normalize a `luxtronik2.write` service value before it is queued.

    Integral numbers become `int`: identity datatypes (Unknown, Seconds, ...)
    queue the value unchanged and `Luxtronik.write()` skips anything that is
    not an int. Fractional numbers stay `float` so scaled datatypes (Celsius
    x10, ...) can convert them - `int(-1.5)` wrote -1 (#811). Numeric strings
    from the text selector are parsed the same way; anything else (selection
    names, bools, non-finite numbers) passes through unchanged.
    """
    if isinstance(value, bool):
        return value
    try:
        number = float(value)
    except (TypeError, ValueError):
        return value
    if not math.isfinite(number):
        return value
    return int(number) if number.is_integer() else number
