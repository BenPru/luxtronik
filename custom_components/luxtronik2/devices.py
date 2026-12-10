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

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Final

from .const import DeviceKey, LuxMkTypes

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
