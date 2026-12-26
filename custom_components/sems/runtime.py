"""Shared account and config-entry runtime state."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, TypeGuard

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant

from .const import DOMAIN, account_key
from .sems_api import SemsApi

if TYPE_CHECKING:
    from .coordinator import SemsDataUpdateCoordinator


@dataclass(slots=True)
class SemsRuntimeData:
    """Runtime data stored on the config entry."""

    api: SemsApi
    coordinator: SemsDataUpdateCoordinator


type SemsConfigEntry = ConfigEntry[SemsRuntimeData]


@dataclass(slots=True)
class _SharedApi:
    """An API client shared by the config entries of one account."""

    api: SemsApi
    entry_ids: set[str]
    poll_lock: asyncio.Lock = field(default_factory=asyncio.Lock)


def _is_shared_api_mapping(value: object) -> TypeGuard[dict[str, _SharedApi]]:
    """Return whether shared account data has its expected shape."""
    return isinstance(value, dict) and all(
        isinstance(key, str) and isinstance(shared, _SharedApi)
        for key, shared in value.items()
    )


def _shared_clients(hass: HomeAssistant) -> dict[str, _SharedApi]:
    """Return the shared API clients, keyed by account."""
    domain_data = hass.data.setdefault(DOMAIN, {})
    if not isinstance(domain_data, dict):
        raise TypeError("SEMS integration data must be a mapping")
    clients = domain_data.setdefault("clients", {})
    if not _is_shared_api_mapping(clients):
        raise TypeError("SEMS shared clients must be a mapping of API clients")
    return clients


def _acquire_shared_api(hass: HomeAssistant, entry: ConfigEntry) -> _SharedApi:
    """Return the account's shared API state, creating it if needed.

    SEMS+ keeps one web session per account, so the stations of an account
    must share one client and token instead of logging in against each other.
    """
    clients = _shared_clients(hass)
    key = account_key(entry.data[CONF_USERNAME])
    shared = clients.get(key)
    if shared is None:
        shared = clients[key] = _SharedApi(
            api=SemsApi(
                hass,
                entry.data[CONF_USERNAME],
                entry.data[CONF_PASSWORD],
                use_async_transport=True,
            ),
            entry_ids=set(),
        )
    else:
        # The most recently set up entry carries the newest password.
        shared.api.update_credentials(
            entry.data[CONF_PASSWORD],
            entry.data[CONF_USERNAME],
        )
    shared.entry_ids.add(entry.entry_id)
    return shared


async def _async_release_api(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Release the entry's reference and close the client after the last one."""
    clients = _shared_clients(hass)
    shared_entry = next(
        (
            (key, shared)
            for key, shared in clients.items()
            if entry.entry_id in shared.entry_ids
        ),
        None,
    )
    if shared_entry is None:
        key = account_key(entry.data[CONF_USERNAME])
        shared = clients.get(key)
        if shared is None:
            return
    else:
        key, shared = shared_entry
    shared.entry_ids.discard(entry.entry_id)
    if not shared.entry_ids:
        del clients[key]
        await hass.async_add_executor_job(shared.api.close)
