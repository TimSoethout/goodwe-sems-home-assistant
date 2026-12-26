"""Typed runtime records for the SEMS integration."""

from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class RawStationData:
    """Raw endpoint state assembled for one station refresh."""

    devices: tuple[dict[str, Any], ...]
    flow: dict[str, Any]
    flow_unavailable: bool
    device_inventory_unavailable: bool


@dataclass(frozen=True, slots=True)
class ParsedDeviceRecord:
    """One parsed SEMS+ device and its source availability."""

    serial_number: str
    device_type: str
    data: dict[str, Any]
    unavailable_sources: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class ParsedStationData:
    """Parsed station devices before legacy-envelope assembly."""

    devices: tuple[ParsedDeviceRecord, ...]
    ev_chargers: dict[str, dict[str, Any]]
    unavailable_inverter_sources: dict[str, set[str]] = field(default_factory=dict)
    unavailable_homekit_sources: set[str] = field(default_factory=set)


@dataclass(frozen=True, slots=True)
class BatteryCabinet:
    """Normalized battery cabinet identity and discovery data."""

    serial_number: str
    index: int
    cabinet_id: str
    name: str
    is_connected: bool | None = None


@dataclass(frozen=True, slots=True)
class InverterRecord:
    """Typed access to one inverter and its mutable API payload."""

    serial_number: str
    payload: dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_payload(
        cls, serial_number: str, payload: Mapping[str, Any]
    ) -> InverterRecord:
        return cls(serial_number=serial_number, payload=dict(payload))

    @property
    def name(self) -> str:
        value = self.payload.get("name")
        return value if isinstance(value, str) else self.serial_number

    @property
    def device_type(self) -> str | None:
        value = self.payload.get("deviceType")
        return value if isinstance(value, str) else None

    @property
    def firmware_version(self) -> Any:
        return self.payload.get("firmwareversion")

    @property
    def model_type(self) -> Any:
        return self.payload.get("model_type")

    @property
    def status(self) -> Any:
        return self.payload.get("status")

    @property
    def battery_count(self) -> int | None:
        value = self.payload.get("battery_count")
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    def value(self, key: str, default: Any = None) -> Any:
        return self.payload.get(key, default)

    def battery(self, index: int) -> dict[str, Any] | None:
        batteries = self.payload.get("more_batterys")
        if not isinstance(batteries, list) or index < 0 or index >= len(batteries):
            return None
        battery = batteries[index]
        return battery if isinstance(battery, dict) else None

    def as_dict(self) -> dict[str, Any]:
        return dict(self.payload)


@dataclass(frozen=True, slots=True)
class BatteryFunction:
    """One supported battery control function."""

    address: Any = None
    id: Any = None


@dataclass(frozen=True, slots=True)
class BatteryRecord:
    """One normalized battery capability record."""

    name: str
    functions: dict[str, BatteryFunction] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ImmediateChargingState:
    """Immediate-battery-charging state."""

    enabled: bool = False
    end_charge_soc: Any = 0
    charging_power: Any = 0


@dataclass(frozen=True, slots=True)
class HomeKitRecord:
    """HomeKit/power-flow payload and its typed identity."""

    serial_number: str | None
    payload: dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> HomeKitRecord:
        serial_number = payload.get("sn")
        return cls(
            serial_number=(serial_number if isinstance(serial_number, str) else None),
            payload=dict(payload),
        )

    @property
    def is_sems_plus_flow(self) -> bool:
        return bool(self.payload.get("isSemsPlusFlow"))

    @property
    def grid_status(self) -> Any:
        return self.payload.get("gridStatus")

    @property
    def load_status(self) -> Any:
        return self.payload.get("loadStatus")

    def value(self, key: str, default: Any = None) -> Any:
        return self.payload.get(key, default)

    def as_dict(self) -> dict[str, Any]:
        return dict(self.payload)


