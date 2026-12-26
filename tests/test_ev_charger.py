"""Tests for GoodWe EV charger (HCA wallbox) support via SEMS+ Web."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock, patch

import pytest
import requests
from homeassistant.components.sensor import SensorStateClass
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME, Platform, UnitOfRatio
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.sems.const import CONF_STATION_ID, DOMAIN
from custom_components.sems.ev_charger import (
    EvChargeModeSelect,
    EvChargerChargingSwitch,
    EvChargerConfigNumber,
    EvChargerConfigSwitch,
    EvChargerFactorSensor,
    EvChargerPlugSensor,
    EvChargerPowerSensor,
    EvChargerSessionSensor,
    EvChargerStatusSensor,
    _source_unavailable_retains_entity,
    ev_charger_sensors,
)
from custom_components.sems.models import EvChargerRecord
from custom_components.sems.sems_api import (
    OutOfRetries,
    SemsApi,
    SemsConnectionError,
    SemsPermissionError,
)

# The response constants below are hand-built, not sanitized captures. Their
# shapes and field names follow the SEMS+ Web UI charger page requests, and the
# integration reading them was checked against a live HCA charger on the
# SEMS+ portal (values and every control). A full charging session was not
# captured yet; replace these with sanitized captures once one is available.
STATION_ID = "12345678-1234-5678-9abc-123456789abc"
CHARGER_SN = "EVC0000SN0TEST1"
API_EXAMPLES_DIR = Path(__file__).parent.parent / "api_examples"

ALL_STATUS = {
    "deviceDetailList": [
        {
            "deviceType": "EV_CHARGER",
            "statusDetailList": [
                {
                    "status": 1,
                    "snList": [CHARGER_SN],
                    "detailMap": {
                        CHARGER_SN: {
                            "sn": CHARGER_SN,
                            "name": "Wallbox",
                            "subtype": "GW11K-HCA-20",
                        }
                    },
                }
            ],
        }
    ]
}
TELEMETRY = [
    {
        "code": "runtime",
        "factors": [
            {
                "code": "Charging_Power",
                "data": "7.2",
                "unit": "kW",
                "alias": "charging_power",
            },
            {"code": "PHASE-A:voltage", "data": "231.5", "unit": "V"},
            {"code": "firmware", "data": "V1.2", "unit": ""},
        ],
    }
]
TELECOUNTING = [
    {
        "code": "telecounting_lifetime",
        "factors": [
            {
                "code": "sessionEnergy",
                "data": "12.5",
                "unit": "kWh",
                "alias": "session_energy",
            }
        ],
    }
]
MODE_INFO = {
    "productModel": "GW11K-HCA-20",
    "ratedPower": 11,
    "controlItemRanges": {"Buy_Pwr_Limit": {"min": 0, "max": 40}},
}
DETAIL = {
    "chargeMode": 1,
    "chargeMaxPower": 11,
    "ratedMaxiChargePower": 11,
    "buyPwrLimit": 0,
    "ensureMinimumChargingPower": 0,
    "gridControlLimitSwitch": 0,
    "dynamicLoad": 0,
    "phaseSwitch": 1,
    "chargedNow": 0,
}
LAST_CHARGE = {"chargeLog": {"workStu": 6, "status": 1}}


def _fake_api_call(url_part, *args, **kwargs):
    if "all-status" in url_part:
        return ALL_STATUS
    if f"{CHARGER_SN}/telemetry" in url_part:
        assert "deviceType=EV_CHARGER" in url_part
        return TELEMETRY
    if f"{CHARGER_SN}/telecounting" in url_part:
        return TELECOUNTING
    if "control-item-content-list" in url_part:
        return MODE_INFO
    if url_part == "/sems-remote/api/ev-charger/detail":
        assert json.loads(kwargs["data"]) == {
            "sn": CHARGER_SN,
            "productModel": "GW11K-HCA-20",
        }
        return DETAIL
    if "chargePile/getLastCharge" in url_part:
        assert f"chargeSn={CHARGER_SN}" in url_part
        return LAST_CHARGE
    return None


def _web_api() -> SemsApi:
    return SemsApi(Mock(), "user", "pass")


def _load_issue_182_data(name: str) -> dict[str, Any]:
    with (API_EXAMPLES_DIR / name).open(encoding="utf-8") as file:
        response = json.load(file)
    assert response["code"] == "00000"
    return response["data"]


@patch.object(SemsApi, "_get_web_energy_statistics", return_value=None)
@patch.object(SemsApi, "getWebStationFlow", return_value={"pEvChar": 7.2})
def test_get_web_data_collects_ev_charger(mock_flow, mock_statistics):
    """Test an EV_CHARGER device is read separately from inverters."""
    with patch.object(SemsApi, "_make_api_call", side_effect=_fake_api_call):
        result = _web_api().getWebData(STATION_ID)

    assert result["inverter"] == []
    charger = result["ev_chargers"][CHARGER_SN]
    assert charger["name"] == "Wallbox"
    assert charger["mode_info"] == MODE_INFO
    assert charger["detail"] == DETAIL
    assert charger["charging_power"] == 7200
    assert charger["charge_log"] == {"workStu": 6, "status": 1}
    assert charger["factors"] == {
        "Charging_Power": {
            "value": 7.2,
            "unit": "kW",
            "alias": "charging_power",
            "source": "telemetry",
        },
        "PHASE-A:voltage": {
            "value": 231.5,
            "unit": "V",
            "alias": "PHASE-A:voltage",
            "source": "telemetry",
        },
        "sessionEnergy": {
            "value": 12.5,
            "unit": "kWh",
            "alias": "session_energy",
            "source": "telecounting",
        },
    }
    assert charger["unavailable_sources"] == set()


@patch.object(SemsApi, "_get_web_energy_statistics", return_value=None)
def test_ev_charger_http_503_does_not_abort_station_refresh(mock_statistics):
    """A charger server failure stays within the optional charger reads."""
    devices = [
        {
            "sn": "INV0000SN0TEST1",
            "name": "Inverter",
            "deviceType": "INVERTER",
        },
        {
            "sn": CHARGER_SN,
            "name": "Wallbox",
            "deviceType": "EV_CHARGER",
        },
    ]
    response = requests.Response()
    response.status_code = 503
    response.url = "https://sems.example/ev-charger"
    with (
        patch.object(
            SemsApi,
            "_fetch_web_station_devices",
            return_value=(devices, False),
        ),
        patch.object(
            SemsApi,
            "_fetch_optional_station_flow",
            return_value=({}, False),
        ),
        patch.object(SemsApi, "getWebInverterTelemetry", return_value={}),
        patch.object(SemsApi, "getWebInverterTelecounting", return_value={}),
        patch.object(
            SemsApi,
            "_get_authenticated_request_context",
            return_value=("https://sems.example/ev-charger", {}, 1),
        ),
        patch.object(
            SemsApi,
            "_make_http_request",
            side_effect=requests.HTTPError(
                "service unavailable", response=response
            ),
        ),
    ):
        result = _web_api().getWebData(STATION_ID)

    assert result["inverter"][0]["invert_full"]["sn"] == "INV0000SN0TEST1"
    assert result["ev_chargers"][CHARGER_SN]["sn"] == CHARGER_SN


async def test_issue_182_response_excerpts_reach_ev_charger_entities(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """Test issue-reported detail and last-charge values through entity setup."""
    del enable_custom_integrations
    detail = _load_issue_182_data("ev_charger_detail_issue_182.json")
    last_charge = _load_issue_182_data("ev_charger_last_charge_issue_182.json")
    sample_serial = "<charger_serial>"
    api = _web_api()

    def captured_api_call(url_part: str, *args: Any, **kwargs: Any) -> Any:
        if "telemetry" in url_part or "telecounting" in url_part:
            raise OutOfRetries("No EV charger response excerpt in issue #182")
        if "control-item-content-list" in url_part:
            # The issue excerpt does not include this response; the model is
            # only needed to reach the captured detail endpoint.
            return {"productModel": "GW11K-HCA"}
        if "chargePile/getLastCharge" in url_part:
            return last_charge
        if url_part == "/sems-remote/api/ev-charger/detail":
            return detail
        raise AssertionError(f"Unexpected EV charger endpoint: {url_part}")

    with patch.object(api, "_make_api_call", side_effect=captured_api_call):
        charger = api.getWebEvCharger(
            "station", {"sn": sample_serial, "name": "GW11K-HCA"}
        )

    data = {
        "inverter": [
            {"invert_full": {"sn": "INV1", "name": "Inverter", "status": 1, "pac": 100}}
        ],
        "ev_chargers": {sample_serial: charger},
    }
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Captured EV charger",
        data={CONF_USERNAME: "u", CONF_PASSWORD: "p", CONF_STATION_ID: "station"},
    )
    entry.add_to_hass(hass)
    with (
        patch("custom_components.sems.sems_api.SemsApi.getData", return_value=data),
        patch(
            "custom_components.sems.sems_api.SemsApi.getEnergyStorageIntegratedCabinets",
            return_value=[],
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    ent_reg = er.async_get(hass)

    def state(platform: Platform, key: str) -> Any:
        entity_id = ent_reg.async_get_entity_id(
            platform, DOMAIN, f"{sample_serial}-ev-{key}"
        )
        assert entity_id is not None, key
        return hass.states.get(entity_id)

    assert state(Platform.SENSOR, "status").state == "charging"
    assert state(Platform.SENSOR, "plug").state == "connected"
    assert float(state(Platform.SENSOR, "session-currentChargeQuantity").state) == 5.67
    assert float(state(Platform.SENSOR, "session-chargeTimeLength").state) == 45
    assert float(state(Platform.SENSOR, "session-mileage").state) == 28.35
    assert state(Platform.SELECT, "charge-mode").state == "fast"
    assert state(Platform.SWITCH, "config-dynamicLoad").state == "off"


def test_ev_charger_commands_use_web_ui_payloads():
    """Test start/stop/mode commands match the SEMS+ Web UI requests."""
    api = _web_api()
    with patch.object(SemsApi, "_make_api_call", return_value={}) as mock_call:
        assert api.startEvCharging("plant", CHARGER_SN, "GW11K-HCA-20", 1)
        assert api.stopEvCharging("plant", CHARGER_SN, "GW11K-HCA-20", 1)
        assert api.setEvChargeMode("plant", CHARGER_SN, "GW11K-HCA-20", 2, DETAIL)
        assert api.setEvChargeMode("plant", CHARGER_SN, "GW11K-HCA-20", 0, DETAIL)
        assert api.setEvChargerConfig(
            "plant", CHARGER_SN, "GW11K-HCA-20", "buyPwrLimit", 5.5
        )

    calls = [
        (c.args[0], json.loads(c.kwargs["data"])) for c in mock_call.call_args_list
    ]
    base = {"sn": CHARGER_SN, "plantId": "plant", "productModel": "GW11K-HCA-20"}
    assert calls == [
        ("/sems-remote/api/ev-charger/startCharge", {**base, "mode": 1}),
        ("/sems-remote/api/ev-charger/stopCharge", {**base, "mode": 1}),
        ("/sems-remote/api/ev-charger/set-mode", {**base, "mode": 2}),
        (
            "/sems-remote/api/ev-charger/set-mode",
            {**base, "mode": 0, "chargeMaxPower": 11, "chargePowerSetted": 0},
        ),
        ("/sems-remote/api/ev-charger/set-config", {**base, "buyPwrLimit": 5.5}),
    ]
    assert all(c.kwargs["method"] == "POST" for c in mock_call.call_args_list)


def test_ev_charger_command_failure_returns_false():
    """Test a rejected command is reported to the caller."""
    with patch.object(SemsApi, "_make_api_call", return_value=None):
        assert not _web_api().startEvCharging("plant", CHARGER_SN, "m", 0)


async def test_ev_charger_entities(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """Test charger sensors, charging switch, and charge mode select."""
    del enable_custom_integrations
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test",
        data={CONF_USERNAME: "u", CONF_PASSWORD: "p", CONF_STATION_ID: STATION_ID},
    )
    entry.add_to_hass(hass)
    data = {
        "inverter": [
            {"invert_full": {"sn": "INV1", "name": "Inverter", "status": 1, "pac": 100}}
        ],
        "ev_chargers": {
            CHARGER_SN: {
                "sn": CHARGER_SN,
                "name": "Wallbox",
                "factors": {
                    "Charging_Power": {
                        "value": 7.2,
                        "unit": "kW",
                        "alias": "charging_power",
                    },
                    "sessionEnergy": {
                        "value": 12.5,
                        "unit": "kWh",
                        "alias": "session_energy",
                    },
                },
                "mode_info": MODE_INFO,
                "detail": DETAIL,
                "charging_power": 7200.0,
                "charge_log": {
                    "workStu": 6,
                    "status": 1,
                    "currentChargeQuantity": 3.5,
                    "greenElec": 2.0,
                    "chargeTimeLength": 95,
                    "chargeEndCauseDetail": "user_stop",
                },
            }
        },
    }
    with (
        patch("custom_components.sems.sems_api.SemsApi.getData", return_value=data),
        patch(
            "custom_components.sems.sems_api.SemsApi.getEnergyStorageIntegratedCabinets",
            return_value=[],
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        ent_reg = er.async_get(hass)

        def state(platform, key):
            entity_id = ent_reg.async_get_entity_id(
                platform, DOMAIN, f"{CHARGER_SN}-ev-{key}"
            )
            assert entity_id is not None, key
            return hass.states.get(entity_id)

        assert state(Platform.SENSOR, "status").state == "charging"
        assert (
            state(Platform.SENSOR, "status").attributes["last_session_end_reason"]
            == "user_stop"
        )
        assert state(Platform.SENSOR, "plug").state == "connected"
        charging_power = state(Platform.SENSOR, "charging-power")
        assert float(charging_power.state) == 7200
        assert charging_power.attributes["unit_of_measurement"] == "W"
        assert (
            float(state(Platform.SENSOR, "session-currentChargeQuantity").state) == 3.5
        )
        assert float(state(Platform.SENSOR, "session-greenElec").state) == 2.0
        duration = state(Platform.SENSOR, "session-chargeTimeLength")
        assert duration.attributes["unit_of_measurement"] == "min"
        assert (
            ent_reg.async_get_entity_id(
                Platform.SENSOR, DOMAIN, f"{CHARGER_SN}-ev-session-purElec"
            )
            is None
        )
        power = state(Platform.SENSOR, "Charging_Power")
        assert float(power.state) == 7.2
        assert power.attributes["unit_of_measurement"] == "kW"
        assert power.attributes["friendly_name"] == "EV Charger Wallbox Charging Power"
        energy = state(Platform.SENSOR, "sessionEnergy")
        assert energy.attributes["device_class"] == "energy"
        assert state(Platform.SWITCH, "charging").state == "on"
        assert state(Platform.SWITCH, "charging").attributes["friendly_name"] == (
            "EV Charger Wallbox Start Charging"
        )
        mode = state(Platform.SELECT, "charge-mode")
        assert mode.state == "pv"
        assert mode.attributes["options"] == ["fast", "pv", "pv_battery"]

        with patch.object(SemsApi, "stopEvCharging", return_value=True) as stop:
            await hass.services.async_call(
                "switch",
                "turn_off",
                {"entity_id": state(Platform.SWITCH, "charging").entity_id},
                blocking=True,
            )
        stop.assert_called_once_with(STATION_ID, CHARGER_SN, "GW11K-HCA-20", 1)

        with patch.object(SemsApi, "setEvChargeMode", return_value=True) as set_mode:
            await hass.services.async_call(
                "select",
                "select_option",
                {"entity_id": mode.entity_id, "option": "fast"},
                blocking=True,
            )
        set_mode.assert_called_once_with(
            STATION_ID, CHARGER_SN, "GW11K-HCA-20", 0, DETAIL
        )

        # "More Control" settings reported by ev-charger/detail.
        assert state(Platform.SWITCH, "config-phaseSwitch").state == "on"
        assert state(Platform.SWITCH, "config-dynamicLoad").state == "off"
        plug_and_charge = state(Platform.SWITCH, "config-chargedNow")
        assert plug_and_charge.state == "off"
        assert plug_and_charge.attributes["friendly_name"] == (
            "EV Charger Wallbox Plug and Charge"
        )
        assert ent_reg.async_get(plug_and_charge.entity_id).entity_category is None
        assert (
            ent_reg.async_get_entity_id(
                Platform.SWITCH, DOMAIN, f"{CHARGER_SN}-ev-config-lockChargingPlug"
            )
            is None
        )
        output = state(Platform.NUMBER, "config-ratedMaxiChargePower")
        assert float(output.state) == 11
        assert output.attributes["min"] == 4.2
        assert output.attributes["max"] == 11
        import_limit = state(Platform.NUMBER, "config-buyPwrLimit")
        assert import_limit.attributes["max"] == 40

        with patch.object(SemsApi, "setEvChargerConfig", return_value=True) as cfg:
            await hass.services.async_call(
                "switch",
                "turn_on",
                {"entity_id": state(Platform.SWITCH, "config-dynamicLoad").entity_id},
                blocking=True,
            )
            await hass.services.async_call(
                "switch",
                "turn_on",
                {"entity_id": plug_and_charge.entity_id},
                blocking=True,
            )
            await hass.services.async_call(
                "number",
                "set_value",
                {"entity_id": import_limit.entity_id, "value": 5.5},
                blocking=True,
            )
        assert cfg.call_args_list[0].args == (
            STATION_ID,
            CHARGER_SN,
            "GW11K-HCA-20",
            "dynamicLoad",
            1,
        )
        assert cfg.call_args_list[1].args == (
            STATION_ID,
            CHARGER_SN,
            "GW11K-HCA-20",
            "chargedNow",
            1,
        )
        assert cfg.call_args_list[2].args == (
            STATION_ID,
            CHARGER_SN,
            "GW11K-HCA-20",
            "buyPwrLimit",
            5.5,
        )


@patch.object(SemsApi, "_get_web_energy_statistics", return_value=None)
@patch.object(SemsApi, "getWebStationFlow", return_value={"pEvChar": "n/a"})
def test_get_web_data_ignores_invalid_ev_charging_power(mock_flow, mock_statistics):
    """Test an invalid station-flow EV power does not break charger data."""
    with patch.object(SemsApi, "_make_api_call", side_effect=_fake_api_call):
        result = _web_api().getWebData(STATION_ID)

    assert "charging_power" not in result["ev_chargers"][CHARGER_SN]


def test_get_web_ev_charger_survives_failing_endpoints():
    """Test each unavailable charger endpoint is skipped independently."""

    def fake_api_call(url_part, *args, **kwargs):
        if "telemetry" in url_part or "ev-charger/detail" in url_part:
            raise OutOfRetries("unavailable")
        if "telecounting" in url_part:
            return {"not": "a list"}
        if "control-item-content-list" in url_part:
            return MODE_INFO
        if "getLastCharge" in url_part:
            return {"chargeLog": None}
        return None

    with patch.object(SemsApi, "_make_api_call", side_effect=fake_api_call):
        charger = _web_api().getWebEvCharger(STATION_ID, {"sn": CHARGER_SN})

    assert charger["factors"] == {}
    assert charger["mode_info"] == MODE_INFO
    assert charger["charge_log"] == {}
    assert charger["detail"] == {}
    assert charger["unavailable_sources"] == {"telemetry", "detail"}


def test_get_web_ev_charger_without_model_skips_detail():
    """Test the detail request needs the charger model."""

    def fake_api_call(url_part, *args, **kwargs):
        if "control-item-content-list" in url_part:
            raise OutOfRetries("unavailable")
        if "getLastCharge" in url_part:
            return []
        assert "ev-charger/detail" not in url_part
        return []

    with patch.object(SemsApi, "_make_api_call", side_effect=fake_api_call):
        charger = _web_api().getWebEvCharger(STATION_ID, {"sn": CHARGER_SN})

    assert charger["mode_info"] == {}
    assert charger["charge_log"] == {}
    assert charger["detail"] == {}
    # Without the model the settings are unavailable too.
    assert charger["unavailable_sources"] == {"mode_info", "detail"}


def test_web_factors_with_units_skips_invalid_entries():
    """Test malformed groups and factors are ignored."""
    assert SemsApi._web_factors_with_units(
        [
            "not a group",
            {
                "factors": [
                    "not a factor",
                    {"code": "missing_data"},
                    {"code": "text", "data": "V1.2"},
                    {"code": 5, "data": "1"},
                    {"code": "power", "data": "1.5", "unit": "", "alias": ""},
                ]
            },
        ]
    ) == {"power": {"value": 1.5, "unit": None, "alias": "power"}}


def _coordinator(charger: dict) -> SimpleNamespace:
    def control(method: Any, *args: Any) -> Any:
        result = method(*args)
        if result is False:
            raise HomeAssistantError("SEMS rejected the control command")
        return result

    return SimpleNamespace(
        data=SimpleNamespace(ev_chargers={CHARGER_SN: charger}),
        last_update_success=True,
        station_id=STATION_ID,
        sems_api=Mock(),
        async_control=AsyncMock(side_effect=control),
        async_request_refresh=AsyncMock(),
    )


def test_source_unavailable_retains_entity_legacy_dicts():
    """Test reconciliation compatibility branches for dict-shaped chargers."""
    coordinator = _coordinator({"unavailable_sources": {"last_charge"}})
    status = EvChargerStatusSensor(coordinator, CHARGER_SN)
    assert _source_unavailable_retains_entity(coordinator, status)

    invalid_coordinator = _coordinator({"unavailable_sources": ["last_charge"]})
    invalid_status = EvChargerStatusSensor(invalid_coordinator, CHARGER_SN)
    assert not _source_unavailable_retains_entity(invalid_coordinator, invalid_status)
    assert not _source_unavailable_retains_entity(invalid_coordinator, object())

    other_source_coordinator = _coordinator({"unavailable_sources": {"telemetry"}})
    other_source_status = EvChargerStatusSensor(other_source_coordinator, CHARGER_SN)
    assert not _source_unavailable_retains_entity(
        other_source_coordinator, other_source_status
    )


def test_ev_charger_entities_handle_missing_and_invalid_values():
    """Test entities report unknown instead of failing on bad SEMS+ data."""
    coordinator = _coordinator(
        {
            "factors": {},
            "mode_info": {"chargeMode": "?", "ratedPower": "?"},
            "detail": {"chargeMode": None},
            "charge_log": {"workStu": "?", "status": "?", "mileage": "?"},
        }
    )

    assert EvChargerStatusSensor(coordinator, CHARGER_SN).native_value is None
    assert EvChargerPlugSensor(coordinator, CHARGER_SN).native_value is None
    assert (
        EvChargerSessionSensor(coordinator, CHARGER_SN, "mileage").native_value is None
    )
    assert EvChargerChargingSwitch(coordinator, CHARGER_SN).is_on is None
    assert EvChargeModeSelect(coordinator, CHARGER_SN).current_option is None
    factor = EvChargerFactorSensor(coordinator, CHARGER_SN, "firmware", {"unit": "rpm"})
    assert factor.native_value is None
    assert factor.native_unit_of_measurement == "rpm"
    assert factor.device_class is None
    assert factor.state_class is None
    assert EvChargerConfigSwitch(coordinator, CHARGER_SN, "dynamicLoad").is_on is None
    number = EvChargerConfigNumber(coordinator, CHARGER_SN, "ratedMaxiChargePower")
    assert number.native_value is None
    # Unknown rated power falls back to a 22 kW charger.
    assert (number.native_min_value, number.native_max_value) == (4.2, 22.0)


@pytest.mark.parametrize(
    ("value", "expected"),
    [("0", False), ("false", False), ("1", True), ("true", True), ("?", None)],
)
def test_ev_charger_config_switch_normalizes_api_booleans(
    value: str, expected: bool | None
) -> None:
    """Config switches do not rely on truthiness for API strings."""
    coordinator = _coordinator({"detail": {"phaseSwitch": value}})

    assert EvChargerConfigSwitch(
        coordinator, CHARGER_SN, "phaseSwitch"
    ).is_on is expected


def test_ev_charger_percentage_factor_uses_unit_of_ratio():
    """Dynamic percentage factors use the ratio unit enum."""
    coordinator = _coordinator({"factors": {"battery": {"value": 42, "unit": "%"}}})

    factor = EvChargerFactorSensor(
        coordinator,
        CHARGER_SN,
        "battery",
        {"value": 42, "unit": "%"},
    )

    assert factor.native_value == 42
    assert factor.native_unit_of_measurement == UnitOfRatio.PERCENTAGE
    assert factor.device_class is None
    assert factor.state_class == SensorStateClass.MEASUREMENT


def test_ev_charger_status_without_work_status():
    """Test missing charger work status remains unknown."""
    coordinator = _coordinator({"charge_log": {}})

    assert EvChargerStatusSensor(coordinator, CHARGER_SN).native_value is None
    assert EvChargerChargingSwitch(coordinator, CHARGER_SN).is_on is None


def test_ev_charger_config_number_ranges():
    """Test number ranges follow the charger's rated power and SEMS ranges."""
    coordinator = _coordinator(
        {
            "mode_info": {
                "ratedPower": 7,
                "controlItemRanges": {"Buy_Pwr_Limit": {"min": "x"}},
            }
        }
    )

    output = EvChargerConfigNumber(coordinator, CHARGER_SN, "ratedMaxiChargePower")
    assert (output.native_min_value, output.native_max_value) == (1.4, 7.0)
    import_limit = EvChargerConfigNumber(coordinator, CHARGER_SN, "buyPwrLimit")
    assert (import_limit.native_min_value, import_limit.native_max_value) == (
        0.0,
        22.0,
    )
    current = EvChargerConfigNumber(coordinator, CHARGER_SN, "currentLimit")
    assert (current.native_min_value, current.native_max_value) == (0.0, 63.0)


