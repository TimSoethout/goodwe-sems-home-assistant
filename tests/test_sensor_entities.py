"""Tests for SEMS sensor entities (Home Assistant integration-style)."""

from __future__ import annotations

import json
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any
from unittest.mock import Mock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import (
    CONF_PASSWORD,
    CONF_USERNAME,
    STATE_UNAVAILABLE,
    Platform,
    UnitOfRatio,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import async_get_platforms
from pytest_homeassistant.common import MockConfigEntry

from custom_components.sems.api.web_adapter import normalize_battery_rack
from custom_components.sems.const import (
    CONF_STATION_ID,
    DOMAIN,
    GOODWE_SPELLING,
    homekit_station_serial,
)
from custom_components.sems.coordinator import SemsDataUpdateCoordinator
from custom_components.sems.models import SemsData
from custom_components.sems.normalization import normalize_energy_statistics_charts
from custom_components.sems.sems_api import SemsApi
from custom_components.sems.sensor import (
    SemsInverterSensor,
    SemsLegacyPowerflowSensor,
    SemsSensor,
    _data_source_for_value_path,
    _percentage_handler,
    convert_status_to_label,
    get_homekit_sn,
    get_value_from_path,
    sensor_options_for_data,
)

from .fixtures import (
    MOCK_GET_DATA_ACTUAL_JSON,
    MOCK_GET_DATA_HOMEKIT_ACTUAL_JSON,
)

MOCK_POWER_STATION_ID = "12345678-1234-5678-9abc-123456789abc"
# Powerflow serial of a station without a HomeKit/smart meter serial.
MOCK_STATION_SERIAL = homekit_station_serial(MOCK_POWER_STATION_ID)


def test_status_code_5_is_normal() -> None:
    """Test that the SEMS+ active status code is mapped to Normal."""
    assert convert_status_to_label(5) == "Normal"


def test_status_code_3_is_waiting() -> None:
    """Test that the SEMS+ non-producing status code is mapped to Waiting."""
    assert convert_status_to_label(3) == "Waiting"


def test_normalize_energy_statistics_charts_wh_values() -> None:
    """Convert chart values returned in Wh to the kWh sensor unit."""
    charts = {
        "sum": 40633.4,
        "consumptionOfLoad": 40633.4,
        "buy": 0.27,
        "contributingRate": 0.5,
    }

    normalized = normalize_energy_statistics_charts(charts, 3.0)

    assert normalized["sum"] == 40.6334
    assert normalized["consumptionOfLoad"] == 40.6334
    assert normalized["buy"] == 0.27
    assert normalized["contributingRate"] == 0.5
    assert charts["sum"] == 40633.4


def test_normalize_energy_statistics_charts_preserves_large_kwh_values() -> None:
    """Do not convert values that are plausible for the station capacity."""
    charts = {"sum": 40633.4}

    normalized = normalize_energy_statistics_charts(charts, 2000.0)

    assert normalized == charts


@pytest.mark.parametrize("capacity", [None, 0, -1])
def test_normalize_energy_statistics_charts_without_capacity(
    capacity: float | None,
) -> None:
    """Leave chart values intact when capacity cannot establish their unit."""
    charts = {"sum": 40633.4}

    normalized = normalize_energy_statistics_charts(charts, capacity)

    assert normalized == charts
    assert normalized is not charts


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ([], None),
        ([1], None),
        (["INV1", "status"], "device_status"),
        (["INV1", "etotal"], "counters"),
        (["INV1", "vpv1"], "telemetry"),
        (["INV1", "meter_phase_a_voltage"], "telemetry"),
        (["INV1", "name"], None),
    ],
)
def test_data_source_for_value_path(path: list[Any], expected: str | None) -> None:
    """Map sensor paths to their SEMS+ data source when one exists."""
    assert _data_source_for_value_path(path) == expected


def test_sensor_value_handlers_cover_missing_and_invalid_values() -> None:
    """Keep malformed and missing values from breaking sensor normalization."""
    assert get_value_from_path({"nested": None}, ["missing"]) is None
    assert get_value_from_path({"nested": None}, ["nested", "value"]) is None
    assert _percentage_handler(0.125, {}) == 12.5
    assert _percentage_handler(None, {}) is None
    assert _percentage_handler("not-a-number", {}) == "not-a-number"

    data = SemsData(
        inverters={},
        homekit={
            "sn": "METER1",
            "gridStatus": "-1",
            GOODWE_SPELLING.batteryStatus: "invalid",
        },
    )
    options = {sensor.unique_id: sensor for sensor in sensor_options_for_data(data)}
    load_status_handler = options["METER1-load-status"].custom_value_handler
    battery_handler = options["METER1-battery"].custom_value_handler
    assert load_status_handler is not None
    assert battery_handler is not None
    assert load_status_handler(5, data.homekit) == -5
    assert load_status_handler(None, data.homekit) is None
    assert load_status_handler("", data.homekit) is None
    assert load_status_handler(5, {}) == 5
    assert battery_handler(5, data.homekit) == 5
    assert load_status_handler(5, {"gridStatus": "-1"}) == -5
    assert battery_handler(5, {GOODWE_SPELLING.batteryStatus: "-1"}) == -5
    assert load_status_handler(5, object()) == 5
    assert get_homekit_sn({"sn": "METER2"}) == "METER2"
    assert get_homekit_sn({"sn": 123}) is None


def test_sensor_options_skip_missing_chart_series() -> None:
    """Do not create chart sensors when no chart or total series exists."""
    data = SemsData(
        inverters={},
        homekit={
            "sn": "METER1",
            GOODWE_SPELLING.hasEnergyStatisticsCharts: True,
        },
    )

    unique_ids = {sensor.unique_id for sensor in sensor_options_for_data(data)}

    assert "METER1-import-energy" not in unique_ids
    assert "METER1-import-energy-total" not in unique_ids


def test_sensor_options_include_battery_slot_sensors() -> None:
    """Expose the battery-slot sensors when a hybrid inverter reports slots."""
    sensors = sensor_options_for_data(
        SemsData(
            inverters={
                "INV1": {
                    "battery_count": 1,
                    "more_batterys": [{"pbattery": 0, "vbattery": 51.2}],
                }
            }
        )
    )

    assert {
        "INV1-0-pbattery",
        "INV1-0-vbattery",
        "INV1-0-ibattery",
        "INV1-0-bms_temperature",
    } <= {sensor.unique_id for sensor in sensors}


@pytest.mark.parametrize(
    ("battery_index", "unavailable"),
    [("invalid", False), (1, True)],
)
def test_battery_source_unavailable_handles_malformed_paths(
    battery_index: str | int, unavailable: bool
) -> None:
    """Only treat valid missing battery slots as unavailable."""
    coordinator = Mock(
        data=SemsData(
            inverters={
                "INV1": {
                    "battery_count": 1,
                    "more_batterys": [{"sn": "BAT1", "soc": 90}],
                }
            }
        )
    )
    description = next(
        sensor
        for sensor in sensor_options_for_data(coordinator.data)
        if sensor.unique_id == "INV1-0-soc"
    )
    sensor = SemsInverterSensor(
        coordinator,
        replace(
            description,
            key="INV1-battery-test",
            unique_id="INV1-battery-test",
            value_path=["INV1", "more_batterys", battery_index, "soc"],
        ),
    )

    assert sensor._source_unavailable() is unavailable


def test_legacy_powerflow_helpers_handle_invalid_values() -> None:
    """Keep legacy attributes stable when optional values are malformed."""
    assert SemsLegacyPowerflowSensor._status_text(None) == "Unknown"
    assert SemsLegacyPowerflowSensor._status_text("invalid") == "Unknown"
    assert SemsLegacyPowerflowSensor._strip_watt_suffix("12(W)") == "12"
    assert SemsLegacyPowerflowSensor._strip_watt_suffix(12) == 12


