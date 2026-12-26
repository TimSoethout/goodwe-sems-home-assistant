"""Tests for the SEMS config flow."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import Mock, patch

import pytest
import requests
from homeassistant.const import (
    CONF_PASSWORD,
    CONF_SCAN_INTERVAL,
    CONF_USERNAME,
    Platform,
)
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ConfigEntryError, HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.sems import async_migrate_entry
from custom_components.sems.config_flow import (
    CannotConnect,
    ConfigFlow,
    InvalidAuth,
    _normalize_station_ids,
    validate_credentials,
)
from custom_components.sems.const import CONF_STATION_ID, DOMAIN
from custom_components.sems.sems_api import (
    NEW_LOGIN_URL,
    OLD_LOGIN_URL,
    SemsApi,
    SemsRateLimitedError,
)

MOCK_USERNAME = "test@example.com"
MOCK_PASSWORD = "test_password"
MOCK_STATION_ID_1 = "12345678-1234-5678-9abc-123456789abc"
MOCK_STATION_ID_2 = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


async def test_validate_credentials_enables_async_transport(
    hass: HomeAssistant,
) -> None:
    """Credential validation uses the injected aiohttp compatibility transport."""
    api = Mock()
    api.test_authentication.return_value = True

    with patch(
        "custom_components.sems.config_flow.SemsApi",
        return_value=api,
    ) as sems_api:
        result = await validate_credentials(
            hass,
            {CONF_USERNAME: MOCK_USERNAME, CONF_PASSWORD: MOCK_PASSWORD},
        )

    assert result is api
    sems_api.assert_called_once_with(
        hass,
        MOCK_USERNAME,
        MOCK_PASSWORD,
        use_async_transport=True,
    )


# ---------------------------------------------------------------------------
# _normalize_station_ids unit tests
# ---------------------------------------------------------------------------


class TestNormalizeStationIds:
    """Tests for _normalize_station_ids helper."""

    def test_single_string_returns_list_with_one_item(self):
        """A plain UUID string is wrapped in a list."""
        result = _normalize_station_ids(MOCK_STATION_ID_1)
        assert result == [MOCK_STATION_ID_1]

    def test_empty_string_returns_empty_list(self):
        """An empty string results in an empty list."""
        assert _normalize_station_ids("") == []

    def test_list_of_strings_returned_as_is(self):
        """A list of strings is returned unchanged."""
        ids = [MOCK_STATION_ID_1, MOCK_STATION_ID_2]
        assert _normalize_station_ids(ids) == ids

    def test_list_filters_empty_strings(self):
        """Empty strings inside a list are removed."""
        assert _normalize_station_ids([MOCK_STATION_ID_1, "", MOCK_STATION_ID_2]) == [
            MOCK_STATION_ID_1,
            MOCK_STATION_ID_2,
        ]

    def test_none_returns_empty_list(self):
        """None input results in an empty list."""
        assert _normalize_station_ids(None) == []

    def test_unsupported_type_returns_empty_list(self):
        """Unsupported types (e.g. int, dict) return an empty list."""
        assert _normalize_station_ids(42) == []
        assert _normalize_station_ids({}) == []


# ---------------------------------------------------------------------------
# Config flow integration tests
# ---------------------------------------------------------------------------


@pytest.fixture
def mock_setup_entry():
    """Prevent the integration from being set up during config flow tests."""
    with patch(
        "custom_components.sems.async_setup_entry",
        return_value=None,
    ) as mock:
        yield mock


async def _init_flow(hass: HomeAssistant) -> dict:
    """Start a fresh config flow and return the first result."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}
    )
    return result


async def test_single_station_creates_entry_directly(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    mock_setup_entry,
) -> None:
    """When exactly one station is found the entry is created without a selection step."""
    del enable_custom_integrations

    result = await _init_flow(hass)
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "user"

    with (
        patch(
            "custom_components.sems.sems_api.SemsApi.test_authentication",
            return_value=True,
        ),
        patch(
            "custom_components.sems.sems_api.SemsApi.getPowerStationIds",
            return_value=MOCK_STATION_ID_1,
        ),
        patch("custom_components.sems.sems_api.SemsApi.close") as mock_close,
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_USERNAME: MOCK_USERNAME, CONF_PASSWORD: MOCK_PASSWORD},
        )

    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["title"] == f"Inverter {MOCK_STATION_ID_1}"
    assert result["data"][CONF_STATION_ID] == MOCK_STATION_ID_1
    assert result["data"][CONF_USERNAME] == MOCK_USERNAME
    mock_close.assert_called_once()


async def test_captured_web_login_and_station_list_create_entry(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    mock_setup_entry,
    requests_mock,
) -> None:
    """Use captured SEMS+ responses through login, discovery, and entry creation."""
    del enable_custom_integrations
    examples = Path(__file__).parent.parent / "api_examples"
    login_capture = json.loads(
        (examples / "web_cross_login.json").read_text(encoding="utf-8")
    )
    station_capture = json.loads(
        (examples / "station_list.json").read_text(encoding="utf-8")
    )
    login_response = login_capture["response"]
    station_id = station_capture["data"]["dataList"][0]["id"]
    station_url = (
        f"{login_response['data']['api'].rstrip('/')}"
        "/sems-plant/api/portal/stations/page"
    )
    requests_mock.post(NEW_LOGIN_URL, json=login_response)
    requests_mock.post(station_url, json=station_capture)

    result = await _init_flow(hass)
    with patch(
        "custom_components.sems.sems_api.async_get_clientsession",
        side_effect=RuntimeError("aiohttp unavailable in requests-mock test"),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_USERNAME: MOCK_USERNAME, CONF_PASSWORD: MOCK_PASSWORD},
        )

    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["title"] == f"Inverter {station_id}"
    assert result["data"][CONF_STATION_ID] == station_id
    assert len(requests_mock.request_history) == 2
    station_request = requests_mock.request_history[1]
    assert station_request.url == station_url
    assert station_request.json() == {"current": 1, "size": 100}
    assert "X-Signature" in station_request.headers


