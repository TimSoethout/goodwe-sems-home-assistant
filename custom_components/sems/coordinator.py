"""SEMS data update coordinator and station refresh orchestration."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta
from functools import partial
from typing import Any

import requests
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import update_coordinator as update_coordinator
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    CONF_STATION_ID,
    DOMAIN,
    GOODWE_SPELLING,
    parse_float,
    redact_for_log,
    redact_value,
    scan_interval_seconds,
)
from .models import (
    BatteryCabinet,
    BatteryRecord,
    ImmediateChargingState,
    SemsData,
    StationSnapshot,
)
from .normalization import (
    DEFAULT_IMMEDIATE_CHARGING_ADDRESSES,
    immediate_charging_candidates,
    normalize_cabinet_index,
    normalize_immediate_charging_response,
    normalize_station_snapshot,
    parse_battery_functions,
)
from .sems_api import (
    OutOfRetries,
    SemsApi,
    SemsAuthError,
    SemsConnectionError,
    SemsPermissionError,
    SemsRateLimitedError,
)


class _FallbackUpdateFailedUnreachable(UpdateFailed):
    """Compatibility fallback before Home Assistant provides the exception."""


UpdateFailedUnreachable: type[UpdateFailed] = getattr(
    update_coordinator,
    "UpdateFailedUnreachable",
    _FallbackUpdateFailedUnreachable,
)

_LOGGER: logging.Logger = logging.getLogger(__package__)

_HOMEKIT_UNIQUE_ID_SUFFIXES = (
    "-import-energy-total",
    "-export-energy-total",
    "-import-energy",
    "-export-energy",
    "-load-status",
    "-homekit",
    "-grid",
)


class SemsDataUpdateCoordinator(DataUpdateCoordinator[SemsData]):
    """Manage fetching and shaping data from the API."""

    def __init__(
        self,
        hass: HomeAssistant,
        sems_api: SemsApi,
        entry: ConfigEntry,
        *,
        poll_lock: asyncio.Lock | None = None,
    ) -> None:
        """Initialize."""
        self.sems_api = sems_api
        self.station_id = entry.data[CONF_STATION_ID]
        self._poll_lock = poll_lock if poll_lock is not None else asyncio.Lock()

        update_interval = timedelta(
            seconds=scan_interval_seconds(entry.data, entry.options)
        )
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=update_interval,
        )

    async def async_control(self, method: Callable[..., Any], *args: Any) -> Any:
        """Run a blocking control command of the API client.

        When SEMS rejects the credentials, ask for reauthentication right away
        instead of waiting for the next refresh to fail as well.
        """
        try:
            result = await self.hass.async_add_executor_job(method, *args)
        except SemsAuthError as err:
            if self.config_entry is not None:
                self.config_entry.async_start_reauth(self.hass)
            raise HomeAssistantError(
                "SEMS rejected the account credentials; reauthenticate the "
                "integration and try again"
            ) from err
        if result is False:
            raise HomeAssistantError("SEMS rejected the control command")
        return result

    def _registered_homekit_sn(self, current_sn: str | None) -> str | None:
        """Return the serial of earlier registered HomeKit sensors, if any.

        Serials other than `current_sn` win, so long-lived entities are kept
        over ones created after the SEMS+ migration changed the serial.
        """
        if self.config_entry is None:
            return None
        serials: dict[str, bool] = {}
        for entity in er.async_entries_for_config_entry(
            er.async_get(self.hass), self.config_entry.entry_id
        ):
            if entity.domain != "sensor":
                continue
            for suffix in _HOMEKIT_UNIQUE_ID_SUFFIXES:
                if not entity.unique_id.endswith(suffix):
                    continue
                serial = entity.unique_id.removesuffix(suffix)
                # 8.0.0 "powerflow-*" IDs are migrated by the sensor platform.
                if serial and serial != "powerflow":
                    serials[serial] = serials.get(serial, False) or (
                        suffix == "-import-energy-total"
                    )
                break
        earlier = {
            sn: has_total for sn, has_total in serials.items() if sn != current_sn
        }
        if not earlier:
            return None
        # Prefer the serial that carries the lifetime import counter.
        return max(earlier, key=lambda sn: earlier[sn])

    def _last_month_energy_requested(self) -> bool:
        """Return whether an enabled sensor needs the previous month's energy.

        The previous-month statistics cost an extra request per refresh, so
        they are only fetched once the user enabled the (disabled by default)
        "Energy Last Month" sensor.
        """
        if self.config_entry is None:
            return False
        suffix = f"-{GOODWE_SPELLING.lastMonthTotalE}"
        return any(
            entity.domain == "sensor"
            and entity.unique_id.endswith(suffix)
            and entity.disabled_by is None
            for entity in er.async_entries_for_config_entry(
                er.async_get(self.hass), self.config_entry.entry_id
            )
        )

    async def _async_get_battery_cabinets(
        self, data: SemsData
    ) -> tuple[tuple[BatteryCabinet, ...], bool]:
        """Fetch and normalize cabinet records not prefetched by the API."""
        if data.battery_cabinets or not data.battery_storage_supported:
            return data.battery_cabinets, False

        _LOGGER.debug("Getting energy storage integrated cabinets")
        cabinet_records: list[BatteryCabinet] = []
        discovery_failed = False
        for serial_number in data.inverters:
            try:
                cabinets = await self.hass.async_add_executor_job(
                    self.sems_api.getEnergyStorageIntegratedCabinets,
                    self.station_id,
                    serial_number,
                )
            except (
                OutOfRetries,
                SemsConnectionError,
                SemsPermissionError,
                SemsRateLimitedError,
            ) as err:
                _LOGGER.debug(
                    "Battery cabinet discovery failed for %s (%s)",
                    redact_value(serial_number),
                    type(err).__name__,
                )
                discovery_failed = True
                continue
            if not isinstance(cabinets, list):
                continue
            for cabinet in cabinets:
                if not isinstance(cabinet, dict):
                    continue
                cabinet_id = cabinet.get("translateCode")
                if not isinstance(cabinet_id, str):
                    continue
                cabinet_name = cabinet.get("name")
                is_connected = cabinet.get("isConnected")
                cabinet_records.append(
                    BatteryCabinet(
                        serial_number=serial_number,
                        index=normalize_cabinet_index(cabinet.get("no")),
                        cabinet_id=cabinet_id,
                        name=cabinet_name if isinstance(cabinet_name, str) else "",
                        is_connected=(
                            is_connected if isinstance(is_connected, bool) else None
                        ),
                    )
                )
        return tuple(cabinet_records), discovery_failed

    async def _async_get_battery_functions(
        self, battery_cabinets: tuple[BatteryCabinet, ...]
    ) -> dict[str, dict[str, BatteryRecord]] | None:
        """Fetch and retain supported battery functions."""
        if battery_cabinets:
            _LOGGER.debug("Getting battery general functions for each cabinet")
        battery_general_functions: dict[str, dict[Any, dict[str, Any]]] = {}
        for cabinet in battery_cabinets:
            if cabinet.is_connected is False:
                continue
            try:
                functions = await self.hass.async_add_executor_job(
                    self.sems_api.getBatteryGeneralFunctions,
                    cabinet.serial_number,
                    cabinet.index,
                )
            except SemsPermissionError as err:
                # Battery controls are optional; keep the station data.
                _LOGGER.debug(
                    "Battery functions request denied for %s (%s)",
                    redact_value(cabinet.serial_number),
                    type(err).__name__,
                )
                continue
            except OutOfRetries as err:
                _LOGGER.debug(
                    "Battery functions request exhausted retries for %s (%s)",
                    redact_value(cabinet.serial_number),
                    type(err).__name__,
                )
                return self.data.batteries if self.data is not None else None
            except SemsConnectionError as err:
                _LOGGER.debug(
                    "Battery functions request transport failed for %s (%s)",
                    redact_value(cabinet.serial_number),
                    type(err).__name__,
                )
                return self.data.batteries if self.data is not None else None
            except SemsRateLimitedError as err:
                _LOGGER.debug(
                    "Battery functions request rate limited for %s (%s)",
                    redact_value(cabinet.serial_number),
                    type(err).__name__,
                )
                return self.data.batteries if self.data is not None else None
            if not isinstance(functions, dict):
                continue
            battery_general_functions.setdefault(cabinet.serial_number, {})[
                cabinet.cabinet_id
            ] = functions

        batteries = parse_battery_functions(
            battery_general_functions,
            battery_cabinets,
        )
        if batteries is None and self.data is not None:
            return self.data.batteries
        return batteries

    async def _async_get_immediate_charging(
        self, batteries: dict[str, dict[str, BatteryRecord]] | None
    ) -> dict[str, ImmediateChargingState] | None:
        """Fetch immediate-charging state for battery-equipped inverters."""
        if not batteries:
            return None

        immediate_charging: dict[str, ImmediateChargingState] = {}
        for inverter_sn, cabinets in batteries.items():
            state: ImmediateChargingState | None = None
            # Try the IDs from the inverter's own function menu first, then the
            # built-in IDs.
            for candidate_addresses, addr_func_map in (
                *immediate_charging_candidates(cabinets),
                (DEFAULT_IMMEDIATE_CHARGING_ADDRESSES, None),
            ):
                try:
                    immediate_charging_result = await self.hass.async_add_executor_job(
                        partial(
                            self.sems_api.getBatteryImmediateChargingStates,
                            inverter_sn,
                            addr_func_map=addr_func_map,
                        )
                    )
                except (
                    OutOfRetries,
                    SemsConnectionError,
                    SemsPermissionError,
                    SemsRateLimitedError,
                ) as err:
                    immediate_charging_result = None
                    _LOGGER.debug(
                        "Immediate-charging state request failed for %s (%s)",
                        redact_value(inverter_sn),
                        type(err).__name__,
                    )
                    break
                result_data = normalize_immediate_charging_response(
                    immediate_charging_result
                )
                if result_data is None or not all(
                    address in result_data for address in candidate_addresses
                ):
                    continue
                enabled_address, soc_address, power_address = candidate_addresses
                enabled_raw = result_data[enabled_address]
                soc_raw = result_data[soc_address]
                power_raw = result_data[power_address]
                enabled_value = parse_float(enabled_raw)
                if (
                    any(
                        isinstance(value, bool)
                        for value in (enabled_raw, soc_raw, power_raw)
                    )
                    or enabled_value not in (0.0, 1.0)
                    or parse_float(soc_raw) is None
                    or parse_float(power_raw) is None
                ):
                    continue
                state = ImmediateChargingState(
                    enabled=bool(enabled_value),
                    end_charge_soc=soc_raw,
                    charging_power=power_raw,
                )
                break
            if state is None:
                # Leave the inverter out so its entities become unavailable
                # instead of reporting a disabled function.
                _LOGGER.debug(
                    "No immediate-charging state for %s",
                    redact_value(inverter_sn),
                )
                continue
            immediate_charging[inverter_sn] = state

        return immediate_charging

    async def _async_update_data(self) -> SemsData:
        """Serialize station refreshes that share one account client."""
        async with self._poll_lock:
            return await self._async_update_data_unlocked()

    async def _async_update_data_unlocked(self) -> SemsData:  # noqa: C901, PLR0912
        """Fetch data from API endpoint.

        This is the place to pre-process the data to lookup tables
        so entities can quickly look up their data.
        """
        try:
            data_result = await self.hass.async_add_executor_job(
                partial(
                    self.sems_api.getData,
                    self.station_id,
                    include_last_month=self._last_month_energy_requested(),
                )
            )
            if isinstance(data_result, SemsData):
                data = data_result
            elif isinstance(data_result, StationSnapshot):
                data = data_result.data
            elif isinstance(data_result, dict):
                # Test/third-party compatibility for callers that still patch
                # or return the legacy envelope. Live API refreshes return SemsData.
                data = normalize_station_snapshot(
                    data_result,
                    self.station_id,
                    self._registered_homekit_sn,
                ).data
            else:
                raise UpdateFailed(
                    "Error communicating with API: invalid station data."
                )
            if isinstance(data_result, SemsData) and data.homekit is not None:
                registered_sn = self._registered_homekit_sn(data.homekit.serial_number)
                if registered_sn and registered_sn != data.homekit.serial_number:
                    homekit_payload = dict(data.homekit.payload)
                    homekit_payload["sn"] = registered_sn
                    data = replace(
                        data,
                        homekit=replace(
                            data.homekit,
                            serial_number=registered_sn,
                            payload=homekit_payload,
                        ),
                    )
            if not data.inverters and data.homekit is None:
                raise UpdateFailed("No data available from API")
            battery_cabinets, discovery_failed = await self._async_get_battery_cabinets(
                data
            )
            data = replace(data, battery_cabinets=battery_cabinets)

            cabinet_source_unavailable = any(
                "cabinets" in sources
                for sources in data.unavailable_inverter_sources.values()
            )
            if (
                (cabinet_source_unavailable or discovery_failed)
                and not battery_cabinets
                and self.data is not None
            ):
                batteries = self.data.batteries
            else:
                batteries = await self._async_get_battery_functions(battery_cabinets)
            immediate_charging = await self._async_get_immediate_charging(batteries)
            data = replace(
                data,
                batteries=batteries,
                immediate_charging=immediate_charging,
            )

        except SemsAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except SemsRateLimitedError as err:
            raise UpdateFailed(
                f"SEMS API rate limited (retry after {err.retry_after}s)",
                retry_after=err.retry_after,
            ) from err
        except (
            SemsConnectionError,
            requests.ConnectionError,
            requests.Timeout,
        ) as err:
            raise UpdateFailedUnreachable(
                f"SEMS API is unreachable: {redact_for_log(str(err))}"
            ) from err
        except (HomeAssistantError, requests.RequestException) as err:
            raise UpdateFailed(
                f"Error communicating with API: {redact_for_log(str(err))}"
            ) from err
        else:
            _LOGGER.debug("semsApi.getData result: %s", redact_for_log(data_result))
            _LOGGER.debug(
                "Resulting data: %s",
                redact_for_log(data),
            )
            return data


# Type alias to keep existing Home Assistant entity annotations working.
type SemsCoordinator = SemsDataUpdateCoordinator
