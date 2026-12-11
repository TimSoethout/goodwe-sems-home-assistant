"""The sems integration."""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    ConfigEntryError,
    ConfigEntryNotReady,
)
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .const import (
    CONF_STATION_ID,
    DOMAIN,
    HOMEKIT_NO_SERIAL,
    LEGACY_HOMEKIT_DEVICE_ID,
    PLATFORMS,
    homekit_device_id,
    homekit_station_serial,
    redact_sensitive_text,
    redact_value,
    scan_interval_seconds,
)
from .coordinator import (
    SemsCoordinator as SemsCoordinator,
)
from .coordinator import SemsDataUpdateCoordinator
from .models import SemsData as SemsData
from .models import StationSnapshot as StationSnapshot
from .normalization import normalize_station_snapshot as normalize_station_snapshot
from .runtime import (
    SemsConfigEntry as SemsConfigEntry,
)
from .runtime import (
    SemsRuntimeData as SemsRuntimeData,
)
from .runtime import (
    _acquire_shared_api,
    _async_release_api,
)

_LOGGER: logging.Logger = logging.getLogger(__package__)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: dict[str, Any]) -> bool:
    """Set up the sems component."""
    return True


async def async_setup_entry(hass: HomeAssistant, entry: SemsConfigEntry) -> None:
    """Set up sems from a config entry."""
    shared_acquired = False
    try:
        try:
            _async_migrate_station_scoped_homekit(hass, entry)
            shared = _acquire_shared_api(hass, entry)
            shared_acquired = True
            sems_api = shared.api
            coordinator = SemsDataUpdateCoordinator(
                hass, sems_api, entry, poll_lock=shared.poll_lock
            )
            entry.runtime_data = SemsRuntimeData(api=sems_api, coordinator=coordinator)
            await coordinator.async_config_entry_first_refresh()
            await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
        except ConfigEntryAuthFailed, ConfigEntryNotReady, ConfigEntryError:
            raise
        except Exception as err:
            raise ConfigEntryError("Failed to set up the SEMS integration") from err
    except BaseException:
        # A failed setup is not unloaded, so release the client here. This
        # covers first-refresh, authentication, and platform setup failures.
        if shared_acquired:
            await _async_release_api(hass, entry)
        raise

    entry.async_on_unload(entry.add_update_listener(_async_update_listener))


async def _async_update_listener(hass: HomeAssistant, entry: SemsConfigEntry) -> None:
    """Apply a changed update interval without reloading the entry.

    A reload would refetch every station of the account at once; the new
    interval instead takes effect from the next scheduled refresh.
    """
    coordinator = entry.runtime_data.coordinator
    update_interval = timedelta(
        seconds=scan_interval_seconds(entry.data, entry.options)
    )
    if coordinator.update_interval != update_interval:
        _LOGGER.debug(
            "SEMS - Update interval of station %s changed to %s",
            redact_value(coordinator.station_id),
            update_interval,
        )
        coordinator.update_interval = update_interval


def _migrate_unique_ids(hass: HomeAssistant, migrations: dict[str, str]) -> None:
    """Migrate unique IDs based on the provided mapping."""
    ent_reg = er.async_get(hass)

    for old_unique_id, new_unique_id in migrations.items():
        entity_id = ent_reg.async_get_entity_id(Platform.SENSOR, DOMAIN, old_unique_id)
        _LOGGER.debug(
            "Entity ID: %s", redact_sensitive_text(entity_id or "<not-found>")
        )
        if entity_id is None:
            continue
        try:
            ent_reg.async_update_entity(entity_id, new_unique_id=new_unique_id)
        except ValueError:
            _LOGGER.warning(
                "Skip unique_id migration of %s because the new ID already exists",
                redact_sensitive_text(entity_id),
            )
        else:
            _LOGGER.info(
                "Migrated unique_id of %s",
                redact_sensitive_text(entity_id),
            )


