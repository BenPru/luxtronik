"""The Luxtronik heatpump integration."""

# region Imports
from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import (
    ATTR_CONFIG_ENTRY_ID,
    ATTR_DEVICE_ID,
    CONF_HOST,
    CONF_PORT,
    MAJOR_VERSION,
    MINOR_VERSION,
    Platform as P,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import (
    ConfigEntryError,
    ConfigEntryNotReady,
    ServiceValidationError,
)
from homeassistant.helpers import device_registry as dr, issue_registry as ir
from homeassistant.helpers.entity_registry import (
    async_entries_for_device,
    async_get,
)

from . import log_capture  # noqa: F401 - attaches the diagnostics log-capture handler
from .common import normalize_write_value
from .const import (
    ATTR_PARAMETER,
    ATTR_VALUE,
    CONF_HA_SENSOR_PREFIX,
    CONFIG_ENTRY_VERSION,
    DOMAIN,
    LOGGER,
    MIN_HA_VERSION,
    PLATFORMS,
    SERVICE_WRITE,
    SERVICE_WRITE_SCHEMA,
    WRITABLE_PARAMETER_PREFIXES,
    DeviceKey,
    SensorKey as SK,
)
from .coordinator import LuxtronikCoordinator, connect_and_get_coordinator
from .devices import CHILD_DEVICE_KEYS
from .registry_cleanup import async_remove_stale_entities, solar_ruled_out

# endregion Imports

type LuxtronikConfigEntry = ConfigEntry[LuxtronikCoordinator]


def _check_ha_version() -> None:
    """Refuse to run on a Home Assistant core older than `MIN_HA_VERSION`.

    HACS gates downloads on hacs.json, but a manual install (or a stale HACS
    data store, #799) can land this release on an older core. There the
    `via_device_id` in the sub-device infos fails deep inside the device
    registry with a bare TypeError, and every sub-device entity goes
    unavailable while the heat pump device sets up fine. On 2026.8 the
    probatio schemas would be the first thing to break. Fail loud instead -
    and before migration, so the entry keeps the version the remedy release
    can still load (a `CONFIG_ENTRY_VERSION` bump is a one-way door).
    """
    if (MAJOR_VERSION, MINOR_VERSION) < MIN_HA_VERSION:
        raise ConfigEntryError(
            "Luxtronik requires Home Assistant "
            f"{MIN_HA_VERSION[0]}.{MIN_HA_VERSION[1]} or newer; this core is "
            f"{MAJOR_VERSION}.{MINOR_VERSION}. Update Home Assistant, or install "
            "the last release supporting your core: 2026.10.06 for Home Assistant "
            "2026.8, 2026.08.29 for 2026.7 and older"
        )


async def async_setup_entry(hass: HomeAssistant, entry: LuxtronikConfigEntry) -> bool:
    """Set up Luxtronik from a config entry."""

    config = entry.data

    _check_ha_version()

    try:
        coordinator = await connect_and_get_coordinator(hass, entry)
    except Exception as err:
        LOGGER.error("Luxtronik connection failed: %s", err)
        ir.async_create_issue(
            hass,
            DOMAIN,
            f"connection_failed_{entry.entry_id}",
            is_fixable=False,
            is_persistent=False,
            severity=ir.IssueSeverity.ERROR,
            translation_key="connection_failed",
            translation_placeholders={
                "host": str(config.get(CONF_HOST, "unknown")),
                "port": str(config.get(CONF_PORT, "")),
                "error": str(err),
            },
        )
        raise ConfigEntryNotReady from err

    # Clear any previous connection failure issue
    ir.async_delete_issue(hass, DOMAIN, f"connection_failed_{entry.entry_id}")

    # Resolve unique_id lazily for entries an earlier release migrated from
    # version 1 without a live device (see I10) - runs once, on the first
    # successful connection after that migration.
    if entry.unique_id is None:
        hass.config_entries.async_update_entry(entry, unique_id=coordinator.unique_id)

    # Registers the physical device and populates `device_infos`: the heat pump
    # has to exist in the registry before the sub-devices can reference it by
    # `via_device_id`, and pruning below needs the map to prune against.
    #
    # Pruning removes device-registry entries that no longer match this
    # device's model (see I10 follow-up) - moved here from async_migrate_entry
    # so a stale entry doesn't need a live connection just to migrate.
    coordinator.async_register_devices()
    await _async_delete_legacy_devices(hass, entry, coordinator)
    async_remove_stale_entities(hass, entry, coordinator)
    await _async_remove_empty_dhw_device(hass, entry, coordinator)

    entry.async_on_unload(entry.add_update_listener(update_listener))

    entry.runtime_data = coordinator

    # Before the platforms, so no entity ever computes a state from the default.
    coordinator.async_restore_evu2_manual()

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # 🛠️ Update title on initial setup only
    host = config.get(CONF_HOST)
    port = config.get(CONF_PORT)

    if coordinator.manufacturer is not None:
        new_title = f"{coordinator.manufacturer} @ {host}:{port}"
    else:
        new_title = f"Luxtronik @ {host}:{port}"

    LOGGER.debug("new_title: %s", new_title)

    # Preserve any user-provided title. Only auto-update when the existing
    # title is empty. If the title already matches `new_title`, do nothing.
    # Otherwise, assume the user renamed the entry and preserve it.
    # Only treat existing title as valid when it's an explicit string value.

    old_title = entry.title if isinstance(entry.title, str) else ""

    if not old_title:
        hass.config_entries.async_update_entry(entry, title=new_title.strip())
    else:
        if old_title == new_title.strip():
            LOGGER.debug("Config entry title already up-to-date: %s", old_title)
        else:
            LOGGER.debug("Preserve user-set config entry title: %s", old_title)

    setup_hass_services(hass, entry)

    LOGGER.debug("Luxtronik integration setup completed for %s", entry.entry_id)

    return True


def setup_hass_services(hass: HomeAssistant, entry: LuxtronikConfigEntry):
    """Register Home Assistant services (once)."""

    if hass.services.has_service(DOMAIN, SERVICE_WRITE):
        return

    async def write_parameter(service):
        """Write a parameter to the Luxtronik heatpump."""
        parameter = service.data.get(ATTR_PARAMETER)
        if not parameter or not isinstance(parameter, str):
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_parameter_name",
                translation_placeholders={"parameter": str(parameter)},
            )

        # int for identity datatypes (Unknown, ...), float kept for scaled ones
        value = normalize_write_value(service.data.get(ATTR_VALUE))

        # Only allow writing to known writable parameter prefixes
        if not parameter.startswith(WRITABLE_PARAMETER_PREFIXES):
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="parameter_not_writable",
                translation_placeholders={
                    "parameter": parameter,
                    "prefixes": ", ".join(WRITABLE_PARAMETER_PREFIXES),
                },
            )

        target_entry = _resolve_write_target(hass, service.data)
        if target_entry is None:  # pragma: no cover
            LOGGER.error("No active Luxtronik coordinator found for service call")
            return

        coordinator = target_entry.runtime_data
        await coordinator.async_write(parameter, value)

    hass.services.async_register(
        DOMAIN, SERVICE_WRITE, write_parameter, schema=SERVICE_WRITE_SCHEMA
    )


