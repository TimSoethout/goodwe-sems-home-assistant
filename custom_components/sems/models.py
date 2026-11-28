"""Typed domain and adapter records for the SEMS integration."""

from collections.abc import Iterator, Mapping, MutableMapping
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
class InverterBatteryRecord(MutableMapping[str, Any]):
    """One battery nested in an inverter telemetry payload."""

    payload: dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> InverterBatteryRecord:
        """Create a record while preserving the mutable API payload."""
        payload_dict = payload if isinstance(payload, dict) else dict(payload)
        return cls(payload=payload_dict)

    def __getitem__(self, key: str) -> Any:
        return self.payload[key]

    def __setitem__(self, key: str, value: Any) -> None:
        self.payload[key] = value

    def __delitem__(self, key: str) -> None:
        del self.payload[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self.payload)

    def __len__(self) -> int:
        return len(self.payload)

    def __eq__(self, other: object) -> bool:
        if isinstance(other, Mapping):
            return dict(self.payload) == dict(other)
        return NotImplemented

    def value(self, key: str, default: Any = None) -> Any:
        """Return a battery field or the supplied default."""
        return self.payload.get(key, default)


@dataclass(frozen=True, slots=True)
class InverterRecord(MutableMapping[str, Any]):
    """Typed access record for one inverter and its telemetry payload."""

    serial_number: str
    payload: dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_payload(
        cls, serial_number: str, payload: Mapping[str, Any]
    ) -> InverterRecord:
        """Create a record while preserving the mutable API payload."""
        payload_dict = payload if isinstance(payload, dict) else dict(payload)
        return cls(serial_number, payload=payload_dict)

    def __getitem__(self, key: str) -> Any:
        if key == "serial_number":
            return self.serial_number
        return self.payload[key]

    def __setitem__(self, key: str, value: Any) -> None:
        if key == "serial_number":
            object.__setattr__(self, "serial_number", str(value))
            return
        self.payload[key] = value

    def __delitem__(self, key: str) -> None:
        del self.payload[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self.payload)

    def __len__(self) -> int:
        return len(self.payload)

    def __eq__(self, other: object) -> bool:
        if isinstance(other, Mapping):
            return dict(self.payload) == dict(other)
        return NotImplemented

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

    def value(self, key: str, default: Any = None) -> Any:
        """Return a typed record field or the supplied default."""
        return self.payload.get(key, default)

    def battery(self, index: int) -> InverterBatteryRecord | None:
        """Return one nested battery telemetry record."""
        batteries = self.payload.get("more_batterys")
        if not isinstance(batteries, list) or index >= len(batteries):
            return None
        battery = batteries[index]
        return (
            InverterBatteryRecord(payload=battery)
            if isinstance(battery, dict)
            else None
        )

    @property
    def battery_count(self) -> int | None:
        value = self.payload.get("battery_count")
        return value if isinstance(value, int) and not isinstance(value, bool) else None


@dataclass(frozen=True, slots=True)
class BatteryFunction(MutableMapping[str, Any]):
    """One supported battery control function."""

    address: Any = None
    id: Any = None

    def __getitem__(self, key: str) -> Any:
        if key == "address":
            return self.address
        if key == "id":
            return self.id
        raise KeyError(key)

    def __setitem__(self, key: str, value: Any) -> None:
        object.__setattr__(self, key, value)

    def __delitem__(self, key: str) -> None:
        raise KeyError(key)

    def __iter__(self) -> Iterator[str]:
        return iter(("address", "id"))

    def __len__(self) -> int:
        return 2

    def __eq__(self, other: object) -> bool:
        if isinstance(other, Mapping):
            return dict(self.items()) == dict(other)
        return NotImplemented


@dataclass(frozen=True, slots=True)
class BatteryRecord(MutableMapping[str, Any]):
    """Normalized battery capability record for one inverter cabinet."""

    name: str
    functions: dict[str, BatteryFunction]

    def __getitem__(self, key: str) -> Any:
        if key == "name":
            return self.name
        if key == "functions":
            return self.functions
        raise KeyError(key)

    def __setitem__(self, key: str, value: Any) -> None:
        if key == "name":
            object.__setattr__(self, "name", str(value))
        elif key == "functions" and isinstance(value, dict):
            object.__setattr__(self, "functions", value)
        else:
            raise KeyError(key)

    def __delitem__(self, key: str) -> None:
        raise KeyError(key)

    def __iter__(self) -> Iterator[str]:
        return iter(("name", "functions"))

    def __len__(self) -> int:
        return 2

    def __eq__(self, other: object) -> bool:
        if isinstance(other, Mapping):
            return dict(self.items()) == dict(other)
        return NotImplemented


