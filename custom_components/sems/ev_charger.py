"""GoodWe EV charger (e.g. HCA wallbox) entities controlled through SEMS+ Web."""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from homeassistant.components.number import NumberDeviceClass, NumberEntity, NumberMode
from homeassistant.components.select import SelectEntity
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    EntityCategory,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfFrequency,
    UnitOfPower,
    UnitOfRatio,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import SemsCoordinator
from .const import DOMAIN, parse_float, redact_sensitive_text
from .models import EvChargerRecord

_LOGGER = logging.getLogger(__name__)

# `chargeLog.workStu` values from the SEMS+ Web UI, as translated states.
EV_CHARGER_STATUS_LABELS = {
    0: "offline",
    2: "fault",
    6: "charging",
    8: "available",
    9: "maintenance",
    10: "available",
}
_EV_CHARGER_CHARGING_STATUS = 6

# SEMS+ charge modes, as listed by the Web UI mode selector (translated options).
EV_CHARGE_MODES = {0: "fast", 1: "pv", 2: "pv_battery"}

_MISSING_REFRESHES_BEFORE_RETIRE = 3


@dataclass(frozen=True, slots=True)
class DynamicEntityReconciliation:
    """Explicit contract for entities reconciled by a coordinator factory."""

    entities: tuple[Entity, ...]
    missing_refreshes_before_retire: int = _MISSING_REFRESHES_BEFORE_RETIRE


# Unit -> (device class, HA unit, state class) for dynamic factor sensors.
_UNIT_MAP: dict[str, tuple[SensorDeviceClass | None, str, SensorStateClass]] = {
    "w": (SensorDeviceClass.POWER, UnitOfPower.WATT, SensorStateClass.MEASUREMENT),
    "kw": (
        SensorDeviceClass.POWER,
        UnitOfPower.KILO_WATT,
        SensorStateClass.MEASUREMENT,
    ),
    "wh": (
        SensorDeviceClass.ENERGY,
        UnitOfEnergy.WATT_HOUR,
        SensorStateClass.TOTAL_INCREASING,
    ),
    "kwh": (
        SensorDeviceClass.ENERGY,
        UnitOfEnergy.KILO_WATT_HOUR,
        SensorStateClass.TOTAL_INCREASING,
    ),
    "v": (
        SensorDeviceClass.VOLTAGE,
        UnitOfElectricPotential.VOLT,
        SensorStateClass.MEASUREMENT,
    ),
    "a": (
        SensorDeviceClass.CURRENT,
        UnitOfElectricCurrent.AMPERE,
        SensorStateClass.MEASUREMENT,
    ),
    "hz": (
        SensorDeviceClass.FREQUENCY,
        UnitOfFrequency.HERTZ,
        SensorStateClass.MEASUREMENT,
    ),
    "℃": (
        SensorDeviceClass.TEMPERATURE,
        UnitOfTemperature.CELSIUS,
        SensorStateClass.MEASUREMENT,
    ),
    "°c": (
        SensorDeviceClass.TEMPERATURE,
        UnitOfTemperature.CELSIUS,
        SensorStateClass.MEASUREMENT,
    ),
    "%": (None, UnitOfRatio.PERCENTAGE, SensorStateClass.MEASUREMENT),
}


def device_info_for_ev_charger(
    serial_number: str, charger: EvChargerRecord | dict[str, Any]
) -> DeviceInfo:
    """Build device info for an EV charger."""
    mode_info = (
        charger.mode_info
        if isinstance(charger, EvChargerRecord)
        else (charger.get("mode_info") or {})
    )
    model = mode_info.get("productModel") or (
        charger.subtype
        if isinstance(charger, EvChargerRecord)
        else charger.get("subtype")
    )
    name = (
        charger.name
        if isinstance(charger, EvChargerRecord)
        else (charger.get("name") or serial_number)
    )
    return DeviceInfo(
        identifiers={(DOMAIN, serial_number)},
        name=f"EV Charger {name}",
        manufacturer="GoodWe",
        model=model or "EV Charger",
        serial_number=serial_number,
    )