def _child_device_entry(hass: HomeAssistant, device_id: str) -> ConfigEntry | None:
    """Return our config entry owning the child device, if `device_id` is one."""
    child = dr.async_get(hass).async_get(
        device_id, include_main_devices=False, include_composite_devices=False
    )
    if child is None:
        return None
    entry = hass.config_entries.async_get_entry(child.config_entry_id)
    return entry if entry is not None and entry.domain == DOMAIN else None


def _resolve_write_target(
    hass: HomeAssistant, service_data: Mapping[str, Any]
) -> LuxtronikConfigEntry | None:
    """Resolve which loaded Luxtronik config entry a `write` service call targets.

    An explicit `device_id` or `config_entry_id` in the service call data pins
    the write to that specific heat pump; `device_id` takes precedence if both
    are given. With no explicit target, falls back to the single loaded config
    entry (pre-existing single-pump behavior) - but raises rather than
    guessing when more than one entry is loaded, since silently picking one
    would risk writing a parameter to the wrong physical heat pump.

    Returns None only when no target was given and no entry is loaded at all.
    """
    device_id = service_data.get(ATTR_DEVICE_ID)
    config_entry_id = service_data.get(ATTR_CONFIG_ENTRY_ID)

    if device_id:
        # A device has a single owning config entry since HA 2026.8; the helper
        # also maps a pre-migration composite device id (still held by older
        # automations) to our split of it. An unknown device comes back as
        # (None, None), another integration's device as (device, None).
        _, target_entry = dr.async_get_device_and_config_entry_for_domain(
            hass, device_id, domain=DOMAIN
        )
        if target_entry is None:
            # HA 2026.9 answers (None, None) for every child device (energy
            # management); child lookup in the helper only came in 2026.10.
            target_entry = _child_device_entry(hass, device_id)
        if target_entry is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_write_target",
                translation_placeholders={"target": f"device_id={device_id}"},
            )
    elif config_entry_id:
        target_entry = hass.config_entries.async_get_entry(config_entry_id)
        if target_entry is None or target_entry.domain != DOMAIN:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_write_target",
                translation_placeholders={
                    "target": f"config_entry_id={config_entry_id}"
                },
            )
    else:
        loaded_entries = [
            entry
            for entry in hass.config_entries.async_entries(DOMAIN)
            if entry.state is ConfigEntryState.LOADED and hasattr(entry, "runtime_data")
        ]
        if len(loaded_entries) > 1:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="ambiguous_write_target",
                translation_placeholders={"count": str(len(loaded_entries))},
            )
        return loaded_entries[0] if loaded_entries else None

    if (
        target_entry is None
        or target_entry.state is not ConfigEntryState.LOADED
        or not hasattr(target_entry, "runtime_data")
    ):
        target = (
            f"device_id={device_id}"
            if device_id
            else f"config_entry_id={config_entry_id}"
        )
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="invalid_write_target",
            translation_placeholders={"target": target},
        )
    return target_entry