async def test_legacy_homekit_sensor_attributes_handle_optional_values(
    hass: HomeAssistant,
) -> None:
    """Preserve legacy values and omit invalid power-flow attributes."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test",
        data={
            CONF_USERNAME: "user",
            CONF_PASSWORD: "pass",
            CONF_STATION_ID: MOCK_POWER_STATION_ID,
        },
    )
    entry.add_to_hass(hass)
    with _mock_no_battery_api(MOCK_GET_DATA_HOMEKIT_ACTUAL_JSON):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    coordinator = entry.runtime_data.coordinator
    homekit = coordinator.data.homekit
    assert homekit is not None
    homekit.payload.update(
        {
            "pv": "1(W)",
            "bettery": "2(W)",
            "load": "12(W)",
            "grid": "-3(W)",
            "gridStatus": "invalid",
            "loadStatus": "invalid",
            "missing": None,
            None: "ignored",
            "isSemsPlusFlow": True,
        }
    )
    entities = {
        entity.unique_id: entity
        for platform in async_get_platforms(hass, DOMAIN)
        for entity in platform.entities.values()
    }
    assert homekit.serial_number is not None
    legacy_sensor = entities[f"{homekit.serial_number}-homekit"]

    assert legacy_sensor.native_value == 12
    attributes = legacy_sensor.extra_state_attributes
    assert attributes is not None
    assert attributes["pv"] == "1"
    assert attributes["bettery"] == "2"
    assert attributes["load"] == "12"
    assert attributes["grid"] == "-3"
    assert attributes["statusText"] == "Unknown"
    assert "missing" not in attributes
    assert None not in attributes
    assert "PowerFlowDirection" not in attributes

    homekit.payload.pop("isSemsPlusFlow")
    homekit.payload.pop("gridStatus")
    assert legacy_sensor.native_value == 12
    homekit.payload["gridStatus"] = "1"
    assert legacy_sensor.native_value == 12
    homekit.payload["gridStatus"] = "0"
    assert legacy_sensor.native_value == 0
    homekit.payload["gridStatus"] = "invalid"
    assert legacy_sensor.native_value == 12

    homekit.payload["loadStatus"] = -1
    assert legacy_sensor.extra_state_attributes["PowerFlowDirection"] == "Export -3(W)"
    homekit.payload["loadStatus"] = 1
    assert legacy_sensor.extra_state_attributes["PowerFlowDirection"] == "Import -3(W)"

    legacy_sensor._attr_unique_id = "not-a-legacy-homekit-sensor"
    assert legacy_sensor.native_value == 12
    assert legacy_sensor.extra_state_attributes is None
    legacy_sensor._attr_unique_id = f"{homekit.serial_number}-homekit"

    coordinator.async_set_updated_data(SemsData(inverters={}, homekit=None))
    with patch.object(
        legacy_sensor, "_get_native_value_from_coordinator", return_value=12
    ):
        assert legacy_sensor.native_value == 12
    assert legacy_sensor.extra_state_attributes is None


@contextmanager
def _mock_no_battery_api(data: dict):
    """Mock coordinator API calls for payloads without battery controls."""
    with (
        patch("custom_components.sems.sems_api.SemsApi.getData", return_value=data),
        patch(
            "custom_components.sems.sems_api.SemsApi.getEnergyStorageIntegratedCabinets",
            return_value=[],
        ),
        patch(
            "custom_components.sems.sems_api.SemsApi.getBatteryGeneralFunctions",
            return_value={},
        ),
    ):
        yield


# Coordinator-compatible getData() result (this corresponds to SemsApi.getData() return value)
MOCK_GET_DATA_RESULT_MINIMAL = {
    "inverter": [
        {
            "invert_full": {
                "name": "Test Inverter",
                "sn": "GW0000SN000TEST1",
                "powerstation_id": MOCK_POWER_STATION_ID,
                "status": 1,
                "capacity": 3.0,
                "pac": 589,
                "etotal": 18843.2,
                "hour_total": 1234,
                "tempperature": 32.0,
                "eday": 8.9,
                "thismonthetotle": 85.7,
                "lastmonthetotle": 76.8,
                "iday": 1.96,
                "itotal": 4145.5,
            }
        }
    ],
    "kpi": {
        "currency": "EUR",
        "total_power": 18843.2,
    },
    "hasPowerflow": False,
    "hasEnergeStatisticsCharts": False,
}


async def test_sensor_state_from_coordinator(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test that the power sensor is created and has the expected state."""
    del enable_custom_integrations
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test",
        data={
            CONF_USERNAME: "user",
            CONF_PASSWORD: "pass",
            CONF_STATION_ID: MOCK_POWER_STATION_ID,
        },
    )
    entry.add_to_hass(hass)

    with _mock_no_battery_api(MOCK_GET_DATA_RESULT_MINIMAL):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    coordinator = entry.runtime_data.coordinator
    ent_reg = er.async_get(hass)
    entity_id = ent_reg.async_get_entity_id(
        Platform.SENSOR, DOMAIN, "GW0000SN000TEST1-power"
    )
    assert entity_id is not None

    state = hass.states.get(entity_id)
    assert state is not None
    assert state.state == "589"
    assert state.attributes.get("unit_of_measurement") == "W"
    assert state.attributes.get("statusText") == "Normal"
    assert state.attributes.get("pac") == 589

    # extra_state_attributes should only be exposed on the `-power` entity
    assert state.attributes.get("capacity") == 3.0
    assert state.attributes.get("status") == 1

    status_entity_id = ent_reg.async_get_entity_id(
        Platform.SENSOR, DOMAIN, "GW0000SN000TEST1-status"
    )
    assert status_entity_id is not None

    status_state = hass.states.get(status_entity_id)
    assert status_state is not None
    assert status_state.state == "Normal"
    assert "pac" not in status_state.attributes
    assert "statusText" not in status_state.attributes

    power_sensor = next(
        entity
        for platform in async_get_platforms(hass, DOMAIN)
        for entity in platform.entities.values()
        if entity.unique_id == "GW0000SN000TEST1-power"
    )
    power_sensor_definition = next(
        sensor
        for sensor in sensor_options_for_data(coordinator.data)
        if sensor.unique_id == "GW0000SN000TEST1-power"
    )
    base_sensor = SemsSensor(
        coordinator,
        replace(
            power_sensor_definition,
            key="base-sensor-test",
            unique_id="base-sensor-test",
            value_path=["missing"],
            name="Test Sensor",
            translation_key="test_sensor",
        ),
    )
    assert base_sensor.native_value is None
    assert base_sensor._attr_name == "Test Sensor"
    assert base_sensor._attr_translation_key == "test_sensor"
    assert base_sensor._get_native_value_from_coordinator() is None

    def reject_conversion(_value: Any) -> Any:
        raise TypeError("invalid value")

    monkeypatch.setattr(power_sensor, "_data_type_converter", reject_conversion)
    assert power_sensor.native_value == 589


async def test_total_energy_sensor_stays_enabled_when_initial_value_is_missing(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """Keep the lifetime energy sensor registered when its initial counter is withheld."""
    del enable_custom_integrations
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test",
        data={
            CONF_USERNAME: "user",
            CONF_PASSWORD: "pass",
            CONF_STATION_ID: MOCK_POWER_STATION_ID,
        },
    )
    entry.add_to_hass(hass)
    inverter_data = MOCK_GET_DATA_RESULT_MINIMAL["inverter"][0]["invert_full"]
    data_without_total = {
        **MOCK_GET_DATA_RESULT_MINIMAL,
        "inverter": [
            {
                "invert_full": {
                    key: value
                    for key, value in inverter_data.items()
                    if key != "etotal"
                }
            }
        ],
    }

    with _mock_no_battery_api(data_without_total):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    ent_reg = er.async_get(hass)
    entity_id = ent_reg.async_get_entity_id(
        Platform.SENSOR, DOMAIN, "GW0000SN000TEST1-energy"
    )
    assert entity_id is not None
    entity_entry = ent_reg.async_get(entity_id)
    assert entity_entry is not None
    assert entity_entry.disabled_by is None
    assert hass.states.get(entity_id).state == "unknown"

    entry.runtime_data.coordinator.async_set_updated_data(
        SemsData(inverters={"GW0000SN000TEST1": {"etotal": 18843.2}})
    )
    await hass.async_block_till_done()

    assert float(hass.states.get(entity_id).state) == pytest.approx(18843.2)


