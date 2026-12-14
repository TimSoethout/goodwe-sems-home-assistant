"""Normalize SEMS station responses and battery capabilities."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from homeassistant.helpers.update_coordinator import UpdateFailed

from .const import GOODWE_SPELLING, homekit_station_serial
from .models import (
    BatteryCabinet,
    BatteryFunction,
    BatteryRecord,
    EvChargerRecord,
    HomeKitRecord,
    InverterRecord,
    SemsData,
    StationSnapshot,
)

_LOGGER: logging.Logger = logging.getLogger(__package__)

_IMMEDIATE_CHARGING_FUNCTION_KEYS = {
    "immediate_charge",
    "stop_charging",
    "end_charge_soc",
    "bat_immediate_charge_power",
}

_ENERGY_STATISTICS_CHART_KEYS = {
    "sum",
    "buy",
    "sell",
    "selfUseOfPv",
    "consumptionOfLoad",
    "charge",
    "disCharge",
    "gensetGen",
    "microGridGen",
}


def normalize_energy_statistics_charts(
    charts: dict[str, Any], inverter_capacity_kw: float | None
) -> dict[str, Any]:
    """Convert daily chart fields from Wh when they exceed inverter capacity."""
    if not inverter_capacity_kw or inverter_capacity_kw <= 0:
        return charts.copy()

    max_daily_energy_kwh = inverter_capacity_kw * 24
    normalized = charts.copy()
    for key in _ENERGY_STATISTICS_CHART_KEYS:
        value = normalized.get(key)
        if (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and value > max_daily_energy_kwh
        ):
            normalized[key] = value / 1000
            _LOGGER.debug(
                "Normalized SEMS chart field %s from %s Wh to %s kWh",
                key,
                value,
                normalized[key],
            )
    return normalized


def normalize_unavailable_sources(
    data_result: dict[str, Any],
) -> tuple[dict[str, set[str]], set[str]]:
    """Normalize and validate optional source availability."""
    unavailable = data_result.get("unavailable_data_sources", {})
    if not isinstance(unavailable, dict):
        raise UpdateFailed("Error communicating with API: invalid source status.")

    raw_inverter_sources = unavailable.get("inverters", {})
    raw_homekit_sources = unavailable.get("homekit", set())
    if not isinstance(raw_inverter_sources, dict) or not isinstance(
        raw_homekit_sources, (set, frozenset)
    ):
        raise UpdateFailed("Error communicating with API: invalid source status.")

    inverter_sources: dict[str, set[str]] = {}
    for serial_number, sources in raw_inverter_sources.items():
        valid_sources = isinstance(sources, (set, frozenset)) and all(
            isinstance(source, str) for source in sources
        )
        if not isinstance(serial_number, str) or not valid_sources:
            raise UpdateFailed("Error communicating with API: invalid source status.")
        inverter_sources[serial_number] = set(sources)
    if any(not isinstance(source, str) for source in raw_homekit_sources):
        raise UpdateFailed("Error communicating with API: invalid source status.")
    return inverter_sources, set(raw_homekit_sources)


def normalize_inverters(
    data_result: dict[str, Any],
) -> dict[str, InverterRecord]:
    """Normalize valid inverter records and skip malformed optional entries."""
    raw_inverters = data_result.get("inverter")
    if raw_inverters is None:
        raw_inverters = []
    if not isinstance(raw_inverters, list):
        raise UpdateFailed(
            "Error communicating with API: invalid inverter data. See debug logs."
        )

    inverters: dict[str, InverterRecord] = {}
    for inverter in raw_inverters:
        if not isinstance(inverter, dict):
            continue
        invert_full = inverter.get("invert_full")
        if not isinstance(invert_full, dict):
            continue
        serial_number = invert_full.get("sn")
        if isinstance(serial_number, str):
            inverters[serial_number] = InverterRecord.from_payload(
                serial_number, invert_full
            )
    return inverters


def normalize_cabinet_index(value: Any) -> int:
    """Normalize a cabinet index to the API method's integer contract."""
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            pass
    return 0