def _factor_name(code: str, alias: str) -> str:
    """Return a readable entity name for a SEMS+ factor."""
    text = alias if alias and alias != code else code
    text = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text.replace(":", " "))
    return " ".join(part.capitalize() for part in re.split(r"[_\s-]+", text) if part)


def _ev_charger_record(
    serial_number: str, charger: EvChargerRecord | dict[str, Any]
) -> EvChargerRecord:
    """Adapt legacy dict-shaped test and compatibility data to a typed record."""
    if isinstance(charger, EvChargerRecord):
        return charger
    return EvChargerRecord.from_payload(serial_number, charger)


class _EvChargerEntity(CoordinatorEntity[SemsCoordinator]):
    """Base entity for an EV charger.

    `_sources` lists the SEMS+ requests the entity's state comes from; the
    entity is unavailable while any of them failed in the last refresh.
    """

    _attr_has_entity_name = True
    _sources: tuple[str, ...] = ()

    def __init__(
        self, coordinator: SemsCoordinator, serial_number: str, key: str
    ) -> None:
        super().__init__(coordinator)
        self.serial_number = serial_number
        self._attr_unique_id = f"{serial_number}-ev-{key}"
        self._attr_device_info = device_info_for_ev_charger(
            serial_number, self._charger
        )

    def reconcile_from(self, replacement: _EvChargerEntity) -> None:
        """Update stable entity metadata from a freshly constructed entity."""
        self._sources = replacement._sources
        self._attr_device_info = replacement._attr_device_info
        for attr in (
            "_attr_name",
            "_attr_translation_key",
            "_attr_options",
            "_attr_native_unit_of_measurement",
            "_attr_native_min_value",
            "_attr_native_max_value",
            "_attr_native_step",
            "_attr_device_class",
            "_attr_state_class",
            "_attr_icon",
        ):
            if hasattr(replacement, attr):
                setattr(self, attr, getattr(replacement, attr))

    @property
    def _charger(self) -> EvChargerRecord:
        raw = (self.coordinator.data.ev_chargers or {}).get(self.serial_number)
        if raw is None:
            return EvChargerRecord(
                serial_number=self.serial_number, name=self.serial_number
            )
        return _ev_charger_record(self.serial_number, raw)

    @property
    def available(self) -> bool:
        """Return False when the charger or one of its data sources is missing."""
        charger = self._charger
        raw = (self.coordinator.data.ev_chargers or {}).get(self.serial_number)
        return (
            super().available
            and raw is not None
            and not set(self._sources) & charger.unavailable_sources
        )

    @property
    def _work_status(self) -> int | None:
        value = self._charger.charge_log.get("workStu")
        if value is None:
            return None
        try:
            return int(value)
        except TypeError, ValueError:
            return None

    @property
    def _mode(self) -> int | None:
        # The current mode is reported by ev-charger/detail; fall back to the
        # mode settings response for older data.
        for source in ("detail", "mode_info"):
            source_payload = (
                self._charger.detail if source == "detail" else self._charger.mode_info
            )
            value = source_payload.get("chargeMode")
            if value is None:
                continue
            try:
                return int(value)
            except TypeError, ValueError:
                continue
        return None

    async def _async_command(
        self, method: Any, *args: Any, require_charge_mode: bool = False
    ) -> None:
        product_model = self._charger.mode_info.get("productModel")
        if not product_model:
            raise HomeAssistantError(
                f"Unable to control {redact_sensitive_text(self.entity_id or 'EV charger')}: charger model is unknown"
            )
        if require_charge_mode:
            mode = self._mode
            if mode is None:
                raise HomeAssistantError(
                    f"Unable to control {redact_sensitive_text(self.entity_id or 'EV charger')}: charge mode is unknown"
                )
            args = (mode, *args)
        await self.coordinator.async_control(
            method,
            self.coordinator.station_id,
            self.serial_number,
            product_model,
            *args,
        )
        await self.coordinator.async_request_refresh()