@pytest.mark.parametrize("enabled", [True, False])
async def test_last_month_energy_is_requested_only_when_enabled(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    enabled: bool,
) -> None:
    """Fetch previous-month statistics once the user enabled that sensor."""
    del enable_custom_integrations
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test",
        data={
            CONF_USERNAME: "user",
            CONF_PASSWORD: "pass",
            CONF_STATION_ID: MOCK_POWER_STATION_ID,
        },
    )
    entry.add_to_hass(hass)
    ent_reg = er.async_get(hass)
    registry_entry = ent_reg.async_get_or_create(
        Platform.SENSOR,
        DOMAIN,
        "GW0000SN000TEST1-lastmonthetotle",
        config_entry=entry,
        disabled_by=None if enabled else er.RegistryEntryDisabler.INTEGRATION,
    )
    data_without_last_month = {
        **MOCK_GET_DATA_RESULT_MINIMAL,
        "inverter": [
            {
                "invert_full": {
                    key: value
                    for key, value in MOCK_GET_DATA_RESULT_MINIMAL["inverter"][0][
                        "invert_full"
                    ].items()
                    if key != "lastmonthetotle"
                }
            }
        ],
    }

    def get_data(*_args, include_last_month: bool = False, **_kwargs):
        return (
            MOCK_GET_DATA_RESULT_MINIMAL
            if include_last_month
            else data_without_last_month
        )

    with (
        _mock_no_battery_api(MOCK_GET_DATA_RESULT_MINIMAL),
        patch(
            "custom_components.sems.sems_api.SemsApi.getData",
            side_effect=get_data,
        ) as mock_get_data,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert mock_get_data.call_args.kwargs == {"include_last_month": enabled}
    if enabled:
        state = hass.states.get(registry_entry.entity_id)
        assert state is not None
        assert float(state.state) == pytest.approx(76.8)


async def test_last_month_energy_is_not_requested_without_config_entry(
    hass: HomeAssistant,
) -> None:
    """Without a config entry there is no registry to check, so skip the request."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test",
        data={
            CONF_USERNAME: "user",
            CONF_PASSWORD: "pass",
            CONF_STATION_ID: MOCK_POWER_STATION_ID,
        },
    )
    entry.add_to_hass(hass)
    coordinator = SemsDataUpdateCoordinator(hass, SemsApi(hass, "user", "pass"), entry)
    coordinator.config_entry = None

    assert coordinator._last_month_energy_requested() is False


async def test_failed_inverter_telemetry_marks_only_its_sensors_unavailable(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """Mark telemetry sensors unavailable without hiding successful counters."""
    del enable_custom_integrations
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test",
        data={
            CONF_USERNAME: "user",
            CONF_PASSWORD: "pass",
            CONF_STATION_ID: MOCK_POWER_STATION_ID,
        },
    )
    entry.add_to_hass(hass)

    with _mock_no_battery_api(MOCK_GET_DATA_RESULT_MINIMAL):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    coordinator = entry.runtime_data.coordinator
    coordinator.async_set_updated_data(
        SemsData(
            inverters={
                "GW0000SN000TEST1": {
                    "etotal": 18843.2,
                }
            },
            unavailable_inverter_sources={
                "GW0000SN000TEST1": {"device_status", "telemetry"},
            },
        )
    )
    await hass.async_block_till_done()

    ent_reg = er.async_get(hass)
    power_entity_id = ent_reg.async_get_entity_id(
        Platform.SENSOR, DOMAIN, "GW0000SN000TEST1-power"
    )
    status_entity_id = ent_reg.async_get_entity_id(
        Platform.SENSOR, DOMAIN, "GW0000SN000TEST1-status"
    )
    energy_entity_id = ent_reg.async_get_entity_id(
        Platform.SENSOR, DOMAIN, "GW0000SN000TEST1-energy"
    )
    assert power_entity_id is not None
    assert status_entity_id is not None
    assert energy_entity_id is not None
    assert hass.states.get(power_entity_id).state == "unavailable"
    assert hass.states.get(status_entity_id).state == "unavailable"
    assert float(hass.states.get(energy_entity_id).state) == 18843.2

    coordinator.async_set_updated_data(
        SemsData(
            inverters={
                "GW0000SN000TEST1": {
                    "pac": 589,
                    "status": 1,
                }
            },
            unavailable_inverter_sources={
                "GW0000SN000TEST1": {"counters"},
            },
        )
    )
    await hass.async_block_till_done()

    assert hass.states.get(power_entity_id).state == "589"
    assert hass.states.get(status_entity_id).state == "Normal"
    assert hass.states.get(energy_entity_id).state == "unavailable"


@pytest.mark.parametrize(
    ("unavailable_data_sources", "expected_disabled_by"),
    [
        ({}, er.RegistryEntryDisabler.INTEGRATION),
        ({"inverters": {"GW0000SN000TEST1": {"counters"}}}, None),
    ],
)
async def test_sensor_not_disabled_when_its_source_failed_at_setup(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    unavailable_data_sources: dict[str, Any],
    expected_disabled_by: er.RegistryEntryDisabler | None,
) -> None:
    """Only disable a missing sensor by default when its source answered."""
    del enable_custom_integrations
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test",
        data={
            CONF_USERNAME: "user",
            CONF_PASSWORD: "pass",
            CONF_STATION_ID: MOCK_POWER_STATION_ID,
        },
    )
    entry.add_to_hass(hass)

    # The fixture has no `eyear`, so Energy This Year has no initial value.
    with _mock_no_battery_api(
        {
            **MOCK_GET_DATA_RESULT_MINIMAL,
            "unavailable_data_sources": unavailable_data_sources,
        }
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    ent_reg = er.async_get(hass)
    entity_id = ent_reg.async_get_entity_id(
        Platform.SENSOR, DOMAIN, "GW0000SN000TEST1-eyear"
    )
    assert entity_id is not None
    entity_entry = ent_reg.async_get(entity_id)
    assert entity_entry is not None
    assert entity_entry.disabled_by is expected_disabled_by


async def test_unique_id_migration_sn_to_sn_power(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """Test migration from old unique_id `sn` to new `sn-power`."""
    del enable_custom_integrations
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test",
        data={
            CONF_USERNAME: "user",
            CONF_PASSWORD: "pass",
            CONF_STATION_ID: MOCK_POWER_STATION_ID,
        },
    )
    entry.add_to_hass(hass)

    ent_reg = er.async_get(hass)
    old_entity_id = ent_reg.async_get_or_create(
        Platform.SENSOR,
        DOMAIN,
        "GW0000SN000TEST1",
        config_entry=entry,
    ).entity_id

    with _mock_no_battery_api(MOCK_GET_DATA_RESULT_MINIMAL):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    migrated_entry = ent_reg.async_get(old_entity_id)
    assert migrated_entry is not None
    assert migrated_entry.unique_id == "GW0000SN000TEST1-power"


async def test_web_meter_data_keeps_registered_homekit_serial(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """Test SEMS+ meter data updates earlier HomeKit entities, not duplicates."""
    del enable_custom_integrations
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test",
        data={
            CONF_USERNAME: "user",
            CONF_PASSWORD: "pass",
            CONF_STATION_ID: MOCK_POWER_STATION_ID,
        },
    )
    entry.add_to_hass(hass)

    ent_reg = er.async_get(hass)
    existing_entity_id = ent_reg.async_get_or_create(
        Platform.SENSOR,
        DOMAIN,
        "GW-HOMEKIT-NO-SERIAL-import-energy-total",
        config_entry=entry,
    ).entity_id

    # SEMS+ Web data: no "homKit" key and the smart meter SN on the powerflow.
    web_data = {
        "inverter": MOCK_GET_DATA_RESULT_MINIMAL["inverter"],
        "hasPowerflow": True,
        "powerflow": {"sn": "METER-SN-1", "grid": -1351.0, "load": 1351.0},
        "hasEnergeStatisticsCharts": True,
        "energeStatisticsCharts": {"buy": 12.84, "sell": 36.77},
        "energeStatisticsTotals": {"buy": 20314.77, "sell": 38846.49},
    }
    with _mock_no_battery_api(web_data):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    state = hass.states.get(existing_entity_id)
    assert state is not None
    assert float(state.state) == 20314.77
    export_entity_id = ent_reg.async_get_entity_id(
        Platform.SENSOR, DOMAIN, f"{MOCK_STATION_SERIAL}-export-energy"
    )
    assert export_entity_id is not None
    assert float(hass.states.get(export_entity_id).state) == 36.77
    assert (
        ent_reg.async_get_entity_id(
            Platform.SENSOR, DOMAIN, "METER-SN-1-import-energy-total"
        )
        is None
    )


@pytest.mark.parametrize(
    ("field", "factor", "expected"),
    [
        ("ipv2", "MPPT-2:Ipv", 4.3),
        ("ppv2", "MPPT-2:Ppv", 1035.44),
    ],
)
def test_pv_string_zero_is_a_measurement(
    field: str, factor: str, expected: float
) -> None:
    """Keep zero current and power distinct from missing MPPT telemetry."""
    path = Path(__file__).parent.parent / "api_examples" / "telemetry_three_phase.json"
    data = json.loads(path.read_text(encoding="utf-8"))["data"]
    api = SemsApi(Mock(), "user", "pass")

    def read_sensor() -> SemsInverterSensor:
        with patch.object(api, "_make_api_call", return_value=data):
            telemetry = api.getWebInverterTelemetry("station", "INV1")
        coordinator = Mock(data=SemsData(inverters={"INV1": telemetry}))
        description = next(
            sensor
            for sensor in sensor_options_for_data(coordinator.data)
            if sensor.unique_id == f"INV1-{field}"
        )
        return SemsInverterSensor(coordinator, description)

    assert float(read_sensor().native_value) == pytest.approx(expected)
    measurement = next(
        item for group in data for item in group["factors"] if item["code"] == factor
    )
    measurement["data"] = "0.0"
    sensor = read_sensor()
    assert sensor.native_value == 0
    assert sensor.entity_registry_enabled_default

    measurement["data"] = None
    missing = read_sensor()
    assert missing.native_value is None
    assert not missing.entity_registry_enabled_default


async def test_captured_semsplus_meter_data_reaches_homekit_sensors(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """Normalize captured SEMS+ responses through the coordinator to sensor states."""
    del enable_custom_integrations
    examples = Path(__file__).parent.parent / "api_examples"

    def load_example(filename: str) -> Any:
        return json.loads((examples / filename).read_text(encoding="utf-8"))["data"]

    def captured_api_call(url_part: str, *args: Any, **kwargs: Any) -> Any:
        if "all-status" in url_part:
            return load_example("smart_meter_all_status.json")
        if "stations/flow" in url_part:
            return load_example("station_flow_import.json")
        if "telemetry" in url_part:
            filename = (
                "smart_meter_telemetry.json"
                if "deviceType=SMART_METER" in url_part
                else "telemetry.json"
            )
            return load_example(filename)
        if "telecounting" in url_part:
            filename = (
                "smart_meter_telecounting.json"
                if "deviceType=SMART_METER" in url_part
                else "telecounting.json"
            )
            return load_example(filename)
        if "statistics" in url_part or "production" in url_part:
            return None
        raise AssertionError(f"Unexpected SEMS+ endpoint: {url_part}")

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test",
        data={
            CONF_USERNAME: "user",
            CONF_PASSWORD: "pass",
            CONF_STATION_ID: MOCK_POWER_STATION_ID,
        },
    )
    entry.add_to_hass(hass)

    with (
        patch(
            "custom_components.sems.sems_api.SemsApi._make_api_call",
            side_effect=captured_api_call,
        ),
        patch(
            "custom_components.sems.sems_api.dt_util.now",
            return_value=datetime(2026, 9, 24, 12),
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    coordinator_data = entry.runtime_data.coordinator.data
    assert coordinator_data is not None
    assert coordinator_data.homekit is not None
    homekit_sn = coordinator_data.homekit.serial_number
    ent_reg = er.async_get(hass)

    for unique_id, expected_value, unit in (
        (f"{homekit_sn}-grid", -1351, "W"),
        (f"{homekit_sn}-meter_power", -1154, "W"),
        (f"{homekit_sn}-import-energy", 12.84, "kWh"),
        (f"{homekit_sn}-export-energy-total", 38846.49, "kWh"),
    ):
        entity_id = ent_reg.async_get_entity_id(Platform.SENSOR, DOMAIN, unique_id)
        assert entity_id is not None
        state = hass.states.get(entity_id)
        assert state is not None
        assert float(state.state) == pytest.approx(expected_value)
        assert state.attributes["unit_of_measurement"] == unit


async def test_captured_semsplus_inverter_without_homekit_reaches_sensors(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """Normalize captured inverter responses without creating HomeKit sensors."""
    del enable_custom_integrations
    examples = Path(__file__).parent.parent / "api_examples"

    def load_example(filename: str) -> Any:
        return json.loads((examples / filename).read_text(encoding="utf-8"))["data"]

    def captured_api_call(url_part: str, *args: Any, **kwargs: Any) -> Any:
        if "all-status" in url_part:
            return load_example("all_status.json")
        if "stations/flow" in url_part:
            return None
        if "telemetry" in url_part:
            return load_example("telemetry.json")
        if "telecounting" in url_part:
            return load_example("telecounting.json")
        if "statistics" in url_part or "production" in url_part:
            return None
        raise AssertionError(f"Unexpected SEMS+ endpoint: {url_part}")

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test",
        data={
            CONF_USERNAME: "user",
            CONF_PASSWORD: "pass",
            CONF_STATION_ID: MOCK_POWER_STATION_ID,
        },
    )
    entry.add_to_hass(hass)

    with (
        patch(
            "custom_components.sems.sems_api.SemsApi._make_api_call",
            side_effect=captured_api_call,
        ),
        patch(
            "custom_components.sems.sems_api.dt_util.now",
            return_value=datetime(2026, 1, 1, 12),
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    coordinator_data = entry.runtime_data.coordinator.data
    assert coordinator_data is not None
    assert coordinator_data.homekit is None
    assert len(coordinator_data.inverters) == 1
    inverter_sn = next(iter(coordinator_data.inverters))
    ent_reg = er.async_get(hass)

    for unique_id, expected_value, unit in (
        (f"{inverter_sn}-power", 1064, "W"),
        (f"{inverter_sn}-eday", 12.34, "kWh"),
    ):
        entity_id = ent_reg.async_get_entity_id(Platform.SENSOR, DOMAIN, unique_id)
        assert entity_id is not None
        state = hass.states.get(entity_id)
        assert state is not None
        assert float(state.state) == pytest.approx(expected_value)
        assert state.attributes["unit_of_measurement"] == unit

    assert (
        ent_reg.async_get_entity_id(
            Platform.SENSOR, DOMAIN, f"{MOCK_STATION_SERIAL}-grid"
        )
        is None
    )


async def test_captured_semsplus_hybrid_and_statistics_reach_sensors(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """Normalize captured hybrid, battery, and yearly data to HA sensor states."""
    del enable_custom_integrations
    examples = Path(__file__).parent.parent / "api_examples"
    requested_years: list[int] = []

    def load_example(filename: str) -> Any:
        return json.loads((examples / filename).read_text(encoding="utf-8"))["data"]

    def captured_api_call(url_part: str, *args: Any, **kwargs: Any) -> Any:
        if "all-status" in url_part:
            return load_example("semsplus_hybrid/all_status.json")
        if "stations/flow" in url_part:
            return load_example("semsplus_hybrid/station_flow.json")
        if "relatedDevices" in url_part:
            return load_example("semsplus_hybrid/related_devices_storage_cabinet.json")
        if "telemetry" in url_part:
            if "deviceType=BAT_SYS" in url_part:
                return load_example("semsplus_hybrid/battery_system_telemetry.json")
            if "deviceType=BATTERY_RACK" in url_part:
                return []
            return load_example("semsplus_hybrid/inverter_telemetry.json")
        if "telecounting" in url_part:
            if "deviceType=BATTERY_RACK" in url_part:
                return []
            return load_example("semsplus_hybrid/inverter_telecounting.json")
        if "statistics" in url_part:
            request = json.loads(kwargs["data"])
            if request["dimension"] == "year":
                year = int(request["startTime"][:4])
                requested_years.append(year)
                if year in (2025, 2026):
                    return load_example(f"semsplus_hybrid/statistics_year_{year}.json")
                return None
            if request["startTime"] == "2026-09-24 00:00:00":
                return load_example("semsplus_hybrid/statistics_day.json")
            return None
        if "production" in url_part:
            return None
        raise AssertionError(f"Unexpected SEMS+ endpoint: {url_part}")

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test",
        data={
            CONF_USERNAME: "user",
            CONF_PASSWORD: "pass",
            CONF_STATION_ID: MOCK_POWER_STATION_ID,
        },
    )
    entry.add_to_hass(hass)

    with (
        patch(
            "custom_components.sems.sems_api.SemsApi._make_api_call",
            side_effect=captured_api_call,
        ),
        patch(
            "custom_components.sems.sems_api.SemsApi.getBatteryGeneralFunctions",
            return_value={},
        ),
        patch(
            "custom_components.sems.sems_api.dt_util.now",
            return_value=datetime(2026, 9, 24, 12),
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    coordinator_data = entry.runtime_data.coordinator.data
    assert coordinator_data is not None
    assert coordinator_data.homekit is not None
    inverter_sn, inverter_data = next(
        (sn, data)
        for sn, data in coordinator_data.inverters.items()
        if data.device_type == "INVERTER"
    )
    assert inverter_data.value("battery_count") == 1
    battery = inverter_data.battery(0)
    assert battery is not None
    assert battery["soc"] == 99
    assert sorted(requested_years) == [2025, 2026]
    assert coordinator_data.homekit.value("Totals_sum") == pytest.approx(7436.1)

    entity_registry = er.async_get(hass)
    homekit_sn = coordinator_data.homekit.serial_number
    for unique_id, expected_value, unit in (
        (f"{inverter_sn}-power", 897, "W"),
        (f"{inverter_sn}-eChargeDay", 20.3, "kWh"),
        (f"{inverter_sn}-0-pbattery", 796.08, "W"),
        (f"{inverter_sn}-0-soc", 99, UnitOfRatio.PERCENTAGE),
        (f"{inverter_sn}-0-bms_temperature", 23.9, "°C"),
        (f"{homekit_sn}-pv", 77.72, "W"),
        (f"{homekit_sn}-grid", -1, "W"),
        (f"{homekit_sn}-battery", -762.45, "W"),
        (f"{homekit_sn}-load", 841.17, "W"),
        (f"{homekit_sn}-total-load-consumption", 15252.6, "kWh"),
        (f"{homekit_sn}-total-self-use", 8671.06, "kWh"),
        (f"{homekit_sn}-total-battery-charge", 7587.8, "kWh"),
    ):
        entity_id = entity_registry.async_get_entity_id(
            Platform.SENSOR, DOMAIN, unique_id
        )
        assert entity_id is not None
        state = hass.states.get(entity_id)
        assert state is not None
        assert float(state.state) == pytest.approx(expected_value)
        assert state.attributes["unit_of_measurement"] == unit


async def test_reported_direct_battery_racks_reach_unavailable_sensors(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """Create Battery 0 entities for direct racks without live telemetry."""
    del enable_custom_integrations
    fixture = (
        Path(__file__).parent.parent
        / "api_examples"
        / "semsplus_hybrid"
        / "direct_battery_racks_issue_319.json"
    )
    snapshot = json.loads(fixture.read_text(encoding="utf-8"))["data"]
    inverters = {}
    for serial_number, reported_device in snapshot["inverters"].items():
        device = reported_device.copy()
        if device["deviceType"] == "BATTERY_RACK":
            device = normalize_battery_rack(device)
        inverters[serial_number] = device

    unavailable_inverters = snapshot["unavailable_inverter_sources"]
    data_result = {
        "inverter": [{"invert_full": device} for device in inverters.values()],
        "hasPowerflow": True,
        "powerflow": snapshot["homekit"],
        "unavailable_data_sources": {
            "inverters": {
                serial_number: set(sources)
                for serial_number, sources in unavailable_inverters.items()
            },
            "homekit": set(snapshot["unavailable_homekit_sources"]),
        },
    }
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test",
        data={
            CONF_USERNAME: "user",
            CONF_PASSWORD: "pass",
            CONF_STATION_ID: MOCK_POWER_STATION_ID,
        },
    )
    entry.add_to_hass(hass)

    with patch(
        "custom_components.sems.sems_api.SemsApi.getData",
        return_value=data_result,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    coordinator_data = entry.runtime_data.coordinator.data
    assert coordinator_data is not None
    racks = {
        serial_number: device
        for serial_number, device in coordinator_data.inverters.items()
        if device.device_type == "BATTERY_RACK"
    }
    assert len(racks) == 6
    assert all(device.battery_count == 1 for device in racks.values())
    assert all(device.battery(0) is not None for device in racks.values())

    entity_registry = er.async_get(hass)
    for serial_number in racks:
        assert (
            entity_registry.async_get_entity_id(
                Platform.SENSOR, DOMAIN, f"{serial_number}-0-soc"
            )
            is not None
        )

    for serial_number in ("<rack_without_data_1>", "<rack_without_data_2>"):
        entity_id = entity_registry.async_get_entity_id(
            Platform.SENSOR, DOMAIN, f"{serial_number}-0-soc"
        )
        assert entity_id is not None
        state = hass.states.get(entity_id)
        assert state is not None
        assert state.state == STATE_UNAVAILABLE

    soc_entity_id = entity_registry.async_get_entity_id(
        Platform.SENSOR, DOMAIN, "<rack_with_counters_and_telemetry>-0-soc"
    )
    assert soc_entity_id is not None
    soc_state = hass.states.get(soc_entity_id)
    assert soc_state is not None
    assert float(soc_state.state) == 100
    charge_entity_id = entity_registry.async_get_entity_id(
        Platform.SENSOR, DOMAIN, "<rack_with_counters_and_telemetry>-eChargeDay"
    )
    assert charge_entity_id is not None
    charge_state = hass.states.get(charge_entity_id)
    assert charge_state is not None
    assert float(charge_state.state) == 5.3


async def test_failed_smart_meter_telemetry_marks_only_meter_sensors_unavailable(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """Keep station-flow sensors available when smart-meter telemetry fails."""
    del enable_custom_integrations
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test",
        data={
            CONF_USERNAME: "user",
            CONF_PASSWORD: "pass",
            CONF_STATION_ID: MOCK_POWER_STATION_ID,
        },
    )
    entry.add_to_hass(hass)

    web_data = {
        "inverter": MOCK_GET_DATA_RESULT_MINIMAL["inverter"],
        "hasPowerflow": True,
        "powerflow": {
            "sn": "METER-SN-1",
            "grid": -1351,
            "load": 1351,
            "meter_power": 1234,
        },
    }
    with _mock_no_battery_api(web_data):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    inverter = MOCK_GET_DATA_RESULT_MINIMAL["inverter"][0]["invert_full"]
    coordinator = entry.runtime_data.coordinator
    coordinator.async_set_updated_data(
        SemsData(
            inverters={inverter["sn"]: inverter},
            homekit={"sn": "METER-SN-1", "load": 1351},
            unavailable_homekit_sources={"telemetry"},
        )
    )
    await hass.async_block_till_done()

    ent_reg = er.async_get(hass)
    meter_entity_id = ent_reg.async_get_entity_id(
        Platform.SENSOR, DOMAIN, "METER-SN-1-meter_power"
    )
    load_entity_id = ent_reg.async_get_entity_id(
        Platform.SENSOR, DOMAIN, "METER-SN-1-load"
    )
    assert meter_entity_id is not None
    assert load_entity_id is not None
    assert hass.states.get(meter_entity_id).state == "unavailable"
    assert hass.states.get(load_entity_id).state == "1351"


async def test_missing_source_objects_mark_existing_sensors_unavailable(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """Mark existing entities unavailable after a successful source omission."""
    del enable_custom_integrations
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test",
        data={
            CONF_USERNAME: "user",
            CONF_PASSWORD: "pass",
            CONF_STATION_ID: MOCK_POWER_STATION_ID,
        },
    )
    entry.add_to_hass(hass)
    web_data = {
        "inverter": MOCK_GET_DATA_RESULT_MINIMAL["inverter"],
        "hasPowerflow": True,
        "powerflow": {"sn": "METER-SN-1", "load": 1351},
    }
    with _mock_no_battery_api(web_data):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    coordinator = entry.runtime_data.coordinator
    inverter_sn = next(iter(coordinator.data.inverters))
    homekit = coordinator.data.homekit
    assert homekit is not None
    ent_reg = er.async_get(hass)
    power_entity_id = ent_reg.async_get_entity_id(
        Platform.SENSOR, DOMAIN, f"{inverter_sn}-power"
    )
    load_entity_id = ent_reg.async_get_entity_id(
        Platform.SENSOR, DOMAIN, "METER-SN-1-load"
    )
    assert power_entity_id is not None
    assert load_entity_id is not None

    coordinator.async_set_updated_data(SemsData(inverters={}, homekit=homekit))
    await hass.async_block_till_done()
    assert hass.states.get(power_entity_id).state == "unavailable"
    assert hass.states.get(load_entity_id).state == "1351"

    coordinator.async_set_updated_data(
        SemsData(
            inverters={
                inverter_sn: MOCK_GET_DATA_RESULT_MINIMAL["inverter"][0]["invert_full"]
            },
            homekit=None,
        )
    )
    await hass.async_block_till_done()
    assert hass.states.get(power_entity_id).state == "589"
    assert hass.states.get(load_entity_id).state == "unavailable"


async def test_failed_statistics_mark_existing_chart_sensors_unavailable(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """Keep live flow states while failed chart data makes chart entities unavailable."""
    del enable_custom_integrations
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test",
        data={
            CONF_USERNAME: "user",
            CONF_PASSWORD: "pass",
            CONF_STATION_ID: MOCK_POWER_STATION_ID,
        },
    )
    entry.add_to_hass(hass)
    web_data = {
        "inverter": MOCK_GET_DATA_RESULT_MINIMAL["inverter"],
        "hasPowerflow": True,
        "hasEnergeStatisticsCharts": True,
        "energeStatisticsCharts": {
            "buy": 1.2,
            "consumptionOfLoad": 4.5,
        },
        "energeStatisticsTotals": {"buy": 12.3},
        "powerflow": {"sn": "METER-SN-1", "load": 1351},
    }
    with _mock_no_battery_api(web_data):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    coordinator = entry.runtime_data.coordinator
    coordinator.async_set_updated_data(
        SemsData(
            inverters=coordinator.data.inverters,
            homekit={
                "sn": "METER-SN-1",
                "load": 1351,
                GOODWE_SPELLING.hasEnergyStatisticsCharts: True,
            },
            unavailable_homekit_sources={"statistics"},
        )
    )
    await hass.async_block_till_done()

    ent_reg = er.async_get(hass)
    assert (
        hass.states.get(
            ent_reg.async_get_entity_id(
                Platform.SENSOR, DOMAIN, "METER-SN-1-import-energy"
            )
        ).state
        == "unavailable"
    )
    assert (
        hass.states.get(
            ent_reg.async_get_entity_id(
                Platform.SENSOR, DOMAIN, "METER-SN-1-import-energy-total"
            )
        ).state
        == "unavailable"
    )
    assert (
        hass.states.get(
            ent_reg.async_get_entity_id(
                Platform.SENSOR, DOMAIN, "METER-SN-1-daily-load-consumption"
            )
        ).state
        == "unavailable"
    )
    assert (
        hass.states.get(
            ent_reg.async_get_entity_id(Platform.SENSOR, DOMAIN, "METER-SN-1-load")
        ).state
        == "1351"
    )


async def test_partial_statistics_create_enabled_unavailable_entities(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """Register statistics entities on an initial partial statistics refresh."""
    del enable_custom_integrations
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test",
        data={
            CONF_USERNAME: "user",
            CONF_PASSWORD: "pass",
            CONF_STATION_ID: MOCK_POWER_STATION_ID,
        },
    )
    entry.add_to_hass(hass)
    payload = {
        **MOCK_GET_DATA_RESULT_MINIMAL,
        "hasPowerflow": True,
        "powerflow": {"sn": "METER-SN-1", "load": 1351},
        "hasEnergeStatisticsCharts": True,
        "unavailable_data_sources": {
            "inverters": {},
            "homekit": {"statistics"},
        },
    }

    with _mock_no_battery_api(payload):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    ent_reg = er.async_get(hass)
    for unique_id in (
        "METER-SN-1-import-energy",
        "METER-SN-1-export-energy",
        "METER-SN-1-daily-self-use",
    ):
        entity_id = ent_reg.async_get_entity_id(Platform.SENSOR, DOMAIN, unique_id)
        assert entity_id is not None
        entity = ent_reg.async_get(entity_id)
        assert entity is not None
        assert entity.disabled_by is None
        assert hass.states.get(entity_id).state == "unavailable"


async def test_failed_refresh_marks_inverter_and_homekit_sensors_unavailable(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """Mark sensors unavailable when the whole coordinator refresh failed."""
    del enable_custom_integrations
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test",
        data={
            CONF_USERNAME: "user",
            CONF_PASSWORD: "pass",
            CONF_STATION_ID: MOCK_POWER_STATION_ID,
        },
    )
    entry.add_to_hass(hass)

    web_data = {
        "inverter": MOCK_GET_DATA_RESULT_MINIMAL["inverter"],
        "hasPowerflow": True,
        "powerflow": {"sn": "METER-SN-1", "load": 1351},
    }
    with _mock_no_battery_api(web_data):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    ent_reg = er.async_get(hass)
    power_entity_id = ent_reg.async_get_entity_id(
        Platform.SENSOR, DOMAIN, "GW0000SN000TEST1-power"
    )
    load_entity_id = ent_reg.async_get_entity_id(
        Platform.SENSOR, DOMAIN, "METER-SN-1-load"
    )
    assert power_entity_id is not None
    assert load_entity_id is not None
    assert hass.states.get(power_entity_id).state == "589"
    assert hass.states.get(load_entity_id).state == "1351"

    coordinator = entry.runtime_data.coordinator
    coordinator.last_update_success = False
    coordinator.async_update_listeners()
    await hass.async_block_till_done()

    assert hass.states.get(power_entity_id).state == "unavailable"
    assert hass.states.get(load_entity_id).state == "unavailable"


async def test_registered_homekit_sn_prefers_earlier_lifetime_serial(
    hass: HomeAssistant,
) -> None:
    """Test the earlier HomeKit serial with a lifetime import counter is kept."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test",
        data={
            CONF_USERNAME: "user",
            CONF_PASSWORD: "pass",
            CONF_STATION_ID: MOCK_POWER_STATION_ID,
        },
    )
    entry.add_to_hass(hass)
    ent_reg = er.async_get(hass)
    for platform, unique_id in (
        (Platform.SWITCH, "SWITCH-SN-import-energy-total"),
        (Platform.SENSOR, "unrelated-sensor"),
        (Platform.SENSOR, "powerflow-import-energy-total"),
        (Platform.SENSOR, "OLD-SN-export-energy"),
        (Platform.SENSOR, "LIFETIME-SN-import-energy-total"),
        (Platform.SENSOR, "METER-SN-import-energy-total"),
    ):
        ent_reg.async_get_or_create(platform, DOMAIN, unique_id, config_entry=entry)

    coordinator = SemsDataUpdateCoordinator(hass, SemsApi(hass, "user", "pass"), entry)

    assert coordinator._registered_homekit_sn("METER-SN") == "LIFETIME-SN"
    assert coordinator._registered_homekit_sn("LIFETIME-SN") == "METER-SN"

    coordinator.config_entry = None
    assert coordinator._registered_homekit_sn("METER-SN") is None