async def test_multiple_stations_auto_creates_all_entries(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    mock_setup_entry,
) -> None:
    """When multiple stations are found, all entries are created automatically."""
    del enable_custom_integrations

    result = await _init_flow(hass)

    with (
        patch(
            "custom_components.sems.sems_api.SemsApi.test_authentication",
            return_value=True,
        ),
        patch(
            "custom_components.sems.sems_api.SemsApi.getPowerStationIds",
            return_value=[MOCK_STATION_ID_1, MOCK_STATION_ID_2],
        ),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_USERNAME: MOCK_USERNAME, CONF_PASSWORD: MOCK_PASSWORD},
        )

    # First station is created immediately, no selection step shown
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_STATION_ID] == MOCK_STATION_ID_1

    await hass.async_block_till_done()
    entries = hass.config_entries.async_entries(DOMAIN)
    station_ids = {entry.data[CONF_STATION_ID] for entry in entries}
    assert station_ids == {MOCK_STATION_ID_1, MOCK_STATION_ID_2}
    unique_ids = {entry.unique_id for entry in entries}
    assert unique_ids == {MOCK_STATION_ID_1, MOCK_STATION_ID_2}


async def test_new_station_inherits_account_update_interval(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    mock_setup_entry,
) -> None:
    """Newly discovered stations use the interval already configured for the account."""
    del enable_custom_integrations
    MockConfigEntry(
        domain=DOMAIN,
        unique_id=MOCK_STATION_ID_1,
        data={
            CONF_USERNAME: MOCK_USERNAME,
            CONF_PASSWORD: MOCK_PASSWORD,
            CONF_STATION_ID: MOCK_STATION_ID_1,
        },
        options={CONF_SCAN_INTERVAL: 300},
    ).add_to_hass(hass)

    result = await _init_flow(hass)
    with (
        patch(
            "custom_components.sems.sems_api.SemsApi.test_authentication",
            return_value=True,
        ),
        patch(
            "custom_components.sems.sems_api.SemsApi.getPowerStationIds",
            return_value=[MOCK_STATION_ID_1, MOCK_STATION_ID_2],
        ),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_USERNAME: MOCK_USERNAME,
                CONF_PASSWORD: MOCK_PASSWORD,
                CONF_SCAN_INTERVAL: 60,
            },
        )
        await hass.async_block_till_done()

    assert result["type"] == FlowResultType.ABORT
    new_station = next(
        entry
        for entry in hass.config_entries.async_entries(DOMAIN)
        if entry.data.get(CONF_STATION_ID) == MOCK_STATION_ID_2
    )
    assert new_station.data[CONF_SCAN_INTERVAL] == 300


async def test_single_station_already_configured_aborts(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    mock_setup_entry,
) -> None:
    """Single-station setup aborts when the station is already configured."""
    del enable_custom_integrations

    MockConfigEntry(
        domain=DOMAIN,
        unique_id=MOCK_STATION_ID_1,
        data={
            CONF_USERNAME: "existing@example.com",
            CONF_PASSWORD: "existing_password",
            CONF_STATION_ID: MOCK_STATION_ID_1,
        },
    ).add_to_hass(hass)

    result = await _init_flow(hass)

    original_abort_if_unique = ConfigFlow._abort_if_unique_id_configured

    def assert_no_reload_on_duplicate(
        flow: ConfigFlow,
        updates: dict | None = None,
        reload_on_update: bool = True,
        **kwargs,
    ) -> None:
        assert reload_on_update is False
        original_abort_if_unique(
            flow,
            updates,
            reload_on_update,
            **kwargs,
        )

    with (
        patch(
            "custom_components.sems.sems_api.SemsApi.test_authentication",
            return_value=True,
        ),
        patch(
            "custom_components.sems.sems_api.SemsApi.getPowerStationIds",
            return_value=MOCK_STATION_ID_1,
        ),
        patch.object(
            ConfigFlow,
            "_abort_if_unique_id_configured",
            new=assert_no_reload_on_duplicate,
        ),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_USERNAME: MOCK_USERNAME, CONF_PASSWORD: MOCK_PASSWORD},
        )

    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_invalid_auth_shows_error(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """Invalid credentials surface the invalid_auth error on the user step."""
    del enable_custom_integrations

    result = await _init_flow(hass)

    with (
        patch(
            "custom_components.sems.sems_api.SemsApi.test_authentication",
            return_value=False,
        ),
        patch("custom_components.sems.sems_api.SemsApi.close") as mock_close,
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_USERNAME: MOCK_USERNAME, CONF_PASSWORD: "wrong"},
        )

    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"]["base"] == "invalid_auth"
    mock_close.assert_called_once()


