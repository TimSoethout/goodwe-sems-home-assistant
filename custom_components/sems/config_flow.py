"""Config flow for sems integration."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from datetime import timedelta
from typing import Any

import probatio
from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_PASSWORD, CONF_SCAN_INTERVAL, CONF_USERNAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import AbortFlow
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .const import (
    CONF_STATION_ID,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
    account_key,
    redact_for_log,
    redact_value,
    scan_interval_seconds,
)
from .runtime import SemsConfigEntry
from .sems_api import SemsApi, SemsRateLimitedError

_LOGGER = logging.getLogger(__name__)

SCAN_INTERVAL_VALIDATOR = probatio.All(
    probatio.Coerce(int), probatio.Range(min=MIN_SCAN_INTERVAL, max=MAX_SCAN_INTERVAL)
)
STEP_USER_DATA_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_USERNAME): str,
        probatio.Required(CONF_PASSWORD): str,
        probatio.Optional(
            CONF_SCAN_INTERVAL, description={"suggested_value": DEFAULT_SCAN_INTERVAL}
        ): SCAN_INTERVAL_VALIDATOR,
    }
)
STEP_REAUTH_DATA_SCHEMA = probatio.Schema({probatio.Required(CONF_PASSWORD): str})


@callback
def _account_entries(hass: HomeAssistant, username: str) -> list[SemsConfigEntry]:
    """Return the config entries (stations) of one SEMS account."""
    key = account_key(username)
    return [
        entry
        for entry in hass.config_entries.async_entries(DOMAIN)
        if account_key(entry.data.get(CONF_USERNAME, "")) == key
    ]


@callback
def _reconfigure_account_entries(
    hass: HomeAssistant,
    reconfigure_entry: SemsConfigEntry,
    current_username: str,
    username: str,
    station_ids: list[str],
) -> list[SemsConfigEntry]:
    """Return entries that belong to either side of the reconfigured account."""
    allowed_stations = set(station_ids)
    old_entries = [
        entry
        for entry in _account_entries(hass, current_username)
        if entry.entry_id == reconfigure_entry.entry_id
        or entry.data.get(CONF_STATION_ID) in allowed_stations
    ]
    seen = set()
    entries: list[SemsConfigEntry] = []
    for entry in (*old_entries, *_account_entries(hass, username)):
        if entry.entry_id not in seen:
            entries.append(entry)
            seen.add(entry.entry_id)
    return entries


def _normalize_station_ids(raw: Any) -> list[str]:
    """Normalize a getPowerStationIds result to a list of station ID strings."""
    if isinstance(raw, str) and raw:
        return [raw]
    if isinstance(raw, list):
        return [str(item) for item in raw if item]
    return []


async def validate_credentials(hass: HomeAssistant, data: dict[str, Any]) -> SemsApi:
    """Validate credentials and return an authenticated API client."""
    _LOGGER.debug(
        "SEMS - Validating credentials for user: %s",
        redact_value(data.get(CONF_USERNAME, "")),
    )
    api = SemsApi(
        hass,
        data[CONF_USERNAME],
        data[CONF_PASSWORD],
        use_async_transport=True,
    )
    try:
        authenticated = await hass.async_add_executor_job(api.test_authentication)
        if not authenticated:
            raise InvalidAuth
        return api
    except BaseException:
        await hass.async_add_executor_job(api.close)
        raise


class ConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for sems."""

    VERSION = 2

    async def _async_create_station_entry(
        self,
        user_input: dict[str, Any],
        station_ids: list[str],
    ) -> config_entries.ConfigFlowResult:
        """Create the primary station entry and schedule additional stations."""
        flow_data = dict(user_input)
        if account_entries := _account_entries(self.hass, user_input[CONF_USERNAME]):
            flow_data[CONF_SCAN_INTERVAL] = scan_interval_seconds(
                account_entries[0].data, account_entries[0].options
            )
        for station_id in station_ids[1:]:
            self.hass.async_create_task(
                self.hass.config_entries.flow.async_init(
                    DOMAIN,
                    context={"source": config_entries.SOURCE_IMPORT},
                    data={**flow_data, CONF_STATION_ID: station_id},
                )
            )

        station_id = station_ids[0]
        await self.async_set_unique_id(station_id)
        self._abort_if_unique_id_configured(reload_on_update=False)
        _LOGGER.debug(
            "SEMS - Creating entry for station %s",
            redact_value(station_id),
        )
        return self.async_create_entry(
            title=f"Inverter {station_id}",
            data={**flow_data, CONF_STATION_ID: station_id},
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Handle the initial step."""
        if user_input is None:
            return self.async_show_form(
                step_id="user",
                data_schema=STEP_USER_DATA_SCHEMA,
            )

        errors: dict[str, str] = {}
        placeholders: dict[str, str] = {}
        api: SemsApi | None = None

        try:
            api = await validate_credentials(self.hass, user_input)

            _LOGGER.debug("SEMS - Credentials valid, fetching station IDs")
            raw_ids = await self.hass.async_add_executor_job(api.getPowerStationIds)
            _LOGGER.debug(
                "SEMS - Found power station IDs: %s",
                redact_for_log(raw_ids),
            )

            station_ids = _normalize_station_ids(raw_ids)

            if not station_ids:
                errors["base"] = "no_stations_found"
            else:
                return await self._async_create_station_entry(user_input, station_ids)

        except CannotConnect:
            errors["base"] = "cannot_connect"
        except InvalidAuth:
            errors["base"] = "invalid_auth"
        except SemsRateLimitedError as err:
            errors["base"] = "rate_limited"
            placeholders["retry_after"] = str(err.retry_after)
        except AbortFlow:
            raise
        except HomeAssistantError:
            errors["base"] = "cannot_connect"
        except Exception as err:  # pylint: disable=broad-except
            _LOGGER.error("Unexpected config-flow exception (%s)", type(err).__name__)
            errors["base"] = "unknown"
        finally:
            if api is not None:
                await self.hass.async_add_executor_job(api.close)

        return self.async_show_form(
            step_id="user",
            data_schema=STEP_USER_DATA_SCHEMA,
            errors=errors,
            description_placeholders=placeholders,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> config_entries.ConfigFlowResult:
        """Handle rejected credentials."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Ask for the new password of the account."""
        reauth_entry = self._get_reauth_entry()
        username = reauth_entry.data[CONF_USERNAME]
        errors: dict[str, str] = {}
        placeholders: dict[str, str] = {"username": username}

        if user_input is not None:
            password = user_input[CONF_PASSWORD]
            api: SemsApi | None = None
            try:
                api = await validate_credentials(
                    self.hass, {CONF_USERNAME: username, CONF_PASSWORD: password}
                )
            except InvalidAuth:
                errors["base"] = "invalid_auth"
            except SemsRateLimitedError as err:
                errors["base"] = "rate_limited"
                placeholders["retry_after"] = str(err.retry_after)
            except HomeAssistantError:
                errors["base"] = "cannot_connect"
            except Exception as err:  # pylint: disable=broad-except
                _LOGGER.error(
                    "Unexpected reauthentication exception (%s)", type(err).__name__
                )
                errors["base"] = "unknown"
            else:
                # All stations of the account share one client, so update them
                # together.
                for entry in _account_entries(self.hass, username):
                    if entry.entry_id == reauth_entry.entry_id:
                        continue
                    self.hass.config_entries.async_update_entry(
                        entry, data={**entry.data, CONF_PASSWORD: password}
                    )
                    self.hass.config_entries.async_schedule_reload(entry.entry_id)
                result = self.async_update_and_abort(
                    reauth_entry, data_updates={CONF_PASSWORD: password}
                )
                self.hass.config_entries.async_schedule_reload(reauth_entry.entry_id)
                return result
            finally:
                if api is not None:
                    await self.hass.async_add_executor_job(api.close)

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=STEP_REAUTH_DATA_SCHEMA,
            description_placeholders=placeholders,
            errors=errors,
        )

    async def _async_validate_reconfigure(
        self, username: str, password: str
    ) -> tuple[list[str] | None, dict[str, str], dict[str, str]]:
        """Validate reconfigure credentials and discover available stations."""
        api: SemsApi | None = None
        try:
            api = await validate_credentials(
                self.hass,
                {CONF_USERNAME: username, CONF_PASSWORD: password},
            )
            raw_ids = await self.hass.async_add_executor_job(api.getPowerStationIds)
            return _normalize_station_ids(raw_ids), {}, {}
        except CannotConnect:
            return None, {"base": "cannot_connect"}, {}
        except InvalidAuth:
            return None, {"base": "invalid_auth"}, {}
        except SemsRateLimitedError as err:
            return None, {"base": "rate_limited"}, {"retry_after": str(err.retry_after)}
        except HomeAssistantError:
            return None, {"base": "cannot_connect"}, {}
        except Exception as err:  # pylint: disable=broad-except
            _LOGGER.error(
                "Unexpected reconfiguration exception (%s)", type(err).__name__
            )
            return None, {"base": "unknown"}, {}
        finally:
            if api is not None:
                await self.hass.async_add_executor_job(api.close)

    async def _async_commit_reconfigure(
        self,
        reconfigure_entry: config_entries.ConfigEntry,
        account_entries: list[config_entries.ConfigEntry],
        username: str,
        password: str,
        station_id: str,
        clear_registry: bool,
    ) -> config_entries.ConfigFlowResult:
        """Commit account-entry reconfiguration and roll back on failure."""
        old_entry_states = [
            (entry, dict(entry.data), entry.title, entry.unique_id)
            for entry in account_entries
        ]
        attempted_entries: list[config_entries.ConfigEntry] = []
        entity_entries: tuple[Any, ...] = ()
        device_entries: tuple[Any, ...] = ()
        if clear_registry:
            ent_reg = er.async_get(self.hass)
            dev_reg = dr.async_get(self.hass)
            entity_entries = tuple(
                er.async_entries_for_config_entry(
                    ent_reg,
                    reconfigure_entry.entry_id,
                )
            )
            device_entries = tuple(
                dr.async_entries_for_config_entry(
                    dev_reg,
                    reconfigure_entry.entry_id,
                )
            )
        registry_cleared_state = [False]
        try:
            for entry in account_entries:
                if entry.entry_id == reconfigure_entry.entry_id:
                    continue
                self.hass.config_entries.async_update_entry(
                    entry,
                    data={
                        **entry.data,
                        CONF_USERNAME: username,
                        CONF_PASSWORD: password,
                    },
                )
            result = self.async_update_and_abort(
                reconfigure_entry,
                reason="reconfigure_successful",
                title=f"Inverter {station_id}",
                unique_id=station_id,
                data={
                    **reconfigure_entry.data,
                    CONF_USERNAME: username,
                    CONF_PASSWORD: password,
                    CONF_STATION_ID: station_id,
                },
            )
            await self._async_reload_reconfigure_entries(
                reconfigure_entry,
                account_entries,
                clear_registry,
                attempted_entries,
                registry_cleared_state,
            )
        except BaseException as original_error:
            rollback_error = await self._async_rollback_reconfigure(
                old_entry_states,
                attempted_entries,
                reconfigure_entry,
                entity_entries,
                device_entries,
                registry_cleared_state[0],
            )
            if rollback_error is not None:
                raise rollback_error from original_error
            raise
        return result

    async def _async_reload_reconfigure_entries(
        self,
        reconfigure_entry: config_entries.ConfigEntry,
        account_entries: list[config_entries.ConfigEntry],
        clear_registry: bool,
        attempted_entries: list[config_entries.ConfigEntry],
        registry_cleared_state: list[bool],
    ) -> None:
        """Reload reconfigured entries, optionally clearing old registry state."""
        if clear_registry:
            ent_reg = er.async_get(self.hass)
            ent_reg.async_clear_config_entry(reconfigure_entry.entry_id)
            dev_reg = dr.async_get(self.hass)
            dev_reg.async_clear_config_entry(reconfigure_entry.entry_id)
            registry_cleared_state[0] = True
        for entry in account_entries:
            attempted_entries.append(entry)
            if not await self.hass.config_entries.async_reload(entry.entry_id):
                raise HomeAssistantError(
                    f"Config entry reload failed for {entry.entry_id}"
                )

    def _restore_registry_snapshot(
        self,
        reconfigure_entry: config_entries.ConfigEntry,
        entity_entries: tuple[Any, ...],
        device_entries: tuple[Any, ...],
    ) -> None:
        """Restore snapshotted entity and device registry customizations."""
        ent_reg = er.async_get(self.hass)
        dev_reg = dr.async_get(self.hass)
        ent_reg.async_clear_config_entry(reconfigure_entry.entry_id)
        dev_reg.async_clear_config_entry(reconfigure_entry.entry_id)
        device_id_map: dict[str, str] = {}
        for device in device_entries:
            restored_device = dev_reg.async_get_or_create(
                config_entry_id=reconfigure_entry.entry_id,
                config_subentry_id=device.config_subentry_id,
                configuration_url=device.configuration_url,
                connections=device.connections,
                disabled_by=device.disabled_by,
                entry_type=device.entry_type,
                hw_version=device.hw_version,
                identifiers=device.identifiers,
                manufacturer=device.manufacturer,
                model=device.model,
                model_id=device.model_id,
                name=device.name,
                serial_number=device.serial_number,
                sw_version=device.sw_version,
                via_device_id=device.via_device_id,
            )
            device_id_map[device.id] = restored_device.id
            dev_reg.async_update_device(
                restored_device.id,
                area_id=device.area_id,
                name_by_user=device.name_by_user,
                labels=device.labels,
            )
        for device in device_entries:
            if (
                device.via_device_id is not None
                and device.via_device_id in device_id_map
            ):
                dev_reg.async_update_device(
                    device_id_map[device.id],
                    via_device_id=device_id_map[device.via_device_id],
                )
        for entry in entity_entries:
            restored_entity = ent_reg.async_get_or_create(
                entry.domain,
                entry.platform,
                entry.unique_id,
                suggested_object_id=entry.entity_id.split(".", 1)[-1],
                capabilities=entry.capabilities,
                config_entry=reconfigure_entry,
                config_subentry_id=entry.config_subentry_id,
                device_id=(
                    device_id_map.get(entry.device_id, entry.device_id)
                    if entry.device_id is not None
                    else None
                ),
                disabled_by=entry.disabled_by,
                entity_category=entry.entity_category,
                hidden_by=entry.hidden_by,
                has_entity_name=entry.has_entity_name,
                original_device_class=entry.original_device_class,
                original_icon=entry.original_icon,
                original_name=entry.original_name,
                supported_features=entry.supported_features,
                translation_key=entry.translation_key,
                unit_of_measurement=entry.unit_of_measurement,
            )
            ent_reg.async_update_entity(
                restored_entity.entity_id,
                aliases=entry.aliases,
                area_id=entry.area_id,
                categories=entry.categories,
                disabled_by=entry.disabled_by,
                hidden_by=entry.hidden_by,
                icon=entry.icon,
                labels=entry.labels,
                name=entry.name,
            )
            for domain, options in entry.options.items():
                ent_reg.async_update_entity_options(
                    restored_entity.entity_id,
                    domain,
                    options,
                )

    async def _async_rollback_reconfigure(
        self,
        old_entry_states: list[
            tuple[
                config_entries.ConfigEntry,
                dict[str, Any],
                str,
                str | None,
            ]
        ],
        attempted_entries: list[config_entries.ConfigEntry],
        reconfigure_entry: config_entries.ConfigEntry,
        entity_entries: tuple[Any, ...],
        device_entries: tuple[Any, ...],
        registry_cleared: bool,
    ) -> HomeAssistantError | None:
        """Restore entry state and reload entries attempted by reconfiguration."""
        for rollback_entry, old_data, old_title, old_unique_id in old_entry_states:
            self.hass.config_entries.async_update_entry(
                rollback_entry,
                data=old_data,
                title=old_title,
                unique_id=old_unique_id,
            )
        if registry_cleared and (entity_entries or device_entries):
            self._restore_registry_snapshot(
                reconfigure_entry,
                entity_entries,
                device_entries,
            )
        rollback_error: HomeAssistantError | None = None
        for entry in attempted_entries:
            try:
                if not await self.hass.config_entries.async_reload(entry.entry_id):
                    rollback_error = HomeAssistantError(
                        f"Rollback reload failed for {entry.entry_id}"
                    )
            except BaseException as err:
                rollback_error = HomeAssistantError(
                    f"Rollback reload failed for {entry.entry_id}"
                )
                rollback_error.__cause__ = err
        return rollback_error

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Update account credentials and the selected station."""
        reconfigure_entry = self._get_reconfigure_entry()
        current_username = reconfigure_entry.data[CONF_USERNAME]
        current_station_id = reconfigure_entry.data[CONF_STATION_ID]
        errors: dict[str, str] = {}
        placeholders: dict[str, str] = {}

        if user_input is not None:
            username = str(user_input[CONF_USERNAME]).strip()
            password = user_input[CONF_PASSWORD]
            station_id = str(user_input[CONF_STATION_ID]).strip()
            station_ids, errors, placeholders = await self._async_validate_reconfigure(
                username, password
            )

            if station_ids is not None:
                if not station_ids:
                    errors["base"] = "no_stations_found"
                elif station_id not in station_ids:
                    errors["base"] = "station_not_available"
                else:
                    duplicate = any(
                        entry.entry_id != reconfigure_entry.entry_id
                        and (
                            entry.unique_id == station_id
                            or entry.data.get(CONF_STATION_ID) == station_id
                        )
                        for entry in self.hass.config_entries.async_entries(DOMAIN)
                    )
                    if duplicate:
                        errors["base"] = "station_already_configured"
                    else:
                        account_entries = _reconfigure_account_entries(
                            self.hass,
                            reconfigure_entry,
                            current_username,
                            username,
                            station_ids,
                        )

                        result = await self._async_commit_reconfigure(
                            reconfigure_entry,
                            account_entries,
                            username,
                            password,
                            station_id,
                            clear_registry=station_id != current_station_id,
                        )
                        return result
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=probatio.Schema(
                {
                    probatio.Required(CONF_USERNAME, default=current_username): str,
                    probatio.Required(CONF_PASSWORD): str,
                    probatio.Required(CONF_STATION_ID, default=current_station_id): str,
                }
            ),
            errors=errors,
            description_placeholders=placeholders,
        )

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> SemsOptionsFlow:
        """Return the options flow."""
        return SemsOptionsFlow()

    async def async_step_import(
        self, import_data: dict[str, Any]
    ) -> config_entries.ConfigFlowResult:
        """Auto-create an entry for an additional discovered station."""
        station_id = str(import_data.get(CONF_STATION_ID, ""))
        await self.async_set_unique_id(station_id)
        self._abort_if_unique_id_configured(reload_on_update=False)
        _LOGGER.debug(
            "SEMS - Auto-adding station %s from multi-station discovery",
            redact_value(station_id),
        )
        return self.async_create_entry(
            title=f"Inverter {station_id}",
            data=import_data,
        )


class CannotConnect(HomeAssistantError):
    """Error to indicate we cannot connect."""


class InvalidAuth(HomeAssistantError):
    """Error to indicate there is invalid auth."""


class SemsOptionsFlow(config_entries.OptionsFlow):
    """Change the update interval of a SEMS account.

    All stations of an account share one client and SEMS+ session, so the
    request budget belongs to the account. The interval is therefore stored on
    every entry of the account, not only on the one being edited.
    """

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Manage the update interval."""
        entry = self.config_entry
        stations = _account_entries(self.hass, entry.data.get(CONF_USERNAME, ""))

        if user_input is not None:
            scan_interval = user_input[CONF_SCAN_INTERVAL]
            update_interval = timedelta(seconds=scan_interval)
            for station in stations:
                self.hass.config_entries.async_update_entry(
                    station,
                    options={**station.options, CONF_SCAN_INTERVAL: scan_interval},
                )
                if station.state is ConfigEntryState.LOADED:
                    station.runtime_data.coordinator.update_interval = update_interval
            return self.async_create_entry(
                data={**entry.options, CONF_SCAN_INTERVAL: scan_interval}
            )

        return self.async_show_form(
            step_id="init",
            data_schema=probatio.Schema(
                {
                    probatio.Required(
                        CONF_SCAN_INTERVAL,
                        default=scan_interval_seconds(entry.data, entry.options),
                    ): SCAN_INTERVAL_VALIDATOR,
                }
            ),
            description_placeholders={
                "station_count": str(max(len(stations), 1)),
                "min_interval": str(MIN_SCAN_INTERVAL),
            },
        )