def _async_migrate_station_scoped_homekit(
    hass: HomeAssistant, entry: ConfigEntry
) -> None:
    """Move HomeKit/powerflow IDs shared by all stations to station-scoped IDs.

    Releases up to 11.12.0-beta.6 gave every station without a HomeKit serial
    the same `GW-HOMEKIT-NO-SERIAL-*` unique IDs and every station the same
    `homeKit` device, so only one station of an account kept those entities.
    The registry entries that belong to this entry move to IDs scoped to its
    station. Only unique IDs and device identifiers change: entity IDs, and
    with them the recorder and Energy dashboard history, are kept.
    """
    station_id = entry.data.get(CONF_STATION_ID)
    if not isinstance(station_id, str) or not station_id:
        return

    ent_reg = er.async_get(hass)
    legacy_prefix = f"{HOMEKIT_NO_SERIAL}-"
    station_serial = homekit_station_serial(station_id)
    _migrate_unique_ids(
        hass,
        {
            entity.unique_id: (
                f"{station_serial}-{entity.unique_id.removeprefix(legacy_prefix)}"
            )
            for entity in er.async_entries_for_config_entry(ent_reg, entry.entry_id)
            if entity.domain == Platform.SENSOR
            and entity.unique_id.startswith(legacy_prefix)
        },
    )

    dev_reg = dr.async_get(hass)
    legacy_identifier = (DOMAIN, LEGACY_HOMEKIT_DEVICE_ID)
    station_identifier = (DOMAIN, homekit_device_id(station_id))
    entry_devices = dr.async_entries_for_config_entry(dev_reg, entry.entry_id)
    legacy_device = next(
        (device for device in entry_devices if legacy_identifier in device.identifiers),
        None,
    )
    if legacy_device is None:
        return
    owner_entry_ids = {
        entity.config_entry_id
        for entity in er.async_entries_for_device(
            ent_reg, legacy_device.id, include_disabled_entities=True
        )
    }
    if owner_entry_ids - {entry.entry_id} or any(
        station_identifier in device.identifiers for device in entry_devices
    ):
        # Another station still has entities on the shared device and takes it
        # over when it is set up. This entry's entities move to its station
        # device when the sensor platform adds them.
        if entry.entry_id not in owner_entry_ids:
            _async_detach_device(dev_reg, legacy_device, entry.entry_id)
        return
    # Keep the device, with its area and name, for this station.
    if (config_entry_id := _device_config_entry_id(legacy_device)) is not None:
        if config_entry_id == entry.entry_id:
            dev_reg.async_update_device(
                legacy_device.id, new_identifiers={station_identifier}
            )
        else:
            dev_reg.async_update_device(
                legacy_device.id,
                new_config_entry_id=entry.entry_id,
                new_identifiers={station_identifier},
            )
        _LOGGER.info("Migrated the shared HomeKit device to a station-scoped device")
        return
    # Older HA versions link one device to several config entries.
    dev_reg.async_update_device(legacy_device.id, new_identifiers={station_identifier})
    for other_entry_id in _device_config_entry_ids(legacy_device) - {entry.entry_id}:
        dev_reg.async_update_device(
            legacy_device.id, remove_config_entry_id=other_entry_id
        )
    _LOGGER.info("Migrated the shared HomeKit device to a station-scoped device")


def _device_config_entry_id(device: dr.DeviceEntry) -> str | None:
    """Return the modern singular config-entry owner of a device."""
    config_entry_id = getattr(device, "config_entry_id", None)
    return config_entry_id if isinstance(config_entry_id, str) else None


def _device_config_entry_ids(device: dr.DeviceEntry) -> set[str]:
    """Return the config entries of a device on old and new HA versions."""
    config_entry_id = _device_config_entry_id(device)
    if config_entry_id is not None:
        return {config_entry_id}
    # Compatibility for HA releases where devices could belong to several entries.
    legacy_config_entries = getattr(device, "config_entries", None)
    if isinstance(legacy_config_entries, (set, frozenset)):
        return set(legacy_config_entries)
    return set()


def _async_detach_device(
    dev_reg: dr.DeviceRegistry, device: dr.DeviceEntry, entry_id: str
) -> None:
    """Remove a config entry from a device, removing the device if it was the last."""
    if (config_entry_id := _device_config_entry_id(device)) is not None:
        if config_entry_id == entry_id:
            dev_reg.async_remove_device(device.id)
        return
    if _device_config_entry_ids(device) - {entry_id}:
        dev_reg.async_update_device(device.id, remove_config_entry_id=entry_id)
    else:
        dev_reg.async_remove_device(device.id)


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Migrate old config entries."""
    if entry.version > 2:
        message = f"Cannot migrate entry version {entry.version}"
        _LOGGER.error(message)
        raise ConfigEntryError(message)

    if entry.version < 2:
        try:
            station_id = entry.data.get(CONF_STATION_ID)
            if entry.unique_id is None and isinstance(station_id, str) and station_id:
                hass.config_entries.async_update_entry(
                    entry, version=2, unique_id=station_id
                )
            else:
                hass.config_entries.async_update_entry(entry, version=2)
        except Exception as err:
            raise ConfigEntryError("Failed to migrate the SEMS config entry") from err


async def async_unload_entry(hass: HomeAssistant, entry: SemsConfigEntry) -> None:
    """Unload a config entry."""
    await hass.config_entries.async_unload_platforms_or_raise(entry, PLATFORMS)
    await _async_release_api(hass, entry)