@pytest.mark.parametrize("reauth", [False, True], ids=["setup", "reauth"])
async def test_login_fallback_transport_exhaustion_cannot_connect(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    reauth: bool,
) -> None:
    """Exhausted login transports are outages, not rejected credentials."""
    del enable_custom_integrations
    if reauth:
        entry = MockConfigEntry(
            domain=DOMAIN,
            unique_id=MOCK_STATION_ID_1,
            data={
                CONF_USERNAME: MOCK_USERNAME,
                CONF_PASSWORD: MOCK_PASSWORD,
                CONF_STATION_ID: MOCK_STATION_ID_1,
            },
        )
        entry.add_to_hass(hass)
        result = await entry.start_reauth_flow(hass)
        submitted = {CONF_PASSWORD: "new_password"}
    else:
        result = await _init_flow(hass)
        submitted = {
            CONF_USERNAME: MOCK_USERNAME,
            CONF_PASSWORD: MOCK_PASSWORD,
        }

    connection_error = requests.ConnectionError("offline")
    with (
        patch.object(
            SemsApi,
            "_get_web_login_token",
            side_effect=connection_error,
        ),
        patch.object(
            SemsApi,
            "_get_new_login_token",
            side_effect=connection_error,
        ),
        patch.object(
            SemsApi,
            "_get_legacy_login_token",
            side_effect=connection_error,
        ),
        patch.object(SemsApi, "close") as mock_close,
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], submitted
        )

    assert result["type"] == FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}
    mock_close.assert_called_once()


async def test_login_fallback_mixed_rejection_is_invalid_auth(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """A credential rejection wins over other login transports failing."""
    del enable_custom_integrations
    result = await _init_flow(hass)

    def login_response(url, *args, **kwargs):
        if url == OLD_LOGIN_URL:
            return {"code": "1001", "msg": "invalid credentials", "data": {}}
        raise requests.ConnectionError("offline")

    with (
        patch.object(
            SemsApi,
            "_make_http_request",
            side_effect=login_response,
        ),
        patch.object(SemsApi, "close") as mock_close,
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_USERNAME: MOCK_USERNAME,
                CONF_PASSWORD: "wrong",
            },
        )

    assert result["type"] == FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}
    mock_close.assert_called_once()


async def test_no_stations_found_shows_error(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """When no station IDs are returned the no_stations_found error is shown."""
    del enable_custom_integrations

    result = await _init_flow(hass)

    with (
        patch(
            "custom_components.sems.sems_api.SemsApi.test_authentication",
            return_value=True,
        ),
        patch(
            "custom_components.sems.sems_api.SemsApi.getPowerStationIds",
            return_value=None,
        ),
        patch("custom_components.sems.sems_api.SemsApi.close") as mock_close,
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_USERNAME: MOCK_USERNAME, CONF_PASSWORD: MOCK_PASSWORD},
        )

    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"]["base"] == "no_stations_found"
    mock_close.assert_called_once()


async def test_migrate_entry_sets_unique_id_from_station_id(
    hass: HomeAssistant,
) -> None:
    """Migration sets unique_id from station_id for existing entries."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=1,
        unique_id=None,
        data={
            CONF_USERNAME: MOCK_USERNAME,
            CONF_PASSWORD: MOCK_PASSWORD,
            CONF_STATION_ID: MOCK_STATION_ID_1,
        },
    )
    entry.add_to_hass(hass)

    assert await async_migrate_entry(hass, entry) is None
    assert entry.version == 2
    assert entry.unique_id == MOCK_STATION_ID_1


async def test_migrate_entry_rejects_future_version(
    hass: HomeAssistant,
) -> None:
    """A config entry from a future major version raises a migration error."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=3,
        unique_id=MOCK_STATION_ID_1,
        data={
            CONF_USERNAME: MOCK_USERNAME,
            CONF_PASSWORD: MOCK_PASSWORD,
            CONF_STATION_ID: MOCK_STATION_ID_1,
        },
    )
    entry.add_to_hass(hass)

    with pytest.raises(ConfigEntryError, match="Cannot migrate entry version 3"):
        await async_migrate_entry(hass, entry)


