"""Config flow to configure the Luxtronik heatpump controller integration."""

# region Imports
from __future__ import annotations

from typing import Any

from homeassistant import config_entries
from homeassistant.components import network
from homeassistant.config_entries import (
    SOURCE_DHCP,
    ConfigEntryState,
    ConfigFlowResult,
)
from homeassistant.const import (
    CONF_HOST,
    CONF_PORT,
    CONF_TIMEOUT,
    MAJOR_VERSION,
    MINOR_VERSION,
)
from homeassistant.core import callback
from homeassistant.data_entry_flow import AbortFlow
from homeassistant.helpers import selector
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
from homeassistant.util.network import is_ip_address

from .const import (
    CONF_DISABLED_ENTITY_GROUPS,
    CONF_HA_SENSOR_CURRENT_POWER_CONSUMPTION,
    CONF_HA_SENSOR_INDOOR_TEMPERATURE,
    CONF_HA_SENSOR_PREFIX,
    CONF_MAX_DATA_LENGTH,
    CONF_RBE_CALCULATED_ROOM_TARGET,
    CONF_UPDATE_INTERVAL,
    CONFIG_ENTRY_VERSION,
    DEFAULT_HOST,
    DEFAULT_MAX_DATA_LENGTH,
    DEFAULT_PORT,
    DEFAULT_TIMEOUT,
    DEFAULT_UPDATE_INTERVAL_OPTION,
    DOMAIN,
    ENTITY_GROUP_SECTIONS,
    LOGGER,
    MIN_HA_VERSION,
    EntityGroup,
    LuxRoomThermostatType,
)
from .coordinator import (
    LuxtronikConnectionError,
    LuxtronikCoordinator,
    LuxtronikSerialNumberError,
    connect_and_get_coordinator,
)
from .entity_groups import GROUPED_ENTITIES, disabled_entity_groups
from .lux_helper import discover
from .schema_compat import vol
from .schema_helper import build_options_schema, build_user_data_schema

# endregion Imports

SELECT_DEVICE_LABEL = "select_device_to_configure"
MANUAL_ENTRY_VALUE = "__manual_entry__"


def _unsupported_core_abort(
    flow: config_entries.ConfigFlow | config_entries.OptionsFlow,
) -> ConfigFlowResult | None:
    """Abort a flow on a Home Assistant core older than `MIN_HA_VERSION`.

    Home Assistant 2026.8 serializes forms with voluptuous_serialize, which
    cannot convert the probatio schemas, so any form there ends in a generic
    "Unknown error". Setup refuses the same cores with the same message.
    DHCP discovery is left alone: its confirmation form has no fields to
    convert, and setup then shows the message, where an aborted discovery
    would be silent.
    """
    if (MAJOR_VERSION, MINOR_VERSION) >= MIN_HA_VERSION:
        return None
    return flow.async_abort(
        reason="unsupported_ha_version",
        description_placeholders={
            "min_version": f"{MIN_HA_VERSION[0]}.{MIN_HA_VERSION[1]}",
            "ha_version": f"{MAJOR_VERSION}.{MINOR_VERSION}",
        },
    )


