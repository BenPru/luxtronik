from homeassistant.const import EntityCategory

from .const import (
    CONF_GROUP_AWAY_DATES_DHW,
    CONF_GROUP_AWAY_DATES_HEATING,
    DeviceKey,
    LuxParameter as LP,
    SensorKey as SK,
)
from .model import (
    LuxtronikDateEntityDescription,
)

CALENDAR_ENTITIES: list[LuxtronikDateEntityDescription] = [
    LuxtronikDateEntityDescription(
        key=SK.AWAY_DHW_STARTDATE,
        luxtronik_key=LP.P0732_AWAY_DHW_STARTDATE,
        device_key=DeviceKey.domestic_water,
        option_group=CONF_GROUP_AWAY_DATES_DHW,
        entity_category=EntityCategory.CONFIG,
    ),
    LuxtronikDateEntityDescription(
        key=SK.AWAY_DHW_ENDDATE,
        luxtronik_key=LP.P0007_AWAY_DHW_ENDDATE,
        device_key=DeviceKey.domestic_water,
        option_group=CONF_GROUP_AWAY_DATES_DHW,
        entity_category=EntityCategory.CONFIG,
    ),
    LuxtronikDateEntityDescription(
        key=SK.AWAY_HEATING_STARTDATE,
        luxtronik_key=LP.P0731_AWAY_HEATING_STARTDATE,
        device_key=DeviceKey.heating,
        option_group=CONF_GROUP_AWAY_DATES_HEATING,
        entity_category=EntityCategory.CONFIG,
    ),
    LuxtronikDateEntityDescription(
        key=SK.AWAY_HEATING_ENDDATE,
        luxtronik_key=LP.P0006_AWAY_HEATING_ENDDATE,
        device_key=DeviceKey.heating,
        option_group=CONF_GROUP_AWAY_DATES_HEATING,
        entity_category=EntityCategory.CONFIG,
    ),
]