async def test_ev_charger_commands_report_errors(hass: HomeAssistant) -> None:
    """Test unknown modes, unknown models, and rejected commands raise errors."""
    coordinator = _coordinator({"mode_info": MODE_INFO, "detail": {}})
    switch = EvChargerChargingSwitch(coordinator, CHARGER_SN)
    switch.hass = hass
    switch.entity_id = "switch.wallbox_start_charging"

    with pytest.raises(HomeAssistantError, match="charge mode is unknown"):
        await switch.async_turn_on()
    with pytest.raises(HomeAssistantError, match="charge mode is unknown"):
        await switch.async_turn_off()
    coordinator.sems_api.startEvCharging.assert_not_called()
    coordinator.sems_api.stopEvCharging.assert_not_called()
    coordinator.async_control.assert_not_awaited()

    coordinator = _coordinator({"mode_info": {}, "detail": {}})
    switch = EvChargerChargingSwitch(coordinator, CHARGER_SN)
    switch.hass = hass
    switch.entity_id = "switch.wallbox_start_charging"

    with pytest.raises(HomeAssistantError, match="model is unknown"):
        await switch.async_turn_on()

    charger = coordinator.data.ev_chargers[CHARGER_SN]
    if not isinstance(charger, EvChargerRecord):
        charger = EvChargerRecord.from_payload(CHARGER_SN, charger)
        coordinator.data.ev_chargers[CHARGER_SN] = charger
    charger.mode_info.clear()
    charger.mode_info.update(MODE_INFO)
    charger.detail["chargeMode"] = 0
    coordinator.sems_api.startEvCharging.return_value = False
    with pytest.raises(HomeAssistantError, match="SEMS rejected"):
        await switch.async_turn_on()
    coordinator.sems_api.startEvCharging.assert_called_once_with(
        STATION_ID, CHARGER_SN, "GW11K-HCA-20", 0
    )
    coordinator.async_control.assert_awaited_once_with(
        coordinator.sems_api.startEvCharging,
        STATION_ID,
        CHARGER_SN,
        "GW11K-HCA-20",
        0,
    )
    coordinator.async_request_refresh.assert_not_called()