async def test_migrate_entry_wraps_update_failure(
    hass: HomeAssistant,
) -> None:
    """Unexpected migration update failures become ConfigEntryError."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=1,
        unique_id=None,
        data={
            CONF_USERNAME: MOCK_USERNAME,
            CONF_PASSWORD: MOCK_PASSWORD,
            CONF_STATION_ID: MOCK_STATION_ID_1,
        },
    )
    entry.add_to_hass(hass)

    with (
        patch.object(
            hass.config_entries,
            "async_update_entry",
            side_effect=RuntimeError("migration update failed"),
        ),
        pytest.raises(
            ConfigEntryError, match="Failed to migrate the SEMS config entry"
        ),
    ):
        await async_migrate_entry(hass, entry)


async def test_rate_limited_shows_retry_after(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """A rate limit during setup is shown as a retryable error with its delay."""
    del enable_custom_integrations

    result = await _init_flow(hass)

    with patch(
        "custom_components.sems.sems_api.SemsApi.test_authentication",
        side_effect=SemsRateLimitedError(retry_after=90),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_USERNAME: MOCK_USERNAME, CONF_PASSWORD: MOCK_PASSWORD},
        )

    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"]["base"] == "rate_limited"
    assert result["description_placeholders"]["retry_after"] == "90"


async def test_other_api_error_shows_cannot_connect(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """Other API errors during setup are retryable connection errors."""
    del enable_custom_integrations

    result = await _init_flow(hass)

    with patch(
        "custom_components.sems.sems_api.SemsApi.test_authentication",
        side_effect=HomeAssistantError("gateway unavailable"),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_USERNAME: MOCK_USERNAME, CONF_PASSWORD: MOCK_PASSWORD},
        )

    assert result["type"] == FlowResultType.FORM
    assert result["errors"]["base"] == "cannot_connect"


@pytest.mark.parametrize(
    ("error", "expected_error"),
    [
        (CannotConnect("connection failed"), "cannot_connect"),
        (RuntimeError("unexpected failure"), "unknown"),
    ],
)
async def test_user_step_handles_connection_and_unexpected_errors(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    error: Exception,
    expected_error: str,
) -> None:
    """Connection and unexpected failures surface an error on the setup form."""
    del enable_custom_integrations

    result = await _init_flow(hass)
    with patch(
        "custom_components.sems.sems_api.SemsApi.test_authentication",
        side_effect=error,
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_USERNAME: MOCK_USERNAME, CONF_PASSWORD: MOCK_PASSWORD},
        )

    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"]["base"] == expected_error


@pytest.mark.parametrize(
    ("error", "expected_error"),
    [
        (HomeAssistantError("connection failed"), "cannot_connect"),
        (RuntimeError("unexpected failure"), "unknown"),
    ],
)
async def test_reauth_handles_connection_and_unexpected_errors(
    hass: HomeAssistant,
    error: Exception,
    expected_error: str,
) -> None:
    """Connection and unexpected failures surface an error on reauthentication."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=MOCK_STATION_ID_1,
        data={
            CONF_USERNAME: MOCK_USERNAME,
            CONF_PASSWORD: MOCK_PASSWORD,
            CONF_STATION_ID: MOCK_STATION_ID_1,
        },
    )
    entry.add_to_hass(hass)
    result = await entry.start_reauth_flow(hass)

    with (
        patch(
            "custom_components.sems.sems_api.SemsApi.test_authentication",
            side_effect=error,
        ),
        patch("custom_components.sems.sems_api.SemsApi.close") as mock_close,
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_PASSWORD: "new_password"}
        )

    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"
    mock_close.assert_called_once()
    assert result["errors"]["base"] == expected_error


async def test_reconfigure_updates_account_and_station(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    mock_setup_entry,
) -> None:
    """Reconfigure validates credentials and updates the selected station."""
    del enable_custom_integrations
    second_entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=MOCK_STATION_ID_2,
        title=f"Inverter {MOCK_STATION_ID_2}",
        data={
            CONF_USERNAME: MOCK_USERNAME,
            CONF_PASSWORD: MOCK_PASSWORD,
            CONF_STATION_ID: MOCK_STATION_ID_2,
        },
    )
    second_entry.add_to_hass(hass)
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=MOCK_STATION_ID_1,
        title=f"Inverter {MOCK_STATION_ID_1}",
        data={
            CONF_USERNAME: MOCK_USERNAME,
            CONF_PASSWORD: MOCK_PASSWORD,
            CONF_STATION_ID: MOCK_STATION_ID_1,
        },
    )
    entry.add_to_hass(hass)

    result = await entry.start_reconfigure_flow(hass)
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "reconfigure"

    with (
        patch(
            "custom_components.sems.sems_api.SemsApi.test_authentication",
            return_value=True,
        ),
        patch(
            "custom_components.sems.sems_api.SemsApi.getPowerStationIds",
            return_value=[MOCK_STATION_ID_1, MOCK_STATION_ID_2],
        ),
        patch("custom_components.sems.sems_api.SemsApi.close") as mock_close,
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_USERNAME: "new@example.com",
                CONF_PASSWORD: "new_password",
                CONF_STATION_ID: MOCK_STATION_ID_1,
            },
        )

    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.unique_id == MOCK_STATION_ID_1
    assert entry.title == f"Inverter {MOCK_STATION_ID_1}"
    assert entry.data[CONF_USERNAME] == "new@example.com"
    assert entry.data[CONF_PASSWORD] == "new_password"
    assert entry.data[CONF_STATION_ID] == MOCK_STATION_ID_1
    assert second_entry.data[CONF_USERNAME] == "new@example.com"
    assert second_entry.data[CONF_PASSWORD] == "new_password"
    mock_close.assert_called_once()