class EvChargerStatusSensor(_EvChargerEntity, SensorEntity):
    """Charger working status (available, charging, fault, ...)."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = sorted({*EV_CHARGER_STATUS_LABELS.values(), "unknown"})
    _attr_translation_key = "ev_status"
    _sources = ("last_charge",)

    def __init__(self, coordinator: SemsCoordinator, serial_number: str) -> None:
        super().__init__(coordinator, serial_number, "status")

    @property
    def native_value(self) -> str | None:
        status = self._work_status
        if status is None:
            return None
        return EV_CHARGER_STATUS_LABELS.get(status, "unknown")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        charge_log = self._charger.charge_log
        attributes = {
            "work_status_code": charge_log.get("workStu"),
            "plug_status_code": charge_log.get("status"),
        }
        for source, target in (
            ("chargeStartTime", "last_session_start"),
            ("chargeEndTime", "last_session_end"),
            ("chargeEndCauseDetail", "last_session_end_reason"),
        ):
            if charge_log.get(source) not in (None, ""):
                attributes[target] = charge_log[source]
        return attributes


class EvChargerPlugSensor(_EvChargerEntity, SensorEntity):
    """Whether a vehicle is plugged in (`chargeLog.status`, 0 = unplugged)."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_icon = "mdi:ev-plug-type2"
    _attr_translation_key = "ev_plug"
    _sources = ("last_charge",)

    def __init__(self, coordinator: SemsCoordinator, serial_number: str) -> None:
        super().__init__(coordinator, serial_number, "plug")
        self._attr_options = ["connected", "disconnected"]

    @property
    def native_value(self) -> str | None:
        status = self._charger.charge_log.get("status")
        if status is None:
            return None
        try:
            return "connected" if int(status) else "disconnected"
        except TypeError, ValueError:
            return None


class EvChargerPowerSensor(_EvChargerEntity, SensorEntity):
    """Live charging power from the station power flow (`pEvChar`)."""

    _attr_device_class = SensorDeviceClass.POWER
    _attr_native_unit_of_measurement = UnitOfPower.WATT
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_translation_key = "ev_charging_power"
    _sources = ("flow",)

    def __init__(self, coordinator: SemsCoordinator, serial_number: str) -> None:
        super().__init__(coordinator, serial_number, "charging-power")

    @property
    def native_value(self) -> float | None:
        return parse_float(self._charger.charging_power)


# Last session values (`chargeLog`): field -> (translation key, unit, class, state).
# They are replaced by the next session, so energies have no state class: a
# counter state class would build misleading long-term statistics.
EV_CHARGER_SESSION_SENSORS: dict[
    str, tuple[str, str | None, SensorDeviceClass | None, SensorStateClass | None]
] = {
    "currentChargeQuantity": (
        "ev_session_energy",
        UnitOfEnergy.KILO_WATT_HOUR,
        SensorDeviceClass.ENERGY,
        None,
    ),
    "greenElec": (
        "ev_session_pv_energy",
        UnitOfEnergy.KILO_WATT_HOUR,
        SensorDeviceClass.ENERGY,
        None,
    ),
    "purElec": (
        "ev_session_grid_energy",
        UnitOfEnergy.KILO_WATT_HOUR,
        SensorDeviceClass.ENERGY,
        None,
    ),
    "averCharP": (
        "ev_session_average_power",
        UnitOfPower.KILO_WATT,
        SensorDeviceClass.POWER,
        SensorStateClass.MEASUREMENT,
    ),
    "maxCharP": (
        "ev_session_max_power",
        UnitOfPower.KILO_WATT,
        SensorDeviceClass.POWER,
        SensorStateClass.MEASUREMENT,
    ),
    "chargeTimeLength": (
        "ev_session_duration",
        UnitOfTime.MINUTES,
        SensorDeviceClass.DURATION,
        SensorStateClass.MEASUREMENT,
    ),
    "mileage": ("ev_session_range_added", None, None, SensorStateClass.MEASUREMENT),
}


