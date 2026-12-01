"""Device helpers for the SEMS integration."""

from collections.abc import Mapping
from typing import Any

from homeassistant.helpers.device_registry import DeviceInfo

from .const import DOMAIN, LEGACY_HOMEKIT_DEVICE_ID, homekit_device_id
from .models import InverterRecord


def device_info_for_homekit(station_id: str | None) -> DeviceInfo:
    """Build device info for a station's HomeKit/powerflow sensors.

    The identifier is scoped to the station, so each station of a multi-station
    account gets its own device.
    """
    identifier = (
        homekit_device_id(station_id) if station_id else LEGACY_HOMEKIT_DEVICE_ID
    )
    return DeviceInfo(
        identifiers={(DOMAIN, identifier)},
        name="HomeKit",
        manufacturer="GoodWe",
    )


SEMS_PLUS_URL = "https://semsplus.goodwe.com/"

# SEMS+ reports data loggers and battery racks in the same device list as
# inverters. They share the inverter entities but are not inverters.
_INVERTER_DEVICE_TYPES = {"INVERTER", "ENERGY_STORAGE_INTEGRATED_CABINET"}
_NON_INVERTER_DEVICE_LABELS = {
    "DONGLE": "Dongle",
    "BATTERY_RACK": "Battery Rack",
}
_SERIAL_SUFFIX_LENGTH = 4


def is_inverter(inverter_data: InverterRecord | Mapping[str, Any]) -> bool:
    """Return whether the device is an inverter that accepts inverter commands.

    Data without a SEMS+ ``deviceType`` comes from the inverter list and is
    treated as an inverter.
    """
    device_type = (
        inverter_data.device_type
        if isinstance(inverter_data, InverterRecord)
        else inverter_data.get("deviceType")
    )
    return device_type is None or device_type in _INVERTER_DEVICE_TYPES


def _device_name(
    serial_number: str, inverter_data: InverterRecord | Mapping[str, Any]
) -> str:
    name = str(
        inverter_data.name
        if isinstance(inverter_data, InverterRecord)
        else inverter_data.get("name") or serial_number
    )
    device_type = (
        inverter_data.device_type
        if isinstance(inverter_data, InverterRecord)
        else inverter_data.get("deviceType")
    )
    label = _NON_INVERTER_DEVICE_LABELS.get(str(device_type))
    if label is None:
        return f"Inverter {name}"
    if not name.casefold().startswith(label.casefold()):
        name = f"{label} {name}"
    if device_type == "DONGLE" and serial_number not in name:
        # SEMS+ names every station's data logger "Dongle 1"; add the end of
        # the serial number so dongles of different stations can be told apart.
        name = f"{name} ({serial_number[-_SERIAL_SUFFIX_LENGTH:]})"
    return name


def device_info_for_inverter(
    serial_number: str, inverter_data: InverterRecord | Mapping[str, Any]
) -> DeviceInfo:
    """Build device info for an inverter.

    This is shared across platforms (sensor, switch, etc.) so entities for the
    same inverter are grouped under the same device and show a consistent name.
    """

    firmware_version = (
        inverter_data.firmware_version
        if isinstance(inverter_data, InverterRecord)
        else inverter_data.get("firmwareversion")
    )
    if firmware_version in (None, ""):
        sw_version = "unknown"
    else:
        sw_version = str(firmware_version)

    device_type = (
        inverter_data.device_type
        if isinstance(inverter_data, InverterRecord)
        else inverter_data.get("deviceType")
    )
    label = _NON_INVERTER_DEVICE_LABELS.get(str(device_type))
    model_type = (
        inverter_data.model_type
        if isinstance(inverter_data, InverterRecord)
        else inverter_data.get("model_type")
    )

    # NOTE: We intentionally keep fallbacks here because not every SEMS payload
    # is guaranteed to contain `model_type`, `firmwareversion`, etc.
    return DeviceInfo(
        identifiers={(DOMAIN, serial_number)},
        name=_device_name(serial_number, inverter_data),
        manufacturer="GoodWe",
        # SEMS+ has no model for dongles and battery racks; the derived
        # `model_type` would only repeat the device name.
        model=label or model_type or "unknown",
        sw_version=sw_version,
        # The legacy SEMS portal has been shut down.
        configuration_url=SEMS_PLUS_URL,
    )