class LuxtronikFlowHandler(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a Luxtronik heatpump controller config flow."""

    VERSION = CONFIG_ENTRY_VERSION

    def __init__(self) -> None:
        """Initialize the config flow with per-instance discovery state.

        Must not be class-level: two flows running concurrently (e.g. two
        users, or discovery + manual entry at the same time) would otherwise
        share the same discovered-device lists.
        """
        super().__init__()
        self._all_devices: list[dict[str, Any]] = []
        self._available_devices: list[dict[str, Any]] = []
        # Set by `async_step_dhcp` for its confirmation step.
        self._discovered_title = ""
        self._discovered_config: dict[str, Any] = {}

    def _build_config(
        self,
        host: str,
        port: int,
        timeout: float = DEFAULT_TIMEOUT,
        max_data_length: int = DEFAULT_MAX_DATA_LENGTH,
    ) -> dict[str, Any]:
        return {
            CONF_HOST: host,
            CONF_PORT: port,
            CONF_TIMEOUT: timeout,
            CONF_MAX_DATA_LENGTH: max_data_length,
        }

    async def _discover_devices(self) -> list[tuple[str, int | None]]:
        """Run device discovery in executor.

        Enumerates every enabled IPv4 adapter via HA's network helper, vs
        just the default adapter we'd get if we passed ``255.255.255.255``.
        """
        broadcasts = await network.async_get_ipv4_broadcast_addresses(self.hass)
        broadcast_addresses = [str(addr) for addr in broadcasts]
        return await self.hass.async_add_executor_job(discover, broadcast_addresses)

    async def _set_unique_id_or_abort(
        self, coordinator: LuxtronikCoordinator, config: dict[str, Any]
    ) -> ConfigFlowResult | None:
        """Set unique ID, returning an abort result if the flow should stop.

        Returns None if the flow should proceed to create/update the entry.
        """
        host = config[CONF_HOST]
        port = config[CONF_PORT]
        try:
            serial_unique_id = coordinator.unique_id
        except LuxtronikSerialNumberError as err:
            LOGGER.error("Could not identify device at %s: %s", host, err)
            return self.async_abort(
                reason="cannot_identify",
                description_placeholders={
                    "host": host,
                    "error": str(err),
                },
            )

        try:
            # A discovered heat pump waiting for confirmation holds the same
            # unique ID. Home Assistant closes that flow once this one adds it.
            await self.async_set_unique_id(serial_unique_id, raise_on_progress=False)
            self._abort_if_unique_id_configured()
            return None
        except AbortFlow:
            return self._abort_already_configured(serial_unique_id, host, port)

    def _abort_already_configured(
        self, serial_unique_id: str, host: str, port: int
    ) -> ConfigFlowResult:
        """Abort with the *reason* the device counts as already configured.

        The unique ID is the heat pump's serial number, so a second endpoint
        aborting here means it reported a serial that an existing entry
        already uses - i.e. it is the same physical controller reached a
        second way (a duplicate port forward is the usual cause, see issue
        #724), not a second pump. Naming the conflicting entry turns an
        otherwise unexplained "This device is already configured." into
        something the user can act on.
        """
        conflict = next(
            (
                entry
                for entry in self._async_current_entries()
                if entry.unique_id == serial_unique_id
            ),
            None,
        )
        if conflict is None:
            LOGGER.debug(
                "Device at %s:%s (serial '%s') is already configured",
                host,
                port,
                serial_unique_id,
            )
            return self.async_abort(reason="already_configured")

        conflict_host = conflict.data.get(CONF_HOST)
        conflict_port = conflict.data.get(CONF_PORT)
        LOGGER.warning(
            "Device at %s:%s reports serial '%s', which is already configured as "
            "'%s' (%s:%s). Both addresses reach the same heat pump - check for a "
            "duplicate port forward if you expected two separate units",
            host,
            port,
            serial_unique_id,
            conflict.title,
            conflict_host,
            conflict_port,
        )
        return self.async_abort(
            reason="already_configured_serial",
            description_placeholders={
                "host": f"{host}:{port}",
                "serial": serial_unique_id,
                "existing_host": f"{conflict_host}:{conflict_port}",
                "existing_title": conflict.title,
            },
        )

    @staticmethod
    def _entry_title_and_data(
        config: dict[str, Any], coordinator: LuxtronikCoordinator
    ) -> tuple[str, dict[str, Any]]:
        manufacturer = coordinator.manufacturer or "Luxtronik"
        title = f"{manufacturer} @ {config[CONF_HOST]}:{config[CONF_PORT]}"
        prefix = f"luxtronik_{coordinator.unique_id}"
        return title, {CONF_HA_SENSOR_PREFIX: prefix, **config}

    def _create_entry(
        self, config: dict[str, Any], coordinator: LuxtronikCoordinator
    ) -> ConfigFlowResult:
        title, data = self._entry_title_and_data(config, coordinator)
        return self.async_create_entry(title=title, data=data)

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle a flow initiated by the user."""
        if (abort := _unsupported_core_abort(self)) is not None:
            return abort
        try:
            LOGGER.debug("Starting async_step_user")

            LOGGER.debug("Starting discovery of Luxtronik devices on network")
            device_list = await self._discover_devices()
        except OSError as err:
            LOGGER.warning("Device discovery failed due to a network error: %s", err)
            return self.async_show_form(
                step_id="manual_entry",
                data_schema=build_user_data_schema(),
                errors={"base": "cannot_connect"},
            )
        except Exception:  # pylint: disable=broad-except
            LOGGER.exception("Could not handle config_flow.async_step_user")
            return self.async_show_form(
                step_id="manual_entry",
                data_schema=build_user_data_schema(),
                errors={"base": "unknown"},
            )

        configured_hosts_ports = {
            (entry.data.get(CONF_HOST), entry.data.get(CONF_PORT))
            for entry in self._async_current_entries()
        }

        self._all_devices = [
            {
                "host": host,
                "port": port,
                "configured": (host, port) in configured_hosts_ports,
            }
            for host, port in device_list
        ]
        LOGGER.debug("All discovered devices with config status: %s", self._all_devices)

        self._available_devices = [d for d in self._all_devices if not d["configured"]]
        LOGGER.debug("Available (unconfigured) devices: %s", self._available_devices)

        if self._available_devices:
            device_options_list: list[selector.SelectOptionDict] = [
                selector.SelectOptionDict(
                    value=f"{d['host']}:{d['port']}",
                    label=f"{d['host']}:{d['port']}",
                )
                for d in self._available_devices
            ]
            # Manual entry must always be reachable, even while discovered
            # devices are pending selection - a pump on another subnet
            # can't be added otherwise.
            device_options_list.append(
                selector.SelectOptionDict(
                    value=MANUAL_ENTRY_VALUE, label="Enter host manually"
                )
            )

            LOGGER.debug("Presenting selection form for available devices")
            LOGGER.debug("device_options_list=%s", device_options_list)

            return self.async_show_form(
                step_id="select_devices",
                data_schema=vol.Schema(
                    {
                        vol.Required(SELECT_DEVICE_LABEL): selector.SelectSelector(
                            selector.SelectSelectorConfig(
                                options=device_options_list,
                                multiple=False,  # ✅ Only one device selectable
                                mode=selector.SelectSelectorMode.DROPDOWN,
                            )
                        )
                    }
                ),
                description_placeholders={
                    "configured": ", ".join(
                        f"{d['host']}:{d['port']}"
                        for d in self._all_devices
                        if d["configured"]
                    )
                },
            )

        LOGGER.debug(
            "All discovered devices are already configured. Showing manual entry form."
        )
        return self.async_show_form(
            step_id="manual_entry", data_schema=build_user_data_schema()
        )

    async def async_step_select_devices(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle user selection of a discovered device."""
        if user_input is None:
            return await self.async_step_user()

        device_str = user_input.get(SELECT_DEVICE_LABEL)
        if device_str is None:
            return self.async_abort(reason="unknown")
        if device_str == MANUAL_ENTRY_VALUE:
            return await self.async_step_manual_entry()
        host, port = device_str.split(":")
        config = self._build_config(host, int(port))

        try:
            coordinator = await connect_and_get_coordinator(self.hass, config)
        except LuxtronikConnectionError as err:
            return self.async_abort(
                reason="cannot_connect",
                description_placeholders={
                    "host": err.host,
                    "connect_error": str(err.original),
                },
            )

        if abort_result := await self._set_unique_id_or_abort(coordinator, config):
            return abort_result

        return self._create_entry(config, coordinator)

    async def async_step_manual_entry(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle manual entry of host and port."""
        if user_input is None:
            LOGGER.debug("Showing manual entry form")
            return self.async_show_form(
                step_id="manual_entry", data_schema=build_user_data_schema()
            )

        config = self._build_config(
            user_input[CONF_HOST],
            int(user_input[CONF_PORT]),
            float(user_input.get(CONF_TIMEOUT, DEFAULT_TIMEOUT)),
            int(user_input.get(CONF_MAX_DATA_LENGTH, DEFAULT_MAX_DATA_LENGTH)),
        )

        try:
            coordinator = await connect_and_get_coordinator(self.hass, config)
        except LuxtronikConnectionError as err:
            return self.async_abort(
                reason="cannot_connect",
                description_placeholders={
                    "host": err.host,
                    "connect_error": str(err.original),
                },
            )

        if abort_result := await self._set_unique_id_or_abort(  # pragma: no cover
            coordinator, config
        ):
            return abort_result

        return self._create_entry(config, coordinator)

    async def async_step_dhcp(
        self, discovery_info: DhcpServiceInfo
    ) -> ConfigFlowResult:
        """Prepare configuration for a DHCP discovered Luxtronik heatpump."""
        try:
            LOGGER.debug(
                "DHCP discovered a possible Luxtronik device '%s' @ '%s'",
                discovery_info.hostname,
                discovery_info.ip,
            )

            configured = [
                entry
                for entry in self._async_current_entries()
                if entry.data.get(CONF_HOST) == discovery_info.ip
            ]

            # Check if IP is already configured
            if configured:
                for entry in configured:
                    # The heat pump is back: don't wait for the next retry.
                    if entry.state is ConfigEntryState.SETUP_RETRY:
                        self.hass.config_entries.async_schedule_reload(entry.entry_id)
                LOGGER.debug(
                    "DHCP IP '%s' is already configured as Luxtronik device, aborting.",
                    discovery_info.ip,
                )
                return self.async_abort(reason="already_configured")

            try:
                heatpump_list = await self._discover_devices()
            except OSError as err:
                # The search only finds the port, so go on with the default
                # one. Another program (BACnet) can hold a port it binds.
                LOGGER.debug("Network search failed during discovery: %s", err)
                heatpump_list = []

            # Check if DHCP device was also discovered as Luxtronik device
            matched = next(
                (
                    (host, port)
                    for host, port in heatpump_list
                    if host == discovery_info.ip
                ),
                None,
            )

            host, port = matched if matched else (discovery_info.ip, DEFAULT_PORT)

            if matched:
                LOGGER.debug(
                    "DHCP device '%s:%s' not yet configured, and recognized as Luxtronik device!",
                    host,
                    port,
                )
            else:
                # Debug: the MAC prefixes in the manifest also match other
                # devices, which end up here on every Home Assistant start.
                LOGGER.debug(
                    "DHCP IP: %s was not discovered as being a Luxtronik device. Will try to connect anyway, using default port %s",
                    discovery_info.ip,
                    DEFAULT_PORT,
                )

            config = self._build_config(host, int(port or DEFAULT_PORT))

            try:
                coordinator = await connect_and_get_coordinator(self.hass, config)
            except LuxtronikConnectionError as err:
                return self.async_abort(
                    reason="cannot_connect",
                    description_placeholders={
                        "host": err.host,
                        "connect_error": str(err.original),
                    },
                )

            try:
                # An older discovery still waiting for confirmation has an
                # outdated address, and Home Assistant won't report the new
                # one again. Without this, this flow is the one that aborts.
                for flow in self._async_in_progress(
                    include_uninitialized=True,
                    match_context={
                        "source": SOURCE_DHCP,
                        "unique_id": coordinator.unique_id,
                    },
                ):
                    self.hass.config_entries.flow.async_abort(flow["flow_id"])
                existing_entry = await self.async_set_unique_id(coordinator.unique_id)
            except LuxtronikSerialNumberError as err:
                LOGGER.error(
                    "Could not identify DHCP-discovered device at %s: %s", host, err
                )
                return self.async_abort(
                    reason="cannot_identify",
                    description_placeholders={"host": host, "error": str(err)},
                )
            # Follow the heat pump to a new IP address, but leave a hostname
            # alone: that is the user's choice and survives an IP change.
            keep_address = existing_entry is not None and not is_ip_address(
                str(existing_entry.data.get(CONF_HOST))
            )
            self._abort_if_unique_id_configured(
                updates=None
                if keep_address
                else {CONF_HOST: host, CONF_PORT: int(port or DEFAULT_PORT)},
                # Our own update listener (see __init__.py) already reloads the
                # entry on any data/options change, so core scheduling its own
                # reload here as well is redundant and triggers a deprecation
                # warning ("has an update listener and should use it for
                # scheduling a reload"), which will start failing in 2026.12.
                reload_on_update=False,
            )

            self._discovered_title, self._discovered_config = (
                self._entry_title_and_data(config, coordinator)
            )
            # The form can stay open for weeks; don't keep a connection to a
            # heat pump that may never be added here.
            await coordinator.async_shutdown()
            return await self.async_step_discovery_confirm()

        except AbortFlow:
            raise
        except Exception as err:
            LOGGER.error("Unhandled DHCP discovery error", exc_info=err)
            return self.async_abort(reason="unknown")

    async def async_step_discovery_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask before adding a discovered heat pump.

        Creating the entry straight away also brought a deleted heat pump
        back: Home Assistant rediscovers a device when its entry is removed.
        """
        if user_input is not None:
            # Another entry may have identified itself as this heat pump since.
            self._abort_if_unique_id_configured()
            return self.async_create_entry(
                title=self._discovered_title, data=self._discovered_config
            )

        placeholders = {"name": self._discovered_title}
        # The name on the card under "Discovered".
        self.context["title_placeholders"] = placeholders
        return self.async_show_form(
            step_id="discovery_confirm", description_placeholders=placeholders
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle reconfiguration of the integration."""
        if (abort := _unsupported_core_abort(self)) is not None:
            return abort
        reconfigure_entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}

        if user_input is not None:
            entry_data = reconfigure_entry.data
            LOGGER.debug(
                "Reconfigure submitted with user_input=%s and existing entry_data=%s",
                user_input,
                entry_data,
            )
            config = self._build_config(
                user_input[CONF_HOST],
                int(user_input[CONF_PORT]),
                float(
                    user_input.get(
                        CONF_TIMEOUT,
                        entry_data.get(CONF_TIMEOUT, DEFAULT_TIMEOUT),
                    )
                ),
                int(
                    user_input.get(
                        CONF_MAX_DATA_LENGTH,
                        entry_data.get(CONF_MAX_DATA_LENGTH, DEFAULT_MAX_DATA_LENGTH),
                    )
                ),
            )
            LOGGER.debug("Reconfigure built config=%s", config)

            try:
                coordinator = await connect_and_get_coordinator(self.hass, config)
            except LuxtronikConnectionError as err:
                LOGGER.warning(
                    "Reconfigure connection failed for host=%s port=%s: %s",
                    config[CONF_HOST],
                    config[CONF_PORT],
                    err,
                )
                errors["base"] = "cannot_connect"
            except Exception:  # pylint: disable=broad-except
                LOGGER.exception("Unexpected exception during reconfigure connect")
                errors["base"] = "unknown"
            else:
                try:
                    LOGGER.debug(
                        "Reconfigure connected and refreshed successfully; entry unique_id=%s, coordinator unique_id=%s",
                        reconfigure_entry.unique_id,
                        coordinator.unique_id,
                    )
                    await self.async_set_unique_id(coordinator.unique_id)
                    # On a loaded entry our update listener (see __init__.py)
                    # does the reload; a second one from the flow is redundant
                    # and logs a deprecation warning. An entry whose setup
                    # failed (the usual case after an IP change) has no
                    # listener, so there the flow has to reload it.
                    update_and_abort = (
                        self.async_update_and_abort
                        if reconfigure_entry.update_listeners
                        else self.async_update_reload_and_abort
                    )
                    if reconfigure_entry.unique_id is None:
                        LOGGER.debug(
                            "Reconfigure updating entry without existing unique_id"
                        )
                        return update_and_abort(
                            reconfigure_entry,
                            unique_id=coordinator.unique_id,
                            data_updates=config,
                        )
                    self._abort_if_unique_id_mismatch()
                    LOGGER.debug("Reconfigure unique_id matches; updating entry")
                    return update_and_abort(
                        reconfigure_entry,
                        unique_id=coordinator.unique_id,
                        data_updates=config,
                    )
                except AbortFlow as err:
                    LOGGER.warning(
                        "Reconfigure aborted during unique_id check: %s",
                        err,
                    )
                    raise
                except LuxtronikSerialNumberError as err:
                    LOGGER.error(
                        "Reconfigure could not identify device at %s: %s",
                        config[CONF_HOST],
                        err,
                    )
                    errors["base"] = "cannot_identify"
                except Exception:  # pylint: disable=broad-except
                    LOGGER.exception("Unexpected exception during reconfigure update")
                    errors["base"] = "unknown"

        form_defaults = {**reconfigure_entry.data, **(user_input or {})}
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=build_user_data_schema(
                host=form_defaults.get(CONF_HOST, DEFAULT_HOST),
                port=form_defaults.get(CONF_PORT, DEFAULT_PORT),
                timeout=form_defaults.get(CONF_TIMEOUT, DEFAULT_TIMEOUT),
                max_data_length=form_defaults.get(
                    CONF_MAX_DATA_LENGTH, DEFAULT_MAX_DATA_LENGTH
                ),
            ),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(  # pragma: no cover
        config_entry: config_entries.ConfigEntry,
    ) -> config_entries.OptionsFlow:
        """Get default options flow."""
        return LuxtronikOptionsFlowHandler()


class LuxtronikOptionsFlowHandler(config_entries.OptionsFlow):
    """Handle a Luxtronik options flow."""

    def _get_value(self, key: str, default=None):
        """Return a value from Luxtronik."""
        return self.config_entry.options.get(
            key, self.config_entry.data.get(key, default)
        )

    def _rbe_calculated_room_target_available(self) -> bool:
        """Offer the RBE room target option only for a plain RBE (#684).

        Unloaded entries have no runtime data; the field is then hidden and a
        stored value is kept by `async_step_user`.
        """
        coordinator = getattr(self.config_entry, "runtime_data", None)
        return (
            getattr(coordinator, "room_thermostat_type", None)
            is LuxRoomThermostatType.rbe
        )

    def _available_entity_groups(self) -> frozenset[EntityGroup]:
        """The groups whose entities can exist on this unit (#880).

        A group's switch is only offered then. Unloaded entries have no
        runtime data: no switch is offered and `async_step_user` keeps the
        stored groups.
        """
        coordinator = getattr(self.config_entry, "runtime_data", None)
        if coordinator is None:
            return frozenset()
        return frozenset(
            description.entity_group
            for _, descriptions in GROUPED_ENTITIES
            for description in descriptions
            if description.entity_group is not None
            and coordinator.entity_supported(description)
        )

    def _save_disabled_entity_groups(
        self, user_input: dict[str, Any], new_options: dict[str, Any]
    ) -> None:
        """Store the switched-off groups from the submitted sections.

        A group whose switch was not offered keeps its stored state; an
        offered one takes its checkbox. Absent means none.
        """
        offered: dict[EntityGroup, bool] = {}
        for section_key, groups in ENTITY_GROUP_SECTIONS.items():
            submitted = user_input.get(section_key) or {}
            for group in groups:
                if group.value in submitted:
                    offered[group] = bool(submitted[group.value])
        disabled = {
            group
            for group in disabled_entity_groups(self.config_entry.options)
            if group not in offered
        } | {group for group, shown in offered.items() if not shown}
        if disabled:
            new_options[CONF_DISABLED_ENTITY_GROUPS] = sorted(
                group.value for group in disabled
            )
        else:
            new_options.pop(CONF_DISABLED_ENTITY_GROUPS, None)

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Start the options flow."""
        if (abort := _unsupported_core_abort(self)) is not None:
            return abort
        return await self.async_step_user(user_input)

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the user options step."""
        try:
            if user_input is not None:
                new_options = dict(self.config_entry.options)
                value = user_input.get(CONF_HA_SENSOR_INDOOR_TEMPERATURE)
                if value:
                    new_options[CONF_HA_SENSOR_INDOOR_TEMPERATURE] = value
                elif (
                    CONF_HA_SENSOR_INDOOR_TEMPERATURE in new_options
                    or CONF_HA_SENSOR_INDOOR_TEMPERATURE in self.config_entry.data
                ):
                    new_options[CONF_HA_SENSOR_INDOOR_TEMPERATURE] = None

                power_value = user_input.get(CONF_HA_SENSOR_CURRENT_POWER_CONSUMPTION)
                if power_value:
                    new_options[CONF_HA_SENSOR_CURRENT_POWER_CONSUMPTION] = power_value
                elif (
                    CONF_HA_SENSOR_CURRENT_POWER_CONSUMPTION in new_options
                    or CONF_HA_SENSOR_CURRENT_POWER_CONSUMPTION
                    in self.config_entry.data
                ):
                    new_options[CONF_HA_SENSOR_CURRENT_POWER_CONSUMPTION] = None

                update_interval = user_input.get(
                    CONF_UPDATE_INTERVAL, DEFAULT_UPDATE_INTERVAL_OPTION
                )
                new_options[CONF_UPDATE_INTERVAL] = update_interval

                # Absent while the field is hidden: keep the stored value.
                if CONF_RBE_CALCULATED_ROOM_TARGET in user_input:
                    new_options[CONF_RBE_CALCULATED_ROOM_TARGET] = bool(
                        user_input[CONF_RBE_CALCULATED_ROOM_TARGET]
                    )

                self._save_disabled_entity_groups(user_input, new_options)

                return self.async_create_entry(title="", data=new_options)

            current_indoor_temp = self._get_value(CONF_HA_SENSOR_INDOOR_TEMPERATURE)
            current_power_consumption_sensor = self._get_value(
                CONF_HA_SENSOR_CURRENT_POWER_CONSUMPTION
            )
            current_interval = self._get_value(
                CONF_UPDATE_INTERVAL, DEFAULT_UPDATE_INTERVAL_OPTION
            )

            return self.async_show_form(
                step_id="user",
                data_schema=build_options_schema(
                    current_indoor_temp=current_indoor_temp,
                    current_power_consumption_sensor=current_power_consumption_sensor,
                    current_interval=current_interval,
                    show_rbe_calculated_room_target=self._rbe_calculated_room_target_available(),
                    current_rbe_calculated_room_target=bool(
                        self._get_value(CONF_RBE_CALCULATED_ROOM_TARGET, False)
                    ),
                    available_groups=self._available_entity_groups(),
                    disabled_groups=disabled_entity_groups(self.config_entry.options),
                ),
                description_placeholders={"name": self.config_entry.title},
            )

        except Exception as err:
            LOGGER.error(
                "Could not handle LuxtronikOptionsFlowHandler.async_step_user: %s",
                user_input,
                exc_info=err,
            )
            return self.async_abort(reason="options_error")
