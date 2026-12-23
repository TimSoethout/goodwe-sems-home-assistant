"""Tests for SEMS immediate-charging entities."""

from __future__ import annotations

import json
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.const import (
    CONF_PASSWORD,
    CONF_USERNAME,
    STATE_UNAVAILABLE,
    Platform,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import async_get_platforms
from pytest_homeassistant.common import MockConfigEntry

from custom_components.sems.const import CONF_STATION_ID, DOMAIN
from custom_components.sems.models import BatteryFunction, BatteryRecord
from custom_components.sems.normalization import (
    immediate_charging_candidates,
    normalize_immediate_charging_response,
)
from custom_components.sems.sems_api import (
    OutOfRetries,
    SemsAuthError,
    SemsPermissionError,
    SemsRateLimitedError,
)
from tests.fixtures import MOCK_GET_DATA_RESULT_MINIMAL

POWER_STATION_ID = "12345678-1234-5678-9abc-123456789abc"
INVERTER_SERIAL = "GW0000SN000TEST1"
BATTERY_ID = "mppt1_battery"

CABINETS = [
    {"no": "1", "name": "BAT1", "translateCode": BATTERY_ID},
]

FUNCTIONS = {
    "functionMenus": {
        "children": [
            {
                "functions": [
                    {
                        "address": "47545",
                        "id": "1991791639537946634",
                        "translateKey": "immediate_charge",
                    },
                    {
                        "address": "47545",
                        "id": "2013217017330515970",
                        "translateKey": "stop_charging",
                    },
                    {
                        "address": "47546",
                        "id": "1991791639537946635",
                        "translateKey": "end_charge_soc",
                    },
                    {
                        "address": "47603",
                        "id": "1991791639537946636",
                        "translateKey": "bat_immediate_charge_power",
                    },
                    {
                        "address": "47942",
                        "id": "unused",
                        "translateKey": "bms1_heating_start_time",
                    },
                ]
            }
        ]
    }
}

STATES = {"47545": 1, "47546": 75, "47603": 65}


async def _setup_entry(
    hass: HomeAssistant,
    *,
    cabinets: list[Any] = CABINETS,
    functions: dict = FUNCTIONS,
    get_data: dict = MOCK_GET_DATA_RESULT_MINIMAL,
    states: dict | None = None,
) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test",
        data={
            CONF_USERNAME: "user",
            CONF_PASSWORD: "pass",
            CONF_STATION_ID: POWER_STATION_ID,
        },
    )
    entry.add_to_hass(hass)

    with (
        patch(
            "custom_components.sems.sems_api.SemsApi.getData",
            return_value=get_data,
        ),
        patch(
            "custom_components.sems.sems_api.SemsApi.getEnergyStorageIntegratedCabinets",
            return_value=cabinets,
        ),
        patch(
            "custom_components.sems.sems_api.SemsApi.getBatteryGeneralFunctions",
            return_value=functions,
        ),
        patch(
            "custom_components.sems.sems_api.SemsApi.getBatteryImmediateChargingStates",
            **(states or {"return_value": STATES}),
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    return entry


def _entity_id(hass: HomeAssistant, platform: Platform, key: str) -> str:
    entity_id = er.async_get(hass).async_get_entity_id(
        platform, DOMAIN, f"{INVERTER_SERIAL}-{BATTERY_ID}-{key}"
    )
    assert entity_id is not None
    return entity_id


async def test_immediate_charging_entities(hass: HomeAssistant) -> None:
    """Create the switch and number entities from supported functions."""
    await _setup_entry(hass)

    assert (
        hass.states.get(
            _entity_id(hass, Platform.SWITCH, "battery_immediate_charging")
        ).state
        == "on"
    )
    assert (
        hass.states.get(_entity_id(hass, Platform.NUMBER, "end_charge_soc")).state
        == "75.0"
    )
    assert (
        hass.states.get(
            _entity_id(hass, Platform.NUMBER, "bat_immediate_charge_power")
        ).state
        == "65.0"
    )


async def test_immediate_charging_entity_commands(hass: HomeAssistant) -> None:
    """Update each immediate-charging control."""
    await _setup_entry(hass)

    for platform, key, value in (
        (Platform.SWITCH, "battery_immediate_charging", "off"),
        (Platform.NUMBER, "end_charge_soc", "70"),
        (Platform.NUMBER, "bat_immediate_charge_power", "60"),
    ):
        entity_id = _entity_id(hass, platform, key)
        hass.states.async_set(entity_id, value)
        await hass.async_block_till_done()
        assert hass.states.get(entity_id).state == value


async def test_control_entities_execute_and_reject_missing_coordinator_data(
    hass: HomeAssistant,
) -> None:
    """Run each command path and fail clearly if coordinator data is unavailable."""
    entry = await _setup_entry(hass)
    coordinator = entry.runtime_data.coordinator
    entities = {
        entity.unique_id: entity
        for platform in async_get_platforms(hass, DOMAIN)
        for entity in platform.entities.values()
    }
    battery_switch = entities[
        f"{INVERTER_SERIAL}-{BATTERY_ID}-battery_immediate_charging"
    ]
    battery_number = entities[f"{INVERTER_SERIAL}-{BATTERY_ID}-end_charge_soc"]
    inverter_switch = entities[f"{INVERTER_SERIAL}-switch"]

    with (
        patch.object(coordinator, "async_control", new_callable=AsyncMock) as control,
        patch.object(
            coordinator, "async_request_refresh", new_callable=AsyncMock
        ) as refresh,
    ):
        await battery_number.async_set_native_value(70.9)
        await battery_switch.async_turn_on()
        await battery_switch.async_turn_off()
        await inverter_switch.async_turn_on()
        await inverter_switch.async_turn_off()

        assert control.await_count == 5
        assert refresh.await_count == 5
        assert control.await_args_list[0].args[4] == int(70.9)

        coordinator_data = coordinator.data
        coordinator.data = None
        try:
            with pytest.raises(HomeAssistantError, match="no coordinator data"):
                await battery_number.async_set_native_value(70)
            with pytest.raises(HomeAssistantError, match="no coordinator data"):
                await battery_switch.async_turn_on()
        finally:
            coordinator.data = coordinator_data

    coordinator.async_set_updated_data(
        replace(
            coordinator.data,
            inverters={},
        )
    )
    await hass.async_block_till_done()
    assert not inverter_switch.available
    assert not battery_switch.available
    assert not battery_number.available
    with patch.object(coordinator, "async_control", new_callable=AsyncMock) as control:
        with pytest.raises(HomeAssistantError, match="inverter is unavailable"):
            await inverter_switch.async_turn_on()
        control.assert_not_awaited()


@pytest.mark.parametrize(
    ("status", "expected_command"),
    [(0, 1), (3, 1), (1, 4)],
)
async def test_inverter_switch_turn_on_command_depends_on_status(
    hass: HomeAssistant, status: int, expected_command: int
) -> None:
    """Switching on from Standby ("Waiting") restarts; otherwise it starts up."""
    entry = await _setup_entry(hass)
    coordinator = entry.runtime_data.coordinator
    inverter_switch = next(
        entity
        for platform in async_get_platforms(hass, DOMAIN)
        for entity in platform.entities.values()
        if entity.unique_id == f"{INVERTER_SERIAL}-switch"
    )
    coordinator.data.inverter(INVERTER_SERIAL).payload["status"] = status

    with (
        patch.object(coordinator, "async_control", new_callable=AsyncMock) as control,
        patch.object(coordinator, "async_request_refresh", new_callable=AsyncMock),
    ):
        await inverter_switch.async_turn_on()

    assert control.await_args.args[2] == expected_command


async def test_battery_control_services_send_expected_api_payloads(
    hass: HomeAssistant,
) -> None:
    """Verify HA control services preserve the discovered battery command data."""
    entry = await _setup_entry(hass)
    coordinator = entry.runtime_data.coordinator
    endpoint = "/sems-remote/api/v1/address/remote/setDeviceFunctionParameters"

    with (
        patch(
            "custom_components.sems.sems_api.SemsApi._make_api_call",
            return_value={},
        ) as api_call,
        patch.object(
            coordinator, "async_request_refresh", new_callable=AsyncMock
        ) as refresh,
    ):
        await hass.services.async_call(
            "switch",
            "turn_on",
            {
                "entity_id": _entity_id(
                    hass, Platform.SWITCH, "battery_immediate_charging"
                )
            },
            blocking=True,
        )
        await hass.services.async_call(
            "number",
            "set_value",
            {
                "entity_id": _entity_id(hass, Platform.NUMBER, "end_charge_soc"),
                "value": 70,
            },
            blocking=True,
        )

    assert refresh.await_count == 2
    assert len(api_call.call_args_list) == 2
    assert [call.args[0] for call in api_call.call_args_list] == [
        endpoint,
        endpoint,
    ]
    assert [call.kwargs["method"] for call in api_call.call_args_list] == [
        "POST",
        "POST",
    ]
    assert [json.loads(call.kwargs["data"]) for call in api_call.call_args_list] == [
        {
            "sn": INVERTER_SERIAL,
            "addressMap": {"47545": 1},
            "addrFuncMap": {"47545": "1991791639537946634"},
            "controlItemLogs": {"immediate_charge": "on"},
            "waitingForDevice": True,
            "plantId": POWER_STATION_ID,
            "deviceName": BATTERY_ID,
        },
        {
            "sn": INVERTER_SERIAL,
            "addressMap": {"47546": 70},
            "addrFuncMap": {"47546": "1991791639537946635"},
            "controlItemLogs": {"end_charge_soc": 70},
            "waitingForDevice": True,
            "plantId": POWER_STATION_ID,
            "deviceName": BATTERY_ID,
        },
    ]


ISSUE_350 = json.loads(
    (
        Path(__file__).resolve().parents[1]
        / "api_examples"
        / "immediate_charging_issue_350.json"
    ).read_text(encoding="utf-8")
)
GW15K_FUNCTIONS = {"functionMenus": ISSUE_350["function_menu"]}


async def test_state_is_read_with_the_function_ids_of_the_inverter_menu(
    hass: HomeAssistant,
) -> None:
    """An inverter whose menu IDs differ from the built-in ones stays available."""
    expected = ISSUE_350["function_menu"]["children"][0]["functions"]
    expected_map = {
        function["address"]: function["id"]
        for function in expected
        if function["translateKey"] != "immediate_charge"
    }

    def read_state(serial_number, *args, addr_func_map=None, **kwargs):
        # SEMS answers read_fail (no data) for IDs it doesn't know for this model.
        if addr_func_map == expected_map:
            return STATES
        return {"sn": serial_number, "data": None}

    await _setup_entry(
        hass, functions=GW15K_FUNCTIONS, states={"side_effect": read_state}
    )

    assert (
        hass.states.get(
            _entity_id(hass, Platform.SWITCH, "battery_immediate_charging")
        ).state
        == "on"
    )
    assert (
        hass.states.get(_entity_id(hass, Platform.NUMBER, "end_charge_soc")).state
        == "75.0"
    )


async def _refresh_with_states(hass: HomeAssistant, entry: MockConfigEntry, **states):
    """Refresh the coordinator with the given immediate-charging state patch."""
    with (
        patch(
            "custom_components.sems.sems_api.SemsApi.getData",
            return_value=MOCK_GET_DATA_RESULT_MINIMAL,
        ),
        patch(
            "custom_components.sems.sems_api.SemsApi.getEnergyStorageIntegratedCabinets",
            return_value=CABINETS,
        ),
        patch(
            "custom_components.sems.sems_api.SemsApi.getBatteryGeneralFunctions",
            return_value=FUNCTIONS,
        ),
        patch(
            "custom_components.sems.sems_api.SemsApi.getBatteryImmediateChargingStates",
            **states,
        ),
    ):
        await entry.runtime_data.coordinator.async_refresh()
        await hass.async_block_till_done()


@pytest.mark.parametrize(
    "states",
    [
        {"return_value": None},
        {"return_value": {"sn": INVERTER_SERIAL, "data": None}},
        {"return_value": {"code": "read_fail", "data": None}},
        {"return_value": {"code": "read_fail"}},
        {"return_value": {}},
        {"side_effect": OutOfRetries("state request failed")},
        {"side_effect": SemsRateLimitedError(retry_after=60)},
    ],
    ids=[
        "no-result",
        "no-data",
        "read-fail-null",
        "read-fail-direct",
        "empty-direct",
        "out-of-retries",
        "rate-limited",
    ],
)
async def test_failed_state_read_marks_entities_unavailable(
    hass: HomeAssistant, states: dict
) -> None:
    """A failed state read must not report immediate charging as off."""
    entry = await _setup_entry(hass)
    control_ids = [
        _entity_id(hass, Platform.SWITCH, "battery_immediate_charging"),
        _entity_id(hass, Platform.NUMBER, "end_charge_soc"),
        _entity_id(hass, Platform.NUMBER, "bat_immediate_charge_power"),
    ]

    await _refresh_with_states(hass, entry, **states)

    assert entry.runtime_data.coordinator.last_update_success
    for entity_id in control_ids:
        assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
    # Without a state the controls report no value, never "off" or 0.
    entities = {
        entity_id: entity
        for platform in async_get_platforms(hass, DOMAIN)
        for entity_id, entity in platform.entities.items()
    }
    assert entities[control_ids[0]].is_on is None
    assert entities[control_ids[1]].native_value is None
    inverter_switch = er.async_get(hass).async_get_entity_id(
        Platform.SWITCH, DOMAIN, f"{INVERTER_SERIAL}-switch"
    )
    assert hass.states.get(inverter_switch).state == "on"

    await _refresh_with_states(hass, entry, return_value=STATES)

    assert hass.states.get(control_ids[0]).state == "on"
    assert hass.states.get(control_ids[1]).state == "75.0"


@pytest.mark.parametrize(
    ("status", "expected_command"),
    [(0, 1), (3, 1), (1, 4)],
)
async def test_inverter_switch_turn_on_depends_on_status(
    hass: HomeAssistant,
    status: int,
    expected_command: int,
) -> None:
    """Waiting inverters restart; normal inverters start up."""
    entry = await _setup_entry(hass)
    coordinator = entry.runtime_data.coordinator
    inverter_switch = next(
        entity
        for platform in async_get_platforms(hass, DOMAIN)
        for entity in platform.entities.values()
        if entity.unique_id == f"{INVERTER_SERIAL}-switch"
    )
    inverter = coordinator.data.inverter(INVERTER_SERIAL)
    assert inverter is not None
    inverter.payload["status"] = status

    with (
        patch.object(coordinator, "async_control", new_callable=AsyncMock) as control,
        patch.object(coordinator, "async_request_refresh", new_callable=AsyncMock),
    ):
        await inverter_switch.async_turn_on()

    assert control.await_args.args[2] == expected_command


async def test_entities_require_supported_functions(hass: HomeAssistant) -> None:
    """Do not add controls when the API does not advertise their functions."""
    await _setup_entry(hass, functions={})

    ent_reg = er.async_get(hass)
    for platform, key in (
        (Platform.SWITCH, "battery_immediate_charging"),
        (Platform.NUMBER, "end_charge_soc"),
        (Platform.NUMBER, "bat_immediate_charge_power"),
    ):
        assert (
            ent_reg.async_get_entity_id(
                platform, DOMAIN, f"{INVERTER_SERIAL}-{BATTERY_ID}-{key}"
            )
            is None
        )


async def test_malformed_cabinet_entries_are_ignored(hass: HomeAssistant) -> None:
    """Ignore cabinet entries without a battery ID next to a valid battery."""
    entry = await _setup_entry(
        hass, cabinets=["unexpected", {"no": "2", "name": "BAT2"}, *CABINETS]
    )

    assert list(entry.runtime_data.coordinator.data.batteries[INVERTER_SERIAL]) == [
        BATTERY_ID
    ]
    assert hass.states.get(
        _entity_id(hass, Platform.SWITCH, "battery_immediate_charging")
    )


async def test_unconnected_battery_slot_is_skipped(hass: HomeAssistant) -> None:
    """Don't look up functions for an empty battery slot reported by SEMS+."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test",
        data={
            CONF_USERNAME: "user",
            CONF_PASSWORD: "pass",
            CONF_STATION_ID: POWER_STATION_ID,
        },
    )
    entry.add_to_hass(hass)
    slot = {
        "no": "1",
        "name": "BAT1",
        "translateCode": BATTERY_ID,
        "type": "BAT_SYS",
        "isConnected": False,
    }

    with (
        patch(
            "custom_components.sems.sems_api.SemsApi.getData",
            return_value=MOCK_GET_DATA_RESULT_MINIMAL,
        ),
        patch(
            "custom_components.sems.sems_api.SemsApi.getEnergyStorageIntegratedCabinets",
            return_value=[slot],
        ),
        patch(
            "custom_components.sems.sems_api.SemsApi.getBatteryGeneralFunctions",
            side_effect=SemsPermissionError("getBatteryGeneralFunctions", "denied"),
        ) as mock_functions,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    mock_functions.assert_not_called()
    assert entry.runtime_data.coordinator.data.batteries is None


async def test_denied_battery_functions_keep_station_data(
    hass: HomeAssistant,
) -> None:
    """A denied battery functions lookup must not fail the station refresh."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test",
        data={
            CONF_USERNAME: "user",
            CONF_PASSWORD: "pass",
            CONF_STATION_ID: POWER_STATION_ID,
        },
    )
    entry.add_to_hass(hass)

    with (
        patch(
            "custom_components.sems.sems_api.SemsApi.getData",
            return_value=MOCK_GET_DATA_RESULT_MINIMAL,
        ),
        patch(
            "custom_components.sems.sems_api.SemsApi.getEnergyStorageIntegratedCabinets",
            return_value=CABINETS,
        ),
        patch(
            "custom_components.sems.sems_api.SemsApi.getBatteryGeneralFunctions",
            side_effect=SemsPermissionError("getBatteryGeneralFunctions", "denied"),
        ) as mock_functions,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    mock_functions.assert_called_once()
    coordinator = entry.runtime_data.coordinator
    assert coordinator.last_update_success
    assert coordinator.data.batteries is None
    assert INVERTER_SERIAL in coordinator.data.inverters


async def test_entities_are_added_after_discovery(hass: HomeAssistant) -> None:
    """Platforms add battery controls when capability data appears later."""
    entry = await _setup_entry(hass, functions={})
    coordinator = entry.runtime_data.coordinator

    with (
        patch(
            "custom_components.sems.sems_api.SemsApi.getData",
            return_value=MOCK_GET_DATA_RESULT_MINIMAL,
        ),
        patch(
            "custom_components.sems.sems_api.SemsApi.getEnergyStorageIntegratedCabinets",
            return_value=CABINETS,
        ),
        patch(
            "custom_components.sems.sems_api.SemsApi.getBatteryGeneralFunctions",
            return_value=FUNCTIONS,
        ),
        patch(
            "custom_components.sems.sems_api.SemsApi.getBatteryImmediateChargingStates",
            return_value=STATES,
        ),
    ):
        await coordinator.async_refresh()
        await hass.async_block_till_done()

    assert er.async_get(hass).async_get_entity_id(
        Platform.NUMBER,
        DOMAIN,
        f"{INVERTER_SERIAL}-{BATTERY_ID}-end_charge_soc",
    )
    assert er.async_get(hass).async_get_entity_id(
        Platform.SWITCH,
        DOMAIN,
        f"{INVERTER_SERIAL}-{BATTERY_ID}-battery_immediate_charging",
    )


@pytest.mark.parametrize(
    "error",
    [
        SemsRateLimitedError(retry_after=60),
        OutOfRetries("battery functions exhausted"),
    ],
)
async def test_transient_functions_keep_discovered_controls(
    hass: HomeAssistant, error: Exception
) -> None:
    """A temporary function lookup failure keeps existing capabilities."""
    entry = await _setup_entry(hass)

    with (
        patch(
            "custom_components.sems.sems_api.SemsApi.getData",
            return_value=MOCK_GET_DATA_RESULT_MINIMAL,
        ),
        patch(
            "custom_components.sems.sems_api.SemsApi.getEnergyStorageIntegratedCabinets",
            return_value=CABINETS,
        ),
        patch(
            "custom_components.sems.sems_api.SemsApi.getBatteryGeneralFunctions",
            side_effect=error,
        ),
        patch(
            "custom_components.sems.sems_api.SemsApi.getBatteryImmediateChargingStates",
            return_value=STATES,
        ),
    ):
        await entry.runtime_data.coordinator.async_refresh()
        await hass.async_block_till_done()

    assert entry.runtime_data.coordinator.last_update_success
    assert entry.runtime_data.coordinator.data.batteries is not None
    assert (
        hass.states.get(_entity_id(hass, Platform.NUMBER, "end_charge_soc")).state
        == "75.0"
    )


async def test_inverter_switch_without_battery(hass: HomeAssistant) -> None:
    """Keep the existing inverter switch independent from battery discovery."""
    await _setup_entry(
        hass,
        cabinets=[],
        functions={},
        get_data={**MOCK_GET_DATA_RESULT_MINIMAL, "info": {"is_stored": False}},
    )

    entity_id = er.async_get(hass).async_get_entity_id(
        Platform.SWITCH, DOMAIN, f"{INVERTER_SERIAL}-switch"
    )
    assert entity_id is not None
    assert hass.states.get(entity_id).state == "on"
    hass.states.async_set(entity_id, "off")
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == "off"


async def test_inverter_switch_status_five_is_on(hass: HomeAssistant) -> None:
    """Treat the SEMS+ normal status as an active inverter switch."""
    get_data = deepcopy(MOCK_GET_DATA_RESULT_MINIMAL)
    get_data["inverter"][0]["status"] = 5

    await _setup_entry(hass, cabinets=[], functions={}, get_data=get_data)

    entity_id = er.async_get(hass).async_get_entity_id(
        Platform.SWITCH, DOMAIN, f"{INVERTER_SERIAL}-switch"
    )
    assert entity_id is not None
    assert hass.states.get(entity_id).state == "on"


def _reauth_flows(hass: HomeAssistant, entry: MockConfigEntry) -> list:
    return hass.config_entries.flow.async_progress_by_handler(
        DOMAIN, match_context={"entry_id": entry.entry_id, "source": SOURCE_REAUTH}
    )


async def test_inverter_switch_rejected_credentials_start_reauth(
    hass: HomeAssistant,
) -> None:
    """A control command rejected for bad credentials asks for reauth."""
    entry = await _setup_entry(
        hass,
        cabinets=[],
        functions={},
        get_data={**MOCK_GET_DATA_RESULT_MINIMAL, "info": {"is_stored": False}},
    )
    entity_id = er.async_get(hass).async_get_entity_id(
        Platform.SWITCH, DOMAIN, f"{INVERTER_SERIAL}-switch"
    )

    with (
        patch(
            "custom_components.sems.sems_api.SemsApi.change_status",
            side_effect=SemsAuthError("rejected"),
        ),
        pytest.raises(HomeAssistantError, match="reauthenticate"),
    ):
        await hass.services.async_call(
            "switch", "turn_off", {"entity_id": entity_id}, blocking=True
        )
    await hass.async_block_till_done()

    assert len(_reauth_flows(hass, entry)) == 1


async def test_battery_number_rejected_credentials_start_reauth(
    hass: HomeAssistant,
) -> None:
    """Battery settings rejected for bad credentials ask for reauth."""
    with patch(
        "custom_components.sems.sems_api.SemsApi.setImmediateChargingEndSoC",
        side_effect=SemsAuthError("rejected"),
    ):
        entry = await _setup_entry(hass)
        with pytest.raises(HomeAssistantError, match="reauthenticate"):
            await hass.services.async_call(
                "number",
                "set_value",
                {
                    "entity_id": _entity_id(hass, Platform.NUMBER, "end_charge_soc"),
                    "value": 80,
                },
                blocking=True,
            )
        await hass.async_block_till_done()

    assert len(_reauth_flows(hass, entry)) == 1


async def test_enveloped_state_dictionary_is_read(hass: HomeAssistant) -> None:
    """A {"data": {...}} envelope is accepted as well as the direct dictionary."""
    await _setup_entry(
        hass,
        states={
            "return_value": {
                "sn": INVERTER_SERIAL,
                "data": {"47545": 1, "47546": 75, "47603": 65},
            }
        },
    )

    assert (
        hass.states.get(
            _entity_id(hass, Platform.SWITCH, "battery_immediate_charging")
        ).state
        == "on"
    )
    assert (
        hass.states.get(_entity_id(hass, Platform.NUMBER, "end_charge_soc")).state
        == "75.0"
    )
    assert (
        hass.states.get(
            _entity_id(hass, Platform.NUMBER, "bat_immediate_charge_power")
        ).state
        == "65.0"
    )


@pytest.mark.parametrize(
    ("result", "expected"),
    [
        ({"47545": 1}, {"47545": 1}),
        ({"sn": "x", "data": {"47545": 1}}, {"47545": 1}),
        ({"sn": "x", "data": None}, None),
        ({"code": "read_fail", "data": None}, None),
        ({"code": "read_fail", "data": {"47545": 1}}, None),
        ({"code": "read_fail"}, None),
        ({"data": {}}, None),
        ({}, None),
        (None, None),
        ([], None),
    ],
)
def test_normalize_immediate_charging_response(result, expected) -> None:
    """Both response shapes yield a state; failed reads yield none."""
    assert normalize_immediate_charging_response(result) == expected


def test_captured_device_function_response_normalizes_inner_state() -> None:
    """A sanitized successful state read keeps the inner address-to-value state."""
    fixture_path = (
        Path(__file__).resolve().parents[1]
        / "api_examples"
        / "device_function_parameters.json"
    )
    capture = json.loads(fixture_path.read_text(encoding="utf-8"))["captures"][0]

    assert normalize_immediate_charging_response(capture["response"]["data"]) == {
        "80017": 0
    }


def _function(address, function_id) -> BatteryFunction:
    return BatteryFunction(address=address, id=function_id)


def _record(**functions: BatteryFunction) -> BatteryRecord:
    return BatteryRecord(name="BAT", functions=functions)


def test_candidates_are_deduplicated_across_cabinets() -> None:
    """Cabinets listing the same functions produce each read once."""
    same = {
        "stop_charging": _function("47545", "a"),
        "end_charge_soc": _function("47546", "b"),
        "bat_immediate_charge_power": _function("47603", "c"),
    }
    candidates = immediate_charging_candidates(
        {"1": _record(**same), "2": _record(**same)}
    )

    assert candidates == [
        (("47545", "47546", "47603"), {"47545": "a", "47546": "b", "47603": "c"})
    ]


def test_stop_candidates_come_before_immediate_charge_candidates() -> None:
    """The stop-control read is tried first, then the immediate-charge one."""
    record = _record(
        immediate_charge=_function("47500", "i"),
        stop_charging=_function("47545", "s"),
        end_charge_soc=_function("47546", "b"),
        bat_immediate_charge_power=_function("47603", "c"),
    )

    candidates = immediate_charging_candidates({"1": record})

    assert [addresses[0] for addresses, _ in candidates] == ["47545", "47500"]


@pytest.mark.parametrize(
    "functions",
    [
        {},
        {"stop_charging": _function("47545", "s")},
        {
            "stop_charging": _function("47545", None),
            "end_charge_soc": _function("47546", "b"),
            "bat_immediate_charge_power": _function("47603", "c"),
        },
        {
            "stop_charging": _function(47545, "s"),
            "end_charge_soc": _function("47546", "b"),
            "bat_immediate_charge_power": _function("47603", "c"),
        },
    ],
    ids=["empty", "incomplete", "missing-id", "non-string-address"],
)
def test_malformed_menu_yields_no_candidates(functions) -> None:
    """Incomplete or malformed menu functions never build a read."""
    assert immediate_charging_candidates({"1": _record(**functions)}) == []


def _menu_batteries() -> dict[str, dict[str, BatteryRecord]]:
    return {
        INVERTER_SERIAL: {
            "1": _record(
                immediate_charge=_function("47500", "i"),
                stop_charging=_function("47545", "s"),
                end_charge_soc=_function("47546", "b"),
                bat_immediate_charge_power=_function("47603", "c"),
            )
        }
    }


async def test_state_comes_from_the_candidate_that_returned_data(
    hass: HomeAssistant,
) -> None:
    """Stop-control is tried first; the successful read supplies every value."""
    entry = await _setup_entry(hass)
    coordinator = entry.runtime_data.coordinator
    calls: list[dict[str, str] | None] = []

    def read_state(serial_number, *args, addr_func_map=None, **kwargs):
        calls.append(addr_func_map)
        if addr_func_map is not None and "47500" in addr_func_map:
            return {"47500": 1, "47546": 40, "47603": 30}
        return None

    with patch(
        "custom_components.sems.sems_api.SemsApi.getBatteryImmediateChargingStates",
        side_effect=read_state,
    ):
        result = await coordinator._async_get_immediate_charging(_menu_batteries())

    assert [sorted(call) for call in calls] == [
        ["47545", "47546", "47603"],
        ["47500", "47546", "47603"],
    ]
    state = result[INVERTER_SERIAL]
    assert (state.enabled, state.end_charge_soc, state.charging_power) == (
        True,
        40,
        30,
    )


async def test_successful_stop_candidate_ends_the_search(hass: HomeAssistant) -> None:
    """No further read is made once a candidate returned state."""
    entry = await _setup_entry(hass)
    coordinator = entry.runtime_data.coordinator

    with patch(
        "custom_components.sems.sems_api.SemsApi.getBatteryImmediateChargingStates",
        return_value={"47545": 0, "47546": 55, "47603": 20},
    ) as read_state:
        result = await coordinator._async_get_immediate_charging(_menu_batteries())

    read_state.assert_called_once()
    state = result[INVERTER_SERIAL]
    assert (state.enabled, state.end_charge_soc, state.charging_power) == (
        False,
        55,
        20,
    )


async def test_partial_candidate_falls_through_to_the_next_read(
    hass: HomeAssistant,
) -> None:
    """A partial state never fills missing values with zero."""
    entry = await _setup_entry(hass)
    coordinator = entry.runtime_data.coordinator

    def read_state(serial_number, *args, addr_func_map=None, **kwargs):
        if addr_func_map is not None and "47545" in addr_func_map:
            return {"47545": 1}
        return {"47500": 1, "47546": 40, "47603": 30}

    with patch(
        "custom_components.sems.sems_api.SemsApi.getBatteryImmediateChargingStates",
        side_effect=read_state,
    ) as read_state_mock:
        result = await coordinator._async_get_immediate_charging(_menu_batteries())

    assert read_state_mock.call_count == 2
    state = result[INVERTER_SERIAL]
    assert (state.enabled, state.end_charge_soc, state.charging_power) == (
        True,
        40,
        30,
    )


@pytest.mark.parametrize(
    ("invalid_index", "invalid_value"),
    [
        (0, None),
        (1, None),
        (2, None),
        (0, 2),
        (0, "not-a-number"),
        (1, "NaN"),
        (2, "inf"),
        (0, True),
        (1, float("nan")),
        (2, float("-inf")),
        (2, {}),
    ],
    ids=[
        "enabled-null",
        "soc-null",
        "power-null",
        "enabled-out-of-range",
        "enabled-not-numeric",
        "soc-nan",
        "power-infinity",
        "enabled-boolean",
        "soc-numeric-nan",
        "power-numeric-infinity",
        "power-object",
    ],
)
async def test_invalid_candidate_values_fall_through_to_legacy_read(
    hass: HomeAssistant, invalid_index: int, invalid_value: Any
) -> None:
    """Invalid model-specific state must not become a false or zero state."""
    entry = await _setup_entry(hass)
    coordinator = entry.runtime_data.coordinator

    def read_state(serial_number, *args, addr_func_map=None, **kwargs):
        if addr_func_map is None:
            return {"47545": 1, "47546": 70, "47603": 20}
        addresses = list(addr_func_map)
        state = dict(zip(addresses, (1, 75, 65), strict=True))
        state[addresses[invalid_index]] = invalid_value
        return state

    with patch(
        "custom_components.sems.sems_api.SemsApi.getBatteryImmediateChargingStates",
        side_effect=read_state,
    ) as read_state_mock:
        result = await coordinator._async_get_immediate_charging(_menu_batteries())

    assert read_state_mock.call_count == 3
    state = result[INVERTER_SERIAL]
    assert (state.enabled, state.end_charge_soc, state.charging_power) == (
        True,
        70,
        20,
    )


async def test_all_null_candidate_values_leave_state_unavailable(
    hass: HomeAssistant,
) -> None:
    """Null values from every candidate must not publish disabled controls."""
    entry = await _setup_entry(hass)
    coordinator = entry.runtime_data.coordinator

    with patch(
        "custom_components.sems.sems_api.SemsApi.getBatteryImmediateChargingStates",
        return_value={
            "47500": None,
            "47545": None,
            "47546": 75,
            "47603": 65,
        },
    ) as read_state:
        result = await coordinator._async_get_immediate_charging(_menu_batteries())

    assert read_state.call_count == 3
    assert result == {}


@pytest.mark.parametrize(
    "error",
    [
        OutOfRetries("state request exhausted"),
        SemsPermissionError("state request", "denied"),
        SemsRateLimitedError(retry_after=60),
    ],
)
async def test_request_error_ends_candidate_search(
    hass: HomeAssistant, error: Exception
) -> None:
    """An authorization or transport failure does not trigger fallback reads."""
    entry = await _setup_entry(hass)
    coordinator = entry.runtime_data.coordinator

    with patch(
        "custom_components.sems.sems_api.SemsApi.getBatteryImmediateChargingStates",
        side_effect=error,
    ) as read_state:
        result = await coordinator._async_get_immediate_charging(_menu_batteries())

    read_state.assert_called_once()
    assert result == {}


async def test_malformed_menu_falls_back_to_the_built_in_read(
    hass: HomeAssistant,
) -> None:
    """Without a complete menu the built-in IDs and addresses are used."""
    entry = await _setup_entry(hass)
    coordinator = entry.runtime_data.coordinator
    batteries = {
        INVERTER_SERIAL: {
            "1": _record(
                stop_charging=_function("47545", None),
                end_charge_soc=_function("47546", "b"),
            )
        }
    }

    with patch(
        "custom_components.sems.sems_api.SemsApi.getBatteryImmediateChargingStates",
        return_value={"47545": 1, "47546": 80, "47603": 10},
    ) as read_state:
        result = await coordinator._async_get_immediate_charging(batteries)

    read_state.assert_called_once_with(INVERTER_SERIAL, addr_func_map=None)
    state = result[INVERTER_SERIAL]
    assert (state.enabled, state.end_charge_soc, state.charging_power) == (
        True,
        80,
        10,
    )


async def test_state_without_candidate_addresses_is_skipped(
    hass: HomeAssistant,
) -> None:
    """A non-empty state with none of the candidate addresses is not accepted."""
    entry = await _setup_entry(hass)
    coordinator = entry.runtime_data.coordinator
    batteries = {
        INVERTER_SERIAL: {
            "1": _record(
                stop_charging=_function("47500", "s"),
                end_charge_soc=_function("47546", "b"),
                bat_immediate_charge_power=_function("47603", "c"),
            )
        }
    }
    responses = [
        {"unrelated": 1},
        {"47545": 1, "47546": 70, "47603": 20},
    ]

    with patch(
        "custom_components.sems.sems_api.SemsApi.getBatteryImmediateChargingStates",
        side_effect=responses,
    ) as read_state:
        result = await coordinator._async_get_immediate_charging(batteries)

    assert read_state.call_count == 2
    state = result[INVERTER_SERIAL]
    assert (state.enabled, state.end_charge_soc, state.charging_power) == (
        True,
        70,
        20,
    )


async def test_state_without_any_known_address_is_unavailable(
    hass: HomeAssistant,
) -> None:
    """When every candidate returns foreign state the inverter is left out."""
    entry = await _setup_entry(hass)
    coordinator = entry.runtime_data.coordinator

    with patch(
        "custom_components.sems.sems_api.SemsApi.getBatteryImmediateChargingStates",
        return_value={"unrelated": 1},
    ):
        result = await coordinator._async_get_immediate_charging(_menu_batteries())

    assert result == {}