@dataclass(frozen=True, slots=True)
class ImmediateChargingState(MutableMapping[str, Any]):
    """Typed immediate-battery-charging state."""

    payload: dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> ImmediateChargingState:
        """Create a state record while preserving the mutable payload."""
        payload_dict = payload if isinstance(payload, dict) else dict(payload)
        return cls(payload=payload_dict)

    @property
    def enabled(self) -> bool:
        return bool(self.payload.get("enabled", False))

    @property
    def end_charge_soc(self) -> Any:
        return self.payload.get("end_charge_soc", 0)

    @property
    def charging_power(self) -> Any:
        return self.payload.get("charging_power", 0)

    def __getitem__(self, key: str) -> Any:
        return self.payload[key]

    def __setitem__(self, key: str, value: Any) -> None:
        self.payload[key] = value

    def __delitem__(self, key: str) -> None:
        del self.payload[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self.payload)

    def __len__(self) -> int:
        return len(self.payload)

    def __eq__(self, other: object) -> bool:
        if isinstance(other, Mapping):
            return dict(self.payload) == dict(other)
        return NotImplemented


@dataclass(frozen=True, slots=True)
class HomeKitRecord(MutableMapping[str, Any]):
    """Typed HomeKit/power-flow runtime payload."""

    payload: dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> HomeKitRecord:
        """Create a record while preserving the mutable API payload."""
        payload_dict = payload if isinstance(payload, dict) else dict(payload)
        return cls(payload=payload_dict)

    @property
    def serial_number(self) -> str | None:
        value = self.payload.get("sn")
        return value if isinstance(value, str) else None

    @property
    def is_sems_plus_flow(self) -> bool:
        return bool(self.payload.get("isSemsPlusFlow"))

    @property
    def load(self) -> Any:
        return self.payload.get("load")

    @property
    def pv(self) -> Any:
        return self.payload.get("pv")

    @property
    def grid(self) -> Any:
        return self.payload.get("grid")

    @property
    def battery(self) -> Any:
        return self.payload.get("battery")

    @property
    def genset(self) -> Any:
        return self.payload.get("genset")

    @property
    def soc(self) -> Any:
        return self.payload.get("soc")

    @property
    def grid_status(self) -> Any:
        return self.payload.get("gridStatus")

    @property
    def load_status(self) -> Any:
        return self.payload.get("loadStatus")

    def value(self, key: str, default: Any = None) -> Any:
        """Return a HomeKit/power-flow field or the supplied default."""
        return self.payload.get(key, default)

    def __getitem__(self, key: str) -> Any:
        return self.payload[key]

    def __setitem__(self, key: str, value: Any) -> None:
        self.payload[key] = value

    def __delitem__(self, key: str) -> None:
        del self.payload[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self.payload)

    def __len__(self) -> int:
        return len(self.payload)

    def __eq__(self, other: object) -> bool:
        if isinstance(other, Mapping):
            return dict(self.payload) == dict(other)
        return NotImplemented


