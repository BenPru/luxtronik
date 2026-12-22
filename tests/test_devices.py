"""Tests for the device tree: topology, building, registering and pruning."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, call, patch

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
)
import pytest
from pytest_homeassistant.common import MockConfigEntry

from conftest import make_coordinator
from custom_components.luxtronik2 import gating
from custom_components.luxtronik2.const import (
    DEFAULT_PORT,
    DOMAIN,
    MIXING_CIRCUIT_TYPE_PARAMETERS,
    DeviceKey,
    LuxMkTypes,
    SensorKey,
)
from custom_components.luxtronik2.coordinator import (
    LuxtronikCoordinator,
)
from custom_components.luxtronik2.devices import (
    CHILD_DEVICE_KEYS,
    DEVICE_TOPOLOGY,
    DeviceKind,
    async_delete_legacy_devices,
    async_remove_empty_dhw_device,
    build_device_info,
    create_device_infos,
    parent_of,
    register_device,
)
from custom_components.luxtronik2.sensor_entities_predefined import SENSORS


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
        coord = make_coordinator(parameters={_MK1: mk1})
        assert parent_of(coord, key) == expected


class TestCoordinatorGetDeviceFallback:
    def test_device_info_none_returns_fallback(self):
        coord = MagicMock()
        coord.device_infos = {}
        coord.unique_id = "test_uid"
        with patch(
            "custom_components.luxtronik2.coordinator.create_device_infos",
            return_value={},
        ):
            result = LuxtronikCoordinator.get_device(coord, DeviceKey.heatpump)
        assert "identifiers" in result.as_dict()

    def test_build_device_info_sets_translation_key(self):
        coord = make_coordinator(
            calculations={
                "ID_WEB_SoftStand": "V3.90.1",
                "ID_WEB_Code_WP_akt": "LWP 10",
            },
            parameters={
                "ID_WP_SerienNummer_DATUM": 20230101,
                "ID_WP_SerienNummer_HEX": 255,
            },
        )
        device_info = build_device_info(coord, DeviceKey.heatpump, "192.168.1.1")
        assert device_info.as_dict()["translation_key"] == DeviceKey.heatpump.value
        assert device_info.as_dict()["name"] == DeviceKey.heatpump.value


class TestDeviceInfoSerialNumber:
    """The serial number decides device identity, so it must be discoverable."""

    @staticmethod
    def _coordinator():
        return make_coordinator(
            calculations={
                "ID_WEB_SoftStand": "V3.90.1",
                "ID_WEB_Code_WP_akt": "LWP 10",
            },
            parameters={
                "ID_WP_SerienNummer_DATUM": 230924,
                "ID_WP_SerienNummer_HEX": 625,
            },
        )

    def test_heatpump_device_exposes_serial_number(self):
        """The physical unit carries the serial in its device info."""
        coord = self._coordinator()

        device_info = build_device_info(coord, DeviceKey.heatpump, "192.168.1.1")

        assert device_info.as_dict()["serial_number"] == "230924_0271"

    def test_serial_number_matches_unique_id_rendering(self):
        """Device page and the duplicate-serial abort message must agree.

        `config_flow` reports collisions using the `unique_id` form, so a user
        comparing that message against the device page has to see the same
        string.
        """
        coord = self._coordinator()

        device_info = build_device_info(coord, DeviceKey.heatpump, "192.168.1.1")

        assert device_info.as_dict()["serial_number"] == coord.unique_id

    @pytest.mark.parametrize(
        "key",
        [DeviceKey.heating, DeviceKey.domestic_water, DeviceKey.cooling],
    )
    def test_logical_subdevices_omit_serial_number(self, key: DeviceKey):
        """Only the physical unit owns the serial.

        Heating/DHW/cooling are logical sub-devices of the same heat pump;
        repeating the serial on each would read as several distinct units
        sharing one serial - the exact confusion reported in #724.
        """
        coord = self._coordinator()

        device_info = build_device_info(coord, key, "192.168.1.1", "some_heatpump_id")

        assert "serial_number" not in device_info.as_dict()


class TestEnergyManagementChildDevice:
    """Energy management is a HA child device of the heat pump (#880)."""

    async def test_child_device_is_parented_by_the_heatpump_registry_id(
        self, hass: HomeAssistant
    ) -> None:
        """`parent_device_id` makes HA register it as a child, inheriting the area."""
        coord, entry = TestCoordinatorSubDeviceParenting._coordinator_with_entry(hass)

        info = coord.get_device(DeviceKey.energy_management)

        heatpump = dr.async_get(hass).async_get_device_by_identifier(
            (DOMAIN, f"{coord.unique_id}_{DeviceKey.heatpump}".lower()),
            entry.entry_id,
        )
        assert heatpump is not None
        assert info.as_dict()["parent_device_id"] == heatpump.id
        assert info.as_dict()["identifiers"] == coord.device_identifiers(
            DeviceKey.energy_management
        )
        assert info.as_dict()["translation_key"] == "energy_management"
        assert "via_device_id" not in info.as_dict()
        # A child device carries no manufacturer/model of its own.
        assert "manufacturer" not in info.as_dict()

    async def test_child_device_is_kept_in_device_infos(
        self, hass: HomeAssistant
    ) -> None:
        """Setup prunes registry devices that are not in `device_infos`."""
        coord, _entry = TestCoordinatorSubDeviceParenting._coordinator_with_entry(hass)

        coord.get_device(DeviceKey.heating)

        assert DeviceKey.energy_management in coord.device_infos

    async def test_registered_at_setup(self, hass: HomeAssistant) -> None:
        """Registered with the other child devices, not by its first entity."""
        coord, entry = TestCoordinatorSubDeviceParenting._coordinator_with_entry(hass)

        coord.async_register_devices()

        registry = dr.async_get(hass)
        child = registry.async_get_child_device_by_identifier(
            next(iter(coord.device_identifiers(DeviceKey.energy_management))),
            entry.entry_id,
        )
        heatpump = registry.async_get_device_by_identifier(
            next(iter(coord.device_identifiers(DeviceKey.heatpump))), entry.entry_id
        )
        assert child is not None
        assert heatpump is not None
        assert child.parent_device_id == heatpump.id

    async def test_adopts_a_device_created_by_its_entity(
        self, hass: HomeAssistant
    ) -> None:
        """Older releases let the first entity create it: keep that device."""
        coord, entry = TestCoordinatorSubDeviceParenting._coordinator_with_entry(hass)
        registry = dr.async_get(hass)
        heatpump = registry.async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers=coord.device_identifiers(DeviceKey.heatpump),
        )
        old = registry.async_get_or_create_child(
            config_entry_id=entry.entry_id,
            identifiers=coord.device_identifiers(DeviceKey.energy_management),
            parent_device_id=heatpump.id,
            translation_key="energy_management",
            name="energy_management",
        )
        utility = ar.async_get(hass).async_create("Utility")
        registry.async_update_child_device(
            old.id, name_by_user="EM", area_id=utility.id
        )

        # HA restores a removed child's id, name and area from its deleted
        # store, so only the removal itself shows a remove-and-recreate.
        with patch.object(
            registry, "async_remove_device", wraps=registry.async_remove_device
        ) as remove:
            coord.async_register_devices()

        remove.assert_not_called()
        child = registry.async_get_child_device_by_identifier(
            next(iter(coord.device_identifiers(DeviceKey.energy_management))),
            entry.entry_id,
        )
        assert child is not None
        assert child.id == old.id
        assert child.name_by_user == "EM"
        assert child.area_id == utility.id

    async def test_no_child_device_without_a_config_entry(
        self, hass: HomeAssistant
    ) -> None:
        """The config-flow probe has no parent id, so no child info is built."""
        coord = make_coordinator(
            hass=hass,
            calculations={
                "ID_WEB_SoftStand": "V3.90.1",
                "ID_WEB_Code_WP_akt": "LWP 10",
            },
            parameters={
                "ID_WP_SerienNummer_DATUM": 20230101,
                "ID_WP_SerienNummer_HEX": 255,
            },
        )
        assert coord.config_entry is None

        coord.get_device(DeviceKey.heating)
        assert DeviceKey.energy_management not in coord.device_infos

        info = coord.get_device(DeviceKey.energy_management)
        assert "parent_device_id" not in info.as_dict()