async def async_unload_entry(hass: HomeAssistant, entry: LuxtronikConfigEntry) -> bool:
    """Unload a config entry."""
    if unload_ok := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        await entry.runtime_data.async_shutdown()

    # Unregister service when no entries remain
    remaining = [
        e
        for e in hass.config_entries.async_entries(DOMAIN)
        if e.entry_id != entry.entry_id
    ]
    if not remaining:
        hass.services.async_remove(DOMAIN, SERVICE_WRITE)

    return unload_ok


async def update_listener(
    hass: HomeAssistant, config_entry: LuxtronikConfigEntry
) -> None:
    """Handle options update."""
    await hass.config_entries.async_reload(config_entry.entry_id)


# Config entries older than this were last written by a 2023 release. The
# steps that brought them forward (prefix defaults, the 2023 entity renames)
# were retired in 2026.12: no install in Home Assistant's analytics still ran
# a release that old. Such an entry has to be removed and added again.
_MIN_MIGRATABLE_VERSION = 7

# The first release that shipped each remaining step, keyed by the version the
# step writes. A test flags a step once it is 2 years older than the current
# release (`registry_cleanup.retirement_due`); retire it only after HA's
# analytics show no install on an older release.
MIGRATION_ADDED_IN: Final[dict[int, str]] = {
    8: "2025.10.1",
    9: "2026.05.18",
    10: "2026.08.15",
}


async def async_migrate_entry(hass: HomeAssistant, config_entry: ConfigEntry) -> bool:
    """Migrate old entry to the latest version."""
    _check_ha_version()
    current_version = config_entry.version
    latest_version = CONFIG_ENTRY_VERSION

    if current_version < _MIN_MIGRATABLE_VERSION:
        # False puts the entry in MIGRATION_ERROR. The `else` below would
        # refuse it too, but only this message names the remedy.
        LOGGER.error(
            "Config entry %s has version %s, which this release can no longer "
            "migrate (versions before %s date from 2023). Remove the "
            "integration and add it again",
            config_entry.title,
            current_version,
            _MIN_MIGRATABLE_VERSION,
        )
        return False

    while current_version < latest_version:
        LOGGER.debug("Starting migration from version %s", current_version)
        new_data = {**config_entry.data}

        if current_version == 7:
            await _rename_curve_entities(hass, config_entry)
            await _async_update_config_entry(hass, config_entry, new_data, 8)
            current_version = 8

        elif current_version == 8:
            await _fix_select_entity_unique_ids(hass, config_entry)
            await _async_update_config_entry(hass, config_entry, new_data, 9)
            current_version = 9

        elif current_version == 9:
            await _rename_aux_heater_energy_entities(hass, config_entry)
            await _async_update_config_entry(hass, config_entry, new_data, 10)
            current_version = 10

        else:
            # A CONFIG_ENTRY_VERSION bump without its step: without this the
            # loop never advances and Home Assistant hangs at startup.
            LOGGER.error(
                "Config entry %s has version %s, which this release has no "
                "migration step for. Install a fixed release, or report this "
                "as an issue",
                config_entry.title,
                current_version,
            )
            return False

    LOGGER.info("Migration to version %s successful", current_version)
    return True


