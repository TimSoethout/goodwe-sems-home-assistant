"""Tests for typed SEMS runtime records."""

from copy import deepcopy

import pytest
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.sems.models import (
    BatteryFunction,
    BatteryRecord,
    EvChargerRecord,
    HomeKitRecord,
    ImmediateChargingState,
    InverterRecord,
    SemsData,
    StationSnapshot,
)
from custom_components.sems.normalization import normalize_station_snapshot

from .fixtures import (
    MOCK_GET_DATA_ACTUAL_JSON,
    MOCK_GET_DATA_HOMEKIT_ACTUAL_JSON,
)


def test_inverter_record_exposes_typed_fields_and_payload_values() -> None:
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

    assert inverter.name == "Inverter"
    assert inverter.device_type == "INVERTER"
    assert inverter.firmware_version == "1.2"
    assert inverter.model_type == "GW"
    assert inverter.status == 1
    assert inverter.battery_count == 1
    assert inverter.value("status") == 1
    assert inverter.battery(0) == {"sn": "BAT1", "soc": 90}
    assert inverter.battery(-1) is None
    assert inverter.battery(1) is None
    assert inverter.as_dict() == payload


def test_battery_records_keep_control_metadata_typed() -> None:
    function = BatteryFunction(address="40330", id="80017")
    battery = BatteryRecord(
        name="BAT1",
        functions={"immediate_charge": function},
    )

    assert battery.name == "BAT1"
    assert battery.functions["immediate_charge"].address == "40330"
    assert battery.functions["immediate_charge"].id == "80017"


def test_immediate_charging_and_homekit_records() -> None:
    state = ImmediateChargingState(
        enabled=True,
        end_charge_soc=80,
        charging_power=2000,
    )
    homekit = HomeKitRecord.from_payload(
        {
            "sn": "METER1",
            "load": 123,
            "gridStatus": 1,
            "isSemsPlusFlow": True,
        }
    )

    assert state.enabled is True
    assert state.end_charge_soc == 80
    assert state.charging_power == 2000
    assert homekit.serial_number == "METER1"
    assert homekit.grid_status == 1
    assert homekit.is_sems_plus_flow is True
    assert homekit.value("load") == 123
    assert homekit.as_dict()["load"] == 123


def test_ev_charger_record_normalizes_optional_payload_sections() -> None:
    charger = EvChargerRecord.from_payload(
        "EV1",
        {
            "name": "Wallbox",
            "subtype": "HCA",
            "mode_info": {"chargeMode": 1},
            "detail": {"currentLimit": 16},
            "charge_log": {"workStu": 6},
            "factors": {"volt": {"value": 230, "unit": "V"}},
            "unavailable_sources": {"detail"},
            "charging_power": 7200,
        },
    )

    assert charger.name == "Wallbox"
    assert charger.subtype == "HCA"
    assert charger.mode_info["chargeMode"] == 1
    assert charger.detail["currentLimit"] == 16
    assert charger.charge_log["workStu"] == 6
    assert charger.factors["volt"]["value"] == 230
    assert charger.unavailable_sources == {"detail"}
    assert charger.charging_power == 7200


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (False, False),
        (True, True),
        (0, False),
        (1, True),
        (0.0, False),
        (1.0, True),
        (" 0 ", False),
        ("false", False),
        ("OFF", False),
        ("1", True),
        ("true", True),
        ("on", True),
        ("unknown", None),
        (2, None),
        (None, None),
    ],
)
def test_ev_charger_record_normalizes_detail_booleans(
    value: object, expected: bool | None
) -> None:
    """Known API boolean representations use explicit values."""
    charger = EvChargerRecord.from_payload(
        "EV1", {"detail": {"phaseSwitch": value}}
    )

    assert charger.detail_boolean("phaseSwitch") is expected


def test_sems_data_adapts_plain_payloads_and_resolves_sensor_values() -> None:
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


def test_sems_data_accepts_typed_and_malformed_optional_records() -> None:
    inverter = InverterRecord(
        serial_number="INV1",
        payload={"status": 1},
    )
    battery = BatteryRecord(
        name="BAT1",
        functions={"immediate_charge": BatteryFunction(address="40330", id="80017")},
    )
    state = ImmediateChargingState(enabled=True)
    homekit = HomeKitRecord.from_payload({"sn": "METER1", "load": 123})
    charger = EvChargerRecord.from_payload(
        "EV1",
        {"name": "Wallbox", "detail": {}},
    )
    data = SemsData(
        inverters={"INV1": inverter},
        batteries={"INV1": {"cabinet": battery}},
        immediate_charging={"INV1": state},
        homekit=homekit,
        ev_chargers={"EV1": charger},
    )

    assert data.inverter("INV1") is inverter
    assert data.battery("INV1", "cabinet") is battery
    assert data.immediate_charging_state("INV1") is state
    assert data.ev_charger("EV1") is charger
    assert data.value_at(["INV1", "status"]) == 1
    assert data.value_at(["INV1", "more_batterys", "0", "soc"]) is None
    assert data.value_at(["INV1", "status", "extra"]) is None

    typed_battery_functions = SemsData(
        inverters={},
        batteries={
            "INV1": {
                "cabinet": {
                    "name": "BAT1",
                    "functions": {
                        "immediate_charge": BatteryFunction(address="40330", id="80017")
                    },
                }
            }
        },
    )
    battery = typed_battery_functions.battery("INV1", "cabinet")
    assert battery is not None
    assert battery.functions["immediate_charge"].address == "40330"

    malformed = SemsData(
        inverters={"BAD": object()},  # type: ignore[dict-item]
        batteries={"INV1": {"bad": object()}},  # type: ignore[dict-item]
        immediate_charging={"INV1": object()},  # type: ignore[dict-item]
        ev_chargers={"EV1": object()},  # type: ignore[dict-item]
    )
    assert malformed.inverter("BAD") is None
    assert malformed.battery("INV1", "bad") is None
    assert malformed.immediate_charging_state("INV1") is None
    assert malformed.ev_charger("EV1") is None

    empty = SemsData(inverters={})
    assert empty.battery("INV1", "cabinet") is None
    assert empty.immediate_charging_state("INV1") is None
    assert empty.ev_charger("EV1") is None
    assert empty.value_at(["INV1", "status"]) is None


