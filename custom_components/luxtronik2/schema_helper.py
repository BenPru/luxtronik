from typing import Any

from homeassistant.const import CONF_HOST, CONF_PORT, CONF_TIMEOUT
from homeassistant.helpers import selector

from .const import (
    CONF_HA_SENSOR_CURRENT_POWER_CONSUMPTION,
    CONF_HA_SENSOR_INDOOR_TEMPERATURE,
    CONF_MAX_DATA_LENGTH,
    CONF_RBE_CALCULATED_ROOM_TARGET,
    CONF_UPDATE_INTERVAL,
    DEFAULT_HOST,
    DEFAULT_MAX_DATA_LENGTH,
    DEFAULT_PORT,
    DEFAULT_TIMEOUT,
    DEFAULT_UPDATE_INTERVAL_OPTION,
    GROUP_OPTION_KEYS,
    UPDATE_INTERVAL_OPTIONS,
)
from .schema_compat import vol


def build_user_data_schema(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    timeout: float = DEFAULT_TIMEOUT,
    max_data_length: int = DEFAULT_MAX_DATA_LENGTH,
) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_HOST, default=host): str,
            vol.Required(CONF_PORT, default=port): vol.Coerce(int),
            vol.Optional(CONF_TIMEOUT, default=timeout): vol.Coerce(float),
            vol.Optional(CONF_MAX_DATA_LENGTH, default=max_data_length): vol.Coerce(
                int
            ),
        }
    )


def build_options_schema(
    current_indoor_temp: str | None = None,
    current_power_consumption_sensor: str | None = None,
    current_interval: str | None = None,
    show_rbe_calculated_room_target: bool = False,
    current_rbe_calculated_room_target: bool = False,
    current_groups: dict[str, bool] | None = None,
) -> vol.Schema:
    interval_options = [
        selector.SelectOptionDict(value=k, label=k) for k in UPDATE_INTERVAL_OPTIONS
    ]
    fields: dict[Any, Any] = {
        vol.Optional(
            CONF_HA_SENSOR_INDOOR_TEMPERATURE,
            description={"suggested_value": current_indoor_temp},
        ): selector.EntitySelector(
            selector.EntitySelectorConfig(domain="sensor", device_class="temperature")
        ),
        vol.Optional(
            CONF_HA_SENSOR_CURRENT_POWER_CONSUMPTION,
            description={"suggested_value": current_power_consumption_sensor},
        ): selector.EntitySelector(
            selector.EntitySelectorConfig(domain="sensor", device_class="power")
        ),
        vol.Optional(
            CONF_UPDATE_INTERVAL,
            default=current_interval or DEFAULT_UPDATE_INTERVAL_OPTION,
            description={
                "suggested_value": current_interval or DEFAULT_UPDATE_INTERVAL_OPTION
            },
        ): selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=interval_options,
                mode=selector.SelectSelectorMode.DROPDOWN,
            )
        ),
    }
    # Only offered for a plain RBE (#684); the caller decides.
    if show_rbe_calculated_room_target:
        fields[
            vol.Optional(
                CONF_RBE_CALCULATED_ROOM_TARGET,
                default=current_rbe_calculated_room_target,
            )
        ] = selector.BooleanSelector()
    # Group switches (#880): one checkbox per group of entities that cut
    # across devices. All on by default; switching one off removes its
    # entities at setup. Keys absent from `current_groups` read as on.
    groups = current_groups or {}
    for group_key in GROUP_OPTION_KEYS:
        fields[vol.Optional(group_key, default=groups.get(group_key, True))] = (
            selector.BooleanSelector()
        )
    return vol.Schema(fields)