_MK1 = "ID_Einst_MK1Typ_akt"
_MK2 = "ID_Einst_MK2Typ_akt"
_MK3 = "ID_Einst_MK3Typ_akt"
_MIXING_CIRCUIT_KEYS = (
    DeviceKey.mixing_circuit_1,
    DeviceKey.mixing_circuit_2,
    DeviceKey.mixing_circuit_3,
)


class TestMixingCircuitDevices:
    """Each configured mixing circuit is a child of the device it serves (#880)."""

    @staticmethod
    def _coordinator(
        hass: HomeAssistant, mk1: Any = 0, mk2: Any = 0, mk3: Any = 0
    ) -> tuple[LuxtronikCoordinator, ConfigEntry]:
        coord, entry = TestCoordinatorSubDeviceParenting._coordinator_with_entry(
            hass, parameters={_MK1: mk1, _MK2: mk2, _MK3: mk3}
        )
        coord.async_register_devices()
        return coord, entry

    @staticmethod
    def _device(
        hass: HomeAssistant, coord: LuxtronikCoordinator, key: DeviceKey
    ) -> dr.DeviceEntry:
        assert coord.config_entry is not None
        device = dr.async_get(hass).async_get_device_by_identifier(
            next(iter(coord.device_identifiers(key))), coord.config_entry.entry_id
        )
        assert device is not None
        return device

    @staticmethod
    def _child(
        hass: HomeAssistant, coord: LuxtronikCoordinator, key: DeviceKey
    ) -> dr.ChildDeviceEntry:
        assert coord.config_entry is not None
        child = dr.async_get(hass).async_get_child_device_by_identifier(
            next(iter(coord.device_identifiers(key))), coord.config_entry.entry_id
        )
        assert child is not None
        return child

    async def test_circuit_type_decodes_code_and_name(
        self, hass: HomeAssistant
    ) -> None:
        """A type register can read the code or the name (#773)."""
        for raw in ("1", 1, "discharge"):
            coord, _entry = self._coordinator(hass, mk1=raw)
            assert (
                coord.mixing_circuit_type(DeviceKey.mixing_circuit_1)
                is LuxMkTypes.discharge
            )
        coord, _entry = self._coordinator(hass, mk1="0")
        assert coord.mixing_circuit_type(DeviceKey.mixing_circuit_1) is LuxMkTypes.off

        coord, _entry = TestCoordinatorSubDeviceParenting._coordinator_with_entry(hass)
        assert coord.mixing_circuit_type(DeviceKey.mixing_circuit_1) is None

    async def test_unconfigured_circuit_is_inactive_and_has_no_device_info(
        self, hass: HomeAssistant
    ) -> None:
        coord, _entry = self._coordinator(hass)

        for key in _MIXING_CIRCUIT_KEYS:
            assert coord.device_key_active(key) is False
            assert key not in coord.device_infos

    async def test_heating_circuit_is_a_child_of_the_heating_device(
        self, hass: HomeAssistant
    ) -> None:
        coord, _entry = self._coordinator(hass, mk1=1)

        heating = self._device(hass, coord, DeviceKey.heating)
        info = coord.device_infos[DeviceKey.mixing_circuit_1]
        assert info.as_dict()["parent_device_id"] == heating.id
        assert (
            self._child(hass, coord, DeviceKey.mixing_circuit_1).parent_device_id
            == heating.id
        )
        assert coord.device_key_active(DeviceKey.mixing_circuit_1) is True

    async def test_cooling_circuit_is_a_child_of_the_cooling_device(
        self, hass: HomeAssistant
    ) -> None:
        coord, _entry = self._coordinator(hass, mk2=3)

        cooling = self._device(hass, coord, DeviceKey.cooling)
        info = coord.device_infos[DeviceKey.mixing_circuit_2]
        assert info.as_dict()["parent_device_id"] == cooling.id

    async def test_heating_cooling_circuit_is_a_child_of_the_heatpump(
        self, hass: HomeAssistant
    ) -> None:
        coord, _entry = self._coordinator(hass, mk1=4)

        heatpump = self._device(hass, coord, DeviceKey.heatpump)
        info = coord.device_infos[DeviceKey.mixing_circuit_1]
        assert info.as_dict()["parent_device_id"] == heatpump.id

    async def test_load_circuit_is_a_child_of_the_heating_device(
        self, hass: HomeAssistant
    ) -> None:
        """Type 2 (load) serves the heating side like type 1."""
        coord, _entry = self._coordinator(hass, mk1=2)

        heating = self._device(hass, coord, DeviceKey.heating)
        info = coord.device_infos[DeviceKey.mixing_circuit_1]
        assert info.as_dict()["parent_device_id"] == heating.id

    async def test_third_circuit_gets_its_own_device(self, hass: HomeAssistant) -> None:
        coord, _entry = self._coordinator(hass, mk3=1)

        heating = self._device(hass, coord, DeviceKey.heating)
        assert (
            self._child(hass, coord, DeviceKey.mixing_circuit_3).parent_device_id
            == heating.id
        )
        assert DeviceKey.mixing_circuit_1 not in coord.device_infos
        assert DeviceKey.mixing_circuit_2 not in coord.device_infos

    async def test_inactive_circuit_lookup_does_not_rebuild_the_devices(
        self, hass: HomeAssistant
    ) -> None:
        """After setup a missing key falls back without registry writes."""
        coord, _entry = self._coordinator(hass, mk1=1)

        with patch(
            "custom_components.luxtronik2.coordinator.create_device_infos"
        ) as rebuild:
            info = coord.get_device(DeviceKey.mixing_circuit_2)

        rebuild.assert_not_called()
        assert info == dr.DeviceInfo(
            identifiers=coord.device_identifiers(DeviceKey.mixing_circuit_2)
        )
        assert DeviceKey.mixing_circuit_2 not in coord.device_infos

    async def test_type4_area_copy_keeps_a_restored_user_area(
        self, hass: HomeAssistant
    ) -> None:
        """A type change re-creates the child; HA restores the user's area."""
        coord, _entry = self._coordinator(hass, mk1=1)
        registry = dr.async_get(hass)
        areas = ar.async_get(hass)
        floor = areas.async_create("Floor")
        attic = areas.async_create("Attic")
        registry.async_update_device(
            self._device(hass, coord, DeviceKey.heating).id, area_id=floor.id
        )
        child = self._child(hass, coord, DeviceKey.mixing_circuit_1)
        registry.async_update_child_device(child.id, area_id=attic.id)

        coord.data.parameters.set(_MK1, 4)
        coord.async_register_devices()

        restored = self._child(hass, coord, DeviceKey.mixing_circuit_1)
        assert restored.id == child.id
        assert (
            restored.parent_device_id
            == self._device(hass, coord, DeviceKey.heatpump).id
        )
        assert restored.area_id == attic.id

    async def test_active_sub_devices_are_registered_before_the_platforms(
        self, hass: HomeAssistant
    ) -> None:
        """A circuit's parent has to exist in the registry before the child."""
        coord, entry = self._coordinator(hass, mk2=3)

        heatpump = self._device(hass, coord, DeviceKey.heatpump)
        for key in (DeviceKey.heating, DeviceKey.cooling):
            assert self._device(hass, coord, key).via_device_id == heatpump.id
        assert (
            dr.async_get(hass).async_get_device_by_identifier(
                next(iter(coord.device_identifiers(DeviceKey.ventilation))),
                entry.entry_id,
            )
            is None
        )

    async def test_type_change_reparents_the_circuit_device(
        self, hass: HomeAssistant
    ) -> None:
        """HA refuses to reparent a child, so it is removed and recreated."""
        coord, _entry = self._coordinator(hass, mk1=1)
        coord.data.parameters.set(_MK1, 3)

        coord.device_infos = create_device_infos(coord, hass, coord._config)

        cooling = self._device(hass, coord, DeviceKey.cooling)
        assert (
            self._child(hass, coord, DeviceKey.mixing_circuit_1).parent_device_id
            == cooling.id
        )

    async def test_type4_area_copy_only_on_creation(self, hass: HomeAssistant) -> None:
        """The circuit serves the heating side, so it starts in heating's area."""
        coord, _entry = self._coordinator(hass)
        registry = dr.async_get(hass)
        areas = ar.async_get(hass)
        floor = areas.async_create("Floor")
        attic = areas.async_create("Attic")
        registry.async_update_device(
            self._device(hass, coord, DeviceKey.heating).id, area_id=floor.id
        )

        coord.data.parameters.set(_MK1, 4)
        coord.async_register_devices()
        child = self._child(hass, coord, DeviceKey.mixing_circuit_1)
        assert child.area_id == floor.id

        registry.async_update_child_device(child.id, area_id=attic.id)
        coord.async_register_devices()
        assert self._child(hass, coord, DeviceKey.mixing_circuit_1).area_id == attic.id

    async def test_type4_no_area_copy_when_areas_match(
        self, hass: HomeAssistant
    ) -> None:
        """Same area as the heat pump: leave it unset so the child inherits."""
        coord, _entry = self._coordinator(hass)
        registry = dr.async_get(hass)
        utility = ar.async_get(hass).async_create("Utility")
        for key in (DeviceKey.heatpump, DeviceKey.heating):
            registry.async_update_device(
                self._device(hass, coord, key).id, area_id=utility.id
            )

        coord.data.parameters.set(_MK1, 4)
        coord.async_register_devices()

        assert self._child(hass, coord, DeviceKey.mixing_circuit_1).area_id is None

    async def test_cooling_circuit_without_cooling_device_gets_no_device(
        self, hass: HomeAssistant
    ) -> None:
        """Ruling: a circuit is only active while its parent device is."""
        with patch.object(gating, "has_cooling", return_value=False):
            coord, entry = self._coordinator(hass, mk1=3)
            assert coord.device_key_active(DeviceKey.mixing_circuit_1) is False

        assert DeviceKey.mixing_circuit_1 not in coord.device_infos
        # The circuit does not pull in the cooling device as its parent.
        assert (
            dr.async_get(hass).async_get_device_by_identifier(
                next(iter(coord.device_identifiers(DeviceKey.cooling))),
                entry.entry_id,
            )
            is None
        )

    async def test_no_circuit_devices_without_a_config_entry(
        self, hass: HomeAssistant
    ) -> None:
        """The config-flow probe has no parent ids, so no circuit info is built."""
        coord = make_coordinator(
            hass=hass,
            calculations={
                "ID_WEB_SoftStand": "V3.90.1",
                "ID_WEB_Code_WP_akt": "LWP 10",
            },
            parameters={
                "ID_WP_SerienNummer_DATUM": 20230101,
                "ID_WP_SerienNummer_HEX": 255,
                _MK1: 1,
            },
        )
        assert coord.config_entry is None

        coord.async_register_devices()

        for key in _MIXING_CIRCUIT_KEYS:
            assert key not in coord.device_infos