async def test_reconfigure_station_change_clears_old_registry(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    mock_setup_entry,
) -> None:
    """Changing stations removes the old entry's entities and devices."""
    del enable_custom_integrations
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=MOCK_STATION_ID_1,
        data={
            CONF_USERNAME: MOCK_USERNAME,
            CONF_PASSWORD: MOCK_PASSWORD,
            CONF_STATION_ID: MOCK_STATION_ID_1,
        },
    )
    entry.add_to_hass(hass)

    ent_reg = er.async_get(hass)
    entity_entry = ent_reg.async_get_or_create(
        Platform.SENSOR,
        DOMAIN,
        "old-station-sensor",
        config_entry=entry,
    )
    dev_reg = dr.async_get(hass)
    dev_reg.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, "old-station-device")},
    )

    result = await entry.start_reconfigure_flow(hass)

    async def reload_creates_new_registry(entry_id: str) -> bool:
        ent_reg.async_get_or_create(
            Platform.SENSOR,
            DOMAIN,
            "new-station-sensor",
            config_entry=entry,
        )
        dev_reg.async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, "new-station-device")},
        )
        return True

    with (
        patch(
            "custom_components.sems.sems_api.SemsApi.test_authentication",
            return_value=True,
        ),
        patch(
            "custom_components.sems.sems_api.SemsApi.getPowerStationIds",
            return_value=[MOCK_STATION_ID_2],
        ),
        patch("custom_components.sems.sems_api.SemsApi.close"),
        patch.object(
            hass.config_entries,
            "async_reload",
            side_effect=reload_creates_new_registry,
        ),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_USERNAME: MOCK_USERNAME,
                CONF_PASSWORD: "new_password",
                CONF_STATION_ID: MOCK_STATION_ID_2,
            },
        )

    assert result["type"] == FlowResultType.ABORT
    assert ent_reg.async_get(entity_entry.entity_id) is None
    assert (
        ent_reg.async_get_entity_id(Platform.SENSOR, DOMAIN, "new-station-sensor")
        is not None
    )
    devices = dr.async_entries_for_config_entry(dev_reg, entry.entry_id)
    assert len(devices) == 1
    assert (DOMAIN, "new-station-device") in devices[0].identifiers


async def test_reconfigure_station_change_preserves_registry_on_reload_failure(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    mock_setup_entry,
) -> None:
    """A failed sibling reload preserves the original station registry."""
    del enable_custom_integrations
    new_station_id = "bbbbbbbb-bbbb-cccc-dddd-eeeeeeeeeeee"
    sibling = MockConfigEntry(
        domain=DOMAIN,
        unique_id=MOCK_STATION_ID_2,
        data={
            CONF_USERNAME: MOCK_USERNAME,
            CONF_PASSWORD: MOCK_PASSWORD,
            CONF_STATION_ID: MOCK_STATION_ID_2,
        },
    )
    sibling.add_to_hass(hass)
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=MOCK_STATION_ID_1,
        data={
            CONF_USERNAME: MOCK_USERNAME,
            CONF_PASSWORD: MOCK_PASSWORD,
            CONF_STATION_ID: MOCK_STATION_ID_1,
        },
    )
    entry.add_to_hass(hass)
    ent_reg = er.async_get(hass)
    entity_entry = ent_reg.async_get_or_create(
        Platform.SENSOR,
        DOMAIN,
        "old-station-sensor",
        config_entry=entry,
    )
    dev_reg = dr.async_get(hass)
    dev_reg.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, "old-station-device")},
    )

    result = await entry.start_reconfigure_flow(hass)
    schedule_calls: list[tuple[str, str]] = []
    target_failed = False

    async def fail_target_reload(entry_id: str) -> bool:
        nonlocal target_failed
        affected = sibling if entry_id == sibling.entry_id else entry
        schedule_calls.append((entry_id, affected.data[CONF_USERNAME]))
        if entry_id == entry.entry_id and not target_failed:
            target_failed = True
            raise RuntimeError("reload failed")
        return True

    with (
        patch.object(SemsApi, "test_authentication", return_value=True),
        patch.object(
            SemsApi,
            "getPowerStationIds",
            return_value=[MOCK_STATION_ID_2, new_station_id],
        ),
        patch.object(SemsApi, "close"),
        patch.object(
            hass.config_entries,
            "async_reload",
            side_effect=fail_target_reload,
        ),
        pytest.raises(RuntimeError, match="reload failed"),
    ):
        await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_USERNAME: "new@example.com",
                CONF_PASSWORD: "new_password",
                CONF_STATION_ID: new_station_id,
            },
        )

    assert entry.unique_id == MOCK_STATION_ID_1
    assert entry.data[CONF_STATION_ID] == MOCK_STATION_ID_1
    assert sibling.data[CONF_USERNAME] == MOCK_USERNAME
    restored_entity = ent_reg.async_get(entity_entry.entity_id)
    assert restored_entity is not None
    assert restored_entity.unique_id == entity_entry.unique_id
    assert len(dr.async_entries_for_config_entry(dev_reg, entry.entry_id)) == 1
    assert schedule_calls == [
        (sibling.entry_id, "new@example.com"),
        (entry.entry_id, "new@example.com"),
        (sibling.entry_id, MOCK_USERNAME),
        (entry.entry_id, MOCK_USERNAME),
    ]