@dataclass(frozen=True, slots=True)
class EvChargerRecord(MutableMapping[str, Any]):
    """Typed EV charger runtime payload."""

    serial_number: str
    payload: dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_payload(
        cls, serial_number: str, payload: Mapping[str, Any]
    ) -> EvChargerRecord:
        """Create a record while preserving the mutable API payload."""
        payload_dict = payload if isinstance(payload, dict) else dict(payload)
        return cls(serial_number=serial_number, payload=payload_dict)

    @property
    def name(self) -> str:
        value = self.payload.get("name")
        return value if isinstance(value, str) else self.serial_number

    @property
    def subtype(self) -> Any:
        return self.payload.get("subtype")

    @property
    def mode_info(self) -> dict[str, Any]:
        value = self.payload.get("mode_info")
        return value if isinstance(value, dict) else {}

    @property
    def detail(self) -> dict[str, Any]:
        value = self.payload.get("detail")
        return value if isinstance(value, dict) else {}

    @property
    def charge_log(self) -> dict[str, Any]:
        value = self.payload.get("charge_log")
        return value if isinstance(value, dict) else {}

    @property
    def factors(self) -> dict[str, dict[str, Any]]:
        value = self.payload.get("factors")
        return value if isinstance(value, dict) else {}

    @property
    def unavailable_sources(self) -> set[str]:
        value = self.payload.get("unavailable_sources")
        return value if isinstance(value, set) else set()

    @property
    def charging_power(self) -> Any:
        return self.payload.get("charging_power")

    def value(self, key: str, default: Any = None) -> Any:
        """Return an EV charger field or the supplied default."""
        return self.payload.get(key, default)

    def __getitem__(self, key: str) -> Any:
        return self.payload[key]

    def __setitem__(self, key: str, value: Any) -> None:
        self.payload[key] = value

    def __delitem__(self, key: str) -> None:
        del self.payload[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self.payload)

    def __len__(self) -> int:
        return len(self.payload)

    def __eq__(self, other: object) -> bool:
        if isinstance(other, Mapping):
            return dict(self.payload) == dict(other)
        return NotImplemented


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

    def __post_init__(self) -> None:  # noqa: C901
        """Normalize mapping-compatible constructor inputs into runtime records."""
        inverters = {
            serial_number: (
                record
                if isinstance(record, InverterRecord)
                else InverterRecord.from_payload(serial_number, record)
                if isinstance(record, Mapping)
                else InverterRecord(serial_number)
            )
            for serial_number, record in self.inverters.items()
        }
        object.__setattr__(self, "inverters", inverters)

        if self.batteries is not None:
            batteries: dict[str, dict[str, BatteryRecord]] = {}
            for serial_number, cabinets in self.batteries.items():
                batteries[serial_number] = {}
                for cabinet_id, record in cabinets.items():
                    if isinstance(record, BatteryRecord):
                        batteries[serial_number][cabinet_id] = record
                        continue
                    if not isinstance(record, Mapping):
                        continue
                    name = record.get("name")
                    raw_functions = record.get("functions")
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
                    batteries[serial_number][cabinet_id] = BatteryRecord(
                        name=name if isinstance(name, str) else "",
                        functions=functions,
                    )
            object.__setattr__(self, "batteries", batteries or None)

        if self.immediate_charging is not None:
            immediate = {
                serial_number: (
                    record
                    if isinstance(record, ImmediateChargingState)
                    else ImmediateChargingState.from_payload(record)
                    if isinstance(record, Mapping)
                    else ImmediateChargingState()
                )
                for serial_number, record in self.immediate_charging.items()
            }
            object.__setattr__(self, "immediate_charging", immediate)

        if isinstance(self.homekit, Mapping) and not isinstance(
            self.homekit, HomeKitRecord
        ):
            object.__setattr__(
                self,
                "homekit",
                HomeKitRecord.from_payload(dict(self.homekit)),
            )

        if self.ev_chargers is not None:
            ev_chargers = {
                serial_number: (
                    record
                    if isinstance(record, EvChargerRecord)
                    else EvChargerRecord.from_payload(serial_number, record)
                    if isinstance(record, Mapping)
                    else EvChargerRecord(serial_number)
                )
                for serial_number, record in self.ev_chargers.items()
            }
            object.__setattr__(self, "ev_chargers", ev_chargers)

    def inverter(self, serial_number: str) -> InverterRecord | None:
        """Return a typed inverter record."""
        record = self.inverters.get(serial_number)
        return record if isinstance(record, InverterRecord) else None

    def battery(self, serial_number: str, cabinet_id: str) -> BatteryRecord | None:
        """Return a typed battery capability record."""
        if self.batteries is None:
            return None
        return self.batteries.get(serial_number, {}).get(cabinet_id)

    def immediate_charging_state(
        self, serial_number: str
    ) -> ImmediateChargingState | None:
        """Return typed immediate-charging state."""
        if self.immediate_charging is None:
            return None
        record = self.immediate_charging.get(serial_number)
        return (
            record
            if isinstance(record, ImmediateChargingState)
            else ImmediateChargingState.from_payload(record)
            if isinstance(record, Mapping)
            else None
        )

    def ev_charger(self, serial_number: str) -> EvChargerRecord | None:
        """Return a typed EV charger record."""
        if self.ev_chargers is None:
            return None
        record = self.ev_chargers.get(serial_number)
        if isinstance(record, EvChargerRecord):
            return record
        if isinstance(record, Mapping):
            return EvChargerRecord.from_payload(serial_number, record)
        return None

    def value_at(self, path: list[str | int]) -> Any:
        """Resolve a sensor value through typed runtime records."""
        if not path:
            return None
        if len(path) == 1:
            field = path[0]
            return (
                self.homekit.value(str(field))
                if isinstance(field, str) and isinstance(self.homekit, HomeKitRecord)
                else None
            )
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
            return battery.value(field) if battery is not None else None
        return None
