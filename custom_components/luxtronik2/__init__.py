"""The Luxtronik heatpump integration."""

# region Imports
from __future__ import annotations

from typing import Any, Final

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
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
)
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.entity_registry import async_get
from homeassistant.helpers.typing import ConfigType

from . import log_capture  # noqa: F401 - attaches the diagnostics log-capture handler
from .const import (
    CONF_HA_SENSOR_PREFIX,
    CONFIG_ENTRY_VERSION,
    DOMAIN,
    LOGGER,
    MIN_HA_VERSION,
    PLATFORMS,
    SensorKey as SK,
)
from .coordinator import LuxtronikCoordinator, connect_and_get_coordinator
from .devices import (
    async_delete_legacy_devices,
    async_remove_empty_dhw_device,
)
from .registry_cleanup import async_remove_stale_entities
from .services import async_setup_services

# endregion Imports

type LuxtronikConfigEntry = ConfigEntry[LuxtronikCoordinator]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the actions once, whether or not an entry loads."""
    async_setup_services(hass)
    return True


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
        # The releases for older cores are named in the message itself, in
        # every translation; update them there when MIN_HA_VERSION moves.
        raise ConfigEntryError(
            translation_domain=DOMAIN,
            translation_key="ha_version_too_old",
            translation_placeholders={
                "minimum": f"{MIN_HA_VERSION[0]}.{MIN_HA_VERSION[1]}",
                "current": f"{MAJOR_VERSION}.{MINOR_VERSION}",
            },
        )


def _root_cause(err: BaseException) -> BaseException:
    """The innermost cause of a chain of `raise ... from ...`.

    The error that reaches setup is connect_and_get_coordinator's
    LuxtronikConnectionError over a ConfigEntryNotReady: from the coordinator's
    connect over the socket error, or from the first refresh over our own
    translated UpdateFailed over the socket error. Only the innermost one is
    the reason; the layers above it would put a second, always English,
    message inside ours.
    """
    while err.__cause__ is not None:
        err = err.__cause__
    return err


async def async_setup_entry(hass: HomeAssistant, entry: LuxtronikConfigEntry) -> bool:
    """Set up Luxtronik from a config entry."""

    config = entry.data

    _check_ha_version()

    try:
        coordinator = await connect_and_get_coordinator(hass, entry)
    except Exception as err:
        # A setup retry, not a repair issue: Home Assistant shows the retry and
        # this reason on the integration card, and it clears by itself.
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key="cannot_connect",
            translation_placeholders={
                "host": str(config.get(CONF_HOST, "unknown")),
                "port": str(config.get(CONF_PORT, "")),
                "error": str(_root_cause(err)),
            },
        ) from err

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
    await async_delete_legacy_devices(hass, entry, coordinator)
    async_remove_stale_entities(hass, entry, coordinator)
    await async_remove_empty_dhw_device(hass, entry, coordinator)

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

    LOGGER.debug("Luxtronik integration setup completed for %s", entry.entry_id)

    return True


async def async_unload_entry(hass: HomeAssistant, entry: LuxtronikConfigEntry) -> bool:
    """Unload a config entry."""
    if unload_ok := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        await entry.runtime_data.async_shutdown()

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