@dataclass(frozen=True, slots=True)
class EvChargerRecord:
    """Typed EV charger runtime data."""

    serial_number: str
    name: str
    subtype: Any = None
    mode_info: dict[str, Any] = field(default_factory=dict)
    detail: dict[str, Any] = field(default_factory=dict)
    charge_log: dict[str, Any] = field(default_factory=dict)
    factors: dict[str, dict[str, Any]] = field(default_factory=dict)
    unavailable_sources: set[str] = field(default_factory=set)
    charging_power: Any = None
    payload: dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_payload(
        cls, serial_number: str, payload: Mapping[str, Any]
    ) -> EvChargerRecord:
        name = payload.get("name")
        mode_info = payload.get("mode_info")
        detail = payload.get("detail")
        charge_log = payload.get("charge_log")
        factors = payload.get("factors")
        unavailable = payload.get("unavailable_sources")
        payload_dict = dict(payload)
        if isinstance(unavailable, (set, frozenset, list, tuple)):
            unavailable_sources = {
                source for source in unavailable if isinstance(source, str)
            }
        else:
            unavailable_sources = set()
        return cls(
            serial_number=serial_number,
            name=name if isinstance(name, str) else serial_number,
            subtype=payload.get("subtype"),
            mode_info=mode_info if isinstance(mode_info, dict) else {},
            detail=detail if isinstance(detail, dict) else {},
            charge_log=charge_log if isinstance(charge_log, dict) else {},
            factors=factors if isinstance(factors, dict) else {},
            unavailable_sources=unavailable_sources,
            charging_power=payload.get("charging_power"),
            payload=payload_dict,
        )

    def as_dict(self) -> dict[str, Any]:
        return dict(self.payload)

    def detail_boolean(self, key: str) -> bool | None:
        """Return a detail value as a boolean when its representation is known."""
        value = self.detail.get(key)
        if isinstance(value, bool):
            return value
        if isinstance(value, int | float) and value in (0, 1):
            return bool(value)
        if not isinstance(value, str):
            return None
        normalized = value.strip().casefold()
        if normalized in ("1", "true", "on", "yes"):
            return True
        if normalized in ("0", "false", "off", "no"):
            return False
        return None


@dataclass(frozen=True, slots=True)
class SemsData:
    """Runtime SEMS data returned by the coordinator."""

    inverters: dict[str, InverterRecord]
    batteries: dict[str, dict[str, BatteryRecord]] | None = None
    battery_cabinets: tuple[BatteryCabinet, ...] = ()
    battery_storage_supported: bool = False
    immediate_charging: dict[str, ImmediateChargingState] | None = None
    homekit: HomeKitRecord | None = None
    currency: str | None = None
    ev_chargers: dict[str, EvChargerRecord] | None = None
    unavailable_inverter_sources: dict[str, set[str]] = field(default_factory=dict)
    unavailable_homekit_sources: set[str] = field(default_factory=set)

    def __post_init__(self) -> None:  # noqa: C901, PLR0912
        """Adapt existing mapping-shaped constructor inputs to typed records."""
        inverters: dict[str, InverterRecord] = {}
        for serial_number, inverter_record in self.inverters.items():
            if isinstance(inverter_record, InverterRecord):
                inverters[serial_number] = inverter_record
            elif isinstance(inverter_record, Mapping):
                inverters[serial_number] = InverterRecord.from_payload(
                    serial_number, inverter_record
                )
        object.__setattr__(self, "inverters", inverters)

        if self.batteries is not None:
            batteries: dict[str, dict[str, BatteryRecord]] = {}
            for serial_number, cabinet_records in self.batteries.items():
                normalized: dict[str, BatteryRecord] = {}
                for cabinet_id, battery_record in cabinet_records.items():
                    if isinstance(battery_record, BatteryRecord):
                        normalized[cabinet_id] = battery_record
                        continue
                    if not isinstance(battery_record, Mapping):
                        continue
                    raw_functions = battery_record.get("functions")
                    functions: dict[str, BatteryFunction] = {}
                    if isinstance(raw_functions, Mapping):
                        for function_name, function in raw_functions.items():
                            if isinstance(function, BatteryFunction):
                                functions[str(function_name)] = function
                            elif isinstance(function, Mapping):
                                functions[str(function_name)] = BatteryFunction(
                                    address=function.get("address"),
                                    id=function.get("id"),
                                )
                    name = battery_record.get("name")
                    normalized[cabinet_id] = BatteryRecord(
                        name=name if isinstance(name, str) else "",
                        functions=functions,
                    )
                batteries[serial_number] = normalized
            object.__setattr__(self, "batteries", batteries or None)

        if self.immediate_charging is not None:
            immediate: dict[str, ImmediateChargingState] = {}
            for serial_number, state_record in self.immediate_charging.items():
                if isinstance(state_record, ImmediateChargingState):
                    immediate[serial_number] = state_record
                elif isinstance(state_record, Mapping):
                    immediate[serial_number] = ImmediateChargingState(
                        enabled=bool(state_record.get("enabled", False)),
                        end_charge_soc=state_record.get("end_charge_soc", 0),
                        charging_power=state_record.get("charging_power", 0),
                    )
            object.__setattr__(self, "immediate_charging", immediate)

        if isinstance(self.homekit, Mapping):
            object.__setattr__(
                self, "homekit", HomeKitRecord.from_payload(self.homekit)
            )

        if self.ev_chargers is not None:
            ev_chargers: dict[str, EvChargerRecord] = {}
            for serial_number, charger_record in self.ev_chargers.items():
                if isinstance(charger_record, EvChargerRecord):
                    ev_chargers[serial_number] = charger_record
                elif isinstance(charger_record, Mapping):
                    ev_chargers[serial_number] = EvChargerRecord.from_payload(
                        serial_number, charger_record
                    )
            object.__setattr__(self, "ev_chargers", ev_chargers)

    def inverter(self, serial_number: str) -> InverterRecord | None:
        return self.inverters.get(serial_number)

    def battery(self, serial_number: str, cabinet_id: str) -> BatteryRecord | None:
        if self.batteries is None:
            return None
        return self.batteries.get(serial_number, {}).get(cabinet_id)

    def immediate_charging_state(
        self, serial_number: str
    ) -> ImmediateChargingState | None:
        if self.immediate_charging is None:
            return None
        return self.immediate_charging.get(serial_number)

    def ev_charger(self, serial_number: str) -> EvChargerRecord | None:
        if self.ev_chargers is None:
            return None
        return self.ev_chargers.get(serial_number)

    def value_at(self, path: list[str | int]) -> Any:
        """Resolve a sensor value at a legacy value path."""
        if not path:
            return None
        if len(path) == 1:
            field = path[0]
            if isinstance(field, str) and self.homekit is not None:
                return self.homekit.value(field)
            return None
        serial_number = path[0]
        if not isinstance(serial_number, str):
            return None
        inverter = self.inverter(serial_number)
        if inverter is None:
            return None
        if len(path) == 2:
            field = path[1]
            return inverter.value(str(field)) if isinstance(field, str) else None
        if len(path) == 4 and path[1] == "more_batterys":
            index = path[2]
            field = path[3]
            if not isinstance(index, int) or not isinstance(field, str):
                return None
            battery = inverter.battery(index)
            return battery.get(field) if battery is not None else None
        return None