async def test_ev_charger_config_commands(hass: HomeAssistant) -> None:
    """Test config switches turn off and whole-ampere numbers send integers."""
    coordinator = _coordinator({"mode_info": MODE_INFO, "detail": {"currentLimit": 16}})
    coordinator.sems_api.setEvChargerConfig.return_value = True
    config_switch = EvChargerConfigSwitch(coordinator, CHARGER_SN, "phaseSwitch")
    number = EvChargerConfigNumber(coordinator, CHARGER_SN, "currentLimit")
    for entity in (config_switch, number):
        entity.hass = hass
        entity.entity_id = "test.entity"

    await config_switch.async_turn_off()
    await number.async_set_native_value(20.0)

    assert [
        call.args[3:] for call in coordinator.sems_api.setEvChargerConfig.call_args_list
    ] == [
        ("phaseSwitch", 0),
        ("currentLimit", 20),
    ]
    assert coordinator.async_request_refresh.await_count == 2


def test_ev_charger_sensors_without_optional_values():
    """Test only always-present sensors are created for a bare charger."""
    coordinator = _coordinator({"charge_log": {}})

    sensors = ev_charger_sensors(coordinator)

    assert [type(sensor) for sensor in sensors] == [
        EvChargerStatusSensor,
        EvChargerPlugSensor,
    ]
    assert sensors[1].native_value is None
    factor = EvChargerFactorSensor(coordinator, CHARGER_SN, "count", {"unit": ""})
    assert factor.native_unit_of_measurement is None


