"""Tests for typed runtime model records."""

import pytest

from custom_components.sems.models import (
    BatteryFunction,
    BatteryRecord,
    EvChargerRecord,
    HomeKitRecord,
    ImmediateChargingState,
    InverterBatteryRecord,
    InverterRecord,
    SemsData,
)


def test_inverter_and_nested_battery_records_are_mapping_compatible() -> None:
    nested_payload = {"sn": "BAT1", "soc": 90}
    nested = InverterBatteryRecord.from_payload(nested_payload)

    assert nested["sn"] == "BAT1"
    assert nested.value("soc") == 90
    nested["soc"] = 91
    assert nested_payload["soc"] == 91
    assert dict(nested) == nested_payload
    assert len(nested) == 2
    assert list(nested) == ["sn", "soc"]
    assert nested == {"sn": "BAT1", "soc": 91}
    del nested["sn"]
    assert "sn" not in nested

    payload = {
        "sn": "INV1",
        "name": "Inverter",
        "deviceType": "INVERTER",
        "firmwareversion": "1.2",
        "model_type": "GW",
        "status": 1,
        "battery_count": 1,
        "more_batterys": [{"sn": "BAT1", "soc": 90}],
    }
    inverter = InverterRecord.from_payload("INV1", payload)

    assert inverter["serial_number"] == "INV1"
    assert dict(inverter) == payload
    assert inverter.name == "Inverter"
    assert inverter.device_type == "INVERTER"
    assert inverter.firmware_version == "1.2"
    assert inverter.model_type == "GW"
    assert inverter.status == 1
    assert inverter.battery_count == 1
    assert inverter.battery(0) is not None
    assert inverter.battery(1) is None
    assert inverter.value("status") == 1
    assert inverter == payload

    inverter["status"] = 2
    assert payload["status"] == 2
    inverter["serial_number"] = "INV2"
    assert inverter.serial_number == "INV2"
    del inverter["status"]
    assert "status" not in inverter


def test_battery_and_immediate_charging_records() -> None:
    function = BatteryFunction(address="40330", id="80017")
    assert function["address"] == "40330"
    assert dict(function) == {"address": "40330", "id": "80017"}
    assert function == {"address": "40330", "id": "80017"}
    function["address"] = "40331"
    assert function.address == "40331"
    assert len(function) == 2
    assert list(function) == ["address", "id"]

    battery = BatteryRecord(name="BAT1", functions={"charge": function})
    assert battery["name"] == "BAT1"
    assert battery["functions"]["charge"] is function
    assert dict(battery)["name"] == "BAT1"
    assert battery == {"name": "BAT1", "functions": {"charge": function}}
    battery["name"] = "BAT2"
    assert battery.name == "BAT2"
    battery["functions"] = {"stop": BatteryFunction(address="40332", id="80018")}
    assert "stop" in battery.functions

    state_payload = {
        "enabled": True,
        "end_charge_soc": 80,
        "charging_power": 2000,
    }
    state = ImmediateChargingState.from_payload(state_payload)
    assert state.enabled is True
    assert state.end_charge_soc == 80
    assert state.charging_power == 2000
    assert dict(state) == state_payload
    assert state == state_payload
    state["enabled"] = False
    assert state_payload["enabled"] is False
    del state["enabled"]
    assert "enabled" not in state


def test_homekit_ev_and_station_record_adapters() -> None:
    homekit_payload = {
        "sn": "METER1",
        "load": 123,
        "pv": 456,
        "grid": -100,
        "battery": -50,
        "genset": 0,
        "soc": 75,
        "gridStatus": 1,
        "loadStatus": -1,
        "isSemsPlusFlow": True,
    }
    homekit = HomeKitRecord.from_payload(homekit_payload)
    assert homekit.serial_number == "METER1"
    assert homekit.is_sems_plus_flow is True
    assert homekit.load == 123
    assert homekit.pv == 456
    assert homekit.grid == -100
    assert homekit.battery == -50
    assert homekit.genset == 0
    assert homekit.soc == 75
    assert homekit.grid_status == 1
    assert homekit.load_status == -1
    assert homekit.value("load") == 123
    assert dict(homekit) == homekit_payload
    assert homekit == homekit_payload
    homekit["load"] = 124
    assert homekit_payload["load"] == 124
    del homekit["load"]
    assert "load" not in homekit

    ev_payload = {
        "sn": "EV1",
        "name": "Wallbox",
        "subtype": "HCA",
        "mode_info": {"productModel": "GW11K", "chargeMode": 1},
        "detail": {"chargeMode": 1, "currentLimit": 16},
        "charge_log": {"workStu": 6, "status": 1},
        "factors": {"volt": {"value": 230, "unit": "V"}},
        "unavailable_sources": {"detail"},
        "charging_power": 7200,
    }
    ev = EvChargerRecord.from_payload("EV1", ev_payload)
    assert ev.name == "Wallbox"
    assert ev.subtype == "HCA"
    assert ev.mode_info["chargeMode"] == 1
    assert ev.detail["currentLimit"] == 16
    assert ev.charge_log["workStu"] == 6
    assert ev.factors["volt"]["value"] == 230
    assert ev.unavailable_sources == {"detail"}
    assert ev.charging_power == 7200
    assert ev.value("name") == "Wallbox"
    assert dict(ev) == ev_payload
    assert ev == ev_payload
    ev["charging_power"] = 7300
    assert ev_payload["charging_power"] == 7300
    del ev["charging_power"]
    assert "charging_power" not in ev