async def test_web_flow_load_sensors_report_consumption_while_exporting(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """Test SEMS+ load sensors stay positive and non-zero while exporting."""
    del enable_custom_integrations
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test",
        data={
            CONF_USERNAME: "user",
            CONF_PASSWORD: "pass",
            CONF_STATION_ID: MOCK_POWER_STATION_ID,
        },
    )
    entry.add_to_hass(hass)

    web_data = {
        "inverter": MOCK_GET_DATA_RESULT_MINIMAL["inverter"],
        "hasPowerflow": True,
        "powerflow": SemsApi._normalize_web_homekit_data(
            {"pSystem": 3.03, "pGrid": 2.53, "pConsum": -0.5}
        ),
    }
    with _mock_no_battery_api(web_data):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    ent_reg = er.async_get(hass)
    for suffix in ("-load", "-homekit"):
        entity_id = ent_reg.async_get_entity_id(
            Platform.SENSOR, DOMAIN, f"{MOCK_STATION_SERIAL}{suffix}"
        )
        assert entity_id is not None
        assert float(hass.states.get(entity_id).state) == 500.0


async def test_web_flow_battery_and_grid_signs_from_captured_samples(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """Check signed Home Assistant power states against captured SEMS+ flows."""
    del enable_custom_integrations

    fixture_path = (
        Path(__file__).parent.parent
        / "api_examples"
        / "station_flow_battery_directions.json"
    )
    with fixture_path.open(encoding="utf-8") as fixture:
        samples = json.load(fixture)["samples"]

    initial_homekit = SemsApi._normalize_web_homekit_data(samples[0]["flow"])
    web_data = {
        "inverter": MOCK_GET_DATA_RESULT_MINIMAL["inverter"],
        "hasPowerflow": True,
        "powerflow": initial_homekit,
    }
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test",
        data={
            CONF_USERNAME: "user",
            CONF_PASSWORD: "pass",
            CONF_STATION_ID: MOCK_POWER_STATION_ID,
        },
    )
    entry.add_to_hass(hass)

    with _mock_no_battery_api(web_data):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    ent_reg = er.async_get(hass)
    battery_entity_id = ent_reg.async_get_entity_id(
        Platform.SENSOR, DOMAIN, f"{MOCK_STATION_SERIAL}-battery"
    )
    grid_entity_id = ent_reg.async_get_entity_id(
        Platform.SENSOR, DOMAIN, f"{MOCK_STATION_SERIAL}-grid"
    )
    load_status_entity_id = ent_reg.async_get_entity_id(
        Platform.SENSOR, DOMAIN, f"{MOCK_STATION_SERIAL}-load-status"
    )
    assert battery_entity_id is not None
    assert grid_entity_id is not None
    assert load_status_entity_id is not None

    coordinator = entry.runtime_data.coordinator
    for sample in samples:
        flow = sample["flow"]
        normalized_flow = SemsApi._normalize_web_homekit_data(flow)
        coordinator.async_set_updated_data(
            SemsData(inverters={}, homekit=normalized_flow)
        )
        await hass.async_block_till_done()

        battery_state = hass.states.get(battery_entity_id)
        grid_state = hass.states.get(grid_entity_id)
        load_status_state = hass.states.get(load_status_entity_id)
        assert battery_state is not None
        assert grid_state is not None
        assert load_status_state is not None
        assert float(battery_state.state) == pytest.approx(-float(flow["pBat"]) * 1000)
        assert float(grid_state.state) == pytest.approx(float(flow["pGrid"]) * 1000)
        assert int(load_status_state.state) == (-1 if float(flow["pGrid"]) > 0 else 1)
        if reported_values := sample.get("reported_local_sensor_values_w"):
            assert round(float(battery_state.state)) == reported_values["battery"]
            assert round(float(grid_state.state)) == reported_values["grid"]