async def test_reconfigure_preserves_target_when_reload_scheduling_fails(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    mock_setup_entry,
) -> None:
    """A target reload failure happens before entry or registry mutation."""
    del enable_custom_integrations
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=MOCK_STATION_ID_1,
        data={
            CONF_USERNAME: MOCK_USERNAME,
            CONF_PASSWORD: MOCK_PASSWORD,
            CONF_STATION_ID: MOCK_STATION_ID_1,
        },
    )
    entry.add_to_hass(hass)
    ent_reg = er.async_get(hass)
    entity_entry = ent_reg.async_get_or_create(
        Platform.SENSOR,
        DOMAIN,
        "old-target-station-sensor",
        config_entry=entry,
    )
    ent_reg.async_update_entity(
        entity_entry.entity_id,
        name="Customized old station",
        icon="mdi:home-assistant",
    )
    dev_reg = dr.async_get(hass)
    dev_reg.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, "old-target-station-device")},
    )

    result = await entry.start_reconfigure_flow(hass)

    target_reload_attempts = 0

    async def fail_reload_after_commit(entry_id: str) -> bool:
        nonlocal target_reload_attempts
        target_reload_attempts += 1
        assert entry_id == entry.entry_id
        if target_reload_attempts == 1:
            assert entry.data[CONF_USERNAME] == "new@example.com"
            assert entry.data[CONF_STATION_ID] == MOCK_STATION_ID_2
            raise RuntimeError("target reload failed")
        assert entry.data[CONF_USERNAME] == MOCK_USERNAME
        assert entry.data[CONF_STATION_ID] == MOCK_STATION_ID_1
        return True

    with (
        patch.object(SemsApi, "test_authentication", return_value=True),
        patch.object(
            SemsApi,
            "getPowerStationIds",
            return_value=[MOCK_STATION_ID_2],
        ),
        patch.object(SemsApi, "close"),
        patch.object(
            hass.config_entries,
            "async_reload",
            side_effect=fail_reload_after_commit,
        ),
        pytest.raises(RuntimeError, match="target reload failed"),
    ):
        await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_USERNAME: "new@example.com",
                CONF_PASSWORD: "new_password",
                CONF_STATION_ID: MOCK_STATION_ID_2,
            },
        )

    assert entry.unique_id == MOCK_STATION_ID_1
    assert entry.data[CONF_USERNAME] == MOCK_USERNAME
    assert entry.data[CONF_STATION_ID] == MOCK_STATION_ID_1
    restored_entity = ent_reg.async_get(entity_entry.entity_id)
    assert restored_entity is not None
    assert restored_entity.unique_id == entity_entry.unique_id
    assert len(dr.async_entries_for_config_entry(dev_reg, entry.entry_id)) == 1


async def test_reconfigure_rolls_back_when_reload_returns_false(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    mock_setup_entry,
) -> None:
    """A false reload result restores the old station and registry."""
    del enable_custom_integrations
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=MOCK_STATION_ID_1,
        data={
            CONF_USERNAME: MOCK_USERNAME,
            CONF_PASSWORD: MOCK_PASSWORD,
            CONF_STATION_ID: MOCK_STATION_ID_1,
        },
    )
    entry.add_to_hass(hass)

    ent_reg = er.async_get(hass)
    entity_entry = ent_reg.async_get_or_create(
        Platform.SENSOR,
        DOMAIN,
        "old-false-reload-sensor",
        config_entry=entry,
    )

    result = await entry.start_reconfigure_flow(hass)
    with (
        patch.object(SemsApi, "test_authentication", return_value=True),
        patch.object(
            SemsApi,
            "getPowerStationIds",
            return_value=[MOCK_STATION_ID_2],
        ),
        patch.object(SemsApi, "close"),
        patch.object(hass.config_entries, "async_reload", return_value=False),
        pytest.raises(HomeAssistantError, match="Rollback reload failed"),
    ):
        await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_USERNAME: "new@example.com",
                CONF_PASSWORD: "new_password",
                CONF_STATION_ID: MOCK_STATION_ID_2,
            },
        )

    assert entry.data[CONF_USERNAME] == MOCK_USERNAME
    assert entry.data[CONF_STATION_ID] == MOCK_STATION_ID_1
    restored_entity = ent_reg.async_get(entity_entry.entity_id)
    assert restored_entity is not None
    assert restored_entity.unique_id == entity_entry.unique_id