def test_get_web_ev_charger_ignores_invalid_detail():
    """Test a non-object detail response leaves the settings empty."""

    def fake_api_call(url_part, *args, **kwargs):
        if "control-item-content-list" in url_part:
            return MODE_INFO
        if "ev-charger/detail" in url_part:
            return []
        return None

    with patch.object(SemsApi, "_make_api_call", side_effect=fake_api_call):
        charger = _web_api().getWebEvCharger(STATION_ID, {"sn": CHARGER_SN})

    assert charger["detail"] == {}


@pytest.mark.parametrize(
    "denied",
    [
        "telemetry",
        "telecounting",
        "control-item-content-list",
        "getLastCharge",
        "detail",
    ],
)
def test_get_web_ev_charger_survives_permission_denied(denied):
    """Test a denied optional charger request does not fail the refresh."""

    def fake_api_call(url_part, *args, **kwargs):
        if denied in url_part:
            raise SemsPermissionError("EV charger call", "denied")
        return _fake_api_call(url_part, *args, **kwargs)

    with patch.object(SemsApi, "_make_api_call", side_effect=fake_api_call):
        charger = _web_api().getWebEvCharger(STATION_ID, {"sn": CHARGER_SN})

    assert charger["sn"] == CHARGER_SN


def test_ev_charger_session_energy_has_no_state_class():
    """Test last-session energies don't build long-term counter statistics."""
    coordinator = _coordinator({"charge_log": {"currentChargeQuantity": 3.5}})

    for field in ("currentChargeQuantity", "greenElec", "purElec"):
        sensor = EvChargerSessionSensor(coordinator, CHARGER_SN, field)
        assert sensor.device_class == "energy"
        assert sensor.state_class is None


