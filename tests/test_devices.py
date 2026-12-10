"""Tests for the device tree: topology, building, registering and pruning."""

from __future__ import annotations

from typing import Any

import pytest
from test_coordinator import _make_coordinator

from custom_components.luxtronik2.const import (
    MIXING_CIRCUIT_TYPE_PARAMETERS,
    DeviceKey,
)
from custom_components.luxtronik2.devices import (
    CHILD_DEVICE_KEYS,
    DEVICE_TOPOLOGY,
    DeviceKind,
    parent_of,
)

_MK1 = "ID_Einst_MK1Typ_akt"


class TestTopologyTable:
    """`DEVICE_TOPOLOGY` is the one place that states the device tree."""

    def test_every_device_key_has_a_node(self) -> None:
        assert set(DEVICE_TOPOLOGY) == set(DeviceKey)

    def test_only_children_name_a_parent(self) -> None:
        for key, node in DEVICE_TOPOLOGY.items():
            if node.kind is DeviceKind.CHILD:
                # Exactly one way to find the parent.
                assert (node.parent is not None) != node.parent_by_type, key
            else:
                assert node.parent is None, key
                assert not node.parent_by_type, key

    def test_parent_by_type_only_on_mixing_circuits(self) -> None:
        assert {
            key for key, node in DEVICE_TOPOLOGY.items() if node.parent_by_type
        } == set(MIXING_CIRCUIT_TYPE_PARAMETERS)

    def test_child_device_keys_order(self) -> None:
        assert (
            DeviceKey.energy_management,
            DeviceKey.mixing_circuit_1,
            DeviceKey.mixing_circuit_2,
            DeviceKey.mixing_circuit_3,
            DeviceKey.circulation_pump,
            DeviceKey.solar,
        ) == CHILD_DEVICE_KEYS

    @pytest.mark.parametrize(
        ("key", "mk1", "expected"),
        [
            (DeviceKey.heatpump, 0, None),
            (DeviceKey.cooling, 0, DeviceKey.heatpump),
            (DeviceKey.solar, 0, DeviceKey.domestic_water),
            (DeviceKey.energy_management, 0, DeviceKey.heatpump),
            (DeviceKey.mixing_circuit_1, 0, None),
            (DeviceKey.mixing_circuit_1, 1, DeviceKey.heating),
            (DeviceKey.mixing_circuit_1, 2, DeviceKey.heating),
            (DeviceKey.mixing_circuit_1, 3, DeviceKey.cooling),
            (DeviceKey.mixing_circuit_1, 4, DeviceKey.heatpump),
            (DeviceKey.mixing_circuit_1, "heating_cooling", DeviceKey.heatpump),
        ],
    )
    def test_parent_of(
        self, key: DeviceKey, mk1: Any, expected: DeviceKey | None
    ) -> None:
        coord = _make_coordinator(parameters={_MK1: mk1})
        assert parent_of(coord, key) == expected