@dataclass(frozen=True, slots=True)
class StationSnapshot:
    """Typed station state plus the legacy-compatible station payload."""

    station_id: str
    data: SemsData
    legacy_payload: dict[str, Any] = field(repr=False)

    @classmethod
    def from_payload(
        cls,
        payload: Any,
        station_id: str,
        registered_homekit_sn: Callable[[str | None], str | None],
    ) -> StationSnapshot:
        """Convert captured station data without changing its legacy envelope."""
        from .normalization import normalize_station_data

        if not isinstance(payload, dict):
            normalize_station_data(payload, station_id, registered_homekit_sn)
        legacy_payload = deepcopy(payload)
        data = normalize_station_data(payload, station_id, registered_homekit_sn)
        return cls(
            station_id=station_id,
            data=data,
            legacy_payload=legacy_payload,
        )

    @classmethod
    def from_legacy_payload(
        cls,
        payload: Any,
        station_id: str,
        registered_homekit_sn: Callable[[str | None], str | None],
    ) -> StationSnapshot:
        """Compatibility-name alias for converting a legacy station envelope."""
        return cls.from_payload(payload, station_id, registered_homekit_sn)

    @property
    def sems_data(self) -> SemsData:
        """Return the typed runtime state."""
        return self.data

    @property
    def inverters(self) -> dict[str, InverterRecord]:
        return self.data.inverters

    @property
    def batteries(self) -> dict[str, dict[str, BatteryRecord]] | None:
        return self.data.batteries

    @property
    def battery_cabinets(self) -> tuple[BatteryCabinet, ...]:
        return self.data.battery_cabinets

    @property
    def battery_storage_supported(self) -> bool:
        return self.data.battery_storage_supported

    @property
    def immediate_charging(
        self,
    ) -> dict[str, ImmediateChargingState] | None:
        return self.data.immediate_charging

    @property
    def ev_chargers(self) -> dict[str, EvChargerRecord] | None:
        return self.data.ev_chargers

    @property
    def unavailable_inverter_sources(self) -> dict[str, set[str]]:
        return self.data.unavailable_inverter_sources

    @property
    def unavailable_homekit_sources(self) -> set[str]:
        return self.data.unavailable_homekit_sources

    @property
    def homekit(self) -> HomeKitRecord | None:
        return self.data.homekit

    @property
    def currency(self) -> str | None:
        return self.data.currency

    def inverter(self, serial_number: str) -> InverterRecord | None:
        return self.data.inverter(serial_number)

    def battery(self, serial_number: str, cabinet_id: str) -> BatteryRecord | None:
        return self.data.battery(serial_number, cabinet_id)

    def immediate_charging_state(
        self, serial_number: str
    ) -> ImmediateChargingState | None:
        return self.data.immediate_charging_state(serial_number)

    def ev_charger(self, serial_number: str) -> EvChargerRecord | None:
        return self.data.ev_charger(serial_number)

    def value_at(self, path: list[str | int]) -> Any:
        return self.data.value_at(path)

    def as_legacy_payload(self) -> dict[str, Any]:
        """Return an isolated copy of the captured legacy-compatible shape."""
        return deepcopy(self.legacy_payload)

    def to_legacy_payload(self) -> dict[str, Any]:
        """Compatibility-name alias for the legacy station payload."""
        return self.as_legacy_payload()