class TestCirculationAndSolarDevices:
    """Circulation pump and Solar are children of the hot water device (#880)."""

    @staticmethod
    def _coordinator(
        hass: HomeAssistant, *, dhw: bool = True, p0085: Any = 0, solar: bool = False
    ) -> LuxtronikCoordinator:
        entry = MockConfigEntry(
            domain=DOMAIN,
            data={CONF_HOST: "192.168.1.100", CONF_PORT: DEFAULT_PORT},
        )
        entry.add_to_hass(hass)
        coord = make_coordinator(
            hass=hass,
            calculations={
                "ID_WEB_SoftStand": "V3.90.1",
                "ID_WEB_Code_WP_akt": "LWP 10",
                # A heating-only unit reads 75.0 on its unwired DHW sensor.
                "ID_WEB_Zaehler_BetrZeitBW": 100 if dhw else 0,
                "ID_WEB_Temperatur_TBW": 48.0 if dhw else 75.0,
                "ID_WEB_Temperatur_TSS": 150.0,
            },
            parameters={
                "ID_WP_SerienNummer_DATUM": 20230101,
                "ID_WP_SerienNummer_HEX": 255,
                "ID_Einst_BWZIP_akt": p0085,
                "ID_BSTD_Solar": 100.0 if solar else 0,
            },
        )
        coord.config_entry = entry
        coord.async_register_devices()
        return coord

    @staticmethod
    def _device(
        hass: HomeAssistant, coord: LuxtronikCoordinator, key: DeviceKey
    ) -> dr.DeviceEntry | None:
        assert coord.config_entry is not None
        return dr.async_get(hass).async_get_device_by_identifier(
            next(iter(coord.device_identifiers(key))), coord.config_entry.entry_id
        )

    @staticmethod
    def _child(
        hass: HomeAssistant, coord: LuxtronikCoordinator, key: DeviceKey
    ) -> dr.ChildDeviceEntry | None:
        assert coord.config_entry is not None
        return dr.async_get(hass).async_get_child_device_by_identifier(
            next(iter(coord.device_identifiers(key))), coord.config_entry.entry_id
        )

    def _assert_child_of_dhw(
        self, hass: HomeAssistant, coord: LuxtronikCoordinator, key: DeviceKey
    ) -> None:
        dhw = self._device(hass, coord, DeviceKey.domestic_water)
        assert dhw is not None
        assert coord.device_infos[key].as_dict()["parent_device_id"] == dhw.id
        child = self._child(hass, coord, key)
        assert child is not None
        assert child.parent_device_id == dhw.id
        assert coord.device_key_active(key) is True

    async def test_circulation_pump_is_a_child_of_the_dhw_device(
        self, hass: HomeAssistant
    ) -> None:
        coord = self._coordinator(hass, p0085=0)
        self._assert_child_of_dhw(hass, coord, DeviceKey.circulation_pump)

    async def test_no_circulation_device_on_a_charging_pump_unit(
        self, hass: HomeAssistant
    ) -> None:
        coord = self._coordinator(hass, p0085=1)
        assert coord.device_key_active(DeviceKey.circulation_pump) is False
        assert DeviceKey.circulation_pump not in coord.device_infos

    async def test_no_circulation_device_when_p0085_is_not_returned(
        self, hass: HomeAssistant
    ) -> None:
        coord = self._coordinator(hass, p0085=None)
        assert coord.device_key_active(DeviceKey.circulation_pump) is False
        assert DeviceKey.circulation_pump not in coord.device_infos

    async def test_no_circulation_device_without_hot_water(
        self, hass: HomeAssistant
    ) -> None:
        coord = self._coordinator(hass, dhw=False, p0085=0)
        assert coord.device_key_active(DeviceKey.circulation_pump) is False
        assert DeviceKey.circulation_pump not in coord.device_infos

    async def test_solar_is_a_child_of_the_dhw_device(
        self, hass: HomeAssistant
    ) -> None:
        coord = self._coordinator(hass, solar=True)
        self._assert_child_of_dhw(hass, coord, DeviceKey.solar)

    async def test_solar_without_hot_water_still_hangs_under_the_dhw_device(
        self, hass: HomeAssistant
    ) -> None:
        """The solar entities sat on the DHW device before, hot water or not."""
        coord = self._coordinator(hass, dhw=False, solar=True)
        self._assert_child_of_dhw(hass, coord, DeviceKey.solar)
        assert coord.device_key_active(DeviceKey.domestic_water) is False

    async def test_solar_entity_follows_the_solar_device_gate(
        self, hass: HomeAssistant
    ) -> None:
        (collector,) = (
            d for d in SENSORS if d.key == SensorKey.SOLAR_COLLECTOR_TEMPERATURE
        )
        coord = self._coordinator(hass, dhw=False, solar=True)
        assert coord.entity_active(collector) is True
        coord = self._coordinator(hass, dhw=True, solar=False)
        assert coord.entity_active(collector) is False

    async def test_no_solar_and_no_hot_water_registers_neither(
        self, hass: HomeAssistant
    ) -> None:
        coord = self._coordinator(hass, dhw=False, p0085=1, solar=False)
        assert coord.device_key_active(DeviceKey.solar) is False
        assert DeviceKey.solar not in coord.device_infos
        assert self._device(hass, coord, DeviceKey.domestic_water) is None