@pytest.mark.parametrize(
    "error",
    [
        OutOfRetries("down"),
        SemsConnectionError("offline"),
        SemsPermissionError("getWebStationFlow", "denied"),
    ],
)
@patch.object(SemsApi, "_get_web_energy_statistics", return_value=None)
def test_get_web_data_marks_flow_unavailable(mock_statistics, error):
    """Test a failed station flow marks the charging power source unavailable."""
    with (
        patch.object(SemsApi, "_make_api_call", side_effect=_fake_api_call),
        patch.object(SemsApi, "getWebStationFlow", side_effect=error),
    ):
        result = _web_api().getWebData(STATION_ID)

    charger = result["ev_chargers"][CHARGER_SN]
    assert "charging_power" not in charger
    assert charger["unavailable_sources"] == {"flow"}


def test_ev_charger_entities_unavailable_when_source_failed():
    """Test entities report unavailable while their SEMS+ request fails."""
    charger = {
        "mode_info": MODE_INFO,
        "detail": DETAIL,
        "charge_log": {"workStu": 6, "status": 1},
        "factors": {
            "volt": {"value": 230.0, "unit": "V", "source": "telemetry"},
            "total": {"value": 9.0, "unit": "kWh", "source": "telecounting"},
        },
        "charging_power": 7200.0,
        "unavailable_sources": {"last_charge", "telemetry"},
    }
    coordinator = _coordinator(charger)

    assert not EvChargerStatusSensor(coordinator, CHARGER_SN).available
    assert not EvChargerPlugSensor(coordinator, CHARGER_SN).available
    assert not EvChargerChargingSwitch(coordinator, CHARGER_SN).available
    assert not EvChargerFactorSensor(
        coordinator, CHARGER_SN, "volt", charger["factors"]["volt"]
    ).available
    assert EvChargerFactorSensor(
        coordinator, CHARGER_SN, "total", charger["factors"]["total"]
    ).available
    assert EvChargeModeSelect(coordinator, CHARGER_SN).available
    assert EvChargerPowerSensor(coordinator, CHARGER_SN).available

    charger["unavailable_sources"] = {"detail"}
    assert not EvChargeModeSelect(coordinator, CHARGER_SN).available
    assert not EvChargerConfigSwitch(coordinator, CHARGER_SN, "phaseSwitch").available
    assert not EvChargerConfigNumber(coordinator, CHARGER_SN, "buyPwrLimit").available
    assert EvChargerStatusSensor(coordinator, CHARGER_SN).available

    assert coordinator.data.ev_chargers is not None
    coordinator.data.ev_chargers.clear()
    assert not EvChargerStatusSensor(coordinator, CHARGER_SN).available