async def test_reconfigure_rolls_back_when_post_clear_reload_returns_false(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    mock_setup_entry,
) -> None:
    """A station reconfigure rolls back if the post-clear reload fails."""
    del enable_custom_integrations
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=MOCK_STATION_ID_1,
        data={
            CONF_USERNAME: MOCK_USERNAME,
            CONF_PASSWORD: MOCK_PASSWORD,
            CONF_STATION_ID: MOCK_STATION_ID_1,
        },
    )
    entry.add_to_hass(hass)
    reload_attempts = 0
    external_entry = MockConfigEntry(domain="external", title="External")
    external_entry.add_to_hass(hass)
    ent_reg = er.async_get(hass)
    entity_entry = ent_reg.async_get_or_create(
        Platform.SENSOR,
        DOMAIN,
        "rollback-sensor",
        config_entry=entry,
    )
    ent_reg.async_update_entity(
        entity_entry.entity_id,
        name="Customized rollback sensor",
        icon="mdi:backup",
    )
    ent_reg.async_update_entity_options(
        entity_entry.entity_id,
        "sensor",
        {"custom": "preserved"},
    )
    dev_reg = dr.async_get(hass)
    external_device = dev_reg.async_get_or_create(
        config_entry_id=external_entry.entry_id,
        identifiers={("external", "shared-device")},
    )
    ent_reg.async_update_entity(
        entity_entry.entity_id,
        device_id=external_device.id,
    )
    parent_device = dev_reg.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, "rollback-parent")},
        name="Customized rollback parent",
    )
    device_entry = dev_reg.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, "rollback-device")},
        name="Customized rollback device",
        via_device_id=parent_device.id,
    )

    async def reload_sequence(entry_id: str) -> bool:
        nonlocal reload_attempts
        reload_attempts += 1
        return False

    result = await entry.start_reconfigure_flow(hass)
    with (
        patch.object(SemsApi, "test_authentication", return_value=True),
        patch.object(
            SemsApi,
            "getPowerStationIds",
            return_value=[MOCK_STATION_ID_2],
        ),
        patch.object(SemsApi, "close"),
        patch.object(
            hass.config_entries,
            "async_reload",
            side_effect=reload_sequence,
        ),
        pytest.raises(
            HomeAssistantError,
            match="reload failed",
        ),
    ):
        await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_USERNAME: "new@example.com",
                CONF_PASSWORD: "new_password",
                CONF_STATION_ID: MOCK_STATION_ID_2,
            },
        )

    assert entry.data[CONF_USERNAME] == MOCK_USERNAME
    assert entry.data[CONF_STATION_ID] == MOCK_STATION_ID_1
    restored_entity = ent_reg.async_get(entity_entry.entity_id)
    assert restored_entity is not None
    assert restored_entity.name == "Customized rollback sensor"
    assert restored_entity.icon == "mdi:backup"
    assert restored_entity.options["sensor"]["custom"] == "preserved"
    assert restored_entity.device_id == external_device.id
    assert restored_entity.device_id == external_device.id
    restored_devices = dr.async_entries_for_config_entry(dev_reg, entry.entry_id)
    assert len(restored_devices) == 2
    restored_child = next(
        device
        for device in restored_devices
        if (DOMAIN, "rollback-device") in device.identifiers
    )
    assert restored_child.via_device_id is not None


async def test_reconfigure_reports_failed_compensation_reload(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    mock_setup_entry,
) -> None:
    """A failed rollback reload is surfaced instead of hidden."""
    del enable_custom_integrations
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=MOCK_STATION_ID_1,
        data={
            CONF_USERNAME: MOCK_USERNAME,
            CONF_PASSWORD: MOCK_PASSWORD,
            CONF_STATION_ID: MOCK_STATION_ID_1,
        },
    )
    entry.add_to_hass(hass)
    reload_attempts = 0

    async def reload_then_fail(entry_id: str) -> bool:
        nonlocal reload_attempts
        reload_attempts += 1
        if reload_attempts == 1:
            raise RuntimeError("new reload failed")
        raise RuntimeError("rollback reload failed")

    result = await entry.start_reconfigure_flow(hass)
    with (
        patch.object(SemsApi, "test_authentication", return_value=True),
        patch.object(
            SemsApi,
            "getPowerStationIds",
            return_value=[MOCK_STATION_ID_2],
        ),
        patch.object(SemsApi, "close"),
        patch.object(
            hass.config_entries,
            "async_reload",
            side_effect=reload_then_fail,
        ),
        pytest.raises(HomeAssistantError, match="Rollback reload failed"),
    ):
        await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_USERNAME: "new@example.com",
                CONF_PASSWORD: "new_password",
                CONF_STATION_ID: MOCK_STATION_ID_2,
            },
        )

    assert entry.data[CONF_USERNAME] == MOCK_USERNAME
    assert reload_attempts == 2


async def test_reconfigure_moves_only_stations_owned_by_new_account(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    mock_setup_entry,
) -> None:
    """Reconfigure splits old entries while refreshing the target account group."""
    del enable_custom_integrations
    new_station_id = "bbbbbbbb-bbbb-cccc-dddd-eeeeeeeeeeee"
    target_account_station_id = "cccccccc-dddd-eeee-ffff-000000000000"
    sibling = MockConfigEntry(
        domain=DOMAIN,
        unique_id=MOCK_STATION_ID_2,
        data={
            CONF_USERNAME: MOCK_USERNAME,
            CONF_PASSWORD: MOCK_PASSWORD,
            CONF_STATION_ID: MOCK_STATION_ID_2,
        },
    )
    sibling.add_to_hass(hass)
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=MOCK_STATION_ID_1,
        data={
            CONF_USERNAME: MOCK_USERNAME,
            CONF_PASSWORD: MOCK_PASSWORD,
            CONF_STATION_ID: MOCK_STATION_ID_1,
        },
    )
    entry.add_to_hass(hass)
    target_account_entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=target_account_station_id,
        data={
            CONF_USERNAME: "new@example.com",
            CONF_PASSWORD: "old_password",
            CONF_STATION_ID: target_account_station_id,
        },
    )
    target_account_entry.add_to_hass(hass)

    result = await entry.start_reconfigure_flow(hass)
    with (
        patch.object(SemsApi, "test_authentication", return_value=True),
        patch.object(
            SemsApi,
            "getPowerStationIds",
            return_value=[new_station_id, target_account_station_id],
        ),
        patch.object(SemsApi, "close"),
        patch.object(
            hass.config_entries, "async_reload", return_value=True
        ) as reload_entry,
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_USERNAME: "new@example.com",
                CONF_PASSWORD: "new_password",
                CONF_STATION_ID: new_station_id,
            },
        )

    assert result["type"] == FlowResultType.ABORT
    assert entry.data[CONF_USERNAME] == "new@example.com"
    assert entry.data[CONF_STATION_ID] == new_station_id
    assert sibling.data == {
        CONF_USERNAME: MOCK_USERNAME,
        CONF_PASSWORD: MOCK_PASSWORD,
        CONF_STATION_ID: MOCK_STATION_ID_2,
    }
    assert target_account_entry.data[CONF_PASSWORD] == "new_password"
    assert {call.args[0] for call in reload_entry.call_args_list} == {
        entry.entry_id,
        target_account_entry.entry_id,
    }