class TestCoordinatorSubDeviceParenting:
    """The four logical sub-devices hang off the physical heat pump device."""

    @staticmethod
    def _coordinator_with_entry(
        hass, parameters: dict[str, Any] | None = None
    ) -> tuple[LuxtronikCoordinator, ConfigEntry]:
        entry = MockConfigEntry(
            domain=DOMAIN,
            data={CONF_HOST: "192.168.1.100", CONF_PORT: DEFAULT_PORT},
        )
        entry.add_to_hass(hass)
        coord = make_coordinator(
            hass=hass,
            calculations={
                "ID_WEB_SoftStand": "V3.90.1",
                "ID_WEB_Code_WP_akt": "LWP 10",
            },
            parameters={
                "ID_WP_SerienNummer_DATUM": 20230101,
                "ID_WP_SerienNummer_HEX": 255,
                **(parameters or {}),
            },
        )
        coord.config_entry = entry
        return coord, entry

    async def test_sub_device_links_to_the_heatpump_by_registry_id(
        self, hass: HomeAssistant
    ) -> None:
        """`via_device_id` carries the heat pump's registry id."""
        coord, entry = self._coordinator_with_entry(hass)

        heating = coord.get_device(DeviceKey.heating)

        heatpump = dr.async_get(hass).async_get_device_by_identifier(
            (DOMAIN, f"{coord.unique_id}_{DeviceKey.heatpump}".lower()),
            entry.entry_id,
        )
        assert heatpump is not None
        assert heating.as_dict()["via_device_id"] == heatpump.id

    async def test_sub_device_does_not_use_the_deprecated_via_device(
        self, hass: HomeAssistant
    ) -> None:
        """The identifier-tuple form was removed from `DeviceInfo` in HA 2026.9."""
        coord, _entry = self._coordinator_with_entry(hass)

        for key in (
            DeviceKey.heating,
            DeviceKey.domestic_water,
            DeviceKey.cooling,
            DeviceKey.ventilation,
        ):
            assert "via_device" not in coord.get_device(key).as_dict()

    async def test_the_heatpump_itself_is_not_parented(
        self, hass: HomeAssistant
    ) -> None:
        """The physical unit is the root; it carries the serial instead."""
        coord, _entry = self._coordinator_with_entry(hass)

        heatpump = coord.get_device(DeviceKey.heatpump)

        assert "via_device_id" not in heatpump.as_dict()
        assert heatpump.as_dict()["serial_number"] == coord.unique_id

    async def test_an_existing_heatpump_device_is_adopted_not_duplicated(
        self, hass: HomeAssistant
    ) -> None:
        """Upgrades keep the device users already have.

        Before this migration the heat pump device was created by
        `entity_platform` from the identifier tuple. Registering it explicitly
        has to find that same device, not add a second one beside it.
        """
        coord, entry = self._coordinator_with_entry(hass)
        registry = dr.async_get(hass)
        existing = registry.async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, f"{coord.unique_id}_{DeviceKey.heatpump}".lower())},
        )

        heating = coord.get_device(DeviceKey.heating)

        assert heating.as_dict()["via_device_id"] == existing.id
        # The active sub-devices are registered too; only one heat pump.
        heatpumps = [
            device
            for device in dr.async_entries_for_config_entry(registry, entry.entry_id)
            if device.identifiers == existing.identifiers
        ]
        assert heatpumps == [registry.async_get(existing.id)]

    async def test_heatpump_registers_through_from_info_when_available(
        self, hass: HomeAssistant
    ) -> None:
        """HA 2026.11+: the `DeviceInfo` is handed over whole, not unpacked.

        `**device_info` only works there through a dict compatibility layer
        due for removal.
        """
        coord, entry = self._coordinator_with_entry(hass)
        registry = dr.async_get(hass)
        from_info = MagicMock(return_value=MagicMock(id="heatpump-device-id"))
        registry.async_get_or_create_from_info = from_info  # pyright: ignore[reportAttributeAccessIssue]

        # The faked heat pump id is not in the registry, so the child devices
        # registered under it (energy management) are faked as well.
        with (
            patch.object(registry, "async_get_or_create") as unpacked,
            patch.object(registry, "async_get_or_create_child"),
        ):
            heating = coord.get_device(DeviceKey.heating)

        unpacked.assert_not_called()
        # The heat pump goes first; the active sub-devices follow the same way.
        assert from_info.call_args_list[0] == call(
            config_entry_id=entry.entry_id,
            device_info=coord.device_infos[DeviceKey.heatpump],
        )
        assert heating.as_dict()["via_device_id"] == "heatpump-device-id"

    def test_heatpump_registers_by_unpacking_on_older_home_assistant(self) -> None:
        """HA 2026.9/2026.10: no `from_info` method, and `DeviceInfo` is a dict."""
        coord = MagicMock()
        registry = MagicMock(spec=["async_get_or_create"])
        info = {"identifiers": {(DOMAIN, "uid_heatpump")}, "name": "heatpump"}

        with patch.object(dr, "async_get", return_value=registry):
            device_id = register_device(coord, MagicMock(), info)  # pyright: ignore[reportArgumentType]

        assert device_id == registry.async_get_or_create.return_value.id
        registry.async_get_or_create.assert_called_once_with(
            config_entry_id=coord.config_entry.entry_id, **info
        )

    async def test_sub_devices_survive_without_a_config_entry(
        self, hass: HomeAssistant
    ) -> None:
        """`config_flow` builds entry-less coordinators; that must not raise."""
        coord = make_coordinator(
            hass=hass,
            calculations={
                "ID_WEB_SoftStand": "V3.90.1",
                "ID_WEB_Code_WP_akt": "LWP 10",
            },
            parameters={
                "ID_WP_SerienNummer_DATUM": 20230101,
                "ID_WP_SerienNummer_HEX": 255,
            },
        )
        assert coord.config_entry is None

        heating = coord.get_device(DeviceKey.heating)

        assert "via_device_id" not in heating.as_dict()
        assert "serial_number" not in heating.as_dict()

    async def test_probe_builds_root_and_sub_devices_only(
        self, hass: HomeAssistant
    ) -> None:
        """Without a config entry nothing is registered and no child is built."""
        coord = make_coordinator(
            hass=hass,
            parameters={
                "ID_WP_SerienNummer_DATUM": 20230101,
                "ID_WP_SerienNummer_HEX": 255,
                _MK1: 1,
                "ID_BSTD_Solar": 100.0,
            },
        )
        assert coord.config_entry is None

        coord.async_register_devices()

        assert set(coord.device_infos) == {
            key
            for key, node in DEVICE_TOPOLOGY.items()
            if node.kind in (DeviceKind.ROOT, DeviceKind.SUB)
        }
        assert list(dr.async_get(hass).devices) == []