async def test_ev_charger_entities_added_when_data_returns(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """Test entities for settings that appear later are added on refresh."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test",
        data={CONF_USERNAME: "u", CONF_PASSWORD: "p", CONF_STATION_ID: STATION_ID},
    )
    entry.add_to_hass(hass)
    charger = {
        "sn": CHARGER_SN,
        "name": "Wallbox",
        "factors": {},
        "mode_info": MODE_INFO,
        "detail": {},
        "charge_log": {"workStu": 8, "status": 0},
        "unavailable_sources": {"detail"},
    }
    data = {
        "inverter": [
            {"invert_full": {"sn": "INV1", "name": "Inverter", "status": 1, "pac": 1}}
        ],
        "ev_chargers": {CHARGER_SN: charger},
    }
    ent_reg = er.async_get(hass)

    def entity_id(platform, key):
        return ent_reg.async_get_entity_id(platform, DOMAIN, f"{CHARGER_SN}-ev-{key}")

    with (
        patch("custom_components.sems.sems_api.SemsApi.getData", return_value=data),
        patch(
            "custom_components.sems.sems_api.SemsApi.getEnergyStorageIntegratedCabinets",
            return_value=[],
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        assert hass.states.get(entity_id(Platform.SENSOR, "status")).state == (
            "available"
        )
        assert hass.states.get(entity_id(Platform.SELECT, "charge-mode")).state == (
            "unavailable"
        )
        assert entity_id(Platform.SWITCH, "config-phaseSwitch") is None
        assert entity_id(Platform.NUMBER, "config-buyPwrLimit") is None

        charger["detail"] = DETAIL
        charger["unavailable_sources"] = set()
        charger["factors"] = {
            "volt": {"value": 230.0, "unit": "V", "source": "telemetry"}
        }
        await entry.runtime_data.coordinator.async_refresh()
        await hass.async_block_till_done()

        assert hass.states.get(entity_id(Platform.SELECT, "charge-mode")).state == (
            "pv"
        )
        assert (
            hass.states.get(entity_id(Platform.SWITCH, "config-phaseSwitch")).state
            == "on"
        )
        assert entity_id(Platform.NUMBER, "config-buyPwrLimit") is not None
        assert float(hass.states.get(entity_id(Platform.SENSOR, "volt")).state) == 230
        # Existing entities are not added twice.
        assert "does not generate unique IDs" not in caplog.text


async def test_ev_charger_capability_retirement_and_reappearance(
    hass: HomeAssistant,
) -> None:
    """Test a stable missing capability retires once and can be discovered again."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test",
        data={CONF_USERNAME: "u", CONF_PASSWORD: "p", CONF_STATION_ID: STATION_ID},
    )
    entry.add_to_hass(hass)
    charger = {
        "sn": CHARGER_SN,
        "name": "Wallbox",
        "factors": {},
        "mode_info": MODE_INFO,
        "detail": DETAIL,
        "charge_log": {"workStu": 8, "status": 0},
        "unavailable_sources": set(),
    }
    data = {
        "inverter": [
            {"invert_full": {"sn": "INV1", "name": "Inverter", "status": 1, "pac": 1}}
        ],
        "ev_chargers": {CHARGER_SN: charger},
    }
    ent_reg = er.async_get(hass)

    def entity_id() -> str | None:
        return ent_reg.async_get_entity_id(
            Platform.SWITCH,
            DOMAIN,
            f"{CHARGER_SN}-ev-config-phaseSwitch",
        )

    with (
        patch("custom_components.sems.sems_api.SemsApi.getData", return_value=data),
        patch(
            "custom_components.sems.sems_api.SemsApi.getEnergyStorageIntegratedCabinets",
            return_value=[],
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert entity_id() is not None

        charger["detail"] = {}
        await entry.runtime_data.coordinator.async_refresh()
        await hass.async_block_till_done()
        assert entity_id() is not None

        charger["detail"] = DETAIL
        await entry.runtime_data.coordinator.async_refresh()
        await hass.async_block_till_done()
        assert entity_id() is not None

        charger["detail"] = {}
        for _ in range(2):
            await entry.runtime_data.coordinator.async_refresh()
            await hass.async_block_till_done()
            assert entity_id() is not None

        await entry.runtime_data.coordinator.async_refresh()
        await hass.async_block_till_done()
        assert entity_id() is None

        charger["detail"] = DETAIL
        await entry.runtime_data.coordinator.async_refresh()
        await hass.async_block_till_done()
        assert entity_id() is not None


async def test_ev_charger_unavailable_source_retains_capability(
    hass: HomeAssistant,
) -> None:
    """Test a capability stays registered while its source is unavailable."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test",
        data={CONF_USERNAME: "u", CONF_PASSWORD: "p", CONF_STATION_ID: STATION_ID},
    )
    entry.add_to_hass(hass)
    charger = {
        "sn": CHARGER_SN,
        "name": "Wallbox",
        "factors": {},
        "mode_info": MODE_INFO,
        "detail": DETAIL,
        "charge_log": {"workStu": 8, "status": 0},
        "unavailable_sources": set(),
    }
    data = {
        "inverter": [
            {"invert_full": {"sn": "INV1", "name": "Inverter", "status": 1, "pac": 1}}
        ],
        "ev_chargers": {CHARGER_SN: charger},
    }
    ent_reg = er.async_get(hass)

    def entity_id() -> str | None:
        return ent_reg.async_get_entity_id(
            Platform.SWITCH,
            DOMAIN,
            f"{CHARGER_SN}-ev-config-phaseSwitch",
        )

    with (
        patch("custom_components.sems.sems_api.SemsApi.getData", return_value=data),
        patch(
            "custom_components.sems.sems_api.SemsApi.getEnergyStorageIntegratedCabinets",
            return_value=[],
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert entity_id() is not None

        charger["detail"] = {}
        charger["unavailable_sources"] = {"detail"}
        for _ in range(3):
            await entry.runtime_data.coordinator.async_refresh()
            await hass.async_block_till_done()
            assert entity_id() is not None


async def test_ev_charger_disappears_after_three_refreshes(
    hass: HomeAssistant,
) -> None:
    """Test a missing EV charger retires all of its dynamic entities."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test",
        data={CONF_USERNAME: "u", CONF_PASSWORD: "p", CONF_STATION_ID: STATION_ID},
    )
    entry.add_to_hass(hass)
    charger = {
        "sn": CHARGER_SN,
        "name": "Wallbox",
        "factors": {"volt": {"value": 230.0, "unit": "V", "source": "telemetry"}},
        "mode_info": MODE_INFO,
        "detail": DETAIL,
        "charge_log": {"workStu": 6, "status": 1},
        "unavailable_sources": set(),
    }
    data = {
        "inverter": [
            {"invert_full": {"sn": "INV1", "name": "Inverter", "status": 1, "pac": 1}}
        ],
        "ev_chargers": {CHARGER_SN: charger},
    }
    ent_reg = er.async_get(hass)

    def ids() -> tuple[str | None, str | None, str | None, str | None]:
        return (
            ent_reg.async_get_entity_id(
                Platform.SENSOR, DOMAIN, f"{CHARGER_SN}-ev-status"
            ),
            ent_reg.async_get_entity_id(
                Platform.SENSOR, DOMAIN, f"{CHARGER_SN}-ev-volt"
            ),
            ent_reg.async_get_entity_id(
                Platform.SWITCH, DOMAIN, f"{CHARGER_SN}-ev-charging"
            ),
            ent_reg.async_get_entity_id(
                Platform.SELECT, DOMAIN, f"{CHARGER_SN}-ev-charge-mode"
            ),
        )

    with (
        patch("custom_components.sems.sems_api.SemsApi.getData", return_value=data),
        patch(
            "custom_components.sems.sems_api.SemsApi.getEnergyStorageIntegratedCabinets",
            return_value=[],
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert all(entity_id is not None for entity_id in ids())

        data["ev_chargers"] = {}
        for _ in range(2):
            await entry.runtime_data.coordinator.async_refresh()
            await hass.async_block_till_done()
            assert all(entity_id is not None for entity_id in ids())

        await entry.runtime_data.coordinator.async_refresh()
        await hass.async_block_till_done()
        assert all(entity_id is None for entity_id in ids())

        data["ev_chargers"] = {CHARGER_SN: charger}
        await entry.runtime_data.coordinator.async_refresh()
        await hass.async_block_till_done()
        assert all(entity_id is not None for entity_id in ids())


async def test_ev_charger_factor_updates_existing_entity(
    hass: HomeAssistant,
) -> None:
    """Test an existing dynamic factor updates unit and value without duplication."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test",
        data={CONF_USERNAME: "u", CONF_PASSWORD: "p", CONF_STATION_ID: STATION_ID},
    )
    entry.add_to_hass(hass)
    charger = {
        "sn": CHARGER_SN,
        "name": "Wallbox",
        "factors": {"volt": {"value": 230.0, "unit": "V", "source": "telemetry"}},
        "mode_info": MODE_INFO,
        "detail": DETAIL,
        "charge_log": {"workStu": 6, "status": 1},
        "unavailable_sources": set(),
    }
    data = {
        "inverter": [
            {"invert_full": {"sn": "INV1", "name": "Inverter", "status": 1, "pac": 1}}
        ],
        "ev_chargers": {CHARGER_SN: charger},
    }

    ent_reg = er.async_get(hass)
    with (
        patch("custom_components.sems.sems_api.SemsApi.getData", return_value=data),
        patch(
            "custom_components.sems.sems_api.SemsApi.getEnergyStorageIntegratedCabinets",
            return_value=[],
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        entity_id = ent_reg.async_get_entity_id(
            Platform.SENSOR,
            DOMAIN,
            f"{CHARGER_SN}-ev-volt",
        )
        assert entity_id is not None
        assert hass.states.get(entity_id).state == "230.0"
        assert hass.states.get(entity_id).attributes["unit_of_measurement"] == "V"

        charger["factors"]["volt"] = {
            "value": 231.5,
            "unit": "kW",
            "source": "telemetry",
        }
        await entry.runtime_data.coordinator.async_refresh()
        await hass.async_block_till_done()

        assert (
            ent_reg.async_get_entity_id(
                Platform.SENSOR,
                DOMAIN,
                f"{CHARGER_SN}-ev-volt",
            )
            == entity_id
        )
        assert hass.states.get(entity_id).state == "231.5"
        assert hass.states.get(entity_id).attributes["unit_of_measurement"] == "kW"


def test_get_web_ev_charger_model_missing_from_mode_info():
    """Test settings stay available when SEMS+ reports no model to query."""

    def fake_api_call(url_part, *args, **kwargs):
        assert "ev-charger/detail" not in url_part
        if "control-item-content-list" in url_part:
            return {"chargeMode": 1}
        return None

    with patch.object(SemsApi, "_make_api_call", side_effect=fake_api_call):
        charger = _web_api().getWebEvCharger(STATION_ID, {"sn": CHARGER_SN})

    assert charger["detail"] == {}
    assert charger["unavailable_sources"] == set()