def normalize_battery_cabinets(
    data_result: dict[str, Any],
) -> tuple[BatteryCabinet, ...]:
    """Normalize prefetched battery cabinet discovery data."""
    sources = data_result.get("_energy_storage_cabinets")
    if not isinstance(sources, dict):
        return ()

    cabinets: list[BatteryCabinet] = []
    for serial_number, records in sources.items():
        if not isinstance(serial_number, str) or not isinstance(records, list):
            continue
        for record in records:
            if not isinstance(record, dict):
                continue
            cabinet_id = record.get("translateCode")
            if not isinstance(cabinet_id, str):
                continue
            cabinet_name = record.get("name")
            is_connected = record.get("isConnected")
            cabinets.append(
                BatteryCabinet(
                    serial_number=serial_number,
                    index=normalize_cabinet_index(record.get("no")),
                    cabinet_id=cabinet_id,
                    name=cabinet_name if isinstance(cabinet_name, str) else "",
                    is_connected=(
                        is_connected if isinstance(is_connected, bool) else None
                    ),
                )
            )
    return tuple(cabinets)


def normalize_homekit(
    data_result: dict[str, Any],
    inverters: dict[str, InverterRecord],
    kpi: dict[str, Any],
    station_id: str,
    registered_homekit_sn: Callable[[str | None], str | None],
) -> HomeKitRecord | None:
    """Normalize optional HomeKit/power-flow data."""
    if not data_result.get("hasPowerflow"):
        return None

    powerflow = data_result.get("powerflow")
    powerflow = dict(powerflow) if isinstance(powerflow, dict) else {}
    has_energy_statistics = bool(
        data_result.get(GOODWE_SPELLING.hasEnergyStatisticsCharts)
    )
    if has_energy_statistics:
        charts = data_result.get(GOODWE_SPELLING.energyStatisticsCharts)
        charts = charts if isinstance(charts, dict) else {}
        capacities = [
            float(inverter.value("capacity"))
            for inverter in inverters.values()
            if isinstance(inverter.value("capacity"), (int, float))
            and not isinstance(inverter.value("capacity"), bool)
        ]
        charts = normalize_energy_statistics_charts(
            charts,
            sum(capacities) if capacities else None,
        )
        totals = data_result.get(GOODWE_SPELLING.energyStatisticsTotals)
        totals = totals if isinstance(totals, dict) else {}
        powerflow = {
            **powerflow,
            **{f"Charts_{key}": value for key, value in charts.items()},
            **{f"Totals_{key}": value for key, value in totals.items()},
        }

    powerflow[GOODWE_SPELLING.hasEnergyStatisticsCharts] = has_energy_statistics
    homekit_data = data_result.get(GOODWE_SPELLING.homeKit)
    homekit_data = homekit_data if isinstance(homekit_data, dict) else powerflow
    homekit_serial = homekit_data.get("sn")
    if not isinstance(homekit_serial, str):
        homekit_serial = None
    if GOODWE_SPELLING.homeKit not in data_result:
        homekit_serial = registered_homekit_sn(homekit_serial) or homekit_serial
    if homekit_serial is None:
        homekit_serial = homekit_station_serial(station_id)
    powerflow["sn"] = homekit_serial
    powerflow["all_time_generation"] = kpi.get("total_power")
    return HomeKitRecord.from_payload(powerflow)


def normalize_station_data(
    data_result: Any,
    station_id: str,
    registered_homekit_sn: Callable[[str | None], str | None],
) -> SemsData:
    """Validate and normalize the API envelope at the coordinator boundary."""
    if not isinstance(data_result, dict):
        raise UpdateFailed("Error communicating with API: invalid station data.")

    inverters = normalize_inverters(data_result)
    unavailable_inverters, unavailable_homekit = normalize_unavailable_sources(
        data_result
    )
    kpi = data_result.get("kpi")
    kpi = kpi if isinstance(kpi, dict) else {}
    currency = kpi.get("currency")
    currency = currency if isinstance(currency, str) else None
    battery_cabinets = normalize_battery_cabinets(data_result)
    info = data_result.get("info")
    battery_storage_supported = (
        isinstance(info, dict) and info.get("is_stored") is True
    ) or isinstance(data_result.get("_energy_storage_cabinets"), dict)
    ev_chargers = data_result.get("ev_chargers")
    normalized_ev_chargers: dict[str, EvChargerRecord] | None = None
    if isinstance(ev_chargers, dict):
        normalized_ev_chargers = {
            serial_number: EvChargerRecord.from_payload(serial_number, charger)
            for serial_number, charger in ev_chargers.items()
            if isinstance(serial_number, str) and isinstance(charger, dict)
        }
    homekit = normalize_homekit(
        data_result,
        inverters,
        kpi,
        station_id,
        registered_homekit_sn,
    )
    if not inverters and homekit is None:
        raise UpdateFailed("No data available from API")

    return SemsData(
        inverters=inverters,
        battery_cabinets=battery_cabinets,
        battery_storage_supported=battery_storage_supported,
        homekit=homekit,
        currency=currency,
        ev_chargers=normalized_ev_chargers,
        unavailable_inverter_sources=unavailable_inverters,
        unavailable_homekit_sources=unavailable_homekit,
    )