def _entry() -> MagicMock:
    return MagicMock(entry_id="test_entry_id")


# ===========================================================================
# async_delete_legacy_devices
# ===========================================================================


class TestAsyncDeleteLegacyDevices:
    @pytest.mark.asyncio
    async def test_removes_devices_with_no_matching_identifiers(self):
        """I10 follow-up: takes an already-connected coordinator, no device I/O."""
        hass = MagicMock()
        entry = _entry()

        current_device = MagicMock()
        current_device.id = "device_current"
        current_device.identifiers = {(DOMAIN, "current")}
        stale_device = MagicMock()
        stale_device.id = "device_stale"
        stale_device.identifiers = {(DOMAIN, "stale")}

        device_registry = MagicMock()
        device_registry.async_remove_device = MagicMock()
        device_registry.async_get_child_device_by_identifier.return_value = None

        coordinator = MagicMock()
        coordinator.device_infos = {DeviceKey.heatpump: MagicMock()}
        coordinator.device_identifiers.return_value = {(DOMAIN, "current")}

        with (
            patch(
                "custom_components.luxtronik2.devices.dr.async_get",
                return_value=device_registry,
            ),
            patch(
                "custom_components.luxtronik2.devices.dr.async_entries_for_config_entry",
                return_value=[current_device, stale_device],
            ),
        ):
            await async_delete_legacy_devices(hass, entry, coordinator)

        device_registry.async_remove_device.assert_called_once_with("device_stale")

    @pytest.mark.asyncio
    async def test_keeps_devices_matching_current_identifiers(self):
        """A device matching a current coordinator identifier is never removed."""
        hass = MagicMock()
        entry = _entry()

        device = MagicMock()
        device.id = "device_current"
        device.identifiers = {(DOMAIN, "current")}

        device_registry = MagicMock()
        device_registry.async_remove_device = MagicMock()
        device_registry.async_get_child_device_by_identifier.return_value = None

        coordinator = MagicMock()
        coordinator.device_infos = {DeviceKey.heatpump: MagicMock()}
        coordinator.device_identifiers.return_value = {(DOMAIN, "current")}

        with (
            patch(
                "custom_components.luxtronik2.devices.dr.async_get",
                return_value=device_registry,
            ),
            patch(
                "custom_components.luxtronik2.devices.dr.async_entries_for_config_entry",
                return_value=[device],
            ),
        ):
            await async_delete_legacy_devices(hass, entry, coordinator)

        device_registry.async_remove_device.assert_not_called()

    @pytest.mark.asyncio
    async def test_prunes_only_child_devices_missing_from_device_infos(self):
        """A configured circuit's child is kept; an unconfigured one's removed.

        The end-to-end tests cannot pin this: HA restores a removed child and
        its entities from the deleted stores on the next setup.
        """
        hass = MagicMock()
        entry = _entry()

        children = {
            (DOMAIN, f"uid_{key}"): MagicMock(id=f"child_{key}")
            for key in CHILD_DEVICE_KEYS
        }
        device_registry = MagicMock()
        device_registry.async_get_child_device_by_identifier.side_effect = (
            lambda identifier, _entry_id: children.get(identifier)
        )

        coordinator = MagicMock()
        coordinator.device_infos = {
            DeviceKey.heatpump: MagicMock(),
            DeviceKey.energy_management: MagicMock(),
            DeviceKey.mixing_circuit_1: MagicMock(),
        }
        coordinator.device_identifiers.side_effect = lambda key: {
            (DOMAIN, f"uid_{key}")
        }

        with (
            patch(
                "custom_components.luxtronik2.devices.dr.async_get",
                return_value=device_registry,
            ),
            patch(
                "custom_components.luxtronik2.devices.dr.async_entries_for_config_entry",
                return_value=[],
            ),
        ):
            await async_delete_legacy_devices(hass, entry, coordinator)

        removed = {
            c.args[0] for c in device_registry.async_remove_device.call_args_list
        }
        assert removed == {
            f"child_{DeviceKey.mixing_circuit_2}",
            f"child_{DeviceKey.mixing_circuit_3}",
            f"child_{DeviceKey.circulation_pump}",
            f"child_{DeviceKey.solar}",
        }


