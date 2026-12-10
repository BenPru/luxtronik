"""The device tree: which devices exist, who their parent is, and their registry upkeep.

`DEVICE_TOPOLOGY` states each device's kind and parent. The heat pump is the
root. Heating, hot water, cooling and ventilation are full sub-devices linked
to it by `via_device_id`. The rest are HA child devices (`parent_device_id`)
that inherit their parent's area; a mixing circuit's parent follows its type
register (#880).

Whether a device is active is detection and stays on the coordinator
(`device_key_active`); this module only reads it.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Final

from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import ChildDeviceInfo
from homeassistant.helpers.entity import DeviceInfo

from .const import MIXING_CIRCUIT_TYPE_PARAMETERS, DeviceKey, LuxMkTypes

if TYPE_CHECKING:
    from .coordinator import LuxtronikCoordinator


class DeviceKind(StrEnum):
    """How a device hangs in the tree."""

    ROOT = "root"  # the heat pump
    SUB = "sub"  # full device, linked to the heat pump by `via_device_id`
    CHILD = "child"  # HA child device: `parent_device_id`, inherits the area


@dataclass(frozen=True, kw_only=True)
class DeviceNode:
    """One device in the tree."""

    kind: DeviceKind
    # A child's fixed parent. A sub-device always hangs off the heat pump.
    parent: DeviceKey | None = None
    # A child whose parent follows its mixing-circuit type register.
    parent_by_type: bool = False


_SUB = DeviceNode(kind=DeviceKind.SUB)
_MIXING_CIRCUIT = DeviceNode(kind=DeviceKind.CHILD, parent_by_type=True)
_UNDER_DHW = DeviceNode(kind=DeviceKind.CHILD, parent=DeviceKey.domestic_water)

# In registration order: a parent comes before its children.
DEVICE_TOPOLOGY: Final[dict[DeviceKey, DeviceNode]] = {
    DeviceKey.heatpump: DeviceNode(kind=DeviceKind.ROOT),
    DeviceKey.heating: _SUB,
    DeviceKey.domestic_water: _SUB,
    DeviceKey.cooling: _SUB,
    DeviceKey.ventilation: _SUB,
    DeviceKey.energy_management: DeviceNode(
        kind=DeviceKind.CHILD, parent=DeviceKey.heatpump
    ),
    DeviceKey.mixing_circuit_1: _MIXING_CIRCUIT,
    DeviceKey.mixing_circuit_2: _MIXING_CIRCUIT,
    DeviceKey.mixing_circuit_3: _MIXING_CIRCUIT,
    DeviceKey.circulation_pump: _UNDER_DHW,
    DeviceKey.solar: _UNDER_DHW,
}

# The device a mixing circuit hangs under, by its type (#880). A
# heating/cooling circuit serves both sides, so it goes on the heat pump.
MIXING_CIRCUIT_PARENTS: Final[dict[LuxMkTypes, DeviceKey]] = {
    LuxMkTypes.discharge: DeviceKey.heating,
    LuxMkTypes.load: DeviceKey.heating,
    LuxMkTypes.cooling: DeviceKey.cooling,
    LuxMkTypes.heating_cooling: DeviceKey.heatpump,
}

CHILD_DEVICE_KEYS: Final[tuple[DeviceKey, ...]] = tuple(
    key for key, node in DEVICE_TOPOLOGY.items() if node.kind is DeviceKind.CHILD
)


def parent_of(coordinator: LuxtronikCoordinator, key: DeviceKey) -> DeviceKey | None:
    """The device `key` hangs under; `None` for the root and an unused circuit."""
    node = DEVICE_TOPOLOGY[key]
    if node.kind is DeviceKind.ROOT:
        return None
    if node.kind is DeviceKind.SUB:
        return DeviceKey.heatpump
    if node.parent_by_type:
        mk_type = coordinator.mixing_circuit_type(key)
        return None if mk_type is None else MIXING_CIRCUIT_PARENTS.get(mk_type)
    return node.parent


def create_device_infos(
    coordinator: LuxtronikCoordinator,
    hass: HomeAssistant,
    config: Mapping[str, Any],
) -> dict[DeviceKey, DeviceInfo | ChildDeviceInfo]:
    """Build every device info and register the devices that are needed now.

    A child device needs its parent's registry id, and a mixing circuit's
    parent may be a sub-device, so parents and the active children are
    registered here rather than by the first entity.
    """
    host = config[CONF_HOST]
    heatpump = build_device_info(coordinator, DeviceKey.heatpump, host)
    heatpump_device_id = register_device(coordinator, hass, heatpump)
    # Built as one map and assigned in a single step: `__init__` prunes the
    # device registry against `device_infos`, so a half-filled map would
    # read as "these devices are gone".
    device_infos: dict[DeviceKey, DeviceInfo | ChildDeviceInfo] = {
        DeviceKey.heatpump: heatpump
    }
    sub_devices = {
        key: build_device_info(coordinator, key, host, heatpump_device_id)
        for key, node in DEVICE_TOPOLOGY.items()
        if node.kind is DeviceKind.SUB
    }
    device_infos.update(sub_devices)
    if heatpump_device_id is None:
        # A child device needs its parent's registry id; without a config
        # entry there is none, and nothing would register it anyway.
        return device_infos
    # An active child's parent is active too, except solar: it hangs under
    # hot water even where no hot water is detected, because its entities
    # sat on that device before #880.
    active_children = {
        key: parent_of(coordinator, key)
        for key in CHILD_DEVICE_KEYS
        if coordinator.device_key_active(key)
    }
    registered: dict[DeviceKey, str] = {DeviceKey.heatpump: heatpump_device_id}
    for key, info in sub_devices.items():
        needed = coordinator.device_key_active(key) or key in active_children.values()
        if needed and (device_id := register_device(coordinator, hass, info)):
            registered[key] = device_id
    for key, parent_key in active_children.items():
        if parent_key is not None and parent_key in registered:
            device_infos[key] = register_child_device(
                coordinator, hass, key, registered[parent_key]
            )
    return device_infos


def register_device(
    coordinator: LuxtronikCoordinator,
    hass: HomeAssistant,
    info: DeviceInfo,
) -> str | None:
    """Register a full device and return its device registry id.

    The sub-devices are linked to the heat pump with `via_device_id`, and
    the child devices to their parent with `parent_device_id`, both
    registry ids rather than identifier tuples, so a parent has to be
    registered before its dependants are built - entity setup is too late.

    Returns `None` when there is no config entry to own the device, which
    leaves the sub-devices unparented. No production path reaches that:
    `config_flow` does build entry-less coordinators to probe a connection,
    but it only ever reads `unique_id` from them. The branch is kept as the
    safe fallback for that shape rather than as a case that happens.
    """
    if coordinator.config_entry is None:
        return None
    registry = dr.async_get(hass)
    entry_id = coordinator.config_entry.entry_id
    # HA 2026.11 made `DeviceInfo` a dataclass and added a method that
    # takes it whole; unpacking it with `**` goes through the dict
    # compatibility layer that is due for removal. Older releases (still
    # supported) only have `async_get_or_create`, where `DeviceInfo` is a
    # plain TypedDict and unpacking is the only way.
    from_info = getattr(registry, "async_get_or_create_from_info", None)
    if from_info is not None:
        return from_info(config_entry_id=entry_id, device_info=info).id
    return registry.async_get_or_create(config_entry_id=entry_id, **info).id


def register_child_device(
    coordinator: LuxtronikCoordinator,
    hass: HomeAssistant,
    key: DeviceKey,
    parent_device_id: str,
) -> ChildDeviceInfo:
    """Register a child device under the device it belongs to.

    HA refuses to reparent a child device, so when its parent changed
    (an installer changed a mixing circuit's type) the old child is
    removed first. HA keeps it as a
    deleted device and restores it (same id, area, name) when it is
    re-created here; its entities come back from the entity registry's
    deleted store with their entity IDs and customisations. A
    heating/cooling circuit (type 4) hangs under the heat pump but serves
    the heating side, so a newly created one starts in the heating
    device's area when that differs from the heat pump's. A device that
    already has an area keeps it, including a user area HA restored.
    """
    info = build_child_device_info(coordinator, key, parent_device_id)
    registry = dr.async_get(hass)
    # Only called once the heat pump is registered, which needs an entry.
    assert coordinator.config_entry is not None
    entry_id = coordinator.config_entry.entry_id
    identifier = next(iter(coordinator.device_identifiers(key)))
    existing = registry.async_get_child_device_by_identifier(identifier, entry_id)
    if existing is not None and existing.parent_device_id != parent_device_id:
        registry.async_remove_device(existing.id)
        existing = None
    child = registry.async_get_or_create_child(
        config_entry_id=entry_id,
        identifiers=coordinator.device_identifiers(key),
        parent_device_id=parent_device_id,
        translation_key=key.value,
        name=str(key.value),
    )
    if (
        existing is None
        and child.area_id is None
        and key in MIXING_CIRCUIT_TYPE_PARAMETERS
        and coordinator.mixing_circuit_type(key) is LuxMkTypes.heating_cooling
    ):
        heatpump = registry.async_get(parent_device_id)
        heating = registry.async_get_device_by_identifier(
            next(iter(coordinator.device_identifiers(DeviceKey.heating))), entry_id
        )
        if (
            heatpump is not None
            and heating is not None
            and heating.area_id != heatpump.area_id
        ):
            registry.async_update_child_device(child.id, area_id=heating.area_id)
    return info


def build_device_info(
    coordinator: LuxtronikCoordinator,
    key: DeviceKey,
    host: str,
    via_device_id: str | None = None,
) -> DeviceInfo:
    """Build a full device: the heat pump, or a sub-device linked to it."""
    # The optional fields are collected first and the `DeviceInfo` built in
    # one call: setting a field afterwards needs `info["x"] = ...` on HA
    # 2026.9/2026.10 (TypedDict) but `info.x = ...` from 2026.11
    # (dataclass, where item assignment is a compatibility layer due for
    # removal). Keyword construction is the one form both accept.
    optional: dict[str, Any] = {}
    if key is DeviceKey.heatpump:  # the root device
        # Only the physical unit carries the serial: heating, domestic
        # water and cooling are logical sub-devices of the same heat pump
        # (they are the ones parented by `via_device_id`), and repeating
        # the serial on each would read as several units sharing one
        # serial.
        #
        # Rendered as `unique_id` rather than `serial_number` so it matches
        # the string `config_flow` prints when a second config entry
        # collides on this serial.
        optional["serial_number"] = coordinator.unique_id
    if via_device_id is not None:
        optional["via_device_id"] = via_device_id
    return DeviceInfo(
        identifiers=coordinator.device_identifiers(key),
        entry_type=None,
        name=str(key.value),
        translation_key=key.value,
        configuration_url=f"http://{host}/",
        sw_version=coordinator.firmware_version,
        model=coordinator.model,
        hw_version=None,
        manufacturer=coordinator.manufacturer,
        **optional,
    )


def build_child_device_info(
    coordinator: LuxtronikCoordinator, key: DeviceKey, parent_device_id: str
) -> ChildDeviceInfo:
    """Build a child device: a logical part of the heat pump.

    HA gives a child device the parent's area, and so its entities. It
    carries no manufacturer, model or firmware of its own. Built in one
    keyword call for the same TypedDict/dataclass reason as
    `build_device_info`.
    """
    return ChildDeviceInfo(
        identifiers=coordinator.device_identifiers(key),
        name=str(key.value),
        translation_key=key.value,
        parent_device_id=parent_device_id,
    )