async def test_unique_id_migration_powerflow_to_homekit_sn(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """Test migration from legacy powerflow unique IDs to HomeKit SN-based IDs."""
    del enable_custom_integrations
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test",
        data={
            CONF_USERNAME: "user",
            CONF_PASSWORD: "pass",
            CONF_STATION_ID: MOCK_POWER_STATION_ID,
        },
    )
    entry.add_to_hass(hass)

    ent_reg = er.async_get(hass)
    legacy_unique_ids = [
        "powerflow-import-energy",
        "powerflow-export-energy",
        "powerflow-import-energy-total",
        "powerflow-export-energy-total",
    ]
    legacy_entity_ids = {
        legacy_unique_id: ent_reg.async_get_or_create(
            Platform.SENSOR,
            DOMAIN,
            legacy_unique_id,
            config_entry=entry,
        ).entity_id
        for legacy_unique_id in legacy_unique_ids
    }

    with _mock_no_battery_api(MOCK_GET_DATA_HOMEKIT_ACTUAL_JSON):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    homekit_sn = (
        MOCK_GET_DATA_HOMEKIT_ACTUAL_JSON.get("homKit", {}).get("sn")
        or MOCK_STATION_SERIAL
    )
    expected_migrations = {
        "powerflow-import-energy": f"{homekit_sn}-import-energy",
        "powerflow-export-energy": f"{homekit_sn}-export-energy",
        "powerflow-import-energy-total": f"{homekit_sn}-import-energy-total",
        "powerflow-export-energy-total": f"{homekit_sn}-export-energy-total",
    }

    for legacy_unique_id, expected_unique_id in expected_migrations.items():
        migrated_entry = ent_reg.async_get(legacy_entity_ids[legacy_unique_id])
        assert migrated_entry is not None
        assert migrated_entry.unique_id == expected_unique_id