def normalize_station_snapshot(
    data_result: Any,
    station_id: str,
    registered_homekit_sn: Callable[[str | None], str | None],
) -> StationSnapshot:
    """Build a typed station snapshot while retaining the legacy envelope."""
    return StationSnapshot.from_payload(
        data_result,
        station_id,
        registered_homekit_sn,
    )


def parse_battery_menu(functions: dict[str, Any]) -> dict[str, BatteryFunction]:
    """Extract supported immediate-charging function metadata."""
    parsed: dict[str, BatteryFunction] = {}
    function_menus = functions.get("functionMenus")
    if not isinstance(function_menus, dict):
        return parsed
    children = function_menus.get("children")
    if not isinstance(children, list):
        return parsed
    for child in children:
        if not isinstance(child, dict):
            continue
        menu_functions = child.get("functions")
        if not isinstance(menu_functions, list):
            continue
        for function in menu_functions:
            if not isinstance(function, dict):
                continue
            function_key = function.get("translateKey")
            if (
                isinstance(function_key, str)
                and function_key in _IMMEDIATE_CHARGING_FUNCTION_KEYS
            ):
                parsed[function_key] = BatteryFunction(
                    address=function.get("address"),
                    id=function.get("id"),
                )
    return parsed


DEFAULT_IMMEDIATE_CHARGING_ADDRESSES = ("47545", "47546", "47603")


def normalize_immediate_charging_response(result: Any) -> dict[str, Any] | None:
    """Return the address-to-value state from a SEMS state response.

    The SEMS web API returns the state dictionary directly, while some callers
    keep the full ``{"data": {...}}`` envelope. Both shapes are accepted. A
    ``data: null`` envelope, a ``read_fail`` code, or an empty state is no state
    at all, so callers never mistake a failed read for a disabled function.
    """
    if not isinstance(result, dict):
        return None
    if "data" in result:
        result = result["data"]
        if not isinstance(result, dict):
            return None
    elif result.get("code") == "read_fail":
        return None
    return result or None


def immediate_charging_candidates(
    cabinets: dict[str, BatteryRecord],
) -> list[tuple[tuple[str, str, str], dict[str, str]]]:
    """Build the immediate-charging state reads from the function menu IDs.

    The function IDs differ between inverter models, so the state read uses the
    IDs from the battery function menu. One read is built per way of switching
    the function on or off (``stop_charging``, ``immediate_charge``), each with
    the end SoC and charging power functions.
    """
    candidates: list[tuple[tuple[str, str, str], dict[str, str]]] = []
    for cabinet in cabinets.values():
        for switch_key in ("stop_charging", "immediate_charge"):
            addresses: list[str] = []
            addr_func_map: dict[str, str] = {}
            for key in (switch_key, "end_charge_soc", "bat_immediate_charge_power"):
                function = cabinet.functions.get(key)
                if function is None:
                    break
                address = function.address
                function_id = function.id
                if not isinstance(address, str) or not isinstance(function_id, str):
                    break
                addresses.append(address)
                addr_func_map[address] = function_id
            else:
                candidate = (
                    (addresses[0], addresses[1], addresses[2]),
                    addr_func_map,
                )
                if candidate not in candidates:
                    candidates.append(candidate)
    return candidates


def parse_battery_functions(
    function_responses: dict[str, dict[str, dict[str, Any]]],
    battery_cabinets: tuple[BatteryCabinet, ...],
) -> dict[str, dict[str, BatteryRecord]] | None:
    """Build the typed battery capability shape from API function responses."""
    batteries: dict[str, dict[str, BatteryRecord]] = {}
    for serial_number, cabinets in function_responses.items():
        for cabinet_id, functions in cabinets.items():
            supported = parse_battery_menu(functions)
            if not supported:
                continue
            cabinet_name = next(
                (
                    cabinet.name
                    for cabinet in battery_cabinets
                    if cabinet.serial_number == serial_number
                    and cabinet.cabinet_id == cabinet_id
                ),
                "",
            )
            batteries.setdefault(serial_number, {})[cabinet_id] = BatteryRecord(
                name=cabinet_name,
                functions=supported,
            )
    return batteries or None
