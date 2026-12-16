"""The Luxtronik actions, registered once when the integration loads.

Registered from `async_setup`, not per config entry, so they exist while the
heat pump is unreachable at startup: automations that use them still validate,
and a call says why it cannot run instead of "action not found".
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from homeassistant.components.sensor import (
    DOMAIN as SENSOR_DOMAIN,
    SensorDeviceClass,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_CONFIG_ENTRY_ID, ATTR_DEVICE_ID, ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import (
    config_validation as cv,
    device_registry as dr,
    service,
)
from homeassistant.helpers.entity import Entity

from .common import normalize_write_value
from .const import (
    ATTR_PARAMETER,
    ATTR_VALUE,
    DOMAIN,
    SERVICE_RECALCULATE_EVU,
    SERVICE_WRITE,
    SERVICE_WRITE_SCHEMA,
    WRITABLE_PARAMETER_PREFIXES,
    SensorKey,
)
from .devices import child_device_entry

if TYPE_CHECKING:
    from . import LuxtronikConfigEntry


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the actions of the Luxtronik integration."""

    async def write_parameter(call: ServiceCall) -> None:
        """Write a parameter to the Luxtronik heatpump."""
        parameter = call.data.get(ATTR_PARAMETER)
        if not parameter or not isinstance(parameter, str):
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_parameter_name",
                translation_placeholders={"parameter": str(parameter)},
            )

        # int for identity datatypes (Unknown, ...), float kept for scaled ones
        value = normalize_write_value(call.data.get(ATTR_VALUE))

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

        target_entry = _resolve_write_target(hass, call.data)
        await target_entry.runtime_data.async_write(parameter, value)

    hass.services.async_register(
        DOMAIN, SERVICE_WRITE, write_parameter, schema=SERVICE_WRITE_SCHEMA
    )

    service.async_register_platform_entity_service(
        hass,
        DOMAIN,
        SERVICE_RECALCULATE_EVU,
        entity_domain=SENSOR_DOMAIN,
        schema={},
        func=_async_recalculate_evu,
        entity_device_classes=[SensorDeviceClass.ENUM],
    )


async def _async_recalculate_evu(entity: Entity, call: ServiceCall) -> None:
    """Rebuild the EVU window of a Status sensor from its recorder history."""
    # Imported here: at module level it is circular (sensor imports the
    # package, whose __init__ imports this module).
    from .sensor import LuxtronikStatusSensorEntity

    if (
        not isinstance(entity, LuxtronikStatusSensorEntity)
        or entity.entity_description.key != SensorKey.STATUS
    ):
        # A device or area target also reaches other enum sensors, such as
        # Smart Grid Status; only naming one of them explicitly is an error.
        if entity.entity_id in cv.ensure_list(call.data.get(ATTR_ENTITY_ID)):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="evu_status_required"
            )
        return
    await entity.async_recalculate_evu()


def _resolve_write_target(
    hass: HomeAssistant, service_data: Mapping[str, Any]
) -> LuxtronikConfigEntry:
    """Resolve which loaded Luxtronik config entry a `write` service call targets.

    An explicit `device_id` or `config_entry_id` in the service call data pins
    the write to that specific heat pump; `device_id` takes precedence if both
    are given. With no explicit target, falls back to the single loaded config
    entry (pre-existing single-pump behavior) - but raises rather than
    guessing when more than one entry is loaded, since silently picking one
    would risk writing a parameter to the wrong physical heat pump. With no
    entry loaded at all (heat pump unreachable since startup), raises too.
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
            target_entry = child_device_entry(hass, device_id)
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
        if not loaded_entries:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="no_loaded_entry"
            )
        return loaded_entries[0]

    if target_entry.state is not ConfigEntryState.LOADED or not hasattr(
        target_entry, "runtime_data"
    ):
        target = (
            f"device_id={device_id}"
            if device_id
            else f"config_entry_id={config_entry_id}"
        )
        # The id is right, the heat pump just isn't loaded (unreachable since
        # startup, or the entry is disabled): say that, not "wrong target".
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="write_target_not_loaded",
            translation_placeholders={"target": target},
        )
    return target_entry