async def test_all_entities_exist(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """Test that all expected entities are created for the given payload."""
    del enable_custom_integrations

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test",
        data={
            CONF_USERNAME: "user",
            CONF_PASSWORD: "pass",
            CONF_STATION_ID: MOCK_POWER_STATION_ID,
        },
    )
    entry.add_to_hass(hass)

    with _mock_no_battery_api(MOCK_GET_DATA_ACTUAL_JSON["data"]):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    inverter_data = MOCK_GET_DATA_ACTUAL_JSON["data"]["inverter"][0]["invert_full"]
    inverter_sn = inverter_data["sn"]
    data = SemsData(
        inverters={inverter_sn: inverter_data},
        currency=MOCK_GET_DATA_ACTUAL_JSON["data"]["kpi"]["currency"],
    )

    expected_sensor_unique_ids = {
        sensor.unique_id for sensor in sensor_options_for_data(data)
    }
    expected_switch_unique_ids = {f"{inverter_sn}-switch"}
    expected_unique_ids = expected_sensor_unique_ids | expected_switch_unique_ids

    ent_reg = er.async_get(hass)
    actual_unique_ids = {
        entity.unique_id
        for entity in er.async_entries_for_config_entry(ent_reg, entry.entry_id)
    }

    assert actual_unique_ids == expected_unique_ids


async def test_exact_unique_ids_single_inverter_fixture(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """Test the exact set of unique IDs for the single-inverter fixture."""
    del enable_custom_integrations

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test",
        data={
            CONF_USERNAME: "user",
            CONF_PASSWORD: "pass",
            CONF_STATION_ID: MOCK_POWER_STATION_ID,
        },
    )
    entry.add_to_hass(hass)

    with _mock_no_battery_api(MOCK_GET_DATA_ACTUAL_JSON["data"]):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    sn = MOCK_GET_DATA_ACTUAL_JSON["data"]["inverter"][0]["invert_full"]["sn"]
    expected_unique_ids = {
        f"{sn}-capacity",
        f"{sn}-eday",
        f"{sn}-eweek",
        f"{sn}-eyear",
        f"{sn}-energy",
        f"{sn}-fac1",
        f"{sn}-fac2",
        f"{sn}-fac3",
        f"{sn}-hour-total",
        f"{sn}-iac1",
        f"{sn}-iac2",
        f"{sn}-iac3",
        f"{sn}-ibattery1",
        f"{sn}-iday",
        f"{sn}-ipv1",
        f"{sn}-ipv2",
        f"{sn}-ipv3",
        f"{sn}-ipv4",
        f"{sn}-itotal",
        f"{sn}-lastmonthetotle",
        f"{sn}-power",
        f"{sn}-status",
        f"{sn}-switch",
        f"{sn}-temperature",
        f"{sn}-thismonthetotle",
        f"{sn}-vac1",
        f"{sn}-vac2",
        f"{sn}-vac3",
        f"{sn}-vbattery1",
        f"{sn}-vpv1",
        f"{sn}-vpv2",
        f"{sn}-vpv3",
        f"{sn}-vpv4",
        f"{sn}-ppv1",
        f"{sn}-ppv2",
        f"{sn}-ppv3",
        f"{sn}-ppv4",
        # Per-inverter meter and energy data
        f"{sn}-pmeter",
        f"{sn}-eChargeDay",
        f"{sn}-eDischargeDay",
    }

    ent_reg = er.async_get(hass)
    actual_unique_ids = {
        entity.unique_id
        for entity in er.async_entries_for_config_entry(ent_reg, entry.entry_id)
    }

    assert actual_unique_ids == expected_unique_ids


async def test_exact_unique_ids_homekit_powerflow_fixture(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """Test the exact set of unique IDs for a HomeKit/powerflow payload."""
    del enable_custom_integrations

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test",
        data={
            CONF_USERNAME: "user",
            CONF_PASSWORD: "pass",
            CONF_STATION_ID: MOCK_POWER_STATION_ID,
        },
    )
    entry.add_to_hass(hass)

    with _mock_no_battery_api(MOCK_GET_DATA_HOMEKIT_ACTUAL_JSON):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    sn = MOCK_GET_DATA_HOMEKIT_ACTUAL_JSON["inverter"][0]["invert_full"]["sn"]
    homekit_sn = (
        MOCK_GET_DATA_HOMEKIT_ACTUAL_JSON.get("homKit", {}).get("sn")
        or MOCK_STATION_SERIAL
    )
    expected_unique_ids = {
        # Regular inverter sensors
        f"{sn}-capacity",
        f"{sn}-eday",
        f"{sn}-eweek",
        f"{sn}-eyear",
        f"{sn}-energy",
        f"{sn}-fac1",
        f"{sn}-fac2",
        f"{sn}-fac3",
        f"{sn}-hour-total",
        f"{sn}-iac1",
        f"{sn}-iac2",
        f"{sn}-iac3",
        f"{sn}-ibattery1",
        f"{sn}-iday",
        f"{sn}-ipv1",
        f"{sn}-ipv2",
        f"{sn}-ipv3",
        f"{sn}-ipv4",
        f"{sn}-itotal",
        f"{sn}-lastmonthetotle",
        f"{sn}-power",
        f"{sn}-status",
        f"{sn}-switch",
        f"{sn}-temperature",
        f"{sn}-thismonthetotle",
        f"{sn}-vac1",
        f"{sn}-vac2",
        f"{sn}-vac3",
        f"{sn}-vbattery1",
        f"{sn}-vpv1",
        f"{sn}-vpv2",
        f"{sn}-vpv3",
        f"{sn}-vpv4",
        f"{sn}-ppv1",
        f"{sn}-ppv2",
        f"{sn}-ppv3",
        f"{sn}-ppv4",
        # HomeKit/powerflow sensors
        f"{homekit_sn}-homekit",
        f"{homekit_sn}-load",
        f"{homekit_sn}-battery",
        f"{homekit_sn}-genset",
        f"{homekit_sn}-grid",
        f"{homekit_sn}-load-status",
        f"{homekit_sn}-pv",
        f"{homekit_sn}-soc",
        # Import/Export sensors
        f"{homekit_sn}-import-energy",
        f"{homekit_sn}-export-energy",
        f"{homekit_sn}-import-energy-total",
        f"{homekit_sn}-export-energy-total",
        # Daily energy statistics
        f"{homekit_sn}-daily-load-consumption",
        f"{homekit_sn}-daily-self-use",
        f"{homekit_sn}-daily-battery-charge",
        f"{homekit_sn}-daily-battery-discharge",
        f"{homekit_sn}-daily-self-sufficiency-rate",
        f"{homekit_sn}-daily-self-use-rate",
        # Total energy statistics
        f"{homekit_sn}-total-load-consumption",
        f"{homekit_sn}-total-self-use",
        f"{homekit_sn}-total-battery-charge",
        f"{homekit_sn}-total-battery-discharge",
        f"{homekit_sn}-total-self-sufficiency-rate",
        f"{homekit_sn}-total-self-use-rate",
        # Per-inverter meter and energy data
        f"{sn}-pmeter",
        f"{sn}-eChargeDay",
        f"{sn}-eDischargeDay",
    }

    ent_reg = er.async_get(hass)
    actual_unique_ids = {
        entity.unique_id
        for entity in er.async_entries_for_config_entry(ent_reg, entry.entry_id)
    }

    assert actual_unique_ids == expected_unique_ids