async def _async_update_config_entry(
    hass: HomeAssistant, config_entry: ConfigEntry, data: dict[str, Any], version: int
) -> None:
    """Update config entry with new data and version."""
    hass.config_entries.async_update_entry(config_entry, data=data, version=version)


async def _rename_aux_heater_energy_entities(
    hass: HomeAssistant, config_entry: ConfigEntry
):
    """Rename the two aux heater energy counters for version 10 migration.

    Their old names were near-synonymous and gave no hint which register
    each read, and "second heat generator" was outright wrong for 1140 -
    it counts the same element as 1059, not ZWE2. The new keys name the
    register, which never changes, while the firmware era each belongs to
    is carried by the translated name. #733
    """
    await _up_many(
        hass,
        config_entry,
        {
            P.SENSOR: [
                (
                    "additional_heat_generator_amount_counter",
                    SK.ADDITIONAL_HEAT_GENERATOR_ENERGY_P1059,
                ),
                (
                    "second_heat_generator_amount_counter",
                    SK.ADDITIONAL_HEAT_GENERATOR_ENERGY_P1140,
                ),
            ],
        },
    )


async def _rename_curve_entities(
    hass: HomeAssistant, config_entry: ConfigEntry
):  # pragma: no cover
    await _up_many(
        hass,
        config_entry,
        {
            P.NUMBER: [
                ("flow_in_circuit2_temperature", SK.FLOW_IN_CIRCUIT1_TEMPERATURE),
                ("flow_in_circuit3_temperature", SK.FLOW_IN_CIRCUIT2_TEMPERATURE),
                (
                    "flow_in_circuit2_target_temperature",
                    SK.FLOW_IN_CIRCUIT1_TARGET_TEMPERATURE,
                ),
                (
                    "flow_in_circuit3_target_temperature",
                    SK.FLOW_IN_CIRCUIT2_TARGET_TEMPERATURE,
                ),
                (
                    "heating_circuit_curve1_temperature",
                    SK.HEATING_CURVE_END_TEMPERATURE,
                ),
                (
                    "heating_circuit_curve2_temperature",
                    SK.HEATING_CURVE_PARALLEL_SHIFT_TEMPERATURE,
                ),
                (
                    "heating_circuit_curve_night_temperature",
                    SK.HEATING_CURVE_NIGHT_TEMPERATURE,
                ),
                (
                    "heating_circuit2_curve1_temperature",
                    SK.HEATING_CURVE_CIRCUIT1_END_TEMPERATURE,
                ),
                (
                    "heating_circuit2_curve2_temperature",
                    SK.HEATING_CURVE_CIRCUIT1_PARALLEL_SHIFT_TEMPERATURE,
                ),
                (
                    "heating_circuit2_curve_night_temperature",
                    SK.HEATING_CURVE_CIRCUIT1_NIGHT_TEMPERATURE,
                ),
                (
                    "heating_circuit3_curve1_temperature",
                    SK.HEATING_CURVE_CIRCUIT3_END_TEMPERATURE,
                ),
                (
                    "heating_circuit3_curve2_temperature",
                    SK.HEATING_CURVE_CIRCUIT3_PARALLEL_SHIFT_TEMPERATURE,
                ),
                (
                    "heating_circuit3_curve_night_temperature",
                    SK.HEATING_CURVE_CIRCUIT3_NIGHT_TEMPERATURE,
                ),
            ]
        },
    )


async def _async_remove_empty_dhw_device(
    hass: HomeAssistant, config_entry: ConfigEntry, coordinator: LuxtronikCoordinator
) -> None:
    """Drop the hot water device once solar is ruled out and it holds nothing.

    Until #880 the solar entities sat on the DHW device itself; they now sit
    on the Solar child device under it. On a unit without hot water they were
    the only thing that put the DHW device in the registry, so it goes too
    once `registry_cleanup.UNDETECTED_SOLAR` has removed them and nothing is
    left on it - that also tidies an empty DHW device on a heating-only unit
    that never had phantom solar. Without solar the Solar child is not in
    `device_infos`, so `_async_delete_legacy_devices` has already pruned it.

    Runs after the whole cleanup table, so a device another rule emptied goes
    on the same setup.
    """
    if not solar_ruled_out(coordinator) or coordinator.has_domestic_water:
        return
    ent_reg = async_get(hass)
    dev_reg = dr.async_get(hass)
    # `async_get_device(identifiers=...)` is deprecated since HA 2026.9 and
    # removed in 2027.8; identifiers are only unique within a config entry.
    (identifier,) = coordinator.device_identifiers(DeviceKey.domestic_water)
    device = dev_reg.async_get_device_by_identifier(identifier, config_entry.entry_id)
    if device is None:
        return
    if not async_entries_for_device(ent_reg, device.id, include_disabled_entities=True):
        dev_reg.async_remove_device(device.id)
        LOGGER.info("Removed the empty hot water device - no hot water detected")