class EvChargerSessionSensor(_EvChargerEntity, SensorEntity):
    """A value of the last charging session."""

    _sources = ("last_charge",)

    def __init__(
        self, coordinator: SemsCoordinator, serial_number: str, field: str
    ) -> None:
        super().__init__(coordinator, serial_number, f"session-{field}")
        self._field = field
        key, unit, device_class, state_class = EV_CHARGER_SESSION_SENSORS[field]
        self._attr_translation_key = key
        self._attr_native_unit_of_measurement = unit
        self._attr_device_class = device_class
        self._attr_state_class = state_class

    @property
    def native_value(self) -> float | None:
        value = self._charger.charge_log.get(self._field)
        return parse_float(value)


class EvChargerFactorSensor(_EvChargerEntity, SensorEntity):
    """Numeric SEMS+ telemetry/telecounting value of a charger."""

    def __init__(
        self,
        coordinator: SemsCoordinator,
        serial_number: str,
        code: str,
        factor: dict[str, Any],
    ) -> None:
        super().__init__(coordinator, serial_number, code)
        self._code = code
        # Names come from SEMS+ factor aliases, so they can't be translated.
        self._attr_name = _factor_name(code, factor.get("alias", code))
        if source := factor.get("source"):
            self._sources = (source,)
        unit = str(factor.get("unit") or "").strip()
        self._initial_unit = unit
        if mapped := _UNIT_MAP.get(unit.lower()):
            device_class, native_unit, state_class = mapped
            self._attr_device_class = device_class
            self._attr_native_unit_of_measurement = native_unit
            self._attr_state_class = state_class
        elif unit:
            self._attr_native_unit_of_measurement = unit

    @property
    def _live_unit(self) -> str:
        factor = self._charger.factors.get(self._code)
        if factor is None:
            return self._initial_unit
        return str(factor.get("unit") or "").strip()

    @property
    def device_class(self) -> SensorDeviceClass | None:
        if mapped := _UNIT_MAP.get(self._live_unit.lower()):
            return mapped[0]
        return None

    @property
    def native_unit_of_measurement(self) -> str | None:
        unit = self._live_unit
        if mapped := _UNIT_MAP.get(unit.lower()):
            return mapped[1]
        return unit or None

    @property
    def state_class(self) -> SensorStateClass | None:
        if mapped := _UNIT_MAP.get(self._live_unit.lower()):
            return mapped[2]
        return None

    @property
    def native_value(self) -> float | None:
        factor = self._charger.factors.get(self._code)
        return factor.get("value") if factor else None