async def test_homekit_powerflow_values_from_api_fixture(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """Test HomeKit/powerflow values extracted from the real API fixture."""
    del enable_custom_integrations

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test",
        data={
            CONF_USERNAME: "user",
            CONF_PASSWORD: "pass",
            CONF_STATION_ID: MOCK_POWER_STATION_ID,
        },
    )
    entry.add_to_hass(hass)

    with _mock_no_battery_api(MOCK_GET_DATA_HOMEKIT_ACTUAL_JSON):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    ent_reg = er.async_get(hass)

    homekit_sn = (
        MOCK_GET_DATA_HOMEKIT_ACTUAL_JSON.get("homKit", {}).get("sn")
        or MOCK_STATION_SERIAL
    )

    load_entity_id = ent_reg.async_get_entity_id(
        Platform.SENSOR, DOMAIN, f"{homekit_sn}-homekit"
    )
    assert load_entity_id is not None
    load_state = hass.states.get(load_entity_id)
    assert load_state is not None
    # `-homekit` follows legacy powerflow behavior: return 0 unless gridStatus == 1
    assert float(load_state.state) == 0.0
    assert load_state.attributes.get("pv") == "0"
    assert load_state.attributes.get("bettery") == "0"
    assert load_state.attributes.get("load") == "2337"
    assert load_state.attributes.get("grid") == "2337"
    assert load_state.attributes.get("statusText") == "Offline"
    assert load_state.attributes.get("PowerFlowDirection") == "Import 2337(W)"

    load_alias_entity_id = ent_reg.async_get_entity_id(
        Platform.SENSOR, DOMAIN, f"{homekit_sn}-load"
    )
    assert load_alias_entity_id is not None
    load_alias_state = hass.states.get(load_alias_entity_id)
    assert load_alias_state is not None
    assert float(load_alias_state.state) == 2337.0

    grid_entity_id = ent_reg.async_get_entity_id(
        Platform.SENSOR, DOMAIN, f"{homekit_sn}-grid"
    )
    assert grid_entity_id is not None
    grid_state = hass.states.get(grid_entity_id)
    assert grid_state is not None
    assert float(grid_state.state) == 2337.0

    pv_entity_id = ent_reg.async_get_entity_id(
        Platform.SENSOR, DOMAIN, f"{homekit_sn}-pv"
    )
    assert pv_entity_id is not None
    pv_state = hass.states.get(pv_entity_id)
    assert pv_state is not None
    assert float(pv_state.state) == 0.0

    battery_entity_id = ent_reg.async_get_entity_id(
        Platform.SENSOR, DOMAIN, f"{homekit_sn}-battery"
    )
    assert battery_entity_id is not None
    battery_state = hass.states.get(battery_entity_id)
    assert battery_state is not None
    assert float(battery_state.state) == 0.0

    genset_entity_id = ent_reg.async_get_entity_id(
        Platform.SENSOR, DOMAIN, f"{homekit_sn}-genset"
    )
    assert genset_entity_id is not None
    genset_state = hass.states.get(genset_entity_id)
    assert genset_state is not None
    assert float(genset_state.state) == 0.0

    soc_entity_id = ent_reg.async_get_entity_id(
        Platform.SENSOR, DOMAIN, f"{homekit_sn}-soc"
    )
    assert soc_entity_id is not None
    soc_state = hass.states.get(soc_entity_id)
    assert soc_state is not None
    assert float(soc_state.state) == 0.0

    load_status_entity_id = ent_reg.async_get_entity_id(
        Platform.SENSOR, DOMAIN, f"{homekit_sn}-load-status"
    )
    assert load_status_entity_id is not None
    load_status_state = hass.states.get(load_status_entity_id)
    assert load_status_state is not None
    assert int(float(load_status_state.state)) == -1

    # Verify the import sensor exists and has correct attributes
    import_entity_id = ent_reg.async_get_entity_id(
        Platform.SENSOR, DOMAIN, f"{homekit_sn}-import-energy"
    )
    assert import_entity_id is not None

    import_state = hass.states.get(import_entity_id)
    assert import_state is not None
    assert float(import_state.state) == 5.12
    assert import_state.attributes.get("unit_of_measurement") == "kWh"

    # Verify the export sensor exists and has correct attributes
    export_entity_id = ent_reg.async_get_entity_id(
        Platform.SENSOR, DOMAIN, f"{homekit_sn}-export-energy"
    )
    assert export_entity_id is not None

    export_state = hass.states.get(export_entity_id)
    assert export_state is not None
    assert float(export_state.state) == 23.22
    assert export_state.attributes.get("unit_of_measurement") == "kWh"

    # Verify the total import sensor
    total_import_entity_id = ent_reg.async_get_entity_id(
        Platform.SENSOR, DOMAIN, f"{homekit_sn}-import-energy-total"
    )
    assert total_import_entity_id is not None

    total_import_state = hass.states.get(total_import_entity_id)
    assert total_import_state is not None
    assert float(total_import_state.state) == 3977.33

    # Verify the total export sensor
    total_export_entity_id = ent_reg.async_get_entity_id(
        Platform.SENSOR, DOMAIN, f"{homekit_sn}-export-energy-total"
    )
    assert total_export_entity_id is not None

    total_export_state = hass.states.get(total_export_entity_id)
    assert total_export_state is not None
    assert float(total_export_state.state) == 12901.2

    # Verify daily load consumption sensor
    daily_load_entity_id = ent_reg.async_get_entity_id(
        Platform.SENSOR, DOMAIN, f"{homekit_sn}-daily-load-consumption"
    )
    assert daily_load_entity_id is not None
    daily_load_state = hass.states.get(daily_load_entity_id)
    assert daily_load_state is not None
    assert float(daily_load_state.state) == 12.2
    assert daily_load_state.attributes.get("unit_of_measurement") == "kWh"

    # Verify daily self use sensor
    daily_self_use_entity_id = ent_reg.async_get_entity_id(
        Platform.SENSOR, DOMAIN, f"{homekit_sn}-daily-self-use"
    )
    assert daily_self_use_entity_id is not None
    daily_self_use_state = hass.states.get(daily_self_use_entity_id)
    assert daily_self_use_state is not None
    assert float(daily_self_use_state.state) == 7.08

    # Verify total load consumption sensor
    total_load_entity_id = ent_reg.async_get_entity_id(
        Platform.SENSOR, DOMAIN, f"{homekit_sn}-total-load-consumption"
    )
    assert total_load_entity_id is not None
    total_load_state = hass.states.get(total_load_entity_id)
    assert total_load_state is not None
    assert float(total_load_state.state) == 7927.13

    # Verify daily self-sufficiency rate (0.5803 → 58.03%)
    daily_sufficiency_entity_id = ent_reg.async_get_entity_id(
        Platform.SENSOR, DOMAIN, f"{homekit_sn}-daily-self-sufficiency-rate"
    )
    assert daily_sufficiency_entity_id is not None
    daily_sufficiency_state = hass.states.get(daily_sufficiency_entity_id)
    assert daily_sufficiency_state is not None
    assert float(daily_sufficiency_state.state) == 58.03
    assert (
        daily_sufficiency_state.attributes.get("unit_of_measurement")
        == UnitOfRatio.PERCENTAGE
    )


@pytest.mark.parametrize(
    "inverter_data",
    [None, []],
    ids=["missing-inverter-list", "empty-inverter-list"],
)
async def test_homekit_only_station_without_inverters(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    inverter_data: list[dict[str, object]] | None,
) -> None:
    """Set up HomeKit sensors from captured SEMS+ flow without inverter data."""
    del enable_custom_integrations
    flow_fixture = Path(__file__).parent.parent / "api_examples" / "station_flow.json"
    with flow_fixture.open(encoding="utf-8") as fixture:
        flow = json.load(fixture)["data"]

    payload: dict[str, Any] = {
        "hasPowerflow": True,
        "hasEnergeStatisticsCharts": False,
        "powerflow": SemsApi._normalize_web_homekit_data(flow),
    }
    if inverter_data is not None:
        payload["inverter"] = inverter_data

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test",
        data={
            CONF_USERNAME: "user",
            CONF_PASSWORD: "pass",
            CONF_STATION_ID: MOCK_POWER_STATION_ID,
        },
    )
    entry.add_to_hass(hass)

    with _mock_no_battery_api(payload):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    pv_entity_id = er.async_get(hass).async_get_entity_id(
        Platform.SENSOR, DOMAIN, f"{MOCK_STATION_SERIAL}-pv"
    )
    assert pv_entity_id is not None
    pv_state = hass.states.get(pv_entity_id)
    assert pv_state is not None
    assert float(pv_state.state) == 2280
    coordinator_data = entry.runtime_data.coordinator.data
    assert coordinator_data is not None
    assert coordinator_data.inverters == {}
    assert entry.state is ConfigEntryState.LOADED