async def test_reconfigure_rejects_station_not_in_account(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """Reconfigure rejects a station the validated account cannot use."""
    del enable_custom_integrations
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=MOCK_STATION_ID_1,
        data={
            CONF_USERNAME: MOCK_USERNAME,
            CONF_PASSWORD: MOCK_PASSWORD,
            CONF_STATION_ID: MOCK_STATION_ID_1,
        },
    )
    entry.add_to_hass(hass)

    result = await entry.start_reconfigure_flow(hass)
    with (
        patch(
            "custom_components.sems.sems_api.SemsApi.test_authentication",
            return_value=True,
        ),
        patch(
            "custom_components.sems.sems_api.SemsApi.getPowerStationIds",
            return_value=[MOCK_STATION_ID_1],
        ),
        patch("custom_components.sems.sems_api.SemsApi.close"),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_USERNAME: MOCK_USERNAME,
                CONF_PASSWORD: "new_password",
                CONF_STATION_ID: MOCK_STATION_ID_2,
            },
        )

    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "reconfigure"
    assert result["errors"]["base"] == "station_not_available"


async def test_reconfigure_rejects_no_stations(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """Reconfigure reports accounts that have no discovered stations."""
    del enable_custom_integrations
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=MOCK_STATION_ID_1,
        data={
            CONF_USERNAME: MOCK_USERNAME,
            CONF_PASSWORD: MOCK_PASSWORD,
            CONF_STATION_ID: MOCK_STATION_ID_1,
        },
    )
    entry.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)

    with (
        patch(
            "custom_components.sems.sems_api.SemsApi.test_authentication",
            return_value=True,
        ),
        patch(
            "custom_components.sems.sems_api.SemsApi.getPowerStationIds",
            return_value=[],
        ),
        patch("custom_components.sems.sems_api.SemsApi.close"),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_USERNAME: MOCK_USERNAME,
                CONF_PASSWORD: "new_password",
                CONF_STATION_ID: MOCK_STATION_ID_1,
            },
        )

    assert result["type"] == FlowResultType.FORM
    assert result["errors"]["base"] == "no_stations_found"


async def test_reconfigure_rejects_duplicate_station(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """Reconfigure rejects a station already owned by another entry."""
    del enable_custom_integrations
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=MOCK_STATION_ID_1,
        data={
            CONF_USERNAME: MOCK_USERNAME,
            CONF_PASSWORD: MOCK_PASSWORD,
            CONF_STATION_ID: MOCK_STATION_ID_1,
        },
    )
    entry.add_to_hass(hass)
    duplicate = MockConfigEntry(
        domain=DOMAIN,
        unique_id=MOCK_STATION_ID_2,
        data={
            CONF_USERNAME: "other@example.com",
            CONF_PASSWORD: "other_password",
            CONF_STATION_ID: MOCK_STATION_ID_2,
        },
    )
    duplicate.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)

    with (
        patch(
            "custom_components.sems.sems_api.SemsApi.test_authentication",
            return_value=True,
        ),
        patch(
            "custom_components.sems.sems_api.SemsApi.getPowerStationIds",
            return_value=[MOCK_STATION_ID_2],
        ),
        patch("custom_components.sems.sems_api.SemsApi.close"),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_USERNAME: "new@example.com",
                CONF_PASSWORD: "new_password",
                CONF_STATION_ID: MOCK_STATION_ID_2,
            },
        )

    assert result["type"] == FlowResultType.FORM
    assert result["errors"]["base"] == "station_already_configured"


@pytest.mark.parametrize(
    ("error", "expected_error"),
    [
        (CannotConnect("offline"), "cannot_connect"),
        (InvalidAuth("rejected"), "invalid_auth"),
        (SemsRateLimitedError(retry_after=90), "rate_limited"),
        (HomeAssistantError("failed"), "cannot_connect"),
        (RuntimeError("unexpected"), "unknown"),
    ],
)
async def test_reconfigure_handles_validation_errors(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    error: Exception,
    expected_error: str,
) -> None:
    """Reconfigure surfaces validation failures without changing the entry."""
    del enable_custom_integrations
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=MOCK_STATION_ID_1,
        data={
            CONF_USERNAME: MOCK_USERNAME,
            CONF_PASSWORD: MOCK_PASSWORD,
            CONF_STATION_ID: MOCK_STATION_ID_1,
        },
    )
    entry.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)

    with (
        patch(
            "custom_components.sems.sems_api.SemsApi.test_authentication",
            side_effect=error,
        ),
        patch("custom_components.sems.sems_api.SemsApi.close") as mock_close,
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_USERNAME: MOCK_USERNAME,
                CONF_PASSWORD: "new_password",
                CONF_STATION_ID: MOCK_STATION_ID_1,
            },
        )

    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "reconfigure"
    assert result["errors"]["base"] == expected_error
    mock_close.assert_called_once()