class TestRemoveEmptyDhwDevice:
    """The DHW device goes once solar is ruled out and nothing is left on it.

    Until #880 the solar entities sat on the DHW device itself. On a unit
    without hot water they were the only thing that put that device in the
    registry, so once the solar rule (`registry_cleanup.UNDETECTED_SOLAR`) has
    removed them it would stay behind holding nothing.
    """

    @staticmethod
    def _coordinator(*, has_solar, has_domestic_water):
        coord = MagicMock()
        coord.has_solar = has_solar
        # V0250 returned: only the detection decides (see the coordinator).
        coord.solar_ruled_out = not has_solar
        coord.has_domestic_water = has_domestic_water
        coord.device_identifiers.side_effect = lambda key: (
            {(DOMAIN, "dhw")} if key is DeviceKey.domestic_water else set()
        )
        return coord

    @staticmethod
    def _registries(registered, remaining_on_device=()):
        ent_reg = MagicMock()
        ent_reg.async_get_entity_id.side_effect = lambda _p, _d, uid: (
            uid if uid in registered else None
        )
        dev_reg = MagicMock()
        dev_reg.async_get_device_by_identifier.return_value = MagicMock(
            id="dhw_device_id"
        )
        return ent_reg, dev_reg, list(remaining_on_device)

    async def _run(self, coord, ent_reg, dev_reg, remaining):
        with (
            patch(
                "custom_components.luxtronik2.devices.er.async_get",
                return_value=ent_reg,
            ),
            patch(
                "custom_components.luxtronik2.devices.dr.async_get",
                return_value=dev_reg,
            ),
            patch(
                "custom_components.luxtronik2.devices.er.async_entries_for_device",
                return_value=remaining,
            ) as entries_for_device,
        ):
            await async_remove_empty_dhw_device(MagicMock(), _entry(), coord)
        return entries_for_device

    @pytest.mark.asyncio
    async def test_keeps_the_dhw_device_when_solar_is_detected(self):
        coord = self._coordinator(has_solar=True, has_domestic_water=False)
        ent_reg, dev_reg, remaining = self._registries(set())

        await self._run(coord, ent_reg, dev_reg, remaining)

        dev_reg.async_remove_device.assert_not_called()

    @pytest.mark.asyncio
    async def test_removes_the_emptied_dhw_device_without_hot_water(self):
        coord = self._coordinator(has_solar=False, has_domestic_water=False)
        ent_reg, dev_reg, remaining = self._registries(
            {"sensor.luxtronik2_solar_buffer_temperature"}
        )

        entries_for_device = await self._run(coord, ent_reg, dev_reg, remaining)

        dev_reg.async_get_device_by_identifier.assert_called_once_with(
            (DOMAIN, "dhw"), "test_entry_id"
        )
        entries_for_device.assert_called_once_with(
            ent_reg, "dhw_device_id", include_disabled_entities=True
        )
        dev_reg.async_remove_device.assert_called_once_with("dhw_device_id")

    @pytest.mark.asyncio
    async def test_logs_the_removed_dhw_device(self, caplog):
        coord = self._coordinator(has_solar=False, has_domestic_water=False)
        ent_reg, dev_reg, remaining = self._registries(set())

        with caplog.at_level("INFO", logger="custom_components.luxtronik2"):
            await self._run(coord, ent_reg, dev_reg, remaining)

        assert [r.getMessage() for r in caplog.records] == [
            "Removed the empty hot water device - no hot water detected"
        ]

    @pytest.mark.asyncio
    async def test_keeps_the_dhw_device_while_entities_remain_on_it(self):
        coord = self._coordinator(has_solar=False, has_domestic_water=False)
        ent_reg, dev_reg, remaining = self._registries(
            set(), remaining_on_device=[MagicMock()]
        )

        await self._run(coord, ent_reg, dev_reg, remaining)

        dev_reg.async_remove_device.assert_not_called()

    @pytest.mark.asyncio
    async def test_keeps_the_dhw_device_with_hot_water(self):
        coord = self._coordinator(has_solar=False, has_domestic_water=True)
        ent_reg, dev_reg, remaining = self._registries(set())

        await self._run(coord, ent_reg, dev_reg, remaining)

        dev_reg.async_get_device_by_identifier.assert_not_called()
        dev_reg.async_remove_device.assert_not_called()

    @pytest.mark.asyncio
    async def test_tolerates_an_unregistered_dhw_device(self):
        coord = self._coordinator(has_solar=False, has_domestic_water=False)
        ent_reg, dev_reg, remaining = self._registries(set())
        dev_reg.async_get_device_by_identifier.return_value = None

        entries_for_device = await self._run(coord, ent_reg, dev_reg, remaining)

        entries_for_device.assert_not_called()
        dev_reg.async_remove_device.assert_not_called()