class EvChargerChargingSwitch(_EvChargerEntity, SwitchEntity):
    """Start or stop charging (SEMS+ "Start charging" toggle)."""

    _attr_icon = "mdi:ev-station"
    _attr_translation_key = "ev_start_charging"
    _sources = ("last_charge", "mode_info")

    def __init__(self, coordinator: SemsCoordinator, serial_number: str) -> None:
        super().__init__(coordinator, serial_number, "charging")

    @property
    def is_on(self) -> bool | None:
        status = self._work_status
        return None if status is None else status == _EV_CHARGER_CHARGING_STATUS

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._async_command(
            self.coordinator.sems_api.startEvCharging,
            require_charge_mode=True,
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._async_command(
            self.coordinator.sems_api.stopEvCharging,
            require_charge_mode=True,
        )


class EvChargeModeSelect(_EvChargerEntity, SelectEntity):
    """Charge mode: fast, PV only, or PV and battery."""

    _attr_icon = "mdi:ev-plug-type2"
    _attr_translation_key = "ev_charge_mode"
    _sources = ("mode_info", "detail")

    def __init__(self, coordinator: SemsCoordinator, serial_number: str) -> None:
        super().__init__(coordinator, serial_number, "charge-mode")
        self._attr_options = list(EV_CHARGE_MODES.values())

    @property
    def current_option(self) -> str | None:
        mode = self._mode
        return None if mode is None else EV_CHARGE_MODES.get(mode)

    async def async_select_option(self, option: str) -> None:
        mode = next(key for key, value in EV_CHARGE_MODES.items() if value == option)
        await self._async_command(
            self.coordinator.sems_api.setEvChargeMode,
            mode,
            self._charger.detail,
        )


# "More Control" switches: detail field -> translation key (sent as 0/1 like
# the Web UI).
EV_CHARGER_CONFIG_SWITCHES = {
    # Main dashboard control in the Web UI, not a More Control setting.
    "chargedNow": "ev_plug_and_charge",
    "ensureMinimumChargingPower": "ev_min_charging_power",
    "gridControlLimitSwitch": "ev_grid_compliance_limit",
    "dynamicLoad": "ev_dynamic_load_management",
    "phaseSwitch": "ev_phase_switching",
    "lockChargingPlug": "ev_lock_charging_plug",
}

# "More Control" numbers: detail field -> (translation key, unit, SEMS range
# key, step).
EV_CHARGER_CONFIG_NUMBERS: dict[str, tuple[str, str, str | None, float]] = {
    "ratedMaxiChargePower": (
        "ev_output_power_limit",
        UnitOfPower.KILO_WATT,
        None,
        0.1,
    ),
    "buyPwrLimit": (
        "ev_max_import_power_limit",
        UnitOfPower.KILO_WATT,
        "Buy_Pwr_Limit",
        0.1,
    ),
    "gridControlLimitValue": (
        "ev_grid_compliance_limit_value",
        UnitOfPower.KILO_WATT,
        "Grid_Control_Limit_Value",
        0.1,
    ),
    "currentLimit": (
        "ev_dynamic_load_import_current_limit",
        UnitOfElectricCurrent.AMPERE,
        "charge_pile_dynamic_load_import_current_limit",
        1,
    ),
}


class EvChargerConfigSwitch(_EvChargerEntity, SwitchEntity):
    """Toggle one EV charger "More Control" setting."""

    _attr_entity_category: EntityCategory | None = EntityCategory.CONFIG
    _sources = ("mode_info", "detail")

    def __init__(
        self, coordinator: SemsCoordinator, serial_number: str, field: str
    ) -> None:
        super().__init__(coordinator, serial_number, f"config-{field}")
        self._field = field
        self._attr_translation_key = EV_CHARGER_CONFIG_SWITCHES[field]
        if field == "chargedNow":
            self._attr_entity_category = None
            self._attr_icon = "mdi:ev-plug-type2"

    @property
    def is_on(self) -> bool | None:
        value = self._charger.detail.get(self._field)
        return None if value is None else bool(value)

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._async_command(
            self.coordinator.sems_api.setEvChargerConfig, self._field, 1
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._async_command(
            self.coordinator.sems_api.setEvChargerConfig, self._field, 0
        )


class EvChargerConfigNumber(_EvChargerEntity, NumberEntity):
    """Set one numeric EV charger "More Control" setting."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = NumberMode.BOX
    _sources = ("mode_info", "detail")

    def __init__(
        self, coordinator: SemsCoordinator, serial_number: str, field: str
    ) -> None:
        super().__init__(coordinator, serial_number, f"config-{field}")
        self._field = field
        key, unit, range_key, step = EV_CHARGER_CONFIG_NUMBERS[field]
        self._range_key = range_key
        self._unit = unit
        self._attr_translation_key = key
        self._attr_native_unit_of_measurement = unit
        self._attr_native_step = step
        self._attr_device_class = (
            NumberDeviceClass.CURRENT
            if unit == UnitOfElectricCurrent.AMPERE
            else NumberDeviceClass.POWER
        )
        self._attr_native_min_value, self._attr_native_max_value = self._range(
            range_key, unit
        )

    def _range(self, range_key: str | None, unit: str) -> tuple[float, float]:
        """Return the allowed range like the Web UI does."""
        rated = parse_float(self._charger.mode_info.get("ratedPower")) or 0.0
        if not rated:
            rated = 22.0
        if range_key is None:
            # Output power: 1.4 kW minimum for single-phase 7 kW chargers,
            # 4.2 kW for three-phase 11/22 kW ones.
            return (1.4 if rated == 7 else 4.2 if rated in (11, 22) else 0.0), rated
        ranges = (self._charger.mode_info.get("controlItemRanges") or {}).get(
            range_key
        ) or {}
        default_max = 63.0 if unit == UnitOfElectricCurrent.AMPERE else max(rated, 22.0)
        min_value = parse_float(ranges.get("min")) or 0.0
        max_value = parse_float(ranges.get("max")) or default_max
        return min_value, max_value

    @property
    def native_min_value(self) -> float:
        return self._range(self._range_key, self._unit)[0]

    @property
    def native_max_value(self) -> float:
        return self._range(self._range_key, self._unit)[1]

    @property
    def native_value(self) -> float | None:
        value = self._charger.detail.get(self._field)
        return parse_float(value)

    async def async_set_native_value(self, value: float) -> None:
        await self._async_command(
            self.coordinator.sems_api.setEvChargerConfig,
            self._field,
            int(value) if self._attr_native_step == 1 else round(value, 1),
        )


def ev_charger_numbers(coordinator: SemsCoordinator) -> list[NumberEntity]:
    """Return "More Control" numbers reported by each charger."""
    numbers: list[NumberEntity] = []
    for serial_number, raw_charger in (coordinator.data.ev_chargers or {}).items():
        charger = _ev_charger_record(serial_number, raw_charger)
        numbers.extend(
            EvChargerConfigNumber(coordinator, serial_number, field)
            for field in EV_CHARGER_CONFIG_NUMBERS
            if charger.detail.get(field) is not None
        )
    return numbers


def ev_charger_sensors(coordinator: SemsCoordinator) -> list[SensorEntity]:
    """Return sensor entities for all discovered EV chargers."""
    sensors: list[SensorEntity] = []
    for serial_number, raw_charger in (coordinator.data.ev_chargers or {}).items():
        charger = _ev_charger_record(serial_number, raw_charger)
        sensors.append(EvChargerStatusSensor(coordinator, serial_number))
        sensors.append(EvChargerPlugSensor(coordinator, serial_number))
        if charger.charging_power is not None:
            sensors.append(EvChargerPowerSensor(coordinator, serial_number))
        sensors.extend(
            EvChargerSessionSensor(coordinator, serial_number, field)
            for field in EV_CHARGER_SESSION_SENSORS
            if charger.charge_log.get(field) is not None
        )
        for code, factor in charger.factors.items():
            sensors.append(
                EvChargerFactorSensor(coordinator, serial_number, code, factor)
            )
    return sensors


def ev_charger_switches(coordinator: SemsCoordinator) -> list[SwitchEntity]:
    """Return charging switches for all discovered EV chargers."""
    switches: list[SwitchEntity] = []
    for serial_number, raw_charger in (coordinator.data.ev_chargers or {}).items():
        charger = _ev_charger_record(serial_number, raw_charger)
        switches.append(EvChargerChargingSwitch(coordinator, serial_number))
        switches.extend(
            EvChargerConfigSwitch(coordinator, serial_number, field)
            for field in EV_CHARGER_CONFIG_SWITCHES
            if charger.detail.get(field) is not None
        )
    return switches


def ev_charger_selects(coordinator: SemsCoordinator) -> list[SelectEntity]:
    """Return charge mode selects for all discovered EV chargers."""
    return [
        EvChargeModeSelect(coordinator, serial_number)
        for serial_number in coordinator.data.ev_chargers or {}
    ]


def ev_charger_sensors_reconciliation(
    coordinator: SemsCoordinator,
) -> DynamicEntityReconciliation:
    """Build the EV sensor reconciliation snapshot."""
    return DynamicEntityReconciliation(tuple(ev_charger_sensors(coordinator)))


def ev_charger_switches_reconciliation(
    coordinator: SemsCoordinator,
) -> DynamicEntityReconciliation:
    """Build the EV switch reconciliation snapshot."""
    return DynamicEntityReconciliation(tuple(ev_charger_switches(coordinator)))


def ev_charger_numbers_reconciliation(
    coordinator: SemsCoordinator,
) -> DynamicEntityReconciliation:
    """Build the EV number reconciliation snapshot."""
    return DynamicEntityReconciliation(tuple(ev_charger_numbers(coordinator)))


def ev_charger_selects_reconciliation(
    coordinator: SemsCoordinator,
) -> DynamicEntityReconciliation:
    """Build the EV select reconciliation snapshot."""
    return DynamicEntityReconciliation(tuple(ev_charger_selects(coordinator)))


def async_add_coordinator_entities(
    coordinator: SemsCoordinator,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
    factory: Callable[[SemsCoordinator], Sequence[Entity]],
) -> None:
    """Add coordinator-backed entities now and whenever discovery expands.

    Factories only build entities for values SEMS+ reported, so an endpoint
    that comes back after a failure gets its entities on a later refresh.
    """
    added: set[str | None] = set()

    @callback
    def add_new_entities() -> None:
        new = [
            entity for entity in factory(coordinator) if entity.unique_id not in added
        ]
        if new:
            added.update(entity.unique_id for entity in new)
            async_add_entities(new)

    add_new_entities()
    entry.async_on_unload(coordinator.async_add_listener(add_new_entities))


def _source_unavailable_retains_entity(
    coordinator: SemsCoordinator,
    entity: Entity,
) -> bool:
    """Return whether a missing dynamic entity's source is unavailable."""
    if not isinstance(entity, _EvChargerEntity):
        return False
    chargers = coordinator.data.ev_chargers or {}
    charger = chargers.get(entity.serial_number)
    if isinstance(charger, EvChargerRecord):
        unavailable_sources = charger.unavailable_sources
    elif isinstance(charger, dict):
        unavailable_sources = charger.get("unavailable_sources")
        if not isinstance(unavailable_sources, set):
            unavailable_sources = set()
    else:
        return False
    return bool(set(entity._sources) & unavailable_sources)


def _update_dynamic_entities(
    tracked: dict[str, Entity],
    missing_refreshes: dict[str, int],
    desired: dict[str, Entity],
) -> list[Entity]:
    """Add or update tracked dynamic entities and reset present refresh counts."""
    to_add: list[Entity] = []
    for unique_id, replacement in desired.items():
        existing = tracked.get(unique_id)
        if existing is None:
            tracked[unique_id] = replacement
            to_add.append(replacement)
            continue
        if isinstance(existing, _EvChargerEntity) and isinstance(
            replacement, _EvChargerEntity
        ):
            existing.reconcile_from(replacement)
        missing_refreshes.pop(unique_id, None)
    return to_add


def _retire_missing_dynamic_entities(
    coordinator: SemsCoordinator,
    entry: ConfigEntry,
    tracked: dict[str, Entity],
    missing_refreshes: dict[str, int],
    desired: dict[str, Entity],
    plan: DynamicEntityReconciliation,
) -> None:
    """Retire dynamic entities absent beyond the stable-refresh policy."""
    for unique_id, existing in tuple(tracked.items()):
        if unique_id in desired:
            continue
        if _source_unavailable_retains_entity(coordinator, existing):
            missing_refreshes.pop(unique_id, None)
            continue
        missing_refreshes[unique_id] = missing_refreshes.get(unique_id, 0) + 1
        if missing_refreshes[unique_id] < plan.missing_refreshes_before_retire:
            continue

        ent_reg = er.async_get(coordinator.hass)
        for registry_entry in er.async_entries_for_config_entry(
            ent_reg, entry.entry_id
        ):
            if registry_entry.unique_id == unique_id:
                ent_reg.async_remove(registry_entry.entity_id)
                break
        tracked.pop(unique_id, None)
        missing_refreshes.pop(unique_id, None)


def async_reconcile_coordinator_entities(
    coordinator: SemsCoordinator,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
    factory: Callable[[SemsCoordinator], DynamicEntityReconciliation],
) -> None:
    """Add, update, and retire dynamic coordinator entities."""
    tracked: dict[str, Entity] = {}
    missing_refreshes: dict[str, int] = {}

    @callback
    def reconcile_entities() -> None:
        plan = factory(coordinator)
        desired = {
            entity.unique_id: entity
            for entity in plan.entities
            if entity.unique_id is not None
        }
        to_add = _update_dynamic_entities(tracked, missing_refreshes, desired)
        if to_add:
            async_add_entities(to_add)
        _retire_missing_dynamic_entities(
            coordinator,
            entry,
            tracked,
            missing_refreshes,
            desired,
            plan,
        )

    reconcile_entities()
    entry.async_on_unload(coordinator.async_add_listener(reconcile_entities))