async def _fix_select_entity_unique_ids(
    hass: HomeAssistant, config_entry: ConfigEntry
) -> None:
    """Fix select entity unique_ids incorrectly using binary_sensor prefix.

    PR #563 fixed ENTITY_ID_FORMAT import in select.py from
    homeassistant.components.binary_sensor to homeassistant.components.select,
    changing unique_ids from binary_sensor.{prefix}_xxx to select.{prefix}_xxx.
    Migrate old unique_ids to prevent duplicate entities.
    """
    prefix = config_entry.data[CONF_HA_SENSOR_PREFIX]
    ent_reg = async_get(hass)
    select_keys = [
        SK.THERMAL_DESINFECTION_DAY,
        SK.DOMESTIC_WATER_MODE_SELECTOR,
        SK.HEATING_MODE_SELECTOR,
    ]
    for key in select_keys:
        old_unique_id = f"binary_sensor.{prefix}_{key}"
        new_unique_id = f"select.{prefix}_{key}"
        entity_id = ent_reg.async_get_entity_id(P.SELECT, DOMAIN, old_unique_id)
        if entity_id is not None:
            try:
                ent_reg.async_update_entity(entity_id, new_unique_id=new_unique_id)
                LOGGER.info(
                    "Migrated select entity unique_id: %s -> %s",
                    old_unique_id,
                    new_unique_id,
                )
            except ValueError as err:
                LOGGER.warning(
                    "Could not migrate select entity %s: %s",
                    old_unique_id,
                    err,
                )


async def _up_many(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    mappings: dict[P, list[tuple[str, SK]]],
):
    prefix = config_entry.data[CONF_HA_SENSOR_PREFIX]
    ent_reg = async_get(hass)

    for platform, items in mappings.items():
        for ident, new_id in items:
            entity_id = f"{platform}.{prefix}_{ident}"
            new_ident = f"{platform}.{prefix}_{new_id}"
            try:
                ent_reg.async_update_entity(
                    entity_id, new_entity_id=new_ident, new_unique_id=new_ident
                )
            except KeyError as err:
                LOGGER.info(
                    "Skip rename entity - Not existing: %s -> %s",
                    entity_id,
                    new_ident,
                    exc_info=err,
                )
            except ValueError as err:
                LOGGER.warning(
                    "Could not rename entity %s -> %s",
                    entity_id,
                    new_ident,
                    exc_info=err,
                )
            except Exception as err:
                LOGGER.error(
                    "Could not rename entity %s -> %s",
                    entity_id,
                    new_ident,
                    exc_info=err,
                )


def _identifiers_exists(
    identifiers_list: list[set[tuple[str, str]]], identifiers: set[tuple[str, str]]
) -> bool:
    return any(ident == identifiers for ident in identifiers_list)


async def _async_delete_legacy_devices(
    hass: HomeAssistant, config_entry: ConfigEntry, coordinator: LuxtronikCoordinator
) -> None:
    """Remove device-registry entries that no longer match this device's model.

    Takes an already-connected coordinator rather than connecting itself, so
    it can run from `async_setup_entry` (where `ConfigEntryNotReady` gives
    automatic retries) instead of from `async_migrate_entry`, which does not
    retry on failure (see I10 follow-up).
    """
    dr_instance = dr.async_get(hass)
    devices: list[dr.DeviceEntry] = dr.async_entries_for_config_entry(
        dr_instance, config_entry.entry_id
    )
    identifiers_list = [
        coordinator.device_identifiers(key) for key in coordinator.device_infos
    ]
    for device_entry in devices:
        if not _identifiers_exists(identifiers_list, device_entry.identifiers):
            dr_instance.async_remove_device(device_entry.id)
    # Child devices are kept apart in the registry and never listed above, so
    # an unconfigured mixing circuit is looked up by its own identifier.
    for key in CHILD_DEVICE_KEYS:
        if key in coordinator.device_infos:
            continue
        for identifier in coordinator.device_identifiers(key):
            child = dr_instance.async_get_child_device_by_identifier(
                identifier, config_entry.entry_id
            )
            if child is not None:
                dr_instance.async_remove_device(child.id)