def test_station_snapshot_accepts_captured_single_inverter_payload() -> None:
    payload = deepcopy(MOCK_GET_DATA_ACTUAL_JSON["data"])
    original_payload = deepcopy(payload)
    inverter_sn = payload["inverter"][0]["invert_full"]["sn"]

    snapshot = normalize_station_snapshot(
        payload,
        "12345678-1234-5678-9abc-123456789abc",
        lambda current_sn: current_sn,
    )

    assert isinstance(snapshot, StationSnapshot)
    assert snapshot.sems_data is snapshot.data
    assert snapshot.station_id == "12345678-1234-5678-9abc-123456789abc"
    assert snapshot.inverter(inverter_sn) is not None
    assert snapshot.inverter(inverter_sn).value("sn") == inverter_sn
    assert snapshot.currency == "EUR"
    assert snapshot.value_at([inverter_sn, "sn"]) == inverter_sn
    assert snapshot.to_legacy_payload() == original_payload
    assert snapshot.as_legacy_payload() == original_payload

    isolated = snapshot.as_legacy_payload()
    isolated["kpi"]["currency"] = "CHANGED"
    assert snapshot.currency == "EUR"


def test_station_snapshot_accepts_captured_homekit_payload() -> None:
    payload = deepcopy(MOCK_GET_DATA_HOMEKIT_ACTUAL_JSON)
    original_payload = deepcopy(payload)

    snapshot = StationSnapshot.from_legacy_payload(
        payload,
        "12345678-1234-5678-9abc-123456789abc",
        lambda current_sn: current_sn,
    )

    assert snapshot.homekit is not None
    assert (
        snapshot.homekit.serial_number
        == "12345678-1234-5678-9abc-123456789abc-powerflow"
    )
    assert snapshot.to_legacy_payload() == original_payload


def test_station_snapshot_preserves_partial_availability_and_source_payload() -> None:
    payload = {
        "inverter": [
            {
                "invert_full": {
                    "sn": "INV1",
                    "name": "Inverter",
                    "etotal": 42,
                }
            }
        ],
        "kpi": {"currency": "EUR", "total_power": 42},
        "hasPowerflow": True,
        "powerflow": {"sn": "METER1", "load": 1351},
        "ev_chargers": {
            "EV1": {
                "sn": "EV1",
                "name": "Wallbox",
                "unavailable_sources": ["telemetry", "detail"],
            }
        },
        "unavailable_data_sources": {
            "inverters": {"INV1": frozenset({"telemetry", "cabinets"})},
            "homekit": frozenset({"statistics"}),
        },
    }
    original_payload = deepcopy(payload)

    snapshot = normalize_station_snapshot(
        payload,
        "12345678-1234-5678-9abc-123456789abc",
        lambda current_sn: current_sn,
    )

    assert snapshot.inverter("INV1") is not None
    assert snapshot.inverter("INV1").value("etotal") == 42
    assert snapshot.currency == "EUR"
    assert snapshot.homekit is not None
    assert snapshot.homekit.value("load") == 1351
    assert snapshot.unavailable_inverter_sources == {"INV1": {"telemetry", "cabinets"}}
    assert snapshot.unavailable_homekit_sources == {"statistics"}
    charger = snapshot.ev_charger("EV1")
    assert charger is not None
    assert charger.unavailable_sources == {"telemetry", "detail"}
    assert snapshot.to_legacy_payload() == original_payload
    assert payload == original_payload


def test_station_snapshot_rejects_invalid_payloads() -> None:
    with pytest.raises(UpdateFailed, match="invalid station data"):
        normalize_station_snapshot(
            [],
            "12345678-1234-5678-9abc-123456789abc",
            lambda current_sn: current_sn,
        )


def test_station_snapshot_exposes_enriched_runtime_fields() -> None:
    snapshot = StationSnapshot(
        station_id="station-1",
        data=SemsData(
            inverters={"INV1": {"sn": "INV1", "status": 1}},
            batteries={
                "INV1": {
                    "cabinet": {
                        "name": "BAT1",
                        "functions": {
                            "immediate_charge": {
                                "address": "40330",
                                "id": "80017",
                            }
                        },
                    }
                }
            },
            battery_cabinets=(),
            battery_storage_supported=True,
            immediate_charging={
                "INV1": {
                    "enabled": True,
                    "end_charge_soc": 80,
                    "charging_power": 2000,
                }
            },
            ev_chargers={"EV1": {"sn": "EV1", "name": "Wallbox"}},
            unavailable_inverter_sources={"INV1": {"telemetry"}},
            unavailable_homekit_sources={"statistics"},
        ),
        legacy_payload={"inverter": []},
    )

    assert snapshot.battery("INV1", "cabinet") is not None
    assert snapshot.immediate_charging_state("INV1").enabled is True
    assert snapshot.ev_charger("EV1") is not None
    assert snapshot.battery_storage_supported is True
    assert snapshot.unavailable_inverter_sources == {"INV1": {"telemetry"}}
    assert snapshot.unavailable_homekit_sources == {"statistics"}