async def test_web_flow_third_party_pv_sensor_from_captured_sample(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    del enable_custom_integrations
    fixture_path = (
        Path(__file__).parent.parent
        / "api_examples"
        / "station_flow_third_party_pv.json"
    )
    with fixture_path.open(encoding="utf-8") as fixture:
        flow = json.load(fixture)["data"]

    payload = {
        "hasPowerflow": True,
        "hasEnergeStatisticsCharts": False,
        "powerflow": SemsApi._normalize_web_homekit_data(flow),
    }
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test",
        data={
            CONF_USERNAME: "user",
            CONF_PASSWORD: "pass",
            CONF_STATION_ID: MOCK_POWER_STATION_ID,
        },
    )
    entry.add_to_hass(hass)

    with _mock_no_battery_api(payload):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    pv_entity_id = er.async_get(hass).async_get_entity_id(
        Platform.SENSOR, DOMAIN, f"{MOCK_STATION_SERIAL}-pv"
    )
    assert pv_entity_id is not None
    pv_state = hass.states.get(pv_entity_id)
    assert pv_state is not None
    assert float(pv_state.state) == 2063


async def test_no_inverter_or_powerflow_data_fails_setup(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """Do not treat a response with no inverter or powerflow data as success."""
    del enable_custom_integrations
    payload = {
        "inverter": [],
        "hasPowerflow": False,
        "hasEnergeStatisticsCharts": False,
    }

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test",
        data={
            CONF_USERNAME: "user",
            CONF_PASSWORD: "pass",
            CONF_STATION_ID: MOCK_POWER_STATION_ID,
        },
    )
    entry.add_to_hass(hass)

    with _mock_no_battery_api(payload):
        assert not await hass.config_entries.async_setup(entry.entry_id)

    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_invalid_inverter_data_fails_setup(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """Reject malformed inverter data even when powerflow is available."""
    del enable_custom_integrations
    payload = {
        "inverter": "invalid",
        "hasPowerflow": True,
        "powerflow": {},
    }

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test",
        data={
            CONF_USERNAME: "user",
            CONF_PASSWORD: "pass",
            CONF_STATION_ID: MOCK_POWER_STATION_ID,
        },
    )
    entry.add_to_hass(hass)

    with _mock_no_battery_api(payload):
        assert not await hass.config_entries.async_setup(entry.entry_id)

    assert entry.state is ConfigEntryState.SETUP_RETRY


def _build_homekit_test_data(
    inverter_status: int = 1,
    inverter_pac: int = 500,
    inverter_temp: float = 32.0,
    inverter_eday: float = 8.9,
    inverter_iday: float = 1.96,
    total_power: float = 500.0,
    pv_value: str = "100(W)",
    pv_status: int = 1,
    load_value: str = "2337(W)",
    load_status: int = 1,
    grid_value: str = "2337(W)",
    grid_status: int = -1,
    battery_value: str = "0(W)",
    battery_status: int = 0,
    genset_value: str = "0(W)",
    soc: int = 50,
) -> dict:
    """Build test data for homekit sensors with configurable values."""
    return {
        "inverter": [
            {
                "invert_full": {
                    "name": "Test Inverter",
                    "sn": "GW0000SN000TEST1",
                    "powerstation_id": MOCK_POWER_STATION_ID,
                    "status": inverter_status,
                    "capacity": 3.0,
                    "pac": inverter_pac,
                    "etotal": 18843.2,
                    "hour_total": 1234,
                    "tempperature": inverter_temp,
                    "eday": inverter_eday,
                    "thismonthetotle": 85.7,
                    "lastmonthetotle": 76.8,
                    "iday": inverter_iday,
                    "itotal": 4145.5,
                }
            }
        ],
        "kpi": {
            "currency": "EUR",
            "total_power": total_power,
        },
        "hasPowerflow": True,
        "hasEnergeStatisticsCharts": False,
        "homKit": {
            "sn": None,  # Falls back to the station-scoped serial
            "homeKitLimit": False,
        },
        "powerflow": {
            "pv": pv_value,
            "pvStatus": pv_status,
            "load": load_value,
            "loadStatus": load_status,
            "grid": grid_value,
            "gridStatus": grid_status,
            "bettery": battery_value,
            "betteryStatus": battery_status,
            "genset": genset_value,
            "soc": soc,
        },
    }


async def test_homekit_sensors_handle_empty_strings_at_night(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """Test that HomeKit sensors handle empty string values without crashing.

    This simulates the scenario where sensors are first created with valid values,
    then receive empty strings when the inverter goes offline at night.
    """
    del enable_custom_integrations

    # Set up with valid homekit data (daytime)
    initial_data = _build_homekit_test_data()

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test",
        data={
            CONF_USERNAME: "user",
            CONF_PASSWORD: "pass",
            CONF_STATION_ID: MOCK_POWER_STATION_ID,
        },
    )
    entry.add_to_hass(hass)

    with _mock_no_battery_api(initial_data):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    ent_reg = er.async_get(hass)
    homekit_sn = MOCK_STATION_SERIAL  # Default when sn is None

    # Verify entities are created and have values
    load_entity_id = ent_reg.async_get_entity_id(
        Platform.SENSOR, DOMAIN, f"{homekit_sn}-homekit"
    )
    assert load_entity_id is not None
    load_state = hass.states.get(load_entity_id)
    assert load_state is not None
    assert float(load_state.state) == 0.0

    load_alias_entity_id = ent_reg.async_get_entity_id(
        Platform.SENSOR, DOMAIN, f"{homekit_sn}-load"
    )
    assert load_alias_entity_id is not None
    load_alias_state = hass.states.get(load_alias_entity_id)
    assert load_alias_state is not None
    assert float(load_alias_state.state) == 2337.0

    battery_entity_id = ent_reg.async_get_entity_id(
        Platform.SENSOR, DOMAIN, f"{homekit_sn}-battery"
    )
    assert battery_entity_id is not None
    battery_state = hass.states.get(battery_entity_id)
    assert battery_state is not None
    assert float(battery_state.state) == 0.0

    # Simulate nighttime with empty strings - this was causing the crash
    nighttime_data = _build_homekit_test_data(
        inverter_status=-1,  # Offline
        inverter_pac=0,
        inverter_temp=0.0,
        inverter_eday=0.0,
        inverter_iday=0.0,
        total_power=0.0,
        pv_value="",  # Empty string when offline
        pv_status=0,
        load_value="",  # Empty string when offline
        grid_value="-817(W)",
        battery_value="",  # Empty string when offline
        genset_value="",
        soc=0,
    )

    # Update coordinator data with nighttime empty strings
    coordinator = entry.runtime_data.coordinator
    with _mock_no_battery_api(nighttime_data):
        await coordinator.async_refresh()
        await hass.async_block_till_done()

    # The sensors should now be unknown (not crash) when values are empty strings
    load_state = hass.states.get(load_entity_id)
    assert load_state is not None
    assert load_state.state == "unknown"

    battery_state = hass.states.get(battery_entity_id)
    assert battery_state is not None
    assert battery_state.state == "unknown"

    # Load status sensor still has valid status values (not empty strings)
    # so it should have a numeric value
    load_status_entity_id = ent_reg.async_get_entity_id(
        Platform.SENSOR, DOMAIN, f"{homekit_sn}-load-status"
    )
    assert load_status_entity_id is not None
    load_status_state = hass.states.get(load_status_entity_id)
    assert load_status_state is not None
    # loadStatus=1 * gridStatus=-1 = -1
    assert load_status_state.state == "-1"


@pytest.mark.parametrize(
    ("telemetry_capture", "counter_capture"),
    [
        ("telemetry.json", "telecounting.json"),
        (
            "semsplus_hybrid/inverter_telemetry.json",
            "semsplus_hybrid/inverter_telecounting.json",
        ),
    ],
)
def test_web_inverter_skips_sensors_without_sems_plus_source(
    telemetry_capture: str, counter_capture: str
) -> None:
    """Do not create legacy sensors that SEMS+ responses never fill."""
    api_examples = Path(__file__).parent.parent / "api_examples"

    def capture(name: str) -> object:
        return json.loads((api_examples / name).read_text(encoding="utf-8"))["data"]

    api = SemsApi(None, "user", "pass")  # type: ignore[arg-type]
    with patch.object(
        api,
        "_make_api_call",
        side_effect=lambda url_part, *args, **kwargs: capture(
            counter_capture if "telecounting" in url_part else telemetry_capture
        ),
    ):
        inverter = {
            "sn": "INV1",
            "name": "Inverter",
            **api.getWebInverterTelemetry("station", "INV1"),
            **api.getWebInverterTelecounting("station", "INV1"),
        }

    unique_ids = {
        sensor.unique_id
        for sensor in sensor_options_for_data(SemsData(inverters={"INV1": inverter}))
    }

    for field in (
        "iday",
        "itotal",
        "vbattery1",
        "ibattery1",
        "iac2",
        "iac3",
        "fac2",
        "fac3",
    ):
        assert f"INV1-{field}" not in unique_ids
    # Fields with a SEMS+ mapping keep their entities even while a value is
    # missing, so IDs stay stable across night-time telemetry gaps.
    for field in ("iac1", "fac1", "vac1", "vac2", "vac3", "lastmonthetotle"):
        assert f"INV1-{field}" in unique_ids


def test_legacy_inverter_fields_keep_their_sensors() -> None:
    """Payloads that carry the legacy fields keep their sensors and IDs."""
    data = SemsData(
        inverters={
            "INV1": {
                "sn": "INV1",
                "iday": 1.5,
                "itotal": 842.5,
                "vbattery1": 0.0,
                "ibattery1": 0.0,
                "iac2": 0.0,
                "fac3": 50.01,
            }
        }
    )

    unique_ids = {sensor.unique_id for sensor in sensor_options_for_data(data)}

    assert {
        "INV1-iday",
        "INV1-itotal",
        "INV1-vbattery1",
        "INV1-ibattery1",
        "INV1-iac2",
        "INV1-fac3",
    } <= unique_ids
