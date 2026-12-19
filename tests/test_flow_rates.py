"""Heating and heat source flow rate sensors (#954).

The firmware copies one variable, the heating flow, into C0155, C0173 and
C0254, whatever upstream's names say. The measured heat source flow is C0272,
filled only on the newer brine models; elsewhere it holds INT_MAX. The
readings below come from diagnostics dumps.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from conftest import make_coordinator
from custom_components.luxtronik2.base import active_descriptions
from custom_components.luxtronik2.const import (
    CONF_HA_SENSOR_PREFIX,
    DOMAIN,
    LUX_NO_VALUE,
    LuxCalculation as LC,
    SensorKey,
)
from custom_components.luxtronik2.sensor import (
    LuxtronikSensorEntity,
    LuxtronikSourceFlowEstimateSensorEntity,
)
from custom_components.luxtronik2.sensor_entities_predefined import (
    SENSORS,
    SENSORS_SOURCE_FLOW_ESTIMATE,
)

_MSW4_16 = {
    "ID_WEB_SoftStand": "V3.92.1",
    "ID_WEB_VD1out": True,
    "ID_WEB_Temperatur_TWE": 7.3,
    "ID_WEB_Temperatur_TWA": 3.4,
    "ID_WEB_WMZ_Durchfluss": 1500,
    "ID_WEB_Durchfluss_WQ": 1500,
    "Heat_Output": 6824,
    "Unknown_Calculation_268": 1016,
    "Durchfluss_WQ": LUX_NO_VALUE,
}
_SP6V = {
    "ID_WEB_SoftStand": "V3.92.3",
    "ID_WEB_VD1out": True,
    "ID_WEB_Temperatur_TWE": 7.5,
    "ID_WEB_Temperatur_TWA": 4.6,
    "ID_WEB_WMZ_Durchfluss": 342,
    "ID_WEB_Durchfluss_WQ": 342,
    "Heat_Output": 2102,
    "Unknown_Calculation_268": 352,
    "Durchfluss_WQ": 402,
}
_BRINE = {"ID_Einst_Medium_Waermequelle": 0}
_AIR = {"ID_Einst_Medium_Waermequelle": 2}


def _created(descriptions, key, calculations, parameters=_BRINE):
    coordinator = make_coordinator(parameters=parameters, calculations=calculations)
    return [d for d in active_descriptions(coordinator, descriptions) if d.key == key]


def _entity(entity_class, description, calculations):
    coordinator = make_coordinator(parameters=_BRINE, calculations=calculations)
    coordinator.get_device = MagicMock()
    entry = MagicMock()
    entry.data = {CONF_HA_SENSOR_PREFIX: DOMAIN}
    entity = entity_class(
        MagicMock(), entry, coordinator, description, description.device_key
    )
    entity.hass = MagicMock()
    entity.hass.config.time_zone = "UTC"
    entity.async_write_ha_state = MagicMock()
    return entity


def _value(entity_class, description, calculations):
    entity = _entity(entity_class, description, calculations)
    entity._handle_coordinator_update()
    return entity.native_value


class TestHeatSourceFlow:
    _KEY = SensorKey.HEAT_SOURCE_FLOW_RATE

    def test_measured_where_the_controller_has_the_sensor(self):
        (description,) = _created(SENSORS, self._KEY, _SP6V)
        assert _value(LuxtronikSensorEntity, description, _SP6V) == 402
        assert not _created(SENSORS_SOURCE_FLOW_ESTIMATE, self._KEY, _SP6V)

    def test_estimated_on_other_brine_units(self):
        assert not _created(SENSORS, self._KEY, _MSW4_16)
        (description,) = _created(SENSORS_SOURCE_FLOW_ESTIMATE, self._KEY, _MSW4_16)
        # Own name, same key: the entity id dashboards look for stays.
        assert description.translation_key_name == "heat_source_flow_rate_estimated"

    @pytest.mark.parametrize(
        ("parameters", "calculations"),
        [
            pytest.param(
                _AIR, {**_MSW4_16, "ID_WEB_Temperatur_TWA": -50.0}, id="air_source"
            ),
            pytest.param(
                _BRINE,
                {k: v for k, v in _MSW4_16.items() if k != "Durchfluss_WQ"},
                id="firmware_before_3_92",
            ),
            pytest.param(
                _BRINE,
                {**_MSW4_16, "ID_WEB_Temperatur_TWA": -50.0},
                id="no_outlet_sensor",
            ),
        ],
    )
    def test_absent_elsewhere(self, parameters, calculations):
        for descriptions in (SENSORS, SENSORS_SOURCE_FLOW_ESTIMATE):
            assert not _created(descriptions, self._KEY, calculations, parameters)

    def test_measured_reads_unknown_while_the_controller_has_no_value(self):
        """After a controller restart; INT_MAX must not reach the statistics."""
        (description,) = _created(SENSORS, self._KEY, _SP6V)
        calculations = {**_SP6V, "Durchfluss_WQ": LUX_NO_VALUE}
        assert _value(LuxtronikSensorEntity, description, calculations) is None


class TestSourceFlowEstimate:
    def _estimate(self, **changes):
        (description,) = SENSORS_SOURCE_FLOW_ESTIMATE
        return _value(
            LuxtronikSourceFlowEstimateSensorEntity,
            description,
            {**_MSW4_16, **changes},
        )

    def test_estimate(self):
        """(6824 - 1016) W / (3.9 K * 1.1 Wh/(l K)) = 1354 l/h."""
        assert self._estimate() == 1350

    def test_estimate_with_only_compressor_2_running(self):
        """A twin unit alternates its compressors (#836)."""
        changes = {"ID_WEB_VD1out": False, "ID_WEB_VD2out": True}
        assert self._estimate(**changes) == 1350

    @pytest.mark.parametrize(
        "changes",
        [
            pytest.param({"ID_WEB_VD1out": False}, id="compressor_off"),
            pytest.param({"ID_WEB_Temperatur_TWA": 6.4}, id="spread_too_small"),
            pytest.param({"ID_WEB_Temperatur_TWA": 9.3}, id="active_cooling"),
            pytest.param({"Heat_Output": 900}, id="no_heat_from_the_source"),
            pytest.param({"Heat_Output": None}, id="heat_output_missing"),
            pytest.param({"Heat_Output": LUX_NO_VALUE}, id="no_heat_output"),
            pytest.param({"Unknown_Calculation_268": LUX_NO_VALUE}, id="no_power"),
        ],
    )
    def test_unknown_without_a_usable_reading(self, changes):
        assert self._estimate(**changes) is None

    def test_no_data_writes_nothing(self):
        (description,) = SENSORS_SOURCE_FLOW_ESTIMATE
        entity = _entity(LuxtronikSourceFlowEstimateSensorEntity, description, _MSW4_16)
        entity.coordinator.data = None
        entity._handle_coordinator_update()
        entity.async_write_ha_state.assert_not_called()


class TestHeatingFlow:
    """C0155 stays 0 on older series 3 firmware, where only C0173 is filled."""

    @pytest.mark.parametrize(
        ("firmware", "register"),
        [
            ("V3.79", LC.C0173_HEATING_FLOW_RATE),
            ("V3.92.1", LC.C0173_HEATING_FLOW_RATE),
            ("V2.88.3", LC.C0173_HEATING_FLOW_RATE),
            ("V4.81.3", LC.C0173_HEATING_FLOW_RATE),
            ("V1.90.0", LC.C0155_HEAT_AMOUNT_FLOW_RATE),
            # Buderus: returns C0155 but no C0173.
            ("B1.52", LC.C0155_HEAT_AMOUNT_FLOW_RATE),
            ("V", LC.C0155_HEAT_AMOUNT_FLOW_RATE),
        ],
    )
    def test_one_sensor_per_unit_from_the_filled_register(self, firmware, register):
        calculations = {**_MSW4_16, "ID_WEB_SoftStand": firmware}
        (description,) = _created(
            SENSORS, SensorKey.HEAT_AMOUNT_FLOW_RATE, calculations
        )
        assert description.luxtronik_key == register