def test_sems_data_normalizes_plain_payloads_and_resolves_values() -> None:
    data = SemsData(
        inverters={
            "INV1": {
                "sn": "INV1",
                "status": 1,
                "battery_count": 1,
                "more_batterys": [{"sn": "BAT1", "soc": 90}],
            }
        },
        batteries={
            "INV1": {
                "cabinet": {
                    "name": "BAT1",
                    "functions": {
                        "immediate_charge": {"address": "40330", "id": "80017"}
                    },
                }
            }
        },
        immediate_charging={
            "INV1": {
                "enabled": True,
                "end_charge_soc": 80,
                "charging_power": 2000,
            }
        },
        homekit={"sn": "METER1", "load": 123},
        ev_chargers={"EV1": {"sn": "EV1", "name": "Wallbox"}},
    )

    assert isinstance(data.inverter("INV1"), InverterRecord)
    assert isinstance(data.battery("INV1", "cabinet"), BatteryRecord)
    assert isinstance(data.immediate_charging_state("INV1"), ImmediateChargingState)
    assert isinstance(data.ev_charger("EV1"), EvChargerRecord)
    assert isinstance(data.homekit, HomeKitRecord)

    assert data.value_at([]) is None
    assert data.value_at(["load"]) == 123
    assert data.value_at(["INV1", "status"]) == 1
    assert data.value_at(["INV1", "more_batterys", 0, "soc"]) == 90
    assert data.value_at(["missing", "status"]) is None
    assert data.value_at(["INV1", "more_batterys", 1, "soc"]) is None
    assert data.value_at([1, "status"]) is None


def test_typed_records_cover_fallback_and_invalid_mapping_paths() -> None:
    nested = InverterBatteryRecord(payload={"soc": 90})
    assert nested.value("missing", "fallback") == "fallback"
    assert (nested == object()) is False

    inverter = InverterRecord(serial_number="INV1")
    assert inverter.name == "INV1"
    assert (inverter == object()) is False

    function = BatteryFunction(address=None, id=None)
    with pytest.raises(KeyError):
        function["missing"]  # type: ignore[index]
    with pytest.raises(KeyError):
        del function["address"]
    assert (function == object()) is False

    battery = BatteryRecord(name="BAT1", functions={})
    with pytest.raises(KeyError):
        battery["missing"]  # type: ignore[index]
    with pytest.raises(KeyError):
        battery["missing"] = "value"
    with pytest.raises(KeyError):
        del battery["name"]
    assert (battery == object()) is False

    state = ImmediateChargingState()
    assert state.enabled is False
    assert state.end_charge_soc == 0
    assert state.charging_power == 0
    assert (state == object()) is False

    homekit = HomeKitRecord()
    assert homekit.serial_number is None
    assert homekit.value("missing", "fallback") == "fallback"
    assert (homekit == object()) is False

    ev = EvChargerRecord(serial_number="EV1")
    assert ev.name == "EV1"
    assert ev.mode_info == {}
    assert ev.detail == {}
    assert ev.charge_log == {}
    assert ev.factors == {}
    assert ev.unavailable_sources == set()
    assert ev.charging_power is None
    assert (ev == object()) is False

    empty = SemsData(inverters={})
    assert empty.battery("INV1", "cabinet") is None
    assert empty.immediate_charging_state("INV1") is None
    assert empty.ev_charger("EV1") is None

    normalized = SemsData(
        inverters={
            "INV1": InverterRecord(
                serial_number="INV1",
                payload={"more_batterys": [{"sn": "BAT1", "soc": 90}]},
            )
        },
        batteries={"INV1": {"cabinet": BatteryRecord(name="BAT1", functions={})}},
        immediate_charging={"INV1": ImmediateChargingState()},
        homekit=HomeKitRecord(payload={"sn": "METER1", "load": 123}),
        ev_chargers={"EV1": EvChargerRecord(serial_number="EV1")},
    )
    assert normalized.inverter("INV1") is not None
    assert normalized.battery("INV1", "cabinet") is not None
    assert normalized.immediate_charging_state("INV1") is not None
    assert normalized.ev_charger("EV1") is not None
    assert normalized.value_at(["INV1", "more_batterys", "0", "soc"]) is None
    assert normalized.value_at(["INV1", "more_batterys", 0, 1]) is None
