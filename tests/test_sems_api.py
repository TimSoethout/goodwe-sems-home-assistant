"""Tests for the SEMS API module."""

import asyncio
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path
from threading import Event
from unittest.mock import Mock, call, patch

import aiohttp
import pytest
import requests
from homeassistant.exceptions import HomeAssistantError

from custom_components.sems import SemsData
from custom_components.sems.api.async_transport import (
    AioHttpResponseAdapter,
    AsyncSemsTransport,
)
from custom_components.sems.api.controls import (
    find_control_function,
    parse_control_attributes,
)
from custom_components.sems.api.web_adapter import normalize_battery_rack
from custom_components.sems.const import (
    parse_float,
    redact_for_log,
    redact_sensitive_text,
    redact_value,
)
from custom_components.sems.sems_api import (
    NEW_LOGIN_URL,
    OLD_LOGIN_URL,
    OutOfRetries,
    SemsApi,
    SemsAuthExpiredError,
    SemsConnectionError,
    SemsPermissionError,
    SemsRateLimitedError,
    _safe_url_for_log,
)
from custom_components.sems.sensor import sensor_options_for_data

# Test data constants - anonymized for privacy
MOCK_INVERTER_SN = "GW0000SN000TEST1"
MOCK_POWER_STATION_ID = "12345678-1234-5678-9abc-123456789abc"
SUCCESS_MESSAGE = "操作成功"
API_EXAMPLES_DIR = Path(__file__).parent.parent / "api_examples"


class FakeAsyncResponse:
    """Small aiohttp response stand-in for transport unit tests."""

    def __init__(self) -> None:
        self.status = 200
        self.headers = {"Content-Type": "application/json"}
        self.url = "https://example.com/api"
        self.payload = {"code": 0, "data": {"ok": True}}

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def text(self) -> str:
        return '{"code": 0, "data": {"ok": true}}'

    async def json(self, content_type=None):
        return self.payload


class FakeInvalidJsonResponse(FakeAsyncResponse):
    """aiohttp response stand-in whose JSON decoding fails."""

    async def text(self) -> str:
        return "not-json"

    async def json(self, content_type=None):
        raise json.JSONDecodeError("invalid", "not-json", 0)


class FakeAsyncSession:
    """Small aiohttp session stand-in."""

    def request(self, *args, **kwargs):
        return FakeAsyncResponse()


class FakeInvalidJsonSession:
    """aiohttp session stand-in for invalid JSON."""

    def request(self, *args, **kwargs):
        return FakeInvalidJsonResponse()


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (12, 12.0),
        ("12.5", 12.5),
        (None, None),
        ("", None),
        ("NaN", None),
        ("inf", None),
        ({}, None),
    ],
)
def test_parse_float(value: object, expected: float | None) -> None:
    """API numeric conversion rejects invalid and non-finite values."""
    assert parse_float(value) == expected


def test_aiohttp_response_adapter() -> None:
    """aiohttp response compatibility preserves status and JSON handling."""
    response = AioHttpResponseAdapter(
        status_code=200,
        headers={"Content-Type": "application/json"},
        url="https://example.com/api",
        text='{"code": 0}',
        payload={"code": 0},
    )
    response.raise_for_status()
    assert response.json() == {"code": 0}

    error = AioHttpResponseAdapter(
        status_code=429,
        headers={"Retry-After": "60"},
        url="https://example.com/api",
        text="rate limited",
        payload=None,
    )
    with pytest.raises(requests.HTTPError) as err:
        error.raise_for_status()
    assert "429" in str(err.value)
    assert err.value.response is not None
    assert err.value.response.status_code == 429
    assert err.value.response.url == "https://example.com/api"
    assert err.value.response.headers["Retry-After"] == "60"
    assert err.value.response.text == "rate limited"

    empty = AioHttpResponseAdapter(
        status_code=200,
        headers={},
        url="https://example.com/api",
        text="",
        payload=None,
    )
    with pytest.raises(ValueError, match="Empty response body"):
        empty.json()

    invalid = AioHttpResponseAdapter(
        status_code=200,
        headers={},
        url="https://example.com/api",
        text="not-json",
        payload=None,
    )
    with pytest.raises(json.JSONDecodeError):
        invalid.json()


@pytest.mark.asyncio
async def test_async_sems_transport_request() -> None:
    """Async SEMS transport returns the compatibility response shape."""
    transport = AsyncSemsTransport(FakeAsyncSession())  # type: ignore[arg-type]
    response = await transport.request(
        "POST",
        "https://example.com/api",
        {"Authorization": "test"},
        '{"test": true}',
        None,
    )
    assert response.status_code == 200
    assert response.json()["data"] == {"ok": True}

    invalid_transport = AsyncSemsTransport(
        FakeInvalidJsonSession()  # type: ignore[arg-type]
    )
    invalid_response = await invalid_transport.request(
        "POST",
        "https://example.com/api",
        {},
        None,
        None,
    )
    assert invalid_response.text == "not-json"


def test_control_metadata_resolution() -> None:
    """Dedicated functions win over the shared status-setting fallback."""
    functions = {
        "functions": [
            {"translateKey": "status_setting", "address": "80017", "id": "1"},
            {"translateKey": "start_up", "address": "40330", "id": "2"},
        ]
    }
    assert find_control_function(functions, "start_up") == functions["functions"][1]
    assert find_control_function(functions, "restart") == functions["functions"][0]
    assert parse_control_attributes(
        {
            "translateKey": "status_setting",
            "address": "80017",
            "id": "1",
            "controlAttr": [{"transKey": "restart", "value": "1"}],
        },
        "restart",
    ) == ("80017", "1", 1, "status_setting", "restart")
    assert (
        parse_control_attributes(
            {
                "translateKey": "status_setting",
                "address": "80017",
                "id": "1",
                "controlAttr": "not-json",
            },
            "restart",
        )
        is None
    )
    assert (
        parse_control_attributes(
            {
                "translateKey": "status_setting",
                "address": None,
                "id": "1",
                "controlAttr": [{"transKey": "restart", "value": "1"}],
            },
            "restart",
        )
        is None
    )
    assert (
        parse_control_attributes(
            {
                "translateKey": "start_up",
                "address": "40330",
                "id": "2",
                "controlAttr": [{"transKey": "start_up"}],
            },
            "start_up",
        )
        is None
    )
    assert (
        parse_control_attributes(
            {
                "translateKey": "start_up",
                "address": "40330",
                "id": "2",
                "controlAttr": {"transKey": "start_up", "value": "0"},
            },
            "start_up",
        )
        is None
    )
    assert find_control_function({}, "restart") is None


def test_battery_rack_normalization() -> None:
    """Flat battery-rack factors become the existing legacy rollup shape."""
    data = normalize_battery_rack(
        {
            "pbattery": 1200,
            "vbattery": 400,
            "ibattery": -3,
            "soc": 85,
            "soh": 98,
            "bms_temperature": 24,
        }
    )
    assert data["battery_count"] == 1
    assert data["more_batterys"] == [
        {
            "pbattery": 1200,
            "vbattery": 400,
            "ibattery": -3,
            "soc": 85,
            "soh": 98,
            "bms_temperature": 24,
        }
    ]


def test_battery_rack_normalization_without_telemetry() -> None:
    """Keep counters and add an empty slot when rack telemetry is unavailable."""
    data = normalize_battery_rack({"status": 5, "eChargeDay": 5.3})

    assert data == {
        "status": 5,
        "eChargeDay": 5.3,
        "battery_count": 1,
        "more_batterys": [{}],
    }


class TestSemsApi:
    """Test class for SemsApi."""

    def setup_method(self):
        """Set up test fixtures."""
        self.hass = Mock()
        self.username = "test_user"
        self.password = "test_password"
        self.api = SemsApi(self.hass, self.username, self.password)

    def test_init(self):
        """Test SemsApi initialization."""
        assert self.api._hass == self.hass
        assert self.api._username == self.username
        assert self.api._password == self.password
        assert self.api._token is None

    def test_async_transport_falls_back_when_injected_session_is_unavailable(self):
        """Test the compatibility constructor rejects no usable HA loop safely."""
        api = SemsApi(
            Mock(),
            "test_user",
            "test_password",
            use_async_transport=True,
        )
        assert api._aiohttp_transport is None
        assert api._aiohttp_loop is None

    def test_async_transport_bridge_unavailable_and_timeout(self):
        """Test the sync bridge maps unavailable and timed-out async sessions."""
        with pytest.raises(requests.ConnectionError, match="unavailable"):
            self.api._execute_async_http_request(
                "POST",
                "https://example.com/api",
                {},
                None,
                None,
            )

        self.api._aiohttp_loop = Mock(spec=asyncio.AbstractEventLoop)
        self.api._aiohttp_transport = Mock()
        future = Mock()
        future.result.side_effect = TimeoutError
        with (
            patch(
                "custom_components.sems.sems_api.asyncio.run_coroutine_threadsafe",
                return_value=future,
            ),
            pytest.raises(requests.Timeout, match="timed out"),
        ):
            self.api._execute_async_http_request(
                "POST",
                "https://example.com/api",
                {},
                None,
                None,
            )

    def test_async_transport_bridge_maps_client_and_runtime_errors(self):
        """Test aiohttp and loop failures become requests exceptions."""
        self.api._aiohttp_loop = Mock(spec=asyncio.AbstractEventLoop)
        self.api._aiohttp_transport = Mock()

        future = Mock()
        future.result.side_effect = aiohttp.ClientError("offline")
        with (
            patch(
                "custom_components.sems.sems_api.asyncio.run_coroutine_threadsafe",
                return_value=future,
            ),
            pytest.raises(requests.ConnectionError, match="offline"),
        ):
            self.api._execute_async_http_request(
                "POST",
                "https://example.com/api",
                {},
                None,
                None,
            )

        future.result.side_effect = RuntimeError("loop closed")
        with (
            patch(
                "custom_components.sems.sems_api.asyncio.run_coroutine_threadsafe",
                return_value=future,
            ),
            pytest.raises(requests.ConnectionError, match="loop closed"),
        ):
            self.api._execute_async_http_request(
                "POST",
                "https://example.com/api",
                {},
                None,
                None,
            )

        with (
            patch(
                "custom_components.sems.sems_api.asyncio.run_coroutine_threadsafe",
                side_effect=RuntimeError("loop closed while scheduling"),
            ),
            pytest.raises(
                requests.ConnectionError, match="loop closed while scheduling"
            ),
        ):
            self.api._execute_async_http_request(
                "POST",
                "https://example.com/api",
                {},
                None,
                None,
            )

    def test_make_http_request_uses_async_transport_adapter(self):
        """Test the compatibility HTTP method consumes the aiohttp adapter."""
        adapter = AioHttpResponseAdapter(
            status_code=200,
            headers={},
            url="https://example.com/api",
            text='{"code": 0, "data": {"ok": true}}',
            payload={"code": 0, "data": {"ok": True}},
        )
        self.api._aiohttp_loop = Mock(spec=asyncio.AbstractEventLoop)
        self.api._aiohttp_transport = Mock()
        with patch.object(
            self.api,
            "_execute_async_http_request",
            return_value=adapter,
        ):
            result = self.api._make_http_request(
                "https://example.com/api",
                {},
                validate_code=True,
            )
        assert result == {"code": 0, "data": {"ok": True}}

    @patch.object(SemsApi, "getLoginToken")
    @patch.object(SemsApi, "_get_web_login_token")
    def test_authentication_reuses_web_token(
        self, mock_web_login, mock_get_login_token
    ):
        """Test Web authentication is reused for station discovery."""
        web_token = {
            "client": "semsPlusWeb",
            "api": "https://eu-gateway.semsportal.com/web/sems",
        }
        mock_web_login.return_value = web_token

        assert self.api.test_authentication() is True

        assert self.api._web_token == web_token
        mock_web_login.assert_called_once_with(self.username, self.password)
        mock_get_login_token.assert_not_called()

    @patch.object(SemsApi, "getLoginToken")
    @patch.object(SemsApi, "_get_web_login_token")
    def test_authentication_falls_back_when_web_login_fails(
        self, mock_web_login, mock_get_login_token
    ):
        """Test legacy authentication remains available as a fallback."""
        mock_web_login.return_value = None
        mock_get_login_token.return_value = {"token": "legacy-token"}

        assert self.api.test_authentication() is True

        mock_get_login_token.assert_called_once_with(self.username, self.password)

    @patch.object(SemsApi, "getLoginToken", return_value={"token": "legacy"})
    @patch.object(
        SemsApi, "_get_web_login_token", side_effect=requests.ConnectionError("offline")
    )
    def test_authentication_falls_back_after_web_request_error(
        self, mock_web_login, mock_legacy_login
    ):
        """A temporary SEMS+ login transport error still permits legacy login."""
        assert self.api.test_authentication()
        mock_web_login.assert_called_once_with(self.username, self.password)
        mock_legacy_login.assert_called_once_with(self.username, self.password)

    def test_authentication_distinguishes_exhausted_login_transports(self):
        """All login endpoints being unavailable is a connection failure."""
        with (
            patch.object(
                self.api,
                "_get_web_login_token",
                side_effect=requests.ConnectionError("offline"),
            ),
            patch.object(
                self.api,
                "_get_new_login_token",
                side_effect=requests.ConnectionError("offline"),
            ),
            patch.object(
                self.api,
                "_get_legacy_login_token",
                side_effect=requests.ConnectionError("offline"),
            ),
            pytest.raises(SemsConnectionError),
        ):
            self.api.test_authentication()

    def test_authentication_prefers_credential_rejection_over_partial_transport(
        self,
    ):
        """A confirmed rejection wins over other login transports failing."""

        def login_response(url, *args, **kwargs):
            if url == OLD_LOGIN_URL:
                return {"code": "1001", "msg": "invalid credentials", "data": {}}
            raise requests.ConnectionError("offline")

        with (
            patch.object(
                self.api,
                "_make_http_request",
                side_effect=login_response,
            ),
        ):
            assert self.api.test_authentication() is False

    def test_authentication_credential_rejection_preempts_transport_outage(self):
        """A parsed credential rejection wins over a fallback transport outage."""
        def reject_web_login(_username, _password):
            self.api._extract_login_token(
                {"code": "1001", "msg": "invalid", "data": {}},
                "web",
                "SEMS+ Web login API call",
            )
            return None

        with (
            patch.object(
                self.api,
                "_get_web_login_token",
                side_effect=reject_web_login,
            ),
            patch.object(
                self.api,
                "getLoginToken",
                side_effect=SemsConnectionError("offline"),
            ),
        ):
            assert self.api.test_authentication() is False

    def test_authentication_preserves_web_rejection_across_fallback_outage(self):
        """A Web credential rejection survives later login transports failing."""

        def login_response(url, *args, **kwargs):
            operation_name = kwargs.get("operation_name", "")
            if operation_name == "SEMS+ Web login API call":
                return {"code": "1001", "msg": "invalid credentials", "data": {}}
            if url == OLD_LOGIN_URL:
                raise requests.ConnectionError("offline")
            raise requests.ConnectionError("offline")

        with (
            patch.object(
                self.api,
                "_make_http_request",
                side_effect=login_response,
            ),
        ):
            assert self.api.test_authentication() is False

    def test_login_rejection_does_not_leak_into_later_attempt(self):
        """A prior mixed login result does not hide a later outage."""
        assert (
            self.api._extract_login_token(
                {"code": "1001", "msg": "invalid", "data": {}},
                "new",
                "login API call",
            )
            is None
        )

        with (
            patch.object(
                self.api,
                "_get_new_login_token",
                return_value=None,
            ),
            patch.object(
                self.api,
                "_get_legacy_login_token",
                return_value={"token": "legacy-token"},
            ),
        ):
            assert self.api.getLoginToken(self.username, self.password) == {
                "token": "legacy-token"
            }

        with (
            patch.object(
                self.api,
                "_get_new_login_token",
                side_effect=requests.ConnectionError("offline"),
            ),
            patch.object(
                self.api,
                "_get_legacy_login_token",
                side_effect=requests.ConnectionError("offline"),
            ),
            patch.object(
                self.api,
                "_get_web_login_token",
                side_effect=requests.ConnectionError("offline"),
            ),
            pytest.raises(SemsConnectionError),
        ):
            self.api.getLoginToken(self.username, self.password)

    def test_web_station_statistics_parses_only_finite_values(self):
        """Test station statistics parsing ignores malformed values."""
        with patch.object(
            self.api,
            "_make_api_call",
            return_value={
                "proSelfConsumRate": 63.85,
                "contributionRate": 59.43,
                "dataList": [
                    {
                        "item": "proSystemTotalStats",
                        "statisticsList": [
                            {"val": "1.25"},
                            {"val": "not-a-number"},
                            {"val": "Infinity"},
                        ],
                    }
                ],
            },
        ) as mock_call:
            result = self.api._get_web_statistics(
                MOCK_POWER_STATION_ID,
                "day",
                datetime(2026, 1, 1),
                datetime(2026, 1, 2),
            )

        assert result == {
            "proSystemTotalStats": [1.25],
            "proSelfConsumRate": [63.85],
            "contributionRate": [59.43],
        }
        request = json.loads(mock_call.call_args.kwargs["data"])
        assert request["stationId"] == MOCK_POWER_STATION_ID
        assert request["dimension"] == "day"
        assert request["items"]
        assert request["isReport"] is False
        assert request["startTime"] == "2026-01-01 00:00:00"
        assert request["endTime"] == "2026-01-02 00:00:00"

    def test_web_station_statistics_parses_sanitized_capture(self):
        """Normalize the captured daily statistics response."""
        with (API_EXAMPLES_DIR / "semsplus_hybrid/statistics_day.json").open(
            encoding="utf-8"
        ) as file:
            response = json.load(file)["data"]

        with patch.object(
            self.api, "_make_api_call", return_value=response
        ) as mock_call:
            result = self.api._get_web_statistics(
                MOCK_POWER_STATION_ID,
                "day",
                datetime(2026, 9, 24),
                datetime(2026, 9, 24, 23, 59, 59),
            )
            assert (
                self.api._get_web_statistics(
                    MOCK_POWER_STATION_ID,
                    "day",
                    datetime(2026, 9, 24),
                    datetime(2026, 9, 24, 23, 59, 59),
                )
                == result
            )

        mock_call.assert_called_once()
        assert result == {
            "proSystemTotalStats": [31.4],
            "proConsumStats": [29.01],
            "proCharStats": [20.3],
            "proDischarStats": [12.8],
            "proGridStats": [9.76],
            "proPurchaseStats": [17.57],
            "proSelfConsumStats": [17.24],
            "contributionRate": [59.43],
            "proSelfConsumRate": [63.85],
        }

    def test_web_station_statistics_suppresses_malformed_response_values(self):
        """Ignore invalid optional series and remember a failed request briefly."""
        response = {
            "dataList": [
                None,
                {"item": 1, "statisticsList": [{"val": 1}]},
                {
                    "item": "invalid",
                    "statisticsList": [None, {"val": None}, {"val": []}],
                },
            ],
            "production": None,
            "proConsum": [],
            "contributionRate": "not-a-number",
        }
        with patch.object(self.api, "_make_api_call", return_value=response):
            assert (
                self.api._get_web_statistics(
                    "station",
                    "day",
                    datetime(2026, 1, 1),
                    datetime(2026, 1, 2),
                )
                == {}
            )

        response.update({"proGrid": "not-a-number", "proPurchase": 2.5})
        with patch.object(self.api, "_make_api_call", return_value=response):
            parsed = self.api._get_web_statistics(
                "station",
                "day",
                datetime(2026, 3, 1),
                datetime(2026, 3, 2),
            )
        assert parsed == {"proPurchaseStats": [2.5]}

        with (
            patch.object(self.api, "_make_api_call", side_effect=OutOfRetries),
        ):
            start = datetime(2026, 2, 1)
            end = datetime(2026, 2, 2)
            assert self.api._get_web_statistics("station", "day", start, end) is None
            assert self.api._get_web_statistics("station", "day", start, end) is None

    def test_web_statistics_backoff_preserves_permission_denial(self):
        """Keep denied statistics optional without retrying every poll."""
        start = datetime(2026, 9, 24)
        end = datetime(2026, 9, 24, 23, 59, 59)

        with patch.object(
            self.api,
            "_make_api_call",
            side_effect=SemsPermissionError("statistics", "denied"),
        ) as mock_api_call:
            for _ in range(2):
                with pytest.raises(SemsPermissionError):
                    self.api._get_web_statistics("station", "day", start, end)

        mock_api_call.assert_called_once()

    @pytest.mark.parametrize(
        "error",
        [
            OutOfRetries("statistics unavailable"),
            SemsPermissionError("statistics", "denied"),
            SemsRateLimitedError(retry_after=60),
        ],
        ids=["retry", "permission", "rate-limit"],
    )
    def test_web_energy_statistics_keeps_cached_result_after_optional_error(
        self, error
    ) -> None:
        """Keep the same-day aggregate when an optional statistics call fails."""
        with (
            patch(
                "custom_components.sems.sems_api.dt_util.now",
                return_value=datetime(2026, 9, 24, 12),
            ),
            patch.object(
                self.api,
                "_get_web_statistics",
                return_value={"proSystemTotalStats": [12.5]},
            ),
            patch.object(
                self.api, "_get_web_production", return_value={"currency": "EUR"}
            ),
        ):
            cached = self.api._get_web_energy_statistics("station", [])

        with (
            patch(
                "custom_components.sems.sems_api.dt_util.now",
                return_value=datetime(2026, 9, 24, 12),
            ),
            patch.object(self.api, "_get_web_statistics", side_effect=error),
            patch.object(self.api, "_get_web_production", side_effect=error),
        ):
            assert self.api._get_web_energy_statistics("station", []) == cached

    @patch.object(
        SemsApi,
        "_get_web_statistics",
        return_value={"proSystemTotalStats": [1.0]},
    )
    @patch.object(
        SemsApi,
        "_get_web_production",
        return_value={"currency": "EUR"},
    )
    @patch("custom_components.sems.sems_api.dt_util.now")
    def test_web_energy_statistics_requests_historic_years_individually(
        self, mock_now, mock_production, mock_statistics
    ):
        """Request each historic year separately so SEMS returns its data."""
        mock_now.return_value = datetime(2026, 9, 25)
        inverters = [{"invert_full": {"addTime": "1545351495000"}}]

        result = self.api._get_web_energy_statistics("station", inverters)

        assert result is not None
        assert mock_production.called
        assert mock_statistics.call_count == 11
        requested_years = sorted(
            (
                call_args.args[1:]
                for call_args in mock_statistics.call_args_list
                if call_args.args[1] == "year"
            ),
            key=lambda request: request[1],
        )
        assert requested_years == [
            (
                "year",
                datetime(year, 1, 1),
                datetime(year + 1, 1, 1) - timedelta(seconds=1),
            )
            for year in range(2018, 2027)
        ]
        assert not any(
            call_args.args[1:]
            == (
                "day",
                datetime(2026, 8, 1),
                datetime(2026, 8, 31, 23, 59, 59),
            )
            for call_args in mock_statistics.call_args_list
        )

    @patch.object(SemsApi, "_get_web_production", return_value={"currency": "EUR"})
    @patch("custom_components.sems.sems_api.dt_util.now")
    def test_web_energy_statistics_withholds_partial_historic_totals(
        self, mock_now, mock_production
    ):
        """A failed historic year must not publish partial lifetime totals."""
        mock_now.return_value = datetime(2026, 9, 25)

        def statistics(
            _power_station_id: str,
            dimension: str,
            _start: datetime,
            _end: datetime,
        ) -> dict[str, list[float]] | None:
            if dimension == "year" and _start.year == 2025:
                return None
            if dimension == "year":
                return {"proSystemTotalStats": [1.0]}
            return None

        with patch.object(SemsApi, "_get_web_statistics", side_effect=statistics):
            result = self.api._get_web_energy_statistics(
                "station", [{"invert_full": {"addTime": "1545351495000"}}]
            )

        assert result is not None
        _charts, totals, _currency, _last_month = result
        assert totals == {}

    @patch.object(
        SemsApi,
        "_get_web_statistics",
        return_value={"proSystemTotalStats": [1.0, 2.0]},
    )
    @patch.object(SemsApi, "_get_web_production", return_value=None)
    @patch("custom_components.sems.sems_api.dt_util.now")
    def test_web_energy_statistics_skips_missing_series(
        self, mock_now, mock_production, mock_statistics
    ):
        """Test series missing from station statistics are not reported as 0."""
        mock_now.return_value = datetime(2026, 9, 25)

        result = self.api._get_web_energy_statistics("station", [])

        assert result is not None
        charts, _totals, _currency, _last_month = result
        assert charts == {"sum": 3.0}

    @patch.object(
        SemsApi,
        "_get_web_energy_statistics",
        return_value=({"sum": 5.0, "buy": 0, "sell": 0}, {"sum": 100.0}, "EUR", 42.0),
    )
    @patch("custom_components.sems.sems_api.dt_util.now")
    def test_get_web_data_prefers_smart_meter_counters(self, mock_now, mock_statistics):
        """Test captured smart-meter counters override station statistics."""
        mock_now.return_value = datetime(2026, 9, 25, 12)

        def load(name):
            with open(API_EXAMPLES_DIR / name, encoding="utf-8") as file:
                return json.load(file)["data"]

        def fake_api_call(url_part, *args, **kwargs):
            if "all-status" in url_part:
                return load("smart_meter_all_status.json")
            if "stations/flow" in url_part:
                return load("station_flow_import.json")
            if "SMART_METER" in url_part and "telecounting" in url_part:
                return load("smart_meter_telecounting.json")
            if "SMART_METER" in url_part and "telemetry" in url_part:
                return load("smart_meter_telemetry.json")
            return []

        with patch.object(SemsApi, "_make_api_call", side_effect=fake_api_call):
            result = self.api.getWebData("station")

        assert result["hasEnergeStatisticsCharts"] is True
        assert result["energeStatisticsCharts"] == {
            "sum": 5.0,
            "buy": 12.84,
            "sell": 36.77,
        }
        assert result["energeStatisticsTotals"] == {
            "sum": 100.0,
            "buy": 20314.77,
            "sell": 38846.49,
        }
        assert result["kpi"] == {"currency": "EUR"}
        # Last month's PV is set when the station has a single real inverter.
        assert [
            inverter["invert_full"].get("lastmonthetotle")
            for inverter in result["inverter"]
        ] == [42.0]

    @patch.object(
        SemsApi,
        "_get_web_statistics",
        return_value={"proSystemTotalStats": [1.0]},
    )
    @patch.object(
        SemsApi,
        "_get_web_production",
        return_value={"currency": 123},
    )
    @patch("custom_components.sems.sems_api.dt_util.now")
    def test_web_energy_statistics_ignores_non_string_currency(
        self, mock_now, _mock_production, _mock_statistics
    ):
        """Test non-string currency values are ignored."""
        mock_now.return_value = datetime(2026, 9, 25)

        result = self.api._get_web_energy_statistics("station", [])

        assert result is not None
        _charts, _totals, currency, _last_month_pv = result
        assert currency is None

    @patch.object(SemsApi, "_make_api_call")
    def test_web_station_production_uses_web_request_contract(self, mock_api_call):
        """Test optional station production totals and currency request."""
        mock_api_call.return_value = {
            "proSystemTotalStats": 31.4,
            "currency": "EUR",
        }

        result = self.api._get_web_production(
            "station",
            datetime(2026, 1, 1),
            datetime(2026, 1, 1, 23, 59, 59),
        )

        assert result == {"proSystemTotalStats": 31.4, "currency": "EUR"}
        mock_api_call.assert_called_once()
        request = json.loads(mock_api_call.call_args.kwargs["data"])
        assert request["items"]
        assert request["isReport"] is False
        assert request["startTime"] == "2026-01-01 00:00:00"
        assert request["endTime"] == "2026-01-01 23:59:59"

    def test_web_station_production_failure_does_not_log_error_text(self, caplog):
        """Keep optional production failure logs free of response details."""
        with patch.object(
            self.api,
            "_make_api_call",
            side_effect=OutOfRetries(f"station {MOCK_POWER_STATION_ID} unavailable"),
        ):
            assert (
                self.api._get_web_production(
                    MOCK_POWER_STATION_ID,
                    datetime(2026, 1, 1),
                    datetime(2026, 1, 1, 23, 59, 59),
                )
                is None
            )

        assert "station production unavailable (OutOfRetries)" in caplog.text
        assert MOCK_POWER_STATION_ID not in caplog.text

    @patch("custom_components.sems.sems_api.requests.Session.request")
    def test_make_http_request_success(self, mock_request):
        """Test successful HTTP request."""
        # Mock successful response
        mock_response = Mock()
        mock_response.status_code = 200
        mock_response.text = '{"code": 0, "data": {"test": "value"}}'
        mock_response.json.return_value = {"code": 0, "data": {"test": "value"}}
        mock_response.raise_for_status.return_value = None
        mock_request.return_value = mock_response

        result = self.api._make_http_request(
            "http://test.com",
            {"Content-Type": "application/json"},
            data='{"test": "data"}',
            operation_name="test operation",
        )

        assert result == {"code": 0, "data": {"test": "value"}}
        mock_request.assert_called_once_with(
            "POST",
            "http://test.com",
            headers={
                "User-Agent": "Home Assistant GoodWe SEMS API Integration",
                "Content-Type": "application/json",
            },
            data='{"test": "data"}',
            json=None,
            timeout=30,
            allow_redirects=False,
        )

    @patch("custom_components.sems.sems_api.requests.Session.request")
    def test_make_http_request_rejects_redirects(self, mock_request):
        """Do not forward request bodies or token headers to another origin."""
        response = Mock(
            status_code=302,
            headers={"Location": "https://attacker.invalid"},
        )
        mock_request.return_value = response

        with pytest.raises(requests.HTTPError, match="unexpected redirect"):
            self.api._make_http_request(
                "https://eu.semsportal.com/api",
                {"token": "secret"},
                operation_name="device telemetry",
            )

        mock_request.assert_called_once()

    @patch("custom_components.sems.sems_api.requests.Session.request")
    def test_make_http_request_validation_failure(self, mock_request):
        """Test HTTP request with validation failure."""
        # Mock response with error code
        mock_response = Mock()
        mock_response.status_code = 200
        mock_response.text = '{"code": 1001, "msg": "Invalid credentials"}'
        mock_response.json.return_value = {"code": 1001, "msg": "Invalid credentials"}
        mock_response.raise_for_status.return_value = None
        mock_request.return_value = mock_response

        result = self.api._make_http_request(
            "http://test.com",
            {"Content-Type": "application/json"},
            operation_name="test operation",
            validate_code=True,
        )

        assert result is None

    @patch("custom_components.sems.sems_api.requests.Session.request")
    def test_make_http_request_no_validation(self, mock_request):
        """Test HTTP request without validation."""
        # Mock response with error code but validation disabled
        mock_response = Mock()
        mock_response.status_code = 200
        mock_response.text = '{"code": 1001, "msg": "Error"}'
        mock_response.json.return_value = {"code": 1001, "msg": "Error"}
        mock_response.raise_for_status.return_value = None
        mock_request.return_value = mock_response

        result = self.api._make_http_request(
            "http://test.com",
            {"Content-Type": "application/json"},
            operation_name="test operation",
            validate_code=False,
        )

        assert result == {"code": 1001, "msg": "Error"}

    @patch("custom_components.sems.sems_api.requests.Session.request")
    def test_make_http_request_network_error(self, mock_request):
        """Test HTTP request with network error."""
        mock_request.side_effect = requests.ConnectionError("Network error")

        with pytest.raises(requests.ConnectionError):
            self.api._make_http_request(
                "http://test.com",
                {"Content-Type": "application/json"},
                operation_name="test operation",
            )

    @pytest.mark.parametrize("operation_name", ["login API call", "device telemetry"])
    @patch("custom_components.sems.sems_api.requests.Session.request")
    def test_make_http_request_logs_http_errors_safely(
        self, mock_request, caplog, operation_name
    ):
        """HTTP failures retain endpoint and response body context."""
        response = Mock(
            status_code=401,
            url=(
                "https://api.example.invalid/equipments/GW0000SN000TEST1/"
                "telemetry?stationId=12345678-1234-5678-9abc-123456789abc"
            ),
            text='{"message":"permission denied"}',
        )
        response.json.side_effect = ValueError("not json")
        error = requests.HTTPError("unauthorized")
        error.response = response
        response.raise_for_status.side_effect = error
        mock_request.return_value = response

        with pytest.raises(requests.HTTPError):
            self.api._make_http_request(
                response.url,
                {},
                operation_name=operation_name,
            )

        assert "permission denied" in caplog.text
        assert MOCK_INVERTER_SN not in caplog.text
        assert MOCK_POWER_STATION_ID not in caplog.text
        assert "telemetry" in caplog.text

    @patch("custom_components.sems.sems_api.requests.Session.request")
    def test_make_http_request_logs_error_without_response(self, mock_request, caplog):
        """Log an HTTP failure when requests provides no response object."""
        error = requests.HTTPError("connection failed before response")
        mock_request.side_effect = error

        with pytest.raises(requests.HTTPError):
            self.api._make_http_request(
                "https://api.example.invalid",
                {},
                operation_name="device telemetry",
            )

        assert "HTTPError" not in caplog.text
        assert "connection failed before response" in caplog.text

    @patch("custom_components.sems.sems_api.requests.Session.request")
    def test_make_http_request_raises_permission_error(self, mock_request):
        """Surface the API's explicit permission-denied response."""
        response = Mock(status_code=200)
        response.json.return_value = {"code": "100025", "description": "denied"}
        response.raise_for_status.return_value = None
        mock_request.return_value = response

        with pytest.raises(SemsPermissionError, match="denied"):
            self.api._make_http_request(
                "https://api.example.invalid",
                {},
                operation_name="device telemetry",
            )

    def test_url_log_context_redacts_identifiers_and_query_values(self):
        """Keep the endpoint shape while removing private request values."""
        safe_url = _safe_url_for_log(
            "https://example.invalid/sems-plant/api/equipments/"
            f"{MOCK_INVERTER_SN}/telemetry"
            f"?stationId={MOCK_POWER_STATION_ID}&sn={MOCK_INVERTER_SN}"
        )

        assert safe_url.endswith(
            "/equipments/<redacted>/telemetry?stationId=<redacted>&sn=<redacted>"
        )
        assert MOCK_INVERTER_SN not in safe_url
        assert MOCK_POWER_STATION_ID not in safe_url
        assert _safe_url_for_log("https://[invalid") == "<invalid-url>"

    def test_start_cooldown_reuses_an_active_deadline(self):
        """Concurrent failures do not extend an existing cooldown."""
        with patch(
            "custom_components.sems.sems_api.time.monotonic",
            side_effect=[100, 100.5],
        ):
            assert self.api._start_cooldown() == 60
            assert self.api._start_cooldown() == 60

        assert self.api._cooldown_strikes == 1

    @patch.object(SemsApi, "_make_http_request")
    def test_get_login_token_success(self, mock_http_request):
        """Test successful login token retrieval."""
        mock_response = {
            "code": 0,
            "data": {"uid": "test-uid", "token": "test-token", "timestamp": 1234567890},
            "api": "https://eu.semsportal.com/sems/",
        }
        mock_http_request.return_value = mock_response

        result = self.api.getLoginToken("test_user", "test_pass")

        expected_token = {
            "uid": "test-uid",
            "token": "test-token",
            "timestamp": 1234567890,
            "api": "https://eu.semsportal.com/sems/",
        }
        assert result == expected_token
        mock_http_request.assert_called_once()

    @pytest.mark.parametrize(
        ("flow", "expected"),
        [
            ({}, ({}, True)),
            ({"pAc": 1.5}, ({"pAc": 1.5}, False)),
        ],
    )
    def test_optional_station_flow_result(
        self, flow: dict, expected: tuple[dict, bool]
    ):
        """Empty station flow is source-unavailable; populated flow is available."""
        with patch.object(SemsApi, "getWebStationFlow", return_value=flow):
            assert (
                self.api._fetch_optional_station_flow("station", False, 2) == expected
            )

    def test_optional_station_flow_propagates_rate_limit(self):
        """Station-flow rate limits remain coordinator-retryable."""
        with (
            patch.object(
                SemsApi,
                "getWebStationFlow",
                side_effect=SemsRateLimitedError(9),
            ),
            pytest.raises(SemsRateLimitedError),
        ):
            self.api._fetch_optional_station_flow("station", False, 2)

    @pytest.mark.parametrize("status_code", [408, 503])
    def test_station_flow_http_transport_error_is_connection_error(self, status_code):
        """Optional station flow HTTP outages propagate as connection errors."""
        response = requests.Response()
        response.status_code = status_code
        response.url = "https://sems.example/station-flow"
        with (
            patch.object(
                self.api,
                "_get_authenticated_request_context",
                return_value=("https://sems.example/station-flow", {}, 1),
            ),
            patch.object(
                self.api,
                "_make_http_request",
                side_effect=requests.HTTPError(
                    "station flow unavailable", response=response
                ),
            ),
            pytest.raises(SemsConnectionError, match="transport failed"),
        ):
            self.api.getWebStationFlow("station")

    def test_hash_password_for_new_login(self):
        """Test SEMS+ password encoding."""
        assert self.api._hash_password_for_new_login("sems_test_password") == (
            "ZTJmYTRkNDJhZTk4Y2NiMTFkYzg0NWJhYWY1YWUxYzc="
        )

    def test_extract_login_token_handles_api_url_fallbacks(self):
        """Resolve login API hosts from the response, token, or known fallback."""
        assert self.api._extract_login_token(None, "new", "login API call") is None
        assert (
            self.api._extract_login_token(
                {"code": "denied", "data": {}}, "new", "login API call"
            )
            is None
        )
        assert (
            self.api._extract_login_token(
                {"code": 0, "data": {"token": "t"}},
                "new",
                "login API call",
            )
            is None
        )
        assert (
            self.api._extract_login_token(
                {"code": 0, "data": []}, "new", "login API call"
            )
            is None
        )
        assert self.api._extract_login_token(
            {
                "code": 0,
                "data": {
                    "api": "https://eu-gateway.semsportal.com/web/sems",
                    "token": "t",
                },
            },
            "new",
            "login API call",
        ) == {
            "api": "https://eu-gateway.semsportal.com/web/sems",
            "token": "t",
        }
        assert self.api._extract_login_token(
            {"code": 0, "data": {"token": "t"}},
            "new",
            "login API call",
            fallback_api_url="https://eu-gateway.semsportal.com/web/sems",
        ) == {
            "api": "https://eu-gateway.semsportal.com/web/sems",
            "token": "t",
        }
        assert (
            self.api._extract_login_token(
                {"code": 0, "data": {"api": "https://api.example"}},
                "new",
                "login API call",
            )
            is None
        )

    @pytest.mark.parametrize(
        "api_base",
        [
            "http://eu.semsportal.com/api",
            "https://eu.semsportal.com.evil.invalid/api",
            "https://evil.invalid?target=eu.semsportal.com/api",
            "https://user:password@eu.semsportal.com/api",
            "https://eu.semsportal.com:444/api",
            "https://eu.semsportal.com/api?target=1",
            "https://eu.semsportal.com/api#fragment",
            "https://attacker.invalid/web/sems",
        ],
    )
    def test_extract_login_token_rejects_untrusted_api_bases(self, api_base):
        """Reject attacker-controlled login destinations before storing tokens."""
        assert (
            self.api._extract_login_token(
                {"code": 0, "api": api_base, "data": {"token": "secret"}},
                "new",
                "login API call",
                fallback_api_url="https://eu-gateway.semsportal.com/web/sems",
            )
            is None
        )

    def test_sems_api_base_shapes_are_validated(self):
        """Keep supported Web and compatibility login API base shapes distinct."""
        assert (
            self.api._extract_gateway_region(
                "https://eu-gateway.semsportal.com/web/sems"
            )
            == "eu"
        )
        assert self.api._extract_gateway_region("https://eu.semsportal.com/api") == "eu"
        assert (
            self.api._extract_gateway_region("https://eu.semsportal.com/sems") == "eu"
        )
        assert self.api._extract_gateway_region("https://gateway.invalid/api") is None
        assert (
            self.api._validated_api_base("https://eu.semsportal.com/api")
            == "https://eu.semsportal.com/api"
        )

    def test_authenticated_request_context_rejects_untrusted_api_base(self):
        """Do not construct requests from an unsupported login API host."""
        self.api._token = {
            "token": "test-token",
            "api": "https://attacker.invalid/api",
        }
        with pytest.raises(ValueError, match="unsupported API base"):
            self.api._get_authenticated_request_context(
                "/test/endpoint",
                False,
                "test API call",
                token_type="legacy",
            )

    def test_get_login_token_new_success_skips_legacy(self):
        """Test new login success without calling the legacy fallback."""
        new_token = {
            "uid": "legacy-uid",
            "token": "legacy-token",
            "api": "https://eu-gateway.semsportal.com/web/sems",
        }

        with (
            patch.object(self.api, "_get_legacy_login_token") as mock_legacy,
            patch.object(self.api, "_get_new_login_token") as mock_new,
        ):
            mock_new.return_value = new_token

            result = self.api.getLoginToken("test_user", "test_pass")

            assert result == new_token
            mock_new.assert_called_once_with("test_user", "test_pass")
            mock_legacy.assert_not_called()
            assert self.api._preferred_login_mode == "new"

    def test_get_login_token_new_failure_legacy_success(self):
        """Test fallback from new login to legacy login."""
        legacy_token = {
            "uid": "new-uid",
            "token": "new-token",
            "api": "https://eu-gateway.semsportal.com/web/sems",
        }

        with (
            patch.object(self.api, "_get_legacy_login_token") as mock_legacy,
            patch.object(self.api, "_get_new_login_token") as mock_new,
        ):
            mock_new.return_value = None
            mock_legacy.return_value = legacy_token

            result = self.api.getLoginToken("test_user", "test_pass")

            assert result == legacy_token
            mock_new.assert_called_once_with("test_user", "test_pass")
            mock_legacy.assert_called_once_with("test_user", "test_pass")
            assert self.api._preferred_login_mode == "legacy"

    def test_get_login_token_both_fail(self):
        """Test login failure when all login modes fail."""
        with (
            patch.object(self.api, "_get_legacy_login_token") as mock_legacy,
            patch.object(self.api, "_get_new_login_token") as mock_new,
        ):
            mock_legacy.return_value = None
            mock_new.return_value = None

            result = self.api.getLoginToken("test_user", "test_pass")

            assert result is None
            mock_legacy.assert_called_once_with("test_user", "test_pass")
            assert mock_new.call_count == 2
            mock_new.assert_has_calls(
                [
                    call("test_user", "test_pass"),
                    call("test_user", "test_pass", is_web=True),
                ]
            )

    def test_get_login_token_web_fallback(self):
        """Test fallback to SEMS+ web login when other login modes fail."""
        web_token = {
            "uid": "web-uid",
            "token": "web-token",
            "api": "https://eu-gateway.semsportal.com/web/sems",
        }

        with (
            patch.object(self.api, "_get_legacy_login_token") as mock_legacy,
            patch.object(
                self.api,
                "_get_new_login_token",
                side_effect=[None, web_token],
            ) as mock_new,
        ):
            mock_legacy.return_value = None
            result = self.api.getLoginToken("test_user", "test_pass")

            assert result == web_token
            mock_legacy.assert_called_once_with("test_user", "test_pass")
            assert mock_new.call_count == 2
            mock_new.assert_has_calls(
                [
                    call("test_user", "test_pass"),
                    call("test_user", "test_pass", is_web=True),
                ]
            )

    def test_get_login_token_exception_falls_back(self):
        """Test fallback when the preferred login raises an exception."""
        legacy_token = {
            "uid": "legacy-uid",
            "token": "legacy-token",
            "api": "https://eu-gateway.semsportal.com/web/sems",
        }

        with (
            patch.object(self.api, "_get_new_login_token") as mock_new,
            patch.object(self.api, "_get_legacy_login_token") as mock_legacy,
        ):
            mock_new.side_effect = requests.RequestException("network error")
            mock_legacy.return_value = legacy_token

            result = self.api.getLoginToken("test_user", "test_pass")

        assert result == legacy_token
        mock_new.assert_called_once_with("test_user", "test_pass")
        mock_legacy.assert_called_once_with("test_user", "test_pass")

    def test_get_login_token_prefers_web_after_web_fallback(self):
        """Test web login remains preferred after recovering authentication."""
        web_token = {
            "uid": "web-uid",
            "token": "web-token",
            "api": "https://eu-gateway.semsportal.com/web/sems",
        }
        self.api._preferred_login_mode = "web"

        with (
            patch.object(self.api, "_get_legacy_login_token") as mock_legacy,
            patch.object(
                self.api,
                "_get_new_login_token",
                return_value=web_token,
            ) as mock_new,
        ):
            result = self.api.getLoginToken("test_user", "test_pass")

            assert result == web_token
            mock_new.assert_called_once_with("test_user", "test_pass", is_web=True)
            mock_legacy.assert_not_called()

    def test_get_login_token_rate_limit_backoff(self):
        """Test rate-limit handling is propagated for coordinator retry scheduling."""
        with (
            patch.object(self.api, "_get_legacy_login_token") as mock_legacy,
            patch.object(self.api, "_get_new_login_token") as mock_new,
        ):
            mock_new.side_effect = SemsRateLimitedError(retry_after=300)

            with pytest.raises(SemsRateLimitedError):
                self.api.getLoginToken("test_user", "test_pass")

            mock_legacy.assert_not_called()

    @patch("custom_components.sems.sems_api.requests.Session.request")
    def test_make_http_request_rate_limit_raises(self, mock_request):
        """Test HTTP request raises SemsRateLimitedError on rate-limit code."""
        mock_response = Mock()
        mock_response.status_code = 200
        mock_response.text = '{"code": "GY0429", "msg": "Too many requests"}'
        mock_response.json.return_value = {"code": "GY0429", "msg": "Too many requests"}
        mock_response.raise_for_status.return_value = None
        mock_request.return_value = mock_response

        with pytest.raises(SemsRateLimitedError):
            self.api._make_http_request(
                "http://test.com",
                {"Content-Type": "application/json"},
                operation_name="test operation",
                validate_code=False,
            )

    @patch.object(SemsApi, "_make_http_request")
    def test_get_login_token_failure(self, mock_http_request):
        """Test failed login token retrieval."""
        mock_http_request.return_value = None

        result = self.api.getLoginToken("test_user", "test_pass")

        assert result is None

    @patch.object(SemsApi, "_make_http_request")
    def test_get_login_token_exception(self, mock_http_request):
        """Test login token retrieval with exception."""
        mock_http_request.side_effect = requests.RequestException("Network error")

        result = self.api.getLoginToken("test_user", "test_pass")

        assert result is None

    @pytest.mark.parametrize(
        "network_error",
        [
            requests.ConnectionError("offline"),
            requests.Timeout("timed out"),
        ],
    )
    @patch.object(SemsApi, "_make_http_request")
    def test_get_login_token_network_errors_propagate(
        self,
        mock_http_request,
        network_error,
    ):
        """True login transport failures are not converted to credential failures."""
        mock_http_request.side_effect = network_error

        with pytest.raises(SemsConnectionError):
            self.api.getLoginToken("test_user", "test_pass")

    @patch.object(SemsApi, "_get_web_login_token", return_value=None)
    def test_test_authentication_success(self, mock_web_login):
        """Test successful authentication test."""
        with patch.object(self.api, "getLoginToken") as mock_login:
            mock_login.return_value = {"token": "test-token"}

            result = self.api.test_authentication()

            assert result is True
            assert self.api._token == {"token": "test-token"}
            mock_web_login.assert_called_once()

    @patch.object(SemsApi, "_get_web_login_token", return_value=None)
    def test_test_authentication_failure(self, mock_web_login):
        """Fallback exhaustion without a rejection is a connection failure."""
        with patch.object(self.api, "getLoginToken") as mock_login:
            mock_login.return_value = None

            with pytest.raises(SemsConnectionError):
                self.api.test_authentication()

            mock_web_login.assert_called_once()

    @patch.object(SemsApi, "_get_web_login_token", return_value=None)
    def test_test_authentication_rejected_credentials(self, mock_web_login):
        """An explicit login rejection is reported as invalid credentials."""

        def reject_login(*_args):
            return self.api._extract_login_token(
                {"code": "100005", "data": None},
                "web",
                "test login",
            )

        with patch.object(self.api, "getLoginToken", side_effect=reject_login):
            assert self.api.test_authentication() is False

        mock_web_login.assert_called_once()

    @patch.object(SemsApi, "_get_web_login_token", return_value=None)
    def test_test_authentication_exception(self, mock_web_login):
        """Invalid login responses are connection failures."""
        with patch.object(self.api, "getLoginToken") as mock_login:
            mock_login.side_effect = TypeError("Test error")

            with pytest.raises(SemsConnectionError):
                self.api.test_authentication()

            mock_web_login.assert_called_once()

    def test_successful_login_real_structure(self, requests_mock):
        """Test successful login token retrieval with real SEMS API response structure."""
        self.api._preferred_login_mode = "legacy"
        login_response = {
            "language": "en",
            "function": [
                "ADD",
                "VIEW",
                "EDIT",
                "DELETE",
                "INVERTER_A",
                "INVERTER_E",
                "INVERTER_D",
            ],
            "hasError": False,
            "msg": SUCCESS_MESSAGE,
            "code": "0",
            "data": {
                "uid": "test-uid-123",
                "timestamp": 1757355815062,
                "token": "test-token-abc123",
                "client": "ios",
                "version": "",
                "language": "en",
            },
            "api": "https://eu.semsportal.com/sems/",
        }

        requests_mock.post(OLD_LOGIN_URL, json=login_response)

        result = self.api.getLoginToken(self.username, self.password)

        assert result is not None
        assert result["uid"] == "test-uid-123"
        assert result["token"] == "test-token-abc123"
        assert result["api"] == "https://eu.semsportal.com/sems/"

    def test_new_login_real_structure(self, requests_mock):
        """Test successful SEMS+ login token retrieval with real response structure."""
        legacy_response = {"code": 1001, "msg": "Invalid credentials", "data": None}
        new_login_response = {
            "code": "00000",
            "description": "成功",
            "data": {
                "uid": "new-uid-123",
                "timestamp": "1777037615323",
                "token": "new-token-abc123",
                "client": "semsPlusWeb",
                "version": "",
                "language": "en",
                "api": "https://eu-gateway.semsportal.com/web/sems",
                "region": "eu",
            },
            "api": "https://eu-gateway.semsportal.com/web/sems",
        }

        requests_mock.post(OLD_LOGIN_URL, json=legacy_response)
        requests_mock.post(NEW_LOGIN_URL, json=new_login_response)

        result = self.api.getLoginToken(self.username, self.password)

        assert result is not None
        assert result["uid"] == "new-uid-123"
        assert result["token"] == "new-token-abc123"
        assert result["api"] == "https://eu-gateway.semsportal.com/web/sems"

    def test_new_login_missing_api_uses_fallback(self, requests_mock):
        """Test SEMS+ login still succeeds when the response omits api."""
        legacy_response = {"code": 1001, "msg": "Invalid credentials", "data": None}
        new_login_response = {
            "code": "00000",
            "description": "成功",
            "data": {
                "uid": "new-uid-123",
                "timestamp": "1777037615323",
                "token": "new-token-abc123",
                "client": "semsPlusWeb",
                "version": "",
                "language": "en",
                "region": "eu",
            },
        }

        requests_mock.post(OLD_LOGIN_URL, json=legacy_response)
        requests_mock.post(NEW_LOGIN_URL, json=new_login_response)

        result = self.api.getLoginToken(self.username, self.password)

        assert result is not None
        assert result["uid"] == "new-uid-123"
        assert result["token"] == "new-token-abc123"
        assert result["api"] == "https://eu-gateway.semsportal.com/web/sems"

    def test_new_login_api_in_data_without_top_level_api(self, requests_mock):
        """Test SEMS+ login prefers api nested under data when top-level api is absent."""
        legacy_response = {"code": 1001, "msg": "Invalid credentials", "data": None}
        new_login_response = {
            "code": "00000",
            "description": "成功",
            "traceId": "ffbdeb4084a2929c15e63e2b37aac1d3",
            "data": {
                "uid": "new-uid-123",
                "timestamp": "1777042079872",
                "token": "new-token-abc123",
                "client": "",
                "version": "",
                "language": "en",
                "api": "https://eu-gateway.semsportal.com/web/sems",
                "region": "eu",
            },
        }

        requests_mock.post(OLD_LOGIN_URL, json=legacy_response)
        requests_mock.post(NEW_LOGIN_URL, json=new_login_response)

        result = self.api.getLoginToken(self.username, self.password)

        assert result is not None
        assert result["uid"] == "new-uid-123"
        assert result["token"] == "new-token-abc123"
        assert result["api"] == "https://eu-gateway.semsportal.com/web/sems"

    def test_redact_value_redacts_scalar_identifiers(self):
        """Test scalar redaction keeps enough identity while hiding serial details."""
        assert redact_value("") == "<redacted>"
        assert redact_value("ab") == "<a*>"
        assert redact_value("test@example.com") == "<***@example.com>"
        assert redact_value("12345678-1234-5678-9abc-123456789abc") == "<1234...9abc>"
        assert redact_value("GW0000SN000TEST1") == "<GW0...ST1>"

    def test_redact_for_log_redacts_nested_sensitive_values(self):
        """Test nested response redaction protects credentials and identifiers."""
        value = {
            "token": {"access": "secret-token"},
            "password": ["first", "second"],
            "data": {
                "sn": "GW0000SN000TEST1",
                "message": "Device GW0000SN000TEST1 connected",
                "pac": 1234,
            },
        }

        redacted = redact_for_log(value)

        assert isinstance(redacted["token"], dict)
        assert redacted["token"]["access"] != "secret-token"
        assert all(
            item != original
            for item, original in zip(
                redacted["password"], ["first", "second"], strict=True
            )
        )
        assert redacted["data"]["sn"] == "<GW0...ST1>"
        assert "GW0000SN000TEST1" not in redacted["data"]["message"]
        assert redacted["data"]["pac"] == 1234
        assert redact_sensitive_text("sensor.GW0000SN000TEST1-load") == (
            "sensor.<GW0...ST1>-load"
        )

    def test_failed_login_invalid_credentials(self, requests_mock):
        """Test failed login with invalid credentials."""
        legacy_response = {
            "hasError": True,
            "code": 1001,
            "msg": "Invalid credentials",
            "data": None,
        }
        new_response = {
            "code": "C0602",
            "description": "account_login_abnormal",
            "data": None,
        }

        requests_mock.post(OLD_LOGIN_URL, json=legacy_response)
        requests_mock.post(NEW_LOGIN_URL, json=new_response)

        result = self.api.getLoginToken(self.username, self.password)

        assert result is None

    def test_api_error_logs_server_description(self, requests_mock, caplog):
        """Test API errors include the server description when msg is absent."""
        requests_mock.post(
            "https://example.test/api",
            json={
                "code": "100004",
                "description": "parameter error.",
                "errorMsg": "parameter error.",
                "data": None,
            },
        )

        with caplog.at_level(logging.WARNING):
            result = self.api._make_http_request(
                "https://example.test/api",
                {},
                operation_name="SEMS+ login API call",
            )

        assert result is None
        assert "code: 100004" in caplog.text
        assert "parameter error." in caplog.text

    def test_response_summary_logs_nested_api(self, requests_mock, caplog):
        """Test login response summaries include the server-provided gateway URL."""
        requests_mock.post(
            "https://example.test/api",
            json={
                "code": "00000",
                "description": "success",
                "data": {"api": "https://eu-gateway.semsportal.com/web/sems"},
            },
        )

        with caplog.at_level(logging.DEBUG):
            self.api._make_http_request(
                "https://example.test/api",
                {},
                operation_name="SEMS+ login API call",
            )

        assert "https://eu-gateway.semsportal.com/web/sems" in caplog.text
        assert "response summary" in caplog.text

    def test_make_http_request_logs_full_response_with_sensitive_fields_redacted(
        self, requests_mock, caplog
    ):
        """Debug logs retain the response shape and redact credentials and identifiers."""
        requests_mock.post(
            "https://example.test/api",
            json={
                "code": "00000",
                "data": {
                    "sn": "GW0000SN000TEST1",
                    "token": "secret-token",
                    "pac": 1234,
                },
            },
        )

        with caplog.at_level(logging.DEBUG):
            result = self.api._make_http_request(
                "https://example.test/api",
                {},
                operation_name="device telemetry",
            )

        assert result["data"]["sn"] == "GW0000SN000TEST1"
        assert "'pac': 1234" in caplog.text
        assert "GW0000SN000TEST1" not in caplog.text
        assert "secret-token" not in caplog.text

    def test_permission_error_is_not_retried(self):
        """Test permission failures propagate without fetching another token."""
        self.api._web_token = {
            "uid": "uid",
            "token": "token",
            "api": "https://eu-gateway.semsportal.com/web/sems",
            "client": "semsPlusWeb",
        }

        with (
            patch.object(
                self.api,
                "_make_http_request",
                side_effect=SemsPermissionError(
                    "getWebInverterTelemetry API call",
                    "You do not have access or operation rights",
                ),
            ) as mock_http_request,
            patch.object(self.api, "_get_web_login_token") as mock_login,
        ):
            with pytest.raises(SemsPermissionError):
                self.api._make_api_call(
                    "/telemetry",
                    operation_name="getWebInverterTelemetry API call",
                    is_web=True,
                    token_type="web",
                )

        mock_http_request.assert_called_once()
        mock_login.assert_not_called()

    def test_make_api_call_maps_transport_errors(self):
        """Map a transport failure to the dedicated SEMS connection error."""
        with (
            patch.object(
                self.api,
                "_get_authenticated_request_context",
                return_value=("https://api.example.invalid", {}, 0),
            ),
            patch.object(
                self.api, "_make_http_request", side_effect=requests.ConnectionError
            ),
            pytest.raises(SemsConnectionError),
        ):
            self.api._make_api_call("/endpoint")

    def test_telecounting_token_error_is_not_error_logged(self, requests_mock, caplog):
        """Test a rejected token is raised for re-login, not logged as an error."""
        requests_mock.post(
            "https://example.test/api",
            json={
                "code": "C0602",
                "description": "account login abnormal",
                "data": None,
            },
        )

        with (
            caplog.at_level(logging.DEBUG),
            pytest.raises(SemsAuthExpiredError, match="C0602"),
        ):
            self.api._make_http_request(
                "https://example.test/api",
                {},
                operation_name="getWebInverterTelecounting API call",
            )

        assert "code C0602" in caplog.text
        assert "account login abnormal" in caplog.text
        assert not any(record.levelno >= logging.WARNING for record in caplog.records)

    def test_login_network_error(self, requests_mock):
        """Test login with network error."""
        requests_mock.post(
            NEW_LOGIN_URL,
            exc=requests.ConnectionError("Network error"),
        )
        requests_mock.post(
            OLD_LOGIN_URL,
            exc=requests.ConnectionError("Network error"),
        )

        with pytest.raises(SemsConnectionError):
            self.api.getLoginToken(self.username, self.password)

    @patch.object(SemsApi, "_make_http_request")
    def test_get_new_web_login_token_success(self, mock_http_request):
        """Test successful web login token retrieval."""
        mock_response = {
            "code": 0,
            "data": {
                "uid": "test-uid",
                "token": "test-token",
                "timestamp": 1234567890,
                "client": "semsPlusWeb",
            },
            "api": "https://eu-gateway.semsportal.com/web/sems",
        }
        mock_http_request.return_value = mock_response

        result = self.api._get_new_login_token("test_user", "test_pass", is_web=True)

        expected_token = {
            "uid": "test-uid",
            "token": "test-token",
            "timestamp": 1234567890,
            "client": "semsPlusWeb",
            "api": "https://eu-gateway.semsportal.com/web/sems",
        }
        assert result == expected_token
        mock_http_request.assert_called_once()

    def test_web_login_uses_regional_browser_identity(self, requests_mock):
        """Test SEMS+ Web login matches the regional browser request."""
        requests_mock.post(
            NEW_LOGIN_URL,
            json={
                "code": "00000",
                "data": {
                    "uid": "test-uid",
                    "token": "test-token",
                    "client": "semsPlusWeb",
                    "api": "https://eu-gateway.semsportal.com/web/sems",
                },
            },
        )

        assert self.api._get_new_login_token("test_user", "test_pass", is_web=True)

        request = requests_mock.last_request
        assert request is not None
        assert request.headers["Origin"] == "https://semsplus.goodwe.com"
        assert request.headers["Referer"] == "https://semsplus.goodwe.com/"
        assert "Chrome/126.0.0.0" in request.headers["User-Agent"]
        assert request.headers["X-Signature"]

    @patch("custom_components.sems.sems_api.time.time")
    def test_generate_signature(self, mock_time):
        """Test SEMS+ web signature encoding."""
        mock_time.return_value = 1234567890
        token = {
            "uid": "test-uid",
            "token": "test-token",
            "timestamp": 1234567890,
            "client": "semsPlusWeb",
            "api": "https://eu-gateway.semsportal.com/web/sems",
        }

        assert self.api._generate_signature(token) == (
            "MjJiNzc3MmY3Y2QzMDlhYTZkNDFkMmMzOWY3ODFiMWMyZjQ4OTQ5YWU2YjZiMTIzMjI1YzJhNGI4MDU3MDk5ZkAxMjM0NTY3ODkwMDAw"
        )

    @patch.object(SemsApi, "_get_new_login_token")
    @patch.object(SemsApi, "_make_http_request")
    def test_make_web_api_call_success(self, mock_http_request, mock_login):
        """Test successful API call."""
        # Set up token
        mock_token = {
            "uid": "test-uid",
            "token": "test-token",
            "timestamp": 1234567890,
            "client": "semsPlusWeb",
            "api": "https://eu-gateway.semsportal.com/web/sems",
        }
        mock_login.return_value = mock_token

        mock_response = {"code": 0, "data": {"result": "success"}}
        mock_http_request.return_value = mock_response

        result = self.api._make_api_call(
            "/test/endpoint",
            data='{"test": "data"}',
            operation_name="test web API call",
            is_web=True,
        )

        assert result == {"result": "success"}
        assert self.api._web_token == mock_token
        mock_login.assert_called_once_with("test_user", "test_password", is_web=True)
        mock_http_request.assert_called_once()

    @patch.object(SemsApi, "_get_new_login_token")
    @patch.object(SemsApi, "_make_http_request")
    def test_make_new_token_web_api_call_success(self, mock_http_request, mock_login):
        """Test a SEMS+ endpoint can use the non-Web login token."""
        mock_token = {
            "uid": "test-uid",
            "token": "test-token",
            "timestamp": 1234567890,
            "client": "semsPlus",
            "api": "https://eu-gateway.semsportal.com/web/sems",
        }
        mock_login.return_value = mock_token
        mock_http_request.return_value = {"code": 0, "data": {"result": "success"}}

        result = self.api._make_api_call(
            "/test/endpoint",
            operation_name="test new-token Web API call",
            is_web=True,
            token_type="new",
        )

        assert result == {"result": "success"}
        assert self.api._new_token == mock_token
        mock_login.assert_called_once_with("test_user", "test_password")
        mock_http_request.assert_called_once()

    @patch.object(SemsApi, "getLoginToken")
    @patch.object(SemsApi, "_make_http_request")
    def test_make_api_call_success(self, mock_http_request, mock_login):
        """Test successful API call."""
        # Set up token
        self.api._token = {
            "token": "test-token",
            "api": "https://eu-gateway.semsportal.com/web/sems",
        }

        mock_response = {"code": 0, "data": {"result": "success"}}
        mock_http_request.return_value = mock_response

        result = self.api._make_api_call(
            "/test/endpoint", data='{"test": "data"}', operation_name="test API call"
        )

        assert result == {"result": "success"}
        mock_http_request.assert_called_once()

    @patch.object(SemsApi, "getLoginToken")
    @patch.object(SemsApi, "_make_http_request")
    def test_make_api_call_token_renewal(self, mock_http_request, mock_login):
        """Test API call with token renewal."""
        # No initial token
        self.api._token = None
        self.api._web_token = {"token": "stale-web-token"}

        mock_login.return_value = {
            "token": "new-token",
            "api": "https://eu-gateway.semsportal.com/web/sems",
        }

        mock_response = {"code": 0, "data": {"result": "success"}}
        mock_http_request.return_value = mock_response

        result = self.api._make_api_call(
            "/test/endpoint", operation_name="test API call"
        )

        assert result == {"result": "success"}
        mock_login.assert_called_once_with(self.username, self.password)
        assert self.api._web_token is None

    @patch.object(SemsApi, "getLoginToken")
    def test_make_api_call_login_failure(self, mock_login):
        """Test a failed login pauses the client instead of retrying."""
        self.api._token = None
        mock_login.return_value = None

        with pytest.raises(SemsRateLimitedError):
            self.api._make_api_call("/test/endpoint", operation_name="test API call")
        with pytest.raises(SemsRateLimitedError):
            self.api._make_api_call("/test/endpoint", operation_name="test API call")

        mock_login.assert_called_once()

    @patch.object(SemsApi, "getLoginToken")
    @patch.object(SemsApi, "_make_http_request")
    def test_make_api_call_retry_on_failure(self, mock_http_request, mock_login):
        """Test API call retry on validation failure."""
        # Set up token
        self.api._token = {
            "token": "test-token",
            "api": "https://eu-gateway.semsportal.com/web/sems",
        }

        # First call is rejected for its token, second succeeds
        mock_http_request.side_effect = [
            SemsAuthExpiredError("test API call rejected the token"),
            {"code": 0, "data": {"result": "success"}},
        ]

        mock_login.return_value = {
            "token": "new-token",
            "api": "https://eu-gateway.semsportal.com/web/sems",
        }

        result = self.api._make_api_call(
            "/test/endpoint", operation_name="test API call", maxTokenRetries=2
        )

        assert result == {"result": "success"}
        assert mock_http_request.call_count == 2
        mock_login.assert_called_once()

    @patch.object(SemsApi, "getLoginToken")
    @patch.object(SemsApi, "_make_http_request")
    def test_make_api_call_api_error_does_not_log_in(
        self, mock_http_request, mock_login
    ):
        """Test other API errors fail without fetching a new token."""
        self.api._token = {
            "token": "test-token",
            "api": "https://eu-gateway.semsportal.com/web/sems",
        }
        mock_http_request.return_value = None

        with pytest.raises(OutOfRetries):
            self.api._make_api_call("/test/endpoint", operation_name="test API call")

        mock_http_request.assert_called_once()
        mock_login.assert_not_called()

    @patch("custom_components.sems.sems_api.requests.Session.request")
    def test_immediate_charging_states_read_fail_does_not_retry(self, mock_request):
        """Reproduce read_fail responses from the immediate charging endpoint."""
        self.api._web_token = {
            "uid": "test-uid",
            "token": "test-token",
            "client": "semsPlusWeb",
            "api": "https://eu-gateway.semsportal.com/web/sems",
        }

        read_fail_response = Mock()
        read_fail_response.status_code = 200
        read_fail_response.json.return_value = {
            "code": "read_fail",
            "description": "读取失败",
            "data": None,
        }
        read_fail_response.raise_for_status.return_value = None

        mock_request.side_effect = [read_fail_response]

        result = self.api.getBatteryImmediateChargingStates(MOCK_INVERTER_SN)

        assert mock_request.call_count == 1
        # No state, rather than an empty state that reads as "disabled".
        assert result is None
        assert (
            mock_request.call_args_list[0]
            .args[1]
            .endswith(
                "/sems-remote/api/v1/address/remote/get-cache-device-function-parameters"
            )
        )

    @patch.object(SemsApi, "_make_http_request")
    def test_make_api_call_rate_limit_propagates(self, mock_http_request):
        """Test API call propagates rate limit errors to coordinator layer."""
        self.api._token = {
            "token": "test-token",
            "api": "https://eu-gateway.semsportal.com/web/sems",
        }
        mock_http_request.side_effect = SemsRateLimitedError(retry_after=300)

        with pytest.raises(SemsRateLimitedError):
            self.api._make_api_call("/test/endpoint", operation_name="test API call")

    @pytest.mark.parametrize(
        "network_error",
        [
            requests.ConnectionError("offline"),
            requests.Timeout("timed out"),
        ],
    )
    @patch.object(SemsApi, "_make_http_request")
    def test_make_api_call_network_errors_propagate(
        self,
        mock_http_request,
        network_error,
    ):
        """Genuine transport failures propagate instead of becoming empty data."""
        self.api._token = {
            "token": "test-token",
            "api": "https://eu-gateway.semsportal.com/web/sems",
        }
        mock_http_request.side_effect = network_error

        with pytest.raises(SemsConnectionError):
            self.api._make_api_call("/test/endpoint", operation_name="test API call")

    @patch.object(SemsApi, "getLoginToken")
    def test_make_api_call_max_retries_exceeded(self, mock_login):
        """Test API call with max retries exceeded."""
        self.api._token = None

        with pytest.raises(OutOfRetries):
            self.api._make_api_call(
                "/test/endpoint", maxTokenRetries=0, operation_name="test API call"
            )

    @patch.object(SemsApi, "_make_api_call")
    def test_get_power_station_ids(self, mock_api_call):
        """Test getPowerStationIds method."""
        mock_api_call.return_value = "station123"

        result = self.api.getPowerStationIds()

        assert result == []
        mock_api_call.assert_called_once_with(
            "/sems-plant/api/portal/stations/page",
            data='{"current": 1, "size": 100}',
            renewToken=False,
            maxTokenRetries=2,
            operation_name="getPowerStationIds API call",
            is_web=True,
            token_type="web",
        )

    @patch.object(SemsApi, "_make_api_call")
    def test_get_power_station_ids_stops_on_malformed_station_list(self, mock_api_call):
        """Malformed legacy-like responses retain empty station discovery."""
        mock_api_call.return_value = {"dataList": "not-a-list"}

        assert self.api.getPowerStationIds() == []
        mock_api_call.assert_called_once()

    @patch.object(SemsApi, "_make_api_call")
    def test_get_web_inverter_devices(self, mock_api_call):
        """Test SEMS+ inverter discovery normalization."""
        mock_api_call.return_value = {
            "deviceDetailList": [
                {
                    "deviceType": "INVERTER",
                    "statusDetailList": [
                        {
                            "status": 1,
                            "snList": ["SN1"],
                            "detailMap": {
                                "SN1": {
                                    "sn": "SN1",
                                    "name": "Inverter",
                                    "subtype": "grid",
                                }
                            },
                        }
                    ],
                },
                {
                    "deviceType": "ENERGY_STORAGE_INTEGRATED_CABINET",
                    "statusDetailList": [
                        {
                            "status": 5,
                            "snList": ["CABINET1"],
                            "detailMap": {
                                "CABINET1": {
                                    "sn": "CABINET1",
                                    "name": "All-in-One",
                                    "subtype": "storage",
                                }
                            },
                        }
                    ],
                },
            ]
        }

        assert self.api.getWebInverterDevices("station") == [
            {
                "sn": "SN1",
                "name": "Inverter",
                "subtype": "grid",
                "deviceType": "INVERTER",
                "status": 1,
            },
            {
                "sn": "CABINET1",
                "name": "All-in-One",
                "subtype": "storage",
                "deviceType": "ENERGY_STORAGE_INTEGRATED_CABINET",
                "status": 5,
            },
        ]
        mock_api_call.assert_called_once_with(
            "/sems-plant/api/stations/device/all-status?stationId=station",
            method="GET",
            renewToken=False,
            maxTokenRetries=2,
            operation_name="getWebInverterDevices API call",
            is_web=True,
            token_type="web",
        )

    @patch.object(SemsApi, "_make_api_call")
    def test_get_web_inverter_devices_ignores_malformed_groups(self, mock_api_call):
        """Ignore invalid device groups and serial entries in a partial response."""
        mock_api_call.return_value = {
            "deviceDetailList": [
                None,
                {"deviceType": "UNSUPPORTED", "statusDetailList": []},
                {
                    "deviceType": "INVERTER",
                    "statusDetailList": [
                        None,
                        {"detailMap": []},
                        {
                            "snList": ["INV1", 1],
                            "detailMap": {"INV1": None},
                        },
                        {
                            "status": 1,
                            "snList": ["INV2"],
                            "detailMap": {"INV2": {"name": "Inverter"}},
                        },
                    ],
                },
            ]
        }

        assert self.api.getWebInverterDevices("station") == [
            {
                "name": "Inverter",
                "sn": "INV2",
                "deviceType": "INVERTER",
                "status": 1,
            }
        ]

    def test_get_web_data_reuses_cached_device_inventory_after_request_failure(self):
        """Reuse recent discovery metadata, but never its stale device status."""
        with (API_EXAMPLES_DIR / "all_status.json").open(encoding="utf-8") as file:
            captured_devices = json.load(file)["data"]

        with (
            patch.object(
                self.api, "_make_api_call", side_effect=[captured_devices, None]
            ),
            patch.object(
                self.api, "getWebInverterTelemetry", return_value={"pac": 1200}
            ),
            patch.object(
                self.api, "getWebInverterTelecounting", return_value={"etotal": 42}
            ),
            patch.object(self.api, "getWebStationFlow", return_value={}),
            patch.object(self.api, "_get_web_energy_statistics", return_value=None),
        ):
            first = self.api.getWebData("station")
            recovered = self.api.getWebData("station")

        first_inverter = first["inverter"][0]["invert_full"]
        recovered_inverter = recovered["inverter"][0]["invert_full"]
        assert recovered_inverter["sn"] == first_inverter["sn"]
        assert recovered_inverter["pac"] == 1200
        assert "status" not in recovered_inverter
        assert recovered["unavailable_data_sources"]["inverters"][
            recovered_inverter["sn"]
        ] == {"device_status"}

    def test_get_web_data_keeps_live_flow_when_optional_statistics_fail(self):
        """Optional statistics permission errors must not fail the live poll."""
        with (
            patch.object(
                self.api,
                "getWebInverterDevices",
                return_value=[{"sn": "SN1", "deviceType": "INVERTER"}],
            ),
            patch.object(
                self.api,
                "getWebStationFlow",
                return_value={"pAc": 1.5, "pGrid": -0.5, "pConsum": 2.0},
            ),
            patch.object(self.api, "getWebInverterTelemetry", return_value={}),
            patch.object(self.api, "getWebInverterTelecounting", return_value={}),
            patch.object(
                self.api,
                "_get_web_energy_statistics",
                side_effect=SemsPermissionError("statistics", "denied"),
            ),
        ):
            result = self.api.getWebData("station")

        assert result["hasPowerflow"] is True
        assert result["powerflow"]["grid"] == -500
        assert result["unavailable_data_sources"]["homekit"] == {"statistics"}

    def test_get_web_data_fetches_station_flow_before_device_burst(self):
        """A device-loop rate limit cannot skip station power flow."""
        calls = []

        def flow(*args, **kwargs):
            calls.append("flow")
            return {"pAc": 1.5}

        def telemetry(*args, **kwargs):
            calls.append("telemetry")
            raise SemsRateLimitedError(retry_after=60)

        with (
            patch.object(
                self.api,
                "getWebInverterDevices",
                return_value=[{"sn": "SN1", "deviceType": "INVERTER"}],
            ),
            patch.object(self.api, "getWebStationFlow", side_effect=flow),
            patch.object(self.api, "getWebInverterTelemetry", side_effect=telemetry),
            patch.object(
                self.api,
                "getWebInverterTelecounting",
                side_effect=SemsRateLimitedError(retry_after=60),
            ),
            patch.object(self.api, "_get_web_energy_statistics", return_value=None),
        ):
            result = self.api.getWebData("station")

        assert calls == ["flow", "telemetry"]
        assert result["hasPowerflow"] is True

    def test_get_web_data_does_not_reuse_inventory_after_successful_empty_response(
        self,
    ):
        """A successful empty device list replaces the cached inventory."""
        with (API_EXAMPLES_DIR / "all_status.json").open(encoding="utf-8") as file:
            captured_devices = json.load(file)["data"]

        with (
            patch.object(
                self.api,
                "_make_api_call",
                side_effect=[
                    captured_devices,
                    {"deviceDetailList": []},
                    None,
                ],
            ),
            patch.object(self.api, "getWebInverterTelemetry", return_value={}),
            patch.object(self.api, "getWebInverterTelecounting", return_value={}),
            patch.object(self.api, "getWebStationFlow", return_value={}),
            patch.object(self.api, "_get_web_energy_statistics", return_value=None),
        ):
            self.api.getWebData("station")
            result = self.api.getWebData("station")
            with pytest.raises(OutOfRetries):
                self.api.getWebData("station")

        assert result["inverter"] == []
        assert "unavailable_data_sources" not in result

    def test_get_web_data_does_not_use_expired_device_inventory(self):
        """Expired discovery metadata cannot hide an unavailable API."""
        self.api._web_cache["devices:station"] = (
            10.0,
            [{"sn": "SN1", "deviceType": "INVERTER", "status": 1}],
        )

        with (
            patch.object(self.api, "getWebInverterDevices", side_effect=OutOfRetries),
            patch("custom_components.sems.sems_api.time.monotonic", return_value=3610),
            pytest.raises(OutOfRetries),
        ):
            self.api.getWebData("station")

    @patch.object(SemsApi, "_get_web_energy_statistics", return_value=None)
    @patch.object(SemsApi, "getWebStationFlow", return_value={})
    @patch.object(SemsApi, "getWebInverterTelecounting", return_value={})
    @patch.object(SemsApi, "getWebInverterTelemetry", return_value={})
    @patch.object(SemsApi, "getWebInverterDevices")
    def test_get_web_data_uses_name_as_model(
        self,
        mock_devices,
        mock_telemetry,
        mock_telecounting,
        mock_flow,
        mock_statistics,
    ):
        """Test SEMS+ fallback combines the device name and subtype as model."""
        mock_devices.return_value = [
            {
                "sn": "SN1",
                "name": "Zolder",
                "subtype": "grid",
                "deviceType": "INVERTER",
            }
        ]

        assert self.api.getWebData("station") == {
            "inverter": [
                {
                    "invert_full": {
                        "sn": "SN1",
                        "name": "Zolder",
                        "subtype": "grid",
                        "deviceType": "INVERTER",
                        "powerstation_id": "station",
                        "model_type": "Zolder (grid)",
                    }
                }
            ]
        }
        mock_telemetry.assert_called_once_with(
            "station", "SN1", False, 2, device_type="INVERTER"
        )
        mock_telecounting.assert_called_once_with(
            "station", "SN1", False, 2, device_type="INVERTER"
        )

    def test_normalize_web_homekit_data_maps_station_flow_and_meter(self):
        """Test SEMS+ station flow and smart-meter values use HomeKit fields."""
        result = SemsApi._normalize_web_homekit_data(
            {"pAc": 0, "pGrid": -1.351, "pConsum": 1.351},
            {
                "sn": "METER1",
                "meter_power": 1351,
                "meter_phase_a_power": -0.451,
                "proPurchaseStatsToday": 1.2,
                "proGridStatsToday": 0.3,
                "proPurchaseStatsTotal": 12.4,
                "proGridStatsTotal": 3.5,
            },
        )

        assert result == {
            "sn": "METER1",
            "gridStatus": 1,
            "loadStatus": 1,
            "isSemsPlusFlow": True,
            "pv": 0,
            "grid": -1351,
            "load": 1351,
            "meter_power": 1351,
            "meter_phase_a_power": -0.451,
            "Charts_buy": 1.2,
            "Charts_sell": 0.3,
            "Totals_buy": 12.4,
            "Totals_sell": 3.5,
            "hasEnergeStatisticsCharts": True,
        }

    def test_normalize_web_homekit_data_load_is_never_negative(self):
        """Test a negative pConsum while exporting maps to positive consumption."""
        result = SemsApi._normalize_web_homekit_data(
            {"pSystem": 3.03, "pGrid": 2.53, "pConsum": -0.5}
        )

        assert result["load"] == 500
        assert result["grid"] == 2530
        assert result["gridStatus"] == -1

    def test_normalize_web_homekit_data_maps_third_party_pv(self):
        with (API_EXAMPLES_DIR / "station_flow_third_party_pv.json").open(
            encoding="utf-8"
        ) as fixture:
            flow = json.load(fixture)["data"]

        result = SemsApi._normalize_web_homekit_data(flow)

        assert result["pv"] == 2063
        assert result["grid"] == -632
        assert result["load"] == 2695

    def test_normalize_web_homekit_data_uses_pac_when_third_party_pv_is_zero(self):
        result = SemsApi._normalize_web_homekit_data({"pThird": 0, "pAc": 1.2})

        assert result["pv"] == 1200

    def test_normalize_web_homekit_data_keeps_zero_pv_during_battery_discharge(self):
        """AC output at night is not PV generation on a GoodWe hybrid."""
        result = SemsApi._normalize_web_homekit_data(
            {
                "isGoodweInverter": True,
                "pSystem": 0,
                "pAc": 1.19288,
                "pBat": 1.19288,
                "pGrid": -0.008,
                "pConsum": 1.20088,
            }
        )

        assert result["pv"] == 0
        assert result["battery"] == pytest.approx(1192.88)
        assert result["batteryStatus"] == -1
        assert result["grid"] == pytest.approx(-8)
        assert result["load"] == pytest.approx(1200.88)

    @pytest.mark.parametrize(
        ("flow", "expected_pv"),
        [
            (
                {"isGoodweInverter": True, "pSystem": 0, "pThird": 0, "pAc": 1.2},
                0,
            ),
            ({"isGoodweInverter": True, "pSystem": "0", "pAc": 1.2}, 0),
            ({"isGoodweInverter": True, "pSystem": 2.4, "pAc": 1.2}, 2400),
            (
                {"isGoodweInverter": True, "pSystem": 0, "pThird": 2.0, "pAc": 1.2},
                2000,
            ),
            ({"isGoodweInverter": True, "pAc": 1.2}, 1200),
            ({"isGoodweInverter": True, "pSystem": None, "pAc": 1.2}, 1200),
            ({"pSystem": 0, "pAc": 1.2}, 1200),
            ({"isGoodweInverter": False, "pSystem": 0, "pAc": 1.2}, 1200),
        ],
    )
    def test_normalize_web_homekit_data_preserves_pv_source_fallbacks(
        self, flow, expected_pv
    ):
        result = SemsApi._normalize_web_homekit_data(flow)

        assert result["pv"] == expected_pv

    def test_normalize_web_homekit_data_skips_null_and_invalid_values(self):
        """Test null or non-numeric flow values are skipped, not raised."""
        result = SemsApi._normalize_web_homekit_data(
            {"pAc": "n/a", "pGrid": None, "pConsum": 1.2, "pBat": "-"}
        )

        assert result["gridStatus"] == 1
        assert result["loadStatus"] == 1
        assert result["load"] == 1200
        assert "pv" not in result
        assert "grid" not in result
        assert "battery" not in result

    def test_web_factor_helpers_ignore_malformed_factors(self):
        """Skip malformed factor groups while preserving numeric values."""
        response = [
            None,
            {
                "factors": [
                    None,
                    {"code": "empty", "data": None},
                    {"code": 1, "data": "2"},
                    {"code": "valid", "data": "2.5", "unit": "", "alias": ""},
                    {"code": "invalid", "data": "not-a-number"},
                ]
            },
        ]

        assert SemsApi._flatten_web_factors(response) == {
            "valid": "2.5",
            "invalid": "not-a-number",
        }
        assert SemsApi._numeric_web_factor({"valid": "2.5"}, "valid") == 2.5
        assert SemsApi._numeric_web_factor({"invalid": "n/a"}, "invalid") is None
        assert SemsApi._numeric_web_factor({}, "missing") is None
        assert SemsApi._web_factors_with_units(response) == {
            "valid": {"value": 2.5, "unit": None, "alias": "valid"}
        }

    def test_prune_web_cache_drops_stale_entries(self):
        """Stale date-keyed entries are evicted; counters and fresh ones stay."""
        day = 86_400
        self.api._web_cache = {
            "station:day:2026-01-01:2026-01-01": (0.0, {"sum": [1.0]}),
            "failed:production:station:2026-01-01:2026-01-01": (0.0, None),
            "counters:station:SN1:INVERTER": (0.0, {"etotal": 10.0}),
            "station:day:2026-01-03:2026-01-03": (2 * day, {"sum": [2.0]}),
        }
        self.api._web_cache_pruned_at = 0.0

        with patch(
            "custom_components.sems.sems_api.time.monotonic",
            return_value=2 * day + 1,
        ):
            self.api._prune_web_cache()

        assert set(self.api._web_cache) == {
            "counters:station:SN1:INVERTER",
            "station:day:2026-01-03:2026-01-03",
        }

    def test_prune_web_cache_runs_at_most_hourly(self):
        """Pruning is skipped until the prune interval has passed."""
        self.api._web_cache = {"old": (0.0, None)}
        self.api._web_cache_pruned_at = 10 * 86_400

        with patch(
            "custom_components.sems.sems_api.time.monotonic",
            return_value=10 * 86_400 + 60,
        ):
            self.api._prune_web_cache()

        assert "old" in self.api._web_cache

    def test_prune_web_cache_synchronizes_concurrent_writes(self):
        """A cache writer cannot mutate the dict while pruning iterates it."""
        iteration_started = Event()
        continue_iteration = Event()

        class PausingDict(dict):
            def items(self):
                entries = iter(super().items())
                yield next(entries)
                iteration_started.set()
                assert continue_iteration.wait(timeout=5)
                yield from entries

        self.api._web_cache = PausingDict({"old-1": (0.0, None), "old-2": (0.0, None)})
        self.api._web_cache_pruned_at = 0.0

        with (
            patch(
                "custom_components.sems.sems_api.time.monotonic",
                return_value=3 * 86_400,
            ),
            ThreadPoolExecutor(max_workers=2) as executor,
        ):
            prune = executor.submit(self.api._prune_web_cache)
            assert iteration_started.wait(timeout=5)
            write = executor.submit(
                self.api._set_web_cache_entry, "fresh", (3 * 86_400, None)
            )
            assert not write.done()
            continue_iteration.set()
            prune.result(timeout=5)
            write.result(timeout=5)

        assert self.api._web_cache == {"fresh": (3 * 86_400, None)}

    def test_get_web_data_prunes_web_cache(self):
        """Every data refresh gives the cache a chance to shrink."""
        with (
            patch.object(
                SemsApi, "_prune_web_cache", side_effect=RuntimeError("pruned")
            ),
            pytest.raises(RuntimeError, match="pruned"),
        ):
            self.api.getWebData("station")

    def test_normalize_web_homekit_data_maps_station_flow_without_meter(self):
        """Test station flow remains usable when no smart meter is discovered."""
        result = SemsApi._normalize_web_homekit_data(
            {
                "pSystem": 2.4,
                "pAc": 2.4,
                "pBat": -1.1,
                "pGrid": -0.5,
                "pConsum": 1.8,
                "soc": 62,
            }
        )

        assert result == {
            "sn": None,
            "gridStatus": 1,
            "loadStatus": 1,
            "isSemsPlusFlow": True,
            "pv": 2400,
            "grid": -500,
            "load": 1800,
            "battery": 1100,
            "batteryStatus": 1,
            "bettery": 1100,
            "betteryStatus": 1,
            "soc": 62,
            "hasEnergeStatisticsCharts": False,
        }

    @patch.object(
        SemsApi,
        "getWebInverterTelecounting",
        return_value={
            "capacity": 3.0,
            "eday": 8.8,
            "eweek": 23.4,
            "thismonthetotle": 185.6,
            "eyear": 2613.6,
            "etotal": 21841.1,
        },
    )
    @pytest.mark.parametrize("status", [-1, 0])
    @patch.object(SemsApi, "_get_web_energy_statistics", return_value=None)
    @patch.object(SemsApi, "getWebStationFlow", return_value={})
    @patch.object(SemsApi, "getWebInverterTelemetry", return_value={})
    @patch.object(SemsApi, "getWebInverterDevices")
    def test_get_web_data_preserves_counters_without_live_telemetry(
        self,
        mock_devices,
        mock_telemetry,
        mock_flow,
        mock_statistics,
        mock_telecounting,
        status,
    ):
        """Test waiting/offline discovery omits pac when live telemetry is missing."""
        mock_devices.return_value = [
            {
                "sn": "SN1",
                "name": "Zolder",
                "subtype": "grid",
                "deviceType": "INVERTER",
                "status": status,
            }
        ]

        inverter = self.api.getWebData("station")["inverter"][0]["invert_full"]

        assert inverter == {
            "sn": "SN1",
            "name": "Zolder",
            "subtype": "grid",
            "deviceType": "INVERTER",
            "status": status,
            "powerstation_id": "station",
            "model_type": "Zolder (grid)",
            "capacity": 3.0,
            "eday": 8.8,
            "eweek": 23.4,
            "thismonthetotle": 185.6,
            "eyear": 2613.6,
            "etotal": 21841.1,
        }
        assert "tempperature" not in inverter
        mock_telemetry.assert_called_once_with(
            "station", "SN1", False, 2, device_type="INVERTER"
        )
        mock_telecounting.assert_called_once_with(
            "station", "SN1", False, 2, device_type="INVERTER"
        )

    @patch.object(SemsApi, "_make_api_call")
    def test_get_web_inverter_telemetry(self, mock_api_call):
        """Test SEMS+ telemetry normalization and unit conversion."""
        mock_api_call.return_value = [
            {
                "code": "system",
                "factors": [
                    {"code": "sn", "data": "SN1"},
                    {"code": "hTotal", "data": "10"},
                    {"code": "Temperature", "data": "25.5"},
                ],
            },
            {
                "code": "ac",
                "factors": [
                    {"code": "pAc", "data": "1.064"},
                    {"code": "gridPF", "data": "-0.001"},
                    {"code": "PHASE-A:Vac", "data": "233.3"},
                    {"code": "PHASE-B:Vac", "data": "234.1"},
                    {"code": "PHASE-C:Vac", "data": "235.2"},
                    {"code": "Iac", "data": "4.3"},
                    {"code": "Fac", "data": "49.95"},
                ],
            },
            {
                "code": "pv",
                "factors": [
                    {"code": "MPPT-1:Vpv", "data": "319.8"},
                    {"code": "MPPT-1:Ipv", "data": "3.1"},
                    {"code": "MPPT-1:Ppv", "data": "0.99138"},
                ],
            },
        ]

        assert self.api.getWebInverterTelemetry("station", "SN1") == {
            "sn": "SN1",
            "hour_total": 10.0,
            "tempperature": 25.5,
            "vac1": 233.3,
            "vac2": 234.1,
            "vac3": 235.2,
            "iac1": 4.3,
            "fac1": 49.95,
            "power_factor": -0.001,
            "pac": 1064.0,
            "vpv1": 319.8,
            "ipv1": 3.1,
            "ppv1": 991.38,
        }

    @patch.object(SemsApi, "_make_api_call")
    def test_get_web_inverter_telemetry_phase_currents(self, mock_api_call):
        """Map captured per-phase SEMS+ current factors."""
        mock_api_call.return_value = json.loads(
            (API_EXAMPLES_DIR / "telemetry_three_phase.json").read_text(
                encoding="utf-8"
            )
        )["data"]

        telemetry = self.api.getWebInverterTelemetry("station", "SN1")
        assert [telemetry[f"iac{i}"] for i in range(1, 4)] == [3.2] * 3

    @pytest.mark.parametrize(
        "method_name",
        ("getWebInverterTelemetry", "getWebInverterTelecounting"),
    )
    @patch.object(SemsApi, "_make_api_call", return_value=None)
    def test_web_measurement_request_failure_raises(self, mock_api_call, method_name):
        """Do not normalize a failed request as a successful empty response."""
        with pytest.raises(OutOfRetries):
            getattr(self.api, method_name)("station", "SN1")

    @pytest.mark.parametrize(
        "method_name",
        ("getWebInverterTelemetry", "getWebInverterTelecounting"),
    )
    @patch("custom_components.sems.sems_api.dt_util.now")
    @patch.object(SemsApi, "_make_api_call", return_value=[])
    def test_empty_web_measurement_response_is_successful(
        self, mock_api_call, mock_now, method_name
    ):
        """Keep a valid empty response distinct from a failed request."""
        mock_now.return_value = datetime(2026, 1, 15, 12)

        assert getattr(self.api, method_name)("station", "SN1") == {}

    @patch.object(SemsApi, "_make_api_call")
    def test_get_web_inverter_devices_keeps_micro_inverters(self, mock_api_call):
        """Micro inverters are discovered like regular inverters."""
        with (API_EXAMPLES_DIR / "micro_inverter_all_status_issue_275.json").open(
            encoding="utf-8"
        ) as file:
            mock_api_call.return_value = json.load(file)["data"]

        assert self.api.getWebInverterDevices("station") == [
            {
                "name": "<micro_inverter_name_1>",
                "deviceType": "MICRO_INVERTER",
                "status": 5,
                "isHems": False,
                "sn": "<micro_inverter_sn_1>",
            },
            {
                "name": "<micro_inverter_name_2>",
                "deviceType": "MICRO_INVERTER",
                "status": 5,
                "isHems": False,
                "sn": "<micro_inverter_sn_2>",
            },
        ]

    @patch.object(SemsApi, "getWebInverterTelecounting", return_value={})
    @patch.object(SemsApi, "_get_web_energy_statistics", return_value=None)
    @patch.object(SemsApi, "getWebStationFlow", return_value={})
    @patch.object(SemsApi, "getWebInverterTelemetry", return_value={"pac": 120})
    def test_get_web_data_exposes_micro_inverters(
        self,
        mock_telemetry,
        mock_flow,
        mock_statistics,
        mock_telecounting,
    ):
        """Micro inverters become inverter entries with their own device type."""
        with (API_EXAMPLES_DIR / "micro_inverter_all_status_issue_275.json").open(
            encoding="utf-8"
        ) as file:
            captured_devices = json.load(file)["data"]

        with patch.object(SemsApi, "_make_api_call", return_value=captured_devices):
            inverters = self.api.getWebData("station")["inverter"]

        assert [i["invert_full"]["sn"] for i in inverters] == [
            "<micro_inverter_sn_1>",
            "<micro_inverter_sn_2>",
        ]
        assert all(
            i["invert_full"]["deviceType"] == "MICRO_INVERTER" for i in inverters
        )
        assert all(i["invert_full"]["pac"] == 120 for i in inverters)
        assert mock_telemetry.call_args_list == [
            call(
                "station",
                "<micro_inverter_sn_1>",
                False,
                2,
                device_type="MICRO_INVERTER",
            ),
            call(
                "station",
                "<micro_inverter_sn_2>",
                False,
                2,
                device_type="MICRO_INVERTER",
            ),
        ]

    @patch.object(SemsApi, "_make_api_call", return_value=[])
    def test_get_web_data_uses_discovered_device_type(self, mock_api_call):
        """Test cabinet telemetry and telecounting use the discovered type."""
        self.api.getWebInverterTelemetry(
            "station",
            "CABINET1",
            device_type="ENERGY_STORAGE_INTEGRATED_CABINET",
        )
        self.api.getWebInverterTelecounting(
            "station",
            "CABINET1",
            device_type="ENERGY_STORAGE_INTEGRATED_CABINET",
        )

        assert (
            mock_api_call.call_args_list[0]
            .args[0]
            .endswith(
                "telemetry?deviceType=ENERGY_STORAGE_INTEGRATED_CABINET&pwId=station"
            )
        )
        assert (
            mock_api_call.call_args_list[1]
            .args[0]
            .endswith(
                "telecounting?deviceType=ENERGY_STORAGE_INTEGRATED_CABINET"
                "&pwId=station&groups=telecounting_real&groups=telecounting_today"
            )
        )

    def _poll_smart_meter(
        self,
        mock_api_call: Mock,
        mock_now: Mock,
        now: datetime,
        buy: float,
        sell: float,
        total_buy: float | None = None,
    ) -> dict:
        """Poll smart-meter counters with the given daily import/export."""
        mock_now.return_value = now
        factors = [
            {"code": "proPurchaseStatsToday", "data": str(buy)},
            {"code": "proGridStatsToday", "data": str(sell)},
        ]
        if total_buy is not None:
            factors.append({"code": "proPurchaseStatsTotal", "data": str(total_buy)})
        mock_api_call.return_value = [{"code": "telecounting", "factors": factors}]
        return self.api.getWebInverterTelecounting(
            "station", "METER1", device_type="SMART_METER"
        )

    @patch("custom_components.sems.sems_api.dt_util.now")
    @patch.object(SemsApi, "_make_api_call")
    def test_smart_meter_counters_hold_single_poll_zero(self, mock_api_call, mock_now):
        """Test a one-poll zero does not reset smart-meter import/export.

        HA treats the zero as a meter reset of a total_increasing sensor and
        books the whole day's import/export again.
        """
        poll = partial(self._poll_smart_meter, mock_api_call, mock_now)
        counters = poll(datetime(2026, 11, 22, 12), 3.84, 1.5, total_buy=800)
        assert counters["proPurchaseStatsToday"] == 3.84

        counters = poll(datetime(2026, 11, 22, 12, 2), 0, 0, total_buy=0)
        assert counters["proPurchaseStatsToday"] == 3.84
        assert counters["proGridStatsToday"] == 1.5
        assert counters["proPurchaseStatsTotal"] == 800

        counters = poll(datetime(2026, 11, 22, 12, 3), 4.05, 1.6, total_buy=800.2)
        assert counters["proPurchaseStatsToday"] == 4.05
        assert counters["proGridStatsToday"] == 1.6

        # A later single dip is held again: the drop count was reset.
        counters = poll(datetime(2026, 11, 22, 12, 5), 0, 0)
        assert counters["proPurchaseStatsToday"] == 4.05

    @patch("custom_components.sems.sems_api.dt_util.now")
    @patch.object(SemsApi, "_make_api_call")
    def test_smart_meter_counters_accept_persistent_drop(self, mock_api_call, mock_now):
        """Test a drop seen on consecutive polls is eventually accepted."""
        poll = partial(self._poll_smart_meter, mock_api_call, mock_now)
        poll(datetime(2026, 11, 22, 12), 5.0, 2.0)
        assert (
            poll(datetime(2026, 11, 22, 12, 1), 1.0, 2.0)["proPurchaseStatsToday"]
            == 5.0
        )
        assert (
            poll(datetime(2026, 11, 22, 12, 2), 1.0, 2.0)["proPurchaseStatsToday"]
            == 5.0
        )
        assert (
            poll(datetime(2026, 11, 22, 12, 3), 1.0, 2.0)["proPurchaseStatsToday"]
            == 1.0
        )
        assert (
            poll(datetime(2026, 11, 22, 12, 4), 1.1, 2.0)["proPurchaseStatsToday"]
            == 1.1
        )

    @patch("custom_components.sems.sems_api.dt_util.now")
    @patch.object(SemsApi, "_make_api_call")
    def test_smart_meter_counters_reset_at_midnight(self, mock_api_call, mock_now):
        """Test the real daily reset and a late reset are both accepted."""
        poll = partial(self._poll_smart_meter, mock_api_call, mock_now)
        poll(datetime(2026, 11, 21, 23, 50), 7.88, 3.0)

        # On time: a low first reading starts confirmation; accept after three
        # consecutive low readings.
        assert (
            poll(datetime(2026, 11, 22, 0, 21), 0.08, 0)["proPurchaseStatsToday"]
            == 7.88
        )
        assert (
            poll(datetime(2026, 11, 22, 0, 22), 0.09, 0)["proPurchaseStatsToday"]
            == 7.88
        )
        assert (
            poll(datetime(2026, 11, 22, 0, 23), 0.10, 0)["proPurchaseStatsToday"]
            == 0.10
        )
        cached = self.api._get_web_cache_entry("counters:station:METER1:SMART_METER")
        assert cached is not None
        assert cached[1]["_periods"]["proPurchaseStatsToday"] == "2026-11-22"

        # Late: SEMS still reports yesterday's total after the hold window,
        # then resets. The reset is accepted after a few polls.
        poll(datetime(2026, 11, 23, 0, 21), 9.5, 3.0)
        poll(datetime(2026, 11, 23, 0, 22), 0.05, 0)
        poll(datetime(2026, 11, 23, 0, 23), 0.06, 0)
        assert (
            poll(datetime(2026, 11, 23, 0, 24), 0.07, 0)["proPurchaseStatsToday"]
            == 0.07
        )

    @patch("custom_components.sems.sems_api.dt_util.now")
    @patch.object(SemsApi, "_make_api_call")
    def test_smart_meter_counters_hold_stale_midnight_value_until_confirmed(
        self, mock_api_call, mock_now
    ):
        """A stale post-window value stays held until the reset is confirmed."""
        poll = partial(self._poll_smart_meter, mock_api_call, mock_now)
        poll(datetime(2026, 11, 22, 23, 50), 7.88, 3.0)

        # SEMS can still return yesterday's high daily totals after the
        # existing midnight hold window.
        counters = poll(datetime(2026, 11, 23, 0, 21), 9.5, 3.5)
        assert counters["proPurchaseStatsToday"] == 7.88
        assert counters["proGridStatsToday"] == 3.0

        counters = poll(datetime(2026, 11, 23, 0, 22), 0.05, 0.01)
        assert counters["proPurchaseStatsToday"] == 7.88
        assert counters["proGridStatsToday"] == 3.0

        counters = poll(datetime(2026, 11, 23, 0, 23), 0.06, 0.02)
        assert counters["proPurchaseStatsToday"] == 7.88
        assert counters["proGridStatsToday"] == 3.0

        counters = poll(datetime(2026, 11, 23, 0, 24), 0.07, 0.03)
        assert counters["proPurchaseStatsToday"] == 0.07
        assert counters["proGridStatsToday"] == 0.03

    @patch("custom_components.sems.sems_api.dt_util.now")
    @patch.object(SemsApi, "_make_api_call")
    def test_smart_meter_malformed_rollover_state_is_recovered(
        self, mock_api_call, mock_now
    ):
        """Malformed rollover metadata is ignored instead of blocking reset."""
        poll = partial(self._poll_smart_meter, mock_api_call, mock_now)
        poll(datetime(2026, 11, 22, 23, 50), 7.88, 3.0)

        cache_key = "counters:station:METER1:SMART_METER"
        cached = self.api._get_web_cache_entry(cache_key)
        assert cached is not None
        assert isinstance(cached[1], dict)
        self.api._set_web_cache_entry(
            cache_key,
            (0, {**cached[1], "_rollover_pending": []}),
        )

        assert (
            poll(datetime(2026, 11, 23, 0, 21), 0.08, 0.01)["proPurchaseStatsToday"]
            == 7.88
        )

    @patch("custom_components.sems.sems_api.dt_util.now")
    @patch.object(SemsApi, "_make_api_call")
    def test_smart_meter_small_yesterday_counter_does_not_stall_rollover(
        self, mock_api_call, mock_now
    ):
        """A tiny previous-day counter must not trigger stale-high rollover hold."""
        poll = partial(self._poll_smart_meter, mock_api_call, mock_now)
        poll(datetime(2026, 11, 21, 23, 50), 0.01, 0.01)

        assert (
            poll(datetime(2026, 11, 22, 0, 21), 0.02, 0.02)["proPurchaseStatsToday"]
            == 0.02
        )

    @patch("custom_components.sems.sems_api.dt_util.now")
    @patch.object(SemsApi, "_make_api_call")
    def test_smart_meter_stale_high_is_confirmed_before_reset(
        self, mock_api_call, mock_now
    ):
        """A stale post-window high is held until low readings confirm reset."""
        poll = partial(self._poll_smart_meter, mock_api_call, mock_now)
        poll(datetime(2026, 11, 22, 23, 50), 7.88, 3.0)

        assert (
            poll(datetime(2026, 11, 23, 0, 21), 9.5, 3.5)["proPurchaseStatsToday"]
            == 7.88
        )
        assert (
            poll(datetime(2026, 11, 23, 0, 22), 0.05, 0.01)["proPurchaseStatsToday"]
            == 7.88
        )
        assert (
            poll(datetime(2026, 11, 23, 0, 23), 0.06, 0.02)["proPurchaseStatsToday"]
            == 7.88
        )
        assert (
            poll(datetime(2026, 11, 23, 0, 24), 0.07, 0.03)["proPurchaseStatsToday"]
            == 0.07
        )

    @patch("custom_components.sems.sems_api.dt_util.now")
    @patch.object(SemsApi, "_make_api_call")
    def test_smart_meter_malformed_rollover_cache_state_is_recovered(
        self, mock_api_call, mock_now
    ):
        """Malformed rollover state falls back to rollover confirmation."""
        poll = partial(self._poll_smart_meter, mock_api_call, mock_now)
        poll(datetime(2026, 11, 22, 23, 50), 7.88, 3.0)

        cache_key = "counters:station:METER1:SMART_METER"
        cached = self.api._get_web_cache_entry(cache_key)
        assert cached is not None
        assert isinstance(cached[1], dict)
        self.api._set_web_cache_entry(
            cache_key,
            (0, {**cached[1], "_rollover_pending": []}),
        )

        assert (
            poll(datetime(2026, 11, 23, 0, 21), 0.08, 0.01)["proPurchaseStatsToday"]
            == 7.88
        )

    @patch("custom_components.sems.sems_api.dt_util.now")
    @patch.object(SemsApi, "_make_api_call")
    def test_smart_meter_missing_today_group_does_not_advance_period(
        self, mock_api_call, mock_now
    ):
        """Test a missing daily group keeps its previous period metadata."""
        values = {"today": 7.88, "total": 800.0}
        fail_today = False

        def fake_api_call(url_part, *args, **kwargs):
            group = url_part.split("&groups=")[-1]
            if group == "telecounting_today":
                if fail_today:
                    raise OutOfRetries("A0400")
                factors = [
                    {"code": "proPurchaseStatsToday", "data": str(values["today"])}
                ]
            elif group == "telecounting_lifetime":
                factors = [
                    {"code": "proPurchaseStatsTotal", "data": str(values["total"])}
                ]
            else:
                return None
            return [{"code": group, "factors": factors}]

        mock_api_call.side_effect = fake_api_call

        def poll(now: datetime) -> dict:
            mock_now.return_value = now
            return self.api.getWebInverterTelecounting(
                "station", "METER1", device_type="SMART_METER"
            )

        assert poll(datetime(2026, 11, 22, 23, 50))["proPurchaseStatsToday"] == 7.88

        # At rollover, today's request fails but the lifetime group succeeds.
        fail_today = True
        mock_now.return_value = datetime(2026, 11, 23, 0, 20)
        assert poll(datetime(2026, 11, 23, 0, 20)) == {"proPurchaseStatsTotal": 800.0}

        # A later daily value starts reset confirmation, even after a missing
        # daily group during the rollover hold.
        fail_today = False
        values["today"] = 0.05
        assert poll(datetime(2026, 11, 23, 0, 21))["proPurchaseStatsToday"] == 7.88
        values["today"] = 0.06
        assert poll(datetime(2026, 11, 23, 0, 22))["proPurchaseStatsToday"] == 7.88
        values["today"] = 0.07
        assert poll(datetime(2026, 11, 23, 0, 23))["proPurchaseStatsToday"] == 0.07

    @patch("custom_components.sems.sems_api.dt_util.now")
    @patch.object(SemsApi, "_make_api_call")
    def test_smart_meter_lifetime_zero_without_history_is_skipped(
        self, mock_api_call, mock_now
    ):
        """Test a zero lifetime import total after a restart is not published."""
        counters = self._poll_smart_meter(
            mock_api_call, mock_now, datetime(2026, 11, 22, 12), 1.0, 0.5, 0
        )
        assert "proPurchaseStatsTotal" not in counters
        assert counters["proPurchaseStatsToday"] == 1.0

    @patch.object(SemsApi, "_make_api_call")
    @patch("custom_components.sems.sems_api.dt_util.now")
    def test_get_web_inverter_telecounting(self, mock_now, mock_api_call):
        """Test SEMS+ energy counter normalization."""
        mock_now.return_value = datetime(2026, 1, 15, 12)
        mock_api_call.return_value = [
            {
                "code": "telecounting_today",
                "factors": [{"code": "proPvStatsToday", "data": "12.34"}],
            },
            {
                "code": "telecounting_month",
                "factors": [{"code": "proPvStatsMonth", "data": "123.45"}],
            },
            {
                "code": "telecounting_week",
                "factors": [{"code": "proPvStatsWeek", "data": "56.78"}],
            },
            {
                "code": "telecounting_year",
                "factors": [{"code": "proPvStatsYear", "data": "2345.67"}],
            },
            {
                "code": "telecounting_lifetime",
                "factors": [
                    {"code": "proPvStatsTotal", "data": "12345.67"},
                    {"code": "ratedPower", "data": "5"},
                ],
            },
        ]

        assert self.api.getWebInverterTelecounting("station", "SN1") == {
            "capacity": 5.0,
            "eday": 12.34,
            "eweek": 56.78,
            "thismonthetotle": 123.45,
            "eyear": 2345.67,
            "etotal": 12345.67,
        }

    @patch("custom_components.sems.sems_api.dt_util.now")
    @patch.object(SemsApi, "_make_api_call")
    def test_get_web_inverter_telecounting_holds_counters_at_midnight(
        self: TestSemsApi, mock_api_call: Mock, mock_now: Mock
    ) -> None:
        """Test previous-day readings after midnight do not stick (#94)."""

        def poll(now: datetime, today: float, week: float, total: float) -> dict:
            mock_now.return_value = now
            mock_api_call.return_value = [
                {
                    "code": "telecounting",
                    "factors": [
                        {"code": "proPvStatsToday", "data": str(today)},
                        {"code": "proPvStatsWeek", "data": str(week)},
                        {"code": "proPvStatsTotal", "data": str(total)},
                    ],
                }
            ]
            return self.api.getWebInverterTelecounting("station", "SN1")

        poll(datetime(2026, 9, 26, 23, 50), 11.0, 62.7, 1517.2)
        poll(datetime(2026, 9, 26, 23, 55), 11.0, 62.7, 1517.2)
        # From 23:58 until the portal has settled, nothing new is published:
        # an early reset, then the previous day's production replayed for
        # several polls.
        replay = [(datetime(2026, 9, 26, 23, 58), 0, 62.7, 1517.2)]
        replay += [
            (datetime(2026, 9, 27, 0, minute), 11.0, 73.7, 1528.2)
            for minute in range(1, 8)
        ]
        replay += [(datetime(2026, 9, 27, 0, 15), 0, 62.7, 1517.2)]
        for now, today, week, total in replay:
            held = poll(now, today, week, total)
            assert (held["eday"], held["eweek"], held["etotal"]) == (
                11.0,
                62.7,
                1517.2,
            )

        settled = poll(datetime(2026, 9, 27, 0, 20), 0, 62.7, 1517.2)
        assert (settled["eday"], settled["eweek"], settled["etotal"]) == (
            0,
            62.7,
            1517.2,
        )
        poll(datetime(2026, 9, 27, 8, 0), 0.1, 62.8, 1517.3)
        morning = poll(datetime(2026, 9, 27, 8, 1), 0.2, 62.9, 1517.4)
        assert (morning["eday"], morning["eweek"], morning["etotal"]) == (
            0.2,
            62.9,
            1517.4,
        )

    @patch("custom_components.sems.sems_api.dt_util.now")
    @patch.object(SemsApi, "_make_api_call")
    def test_get_web_inverter_telecounting_does_not_cache_midnight_cold_start(
        self: TestSemsApi, mock_api_call: Mock, mock_now: Mock
    ) -> None:
        """Test stale rollover readings on startup are not cached as current."""
        mock_api_call.return_value = [
            {
                "code": "telecounting",
                "factors": [
                    {"code": "proPvStatsToday", "data": "11.0"},
                    {"code": "proPvStatsWeek", "data": "73.7"},
                    {"code": "proPvStatsTotal", "data": "1528.2"},
                ],
            }
        ]
        mock_now.return_value = datetime(2026, 9, 27, 0, 1)
        assert self.api.getWebInverterTelecounting("station", "SN1") == {}

        mock_now.return_value = datetime(2026, 9, 27, 0, 14)
        assert self.api.getWebInverterTelecounting("station", "SN1") == {}

        mock_now.return_value = datetime(2026, 9, 27, 0, 15)
        assert self.api.getWebInverterTelecounting("station", "SN1") == {}

        mock_api_call.return_value = [
            {
                "code": "telecounting",
                "factors": [
                    {"code": "proPvStatsToday", "data": "0"},
                    {"code": "proPvStatsWeek", "data": "62.7"},
                    {"code": "proPvStatsTotal", "data": "1517.2"},
                ],
            }
        ]
        mock_now.return_value = datetime(2026, 9, 27, 0, 20)
        counters = self.api.getWebInverterTelecounting("station", "SN1")
        assert (counters["eday"], counters["eweek"], counters["etotal"]) == (
            0,
            62.7,
            1517.2,
        )

    @patch.object(SemsApi, "_make_api_call")
    @patch("custom_components.sems.sems_api.dt_util.now")
    def test_get_web_inverter_telecounting_ignores_invalid_lifetime_reset(
        self, mock_now, mock_api_call
    ):
        """Test a transient zero lifetime counter is not published."""
        mock_now.return_value = datetime(2026, 1, 15, 12)
        response = [
            {
                "code": "telecounting_lifetime",
                "factors": [{"code": "proPvStatsTotal", "data": "12345.67"}],
            }
        ]
        mock_api_call.return_value = response
        assert self.api.getWebInverterTelecounting("station", "SN1") == {
            "etotal": 12345.67
        }

        mock_api_call.return_value = [
            {
                "code": "telecounting_lifetime",
                "factors": [{"code": "proPvStatsTotal", "data": "0"}],
            }
        ]
        assert self.api.getWebInverterTelecounting("station", "SN1") == {
            "etotal": 12345.67
        }

        mock_api_call.return_value = [
            {
                "code": "telecounting_lifetime",
                "factors": [{"code": "proPvStatsTotal", "data": "12345"}],
            }
        ]
        assert self.api.getWebInverterTelecounting("station", "SN1") == {
            "etotal": 12345.67
        }

        mock_api_call.return_value = [
            {
                "code": "telecounting_lifetime",
                "factors": [{"code": "proPvStatsTotal", "data": "12346.1"}],
            }
        ]
        assert self.api.getWebInverterTelecounting("station", "SN1") == {
            "etotal": 12346.1
        }

    @patch.object(SemsApi, "_make_api_call")
    @patch("custom_components.sems.sems_api.dt_util.now")
    def test_get_web_inverter_telecounting_ignores_battery_lifetime_reset(
        self, mock_now, mock_api_call
    ):
        """Test transient zero battery lifetime counters are not published (#249)."""
        mock_now.return_value = datetime(2026, 9, 29, 16, 51)

        def poll(charge: str, discharge: str) -> dict:
            mock_api_call.return_value = [
                {
                    "code": "telecounting_lifetime",
                    "factors": [
                        {"code": "proCharStatsTotal", "data": charge},
                        {"code": "proDischarStatsTotal", "data": discharge},
                    ],
                }
            ]
            return self.api.getWebInverterTelecounting("station", "SN1")

        expected = {"echarge_total": 7720.0, "edischarge_total": 7436.0}
        assert poll("7720", "7436") == expected
        assert poll("0", "0") == expected
        assert poll("7719", "7435") == expected
        assert poll("7721", "7437") == {
            "echarge_total": 7721.0,
            "edischarge_total": 7437.0,
        }

    @patch.object(SemsApi, "_make_api_call")
    @patch("custom_components.sems.sems_api.dt_util.now")
    def test_get_web_inverter_telecounting_skips_zero_lifetime_without_history(
        self, mock_now, mock_api_call
    ):
        """Test zero lifetime counters on the first poll are not published (#249)."""
        mock_now.return_value = datetime(2026, 9, 29, 16, 51)
        mock_api_call.return_value = [
            {
                "code": "telecounting",
                "factors": [
                    {"code": "proPvStatsToday", "data": "0"},
                    {"code": "proPvStatsTotal", "data": "0"},
                    {"code": "proCharStatsTotal", "data": "0"},
                    {"code": "proDischarStatsTotal", "data": "0"},
                ],
            }
        ]
        assert self.api.getWebInverterTelecounting("station", "SN1") == {"eday": 0.0}

        mock_api_call.return_value = [
            {
                "code": "telecounting",
                "factors": [
                    {"code": "proPvStatsToday", "data": "12.5"},
                    {"code": "proPvStatsTotal", "data": "7610"},
                    {"code": "proCharStatsTotal", "data": "7720"},
                    {"code": "proDischarStatsTotal", "data": "7436"},
                ],
            }
        ]
        assert self.api.getWebInverterTelecounting("station", "SN1") == {
            "eday": 12.5,
            "etotal": 7610.0,
            "echarge_total": 7720.0,
            "edischarge_total": 7436.0,
        }

    @patch("custom_components.sems.sems_api.dt_util.now")
    @patch.object(SemsApi, "_make_api_call")
    def test_get_web_inverter_telecounting_preserves_period_counters(
        self, mock_api_call, mock_now
    ):
        """Test period counters only reset when their period changes."""
        mock_now.return_value = datetime(2026, 1, 15, 12)
        response = [
            {
                "code": "telecounting",
                "factors": [
                    {"code": "proPvStatsToday", "data": "10"},
                    {"code": "proPvStatsWeek", "data": "20"},
                    {"code": "proPvStatsMonth", "data": "30"},
                    {"code": "proPvStatsYear", "data": "40"},
                ],
            }
        ]
        mock_api_call.return_value = response
        assert self.api.getWebInverterTelecounting("station", "SN1") == {
            "eday": 10.0,
            "eweek": 20.0,
            "thismonthetotle": 30.0,
            "eyear": 40.0,
        }

        mock_api_call.return_value = [
            {
                "code": "telecounting",
                "factors": [
                    {"code": "proPvStatsToday", "data": "0"},
                    {"code": "proPvStatsWeek", "data": "0"},
                    {"code": "proPvStatsMonth", "data": "0"},
                    {"code": "proPvStatsYear", "data": "0"},
                ],
            }
        ]
        assert self.api.getWebInverterTelecounting("station", "SN1") == {
            "eday": 10.0,
            "eweek": 20.0,
            "thismonthetotle": 30.0,
            "eyear": 40.0,
        }

        mock_now.return_value = datetime(2026, 2, 1, 12)
        assert self.api.getWebInverterTelecounting("station", "SN1") == {
            "eday": 0.0,
            "eweek": 0.0,
            "thismonthetotle": 0.0,
            "eyear": 40.0,
        }

    @patch.object(SemsApi, "_make_api_call")
    @patch("custom_components.sems.sems_api.dt_util.now")
    def test_get_web_inverter_telecounting_maps_battery_counters(
        self, mock_now, mock_api_call
    ):
        """Test SEMS+ battery charge and discharge counter normalization."""
        mock_now.return_value = datetime(2026, 1, 15, 12)
        mock_api_call.return_value = [
            {
                "code": "telecounting_today",
                "factors": [
                    {"code": "proCharStatsToday", "data": "12.1"},
                    {"code": "proDischarStatsToday", "data": "5.4"},
                ],
            },
            {
                "code": "telecounting_lifetime",
                "factors": [
                    {"code": "proCharStatsTotal", "data": "120.1"},
                    {"code": "proDischarStatsTotal", "data": "55.4"},
                ],
            },
        ]

        assert self.api.getWebInverterTelecounting("station", "SN1") == {
            "eChargeDay": 12.1,
            "eDischargeDay": 5.4,
            "echarge_total": 120.1,
            "edischarge_total": 55.4,
        }

    @patch.object(SemsApi, "_make_api_call")
    def test_get_battery_system_telemetry(self, mock_api_call):
        """Test BAT_SYS telemetry normalization."""
        mock_api_call.return_value = [
            {
                "code": "battery",
                "factors": [
                    {"code": "soc", "data": "85"},
                    {"code": "pBat", "data": "1.2"},
                    {"code": "voltage", "data": "400"},
                    {"code": "a", "data": "3"},
                    {"code": "batSysTemp", "data": "24"},
                ],
            }
        ]

        assert self.api.getBatterySystemTelemetry("station", "BAT1") == {
            "soc": 85.0,
            "power": 1.2,
            "voltage": 400.0,
            "current": 3.0,
            "temperature": 24.0,
        }
        mock_api_call.assert_called_once_with(
            "/sems-plant/api/equipments/BAT1/telemetry?deviceType=BAT_SYS&pwId=station",
            method="GET",
            renewToken=False,
            maxTokenRetries=2,
            operation_name="getBatterySystemTelemetry API call",
            is_web=True,
            token_type="web",
        )

    @patch.object(SemsApi, "_make_api_call")
    def test_get_web_inverter_telecounting_normalizes_captured_meter_counters(
        self, mock_api_call
    ):
        """Map the captured smart-meter lifetime and period counters."""
        with (API_EXAMPLES_DIR / "smart_meter_telecounting.json").open(
            encoding="utf-8"
        ) as file:
            mock_api_call.return_value = json.load(file)["data"]

        with patch(
            "custom_components.sems.sems_api.dt_util.now",
            return_value=datetime(2026, 9, 24, 12),
        ):
            result = self.api.getWebInverterTelecounting(
                MOCK_POWER_STATION_ID, "METER1", device_type="SMART_METER"
            )

        assert result["proPurchaseStatsToday"] == 12.84
        assert result["proGridStatsToday"] == 36.77
        assert result["proPurchaseStatsTotal"] == 20314.77
        assert result["proGridStatsTotal"] == 38846.49

    @patch.object(SemsApi, "getBatterySystemTelemetry")
    def test_get_web_batteries_maps_existing_entity_shape(self, mock_telemetry):
        """Test related BAT_SYS values map to the existing battery sensors."""
        mock_telemetry.return_value = {
            "soc": 85,
            "soh": 98,
            "power": -1.2,
            "voltage": 400,
            "current": -3,
            "temperature": 24,
        }

        assert self.api._get_web_batteries(
            "station",
            [{"sn": "BAT1", "deviceType": "BAT_SYS"}],
        ) == [
            {
                "sn": "BAT1",
                "soc": 85,
                "soh": 98,
                "pbattery": -1200,
                "vbattery": 400,
                "ibattery": -3,
                "bms_temperature": 24,
            }
        ]
        mock_telemetry.assert_called_once_with("station", "BAT1")

    @patch.object(SemsApi, "getBatterySystemTelemetry", return_value={})
    def test_get_web_batteries_ignores_invalid_and_empty_devices(self, mock_telemetry):
        """Skip malformed related devices and batteries with no reported values."""
        assert (
            self.api._get_web_batteries(
                "station",
                [
                    None,
                    {"type": "INVERTER", "sn": "INV1"},
                    {"type": "BAT_SYS"},
                    {"type": "BAT_SYS", "sn": 123},
                    {"type": "BAT_SYS", "sn": "BAT1"},
                ],
            )
            == []
        )
        mock_telemetry.assert_called_once_with("station", "BAT1")

    @patch.object(SemsApi, "_make_api_call")
    def test_get_power_station_ids_uses_web_station_list(self, mock_api_call):
        """Test station discovery uses the SEMS+ Web station list."""
        mock_api_call.return_value = {
            "dataList": [{"id": "station-1"}, {"id": "station-2"}]
        }

        assert self.api.getPowerStationIds() == ["station-1", "station-2"]
        mock_api_call.assert_called_once_with(
            "/sems-plant/api/portal/stations/page",
            data='{"current": 1, "size": 100}',
            renewToken=False,
            maxTokenRetries=2,
            operation_name="getPowerStationIds API call",
            is_web=True,
            token_type="web",
        )

    @patch.object(SemsApi, "_make_api_call")
    def test_get_power_station_ids_paginates_captured_shape(self, mock_api_call):
        """Collect all station IDs when the first page is full."""
        captured = json.loads(
            (API_EXAMPLES_DIR / "station_list.json").read_text(encoding="utf-8")
        )["data"]
        station_template = captured["dataList"][0]
        first_page = {
            **captured,
            "dataList": [
                {**station_template, "id": f"station-{index}"} for index in range(100)
            ],
            "current": 1,
            "size": 100,
            "total": 101,
        }
        second_page = {
            **captured,
            "dataList": [{**station_template, "id": "station-100"}],
            "current": 2,
            "size": 100,
            "total": 101,
        }
        mock_api_call.side_effect = [first_page, second_page]

        assert self.api.getPowerStationIds() == [
            f"station-{index}" for index in range(101)
        ]
        assert mock_api_call.call_args_list == [
            call(
                "/sems-plant/api/portal/stations/page",
                data='{"current": 1, "size": 100}',
                renewToken=False,
                maxTokenRetries=2,
                operation_name="getPowerStationIds API call",
                is_web=True,
                token_type="web",
            ),
            call(
                "/sems-plant/api/portal/stations/page",
                data='{"current": 2, "size": 100}',
                renewToken=False,
                maxTokenRetries=2,
                operation_name="getPowerStationIds API call",
                is_web=True,
                token_type="web",
            ),
        ]

    @patch.object(SemsApi, "_build_web_station_refresh")
    def test_get_data_uses_web_api(self, mock_web_data):
        """Test getData uses the SEMS+ Web API."""
        typed_data = SemsData(
            inverters={"SN1": {"sn": "SN1"}},
        )
        mock_web_data.return_value = (
            typed_data,
            {"inverter": [{"invert_full": {"sn": "SN1"}}]},
        )

        result = self.api.getData("station123", renewToken=True, maxTokenRetries=1)

        assert result is typed_data
        mock_web_data.assert_called_once_with(
            "station123", True, 1, include_last_month=False
        )

    @patch.object(SemsApi, "_make_api_call")
    def test_get_energy_storage_integrated_cabinets(self, mock_api_call):
        """Test getEnergyStorageIntegratedCabinets method."""
        expected_data = [
            {
                "sn": "VD506170156742NAH34BL7824",
                "no": "1",
                "name": "BAT1",
                "translateCode": "mppt1_battery",
                "type": "BAT_SYS",
                "status": 6,
                "soc": 55.0,
                "isConnected": True,
                "pbat": -11.54568,
            }
        ]

        mock_api_call.return_value = expected_data

        power_station_id = "station123"
        serial_number = "test_sn"

        result = self.api.getEnergyStorageIntegratedCabinets(
            power_station_id, serial_number
        )

        assert result == expected_data

        mock_api_call.assert_called_once_with(
            f"/sems-plant/api/equipments/{serial_number}/relatedDevices?sn={serial_number}&deviceType=ENERGY_STORAGE_INTEGRATED_CABINET&pwId={power_station_id}",
            method="GET",
            renewToken=False,
            maxTokenRetries=2,
            operation_name="getEnergyStorageIntegratedCabinets API call",
            is_web=True,
        )

    @patch.object(SemsApi, "_make_api_call")
    def test_get_battery_general_functions(self, mock_api_call):
        """Test battery function request."""
        mock_api_call.return_value = {}

        serial_number = "test_sn"
        bat_index = 1

        result = self.api.getBatteryGeneralFunctions(serial_number, bat_index)

        assert result == {}

        mock_api_call.assert_called_once_with(
            "/sems-remote/api/v2/address/remote/getDeviceFunctionTabMenus",
            method="POST",
            data='{"batIndex": "1", "menuCode": 1, "module": "GENERAL_FUNCTIONS", "sn": "test_sn"}',
            renewToken=False,
            maxTokenRetries=2,
            operation_name="getBatteryGeneralFunctions API call",
            is_web=True,
            retry_on_api_error=False,
        )

    @patch.object(SemsApi, "_make_api_call", return_value=[])
    def test_get_battery_general_functions_rejects_non_object_response(
        self, mock_api_call
    ):
        assert self.api.getBatteryGeneralFunctions("test_sn", 1) == {}
        mock_api_call.assert_called_once()

    @patch.object(SemsApi, "_make_api_call")
    def test_get_battery_immediate_charging_states_uses_given_function_ids(
        self, mock_api_call
    ):
        """The state read uses the function IDs of the inverter's own menu."""
        mock_api_call.return_value = {"data": {}}
        addr_func_map = {"47545": "111", "47546": "222", "47603": "333"}

        self.api.getBatteryImmediateChargingStates(
            "test_sn", addr_func_map=addr_func_map
        )

        body = json.loads(mock_api_call.call_args.kwargs["data"])
        assert body == {
            "sn": "test_sn",
            "addresses": ["47545", "47545", "47546", "47603"],
            "addrFuncMap": addr_func_map,
        }

    @patch.object(SemsApi, "_make_api_call")
    def test_get_battery_immediate_charging_states_accepts_captured_success(
        self, mock_api_call
    ):
        """A sanitized device-function state response supplies the inner state."""
        fixture_path = (
            Path(__file__).resolve().parents[1]
            / "api_examples"
            / "device_function_parameters.json"
        )
        capture = json.loads(fixture_path.read_text(encoding="utf-8"))["captures"][0]
        mock_api_call.return_value = capture["response"]["data"]

        result = self.api.getBatteryImmediateChargingStates(
            "<device_sn>",
            addr_func_map=capture["request"]["addrFuncMap"],
        )

        assert result == capture["response"]["data"]
        body = json.loads(mock_api_call.call_args.kwargs["data"])
        assert body["sn"] == "<device_sn>"
        assert body["addrFuncMap"] == capture["request"]["addrFuncMap"]
        assert body["addresses"] == ["80017", "80017"]

    @patch.object(SemsApi, "_make_api_call")
    def test_get_battery_immediate_charging_states(self, mock_api_call):
        """Test getBatteryImmediateChargingStates method."""
        expected_data = {"47545": 0, "47546": 100, "47603": 100}

        mock_api_call.return_value = expected_data

        serial_number = "test_sn"

        result = self.api.getBatteryImmediateChargingStates(serial_number)

        assert result == expected_data

        mock_api_call.assert_called_once_with(
            "/sems-remote/api/v1/address/remote/get-cache-device-function-parameters",
            method="POST",
            data='{"sn": "test_sn", "addresses": ["47545", "47545", "47546", "47603"], "addrFuncMap": {"47545": "2013217017330515970", "47546": "1991791639537946635", "47603": "1991791639537946636"}}',
            renewToken=False,
            maxTokenRetries=2,
            operation_name="getBatteryImmediateChargingStates API call",
            is_web=True,
            retry_on_api_error=False,
        )

    def test_change_status_requires_station_and_device_context(self):
        """Do not issue an inverter command without the station context."""
        with pytest.raises(
            HomeAssistantError,
            match="station and device context are unavailable",
        ):
            self.api.change_status("inverter123", 1)

    @pytest.mark.parametrize(
        ("status", "action", "address", "function_id"),
        [
            (1, "restart", "40332", "1991318013514100737"),
            (4, "start_up", "40330", "1991318013509906434"),
            (2, "shutdown", "40331", "1991318013509906435"),
            (1, "restart", "40332", "1991318013514100737"),
        ],
    )
    def test_change_status_uses_discovered_web_control(
        self, status, action, address, function_id
    ):
        """Test inverter control uses the captured per-device function metadata."""
        capture = json.loads((API_EXAMPLES_DIR / "device_start_stop.json").read_text())[
            "additional_web_ui_captures"
        ]
        tabs_capture = capture["latest_inverter_menu_capture"]
        function_capture = capture["function_discovery"]
        device_tabs = tabs_capture["response"]["data"]
        menu_id = next(
            menu["menuId"]
            for menu in device_tabs
            if menu.get("translateKey") == "device_start_stop"
        )
        with patch.object(
            self.api,
            "_make_api_call",
            side_effect=[
                device_tabs,
                function_capture["functions_response"]["data"],
                {},
            ],
        ) as mock_api_call:
            self.api.change_status(
                "inverter123",
                status,
                plant_id="station123",
                device_name="Inverter",
            )

        calls = mock_api_call.call_args_list
        assert calls[0].args[0] == (
            "/sems-remote/api/v2/address/remote/getAllDeviceFunctionTabs"
        )
        assert json.loads(calls[0].kwargs["data"]) == {
            "sn": "inverter123",
            "batIndex": "",
            "menuCode": 0,
        }
        assert calls[1].args[0] == (
            "/sems-remote/api/v2/address/remote/getDeviceFunctionTabMenus"
        )
        assert json.loads(calls[1].kwargs["data"]) == {
            "sn": "inverter123",
            "menuId": menu_id,
            "batIndex": "",
            "menuCode": 0,
        }
        assert calls[2].args[0] == (
            "/sems-remote/api/v1/address/remote/setDeviceFunctionParameters"
        )
        assert json.loads(calls[2].kwargs["data"]) == {
            "sn": "inverter123",
            "addressMap": {address: 0},
            "addrFuncMap": {address: function_id},
            "controlItemLogs": {action: action},
            "waitingForDevice": True,
            "plantId": "station123",
            "deviceName": "Inverter",
            "virtualSn": "inverter123",
        }
        assert (
            self.api.getInverterControlFunctions("inverter123")
            == function_capture["functions_response"]["data"]["functionMenus"]
        )
        assert mock_api_call.call_count == 3

    @pytest.mark.parametrize(
        ("status", "action", "value"),
        [(1, "restart", 1), (2, "stop", 2), (4, "start_up", 4)],
    )
    def test_change_status_uses_captured_status_setting_function(
        self, status, action, value, caplog
    ):
        """Test the shared status_setting function uses its captured action value."""
        capture = json.loads((API_EXAMPLES_DIR / "device_start_stop.json").read_text())[
            "additional_web_ui_captures"
        ]
        device_tabs = capture["latest_inverter_menu_capture"]["response"]["data"]
        function_response = capture["latest_inverter_function_capture"]["response"][
            "data"
        ]
        with (
            caplog.at_level("DEBUG", logger="custom_components.sems.sems_api"),
            patch.object(
                self.api,
                "_make_api_call",
                side_effect=[device_tabs, function_response, {}],
            ) as mock_api_call,
        ):
            self.api.change_status(
                "inverter123",
                status,
                plant_id="station123",
                device_name="Inverter",
            )

        assert (
            f"SEMS+ Web inverter command for <I*******>: status_setting -> {action} "
            f"(address 80017, value {value})"
        ) in caplog.text

        assert json.loads(mock_api_call.call_args_list[2].kwargs["data"]) == {
            "sn": "inverter123",
            "addressMap": {"80017": value},
            "addrFuncMap": {"80017": "<function_id>"},
            "controlItemLogs": {"status_setting": action},
            "waitingForDevice": True,
            "plantId": "station123",
            "deviceName": "Inverter",
            "virtualSn": "inverter123",
        }
        assert mock_api_call.call_count == 3

    def test_inverter_control_function_discovery_falls_back_to_tree(self):
        """Test the older captured function-tree response remains supported."""
        capture = json.loads((API_EXAMPLES_DIR / "device_start_stop.json").read_text())[
            "additional_web_ui_captures"
        ]["function_discovery"]
        with patch.object(
            self.api,
            "_make_api_call",
            side_effect=[
                [],
                capture["tree_response"]["data"],
                capture["functions_response"]["data"],
            ],
        ) as mock_api_call:
            result = self.api.getInverterControlFunctions("inverter123")

        assert result == capture["functions_response"]["data"]["functionMenus"]
        assert [call.args[0] for call in mock_api_call.call_args_list] == [
            "/sems-remote/api/v2/address/remote/getAllDeviceFunctionTabs",
            "/sems-remote/api/v2/address/remote/getTopTreeByCode",
            "/sems-remote/api/v2/address/remote/getDeviceFunctionTabMenus",
        ]
        assert json.loads(mock_api_call.call_args_list[2].kwargs["data"])["menuId"] == (
            "<device_start_stop_menu_id>"
        )

    def test_inverter_control_function_discovery_handles_retries_without_menu(self):
        with (
            patch.object(
                self.api, "getAllDeviceFunctionTabs", side_effect=OutOfRetries
            ),
            patch.object(self.api, "getTopTreeByCode", return_value={}),
            patch.object(self.api, "getDeviceFunctionTabMenus") as mock_get_menus,
            pytest.raises(OutOfRetries),
        ):
            self.api.getInverterControlFunctions("inverter123")

        mock_get_menus.assert_not_called()

    def test_inverter_control_function_discovery_ignores_empty_menu_ids(self):
        with (
            patch.object(
                self.api,
                "getAllDeviceFunctionTabs",
                return_value=[{"funcKey": "device_start_stop", "menuId": ""}],
            ),
            patch.object(
                self.api,
                "getTopTreeByCode",
                return_value={
                    "functionMenus": {
                        "funcKey": "device_start_stop",
                        "menuId": "",
                        "children": None,
                    }
                },
            ),
            patch.object(self.api, "getDeviceFunctionTabMenus") as mock_get_menus,
        ):
            assert self.api.getInverterControlFunctions("inverter123") == {}

        mock_get_menus.assert_not_called()

    @pytest.mark.parametrize("function_menus", [None, {"functions": {}}])
    def test_inverter_control_function_discovery_rejects_malformed_function_response(
        self, function_menus
    ):
        with (
            patch.object(
                self.api,
                "getAllDeviceFunctionTabs",
                return_value=[{"funcKey": "device_start_stop", "menuId": "menu123"}],
            ),
            patch.object(
                self.api,
                "getDeviceFunctionTabMenus",
                return_value={"functionMenus": function_menus},
            ),
        ):
            assert self.api.getInverterControlFunctions("inverter123") == {}

    @patch.object(SemsApi, "setDeviceFunctionParameters", side_effect=OutOfRetries)
    @patch.object(
        SemsApi,
        "getInverterControlFunctions",
        return_value={
            "functions": [
                {
                    "translateKey": "shutdown",
                    "address": "40331",
                    "id": "function123",
                    "controlAttr": '[{"transKey":"shutdown","value":"0"}]',
                }
            ]
        },
    )
    def test_try_web_change_status_handles_out_of_retries(
        self, mock_functions, mock_set_parameters
    ):
        attempt = self.api._try_web_change_status(
            "inverter123",
            "station123",
            "Inverter",
            "shutdown",
            False,
            2,
        )

        assert attempt.succeeded is False
        assert attempt.action_discovered is True
        assert isinstance(attempt.failure, OutOfRetries)
        mock_functions.assert_called_once()
        mock_set_parameters.assert_called_once()

    @patch.object(SemsApi, "getInverterControlFunctions", side_effect=OutOfRetries)
    def test_change_status_raises_when_web_discovery_retries_are_exhausted(
        self, mock_functions
    ):
        with pytest.raises(
            HomeAssistantError,
            match=r"control request failed after retries",
        ):
            self.api.change_status(
                "inverter123",
                2,
                plant_id="station123",
                device_name="Inverter",
            )

        assert mock_functions.call_count == 1

    @pytest.mark.parametrize(
        ("error", "message"),
        [
            (SemsConnectionError("offline"), "temporarily unreachable"),
            (SemsRateLimitedError(9), "retry after 9 seconds"),
        ],
    )
    @patch.object(SemsApi, "getInverterControlFunctions")
    def test_change_status_reports_transient_discovery_error(
        self,
        mock_functions,
        error: HomeAssistantError,
        message: str,
    ):
        """Transient control discovery failures retain actionable context."""
        mock_functions.side_effect = error

        with pytest.raises(HomeAssistantError, match=message):
            self.api.change_status(
                "inverter123",
                2,
                plant_id="station123",
                device_name="Inverter",
            )

    @patch.object(SemsApi, "setDeviceFunctionParameters", side_effect=OutOfRetries)
    @patch.object(
        SemsApi,
        "getInverterControlFunctions",
        return_value={
            "functions": [
                {
                    "translateKey": "shutdown",
                    "address": "40331",
                    "id": "function123",
                    "controlAttr": '[{"transKey":"shutdown","value":"2"}]',
                }
            ]
        },
    )
    def test_change_status_reports_transient_write_error(
        self, mock_functions, mock_set_parameters
    ):
        """A failed control write is not reported as missing permission."""
        with pytest.raises(
            HomeAssistantError,
            match="control request failed after retries",
        ):
            self.api.change_status(
                "inverter123",
                2,
                plant_id="station123",
                device_name="Inverter",
            )

        mock_functions.assert_called_once()
        mock_set_parameters.assert_called_once()

    @patch.object(SemsApi, "setDeviceFunctionParameters")
    @patch.object(SemsApi, "getTopTreeByCode", return_value={})
    @patch.object(SemsApi, "getAllDeviceFunctionTabs", side_effect=OutOfRetries)
    def test_change_status_preserves_control_discovery_retry_failure(
        self, mock_tabs, mock_tree, mock_set_parameters
    ):
        """Exhausted control discovery does not become a missing command."""
        with pytest.raises(HomeAssistantError, match="failed after retries"):
            self.api.change_status(
                "inverter123",
                1,
                plant_id="station123",
                device_name="Inverter",
            )

        mock_tabs.assert_called_once()
        mock_tree.assert_called_once()
        mock_set_parameters.assert_not_called()

    @pytest.mark.parametrize("status_code", [408, 503])
    def test_control_discovery_http_error_is_connection_failure(
        self,
        status_code,
    ):
        """Control metadata 408/5xx remains a retryable transport failure."""
        response = requests.Response()
        response.status_code = status_code
        response.url = "https://sems.example/control-discovery"

        with (
            patch.object(
                self.api,
                "_get_authenticated_request_context",
                return_value=("https://sems.example/control-discovery", {}, 1),
            ),
            patch.object(
                self.api,
                "_make_http_request",
                side_effect=requests.HTTPError(
                    "control discovery unavailable", response=response
                ),
            ),
            pytest.raises(SemsConnectionError, match="transport failed"),
        ):
            self.api.getInverterControlFunctions("inverter123")

    @patch.object(SemsApi, "setDeviceFunctionParameters")
    @patch.object(SemsApi, "getInverterControlFunctions")
    def test_change_status_does_not_fallback_after_restart_transport_failure(
        self, mock_functions, mock_set_parameters
    ):
        """A transient Restart discovery failure does not send Start up."""
        mock_functions.side_effect = [
            SemsConnectionError("offline"),
            {
                "functions": [
                    {
                        "translateKey": "start_up",
                        "address": "40330",
                        "id": "function123",
                        "controlAttr": '[{"transKey":"start_up","value":"4"}]',
                    }
                ]
            },
        ]

        with pytest.raises(HomeAssistantError, match="temporarily unreachable"):
            self.api.change_status(
                "inverter123",
                1,
                plant_id="station123",
                device_name="Inverter",
            )

        mock_functions.assert_called_once()
        mock_set_parameters.assert_not_called()

    @patch.object(SemsApi, "setDeviceFunctionParameters", side_effect=OutOfRetries)
    @patch.object(
        SemsApi,
        "getInverterControlFunctions",
        side_effect=[
            {},
            {
                "functions": [
                    {
                        "translateKey": "start_up",
                        "address": "40330",
                        "id": "function123",
                        "controlAttr": '[{"transKey":"start_up","value":"4"}]',
                    }
                ]
            },
        ],
    )
    def test_change_status_reports_fallback_write_failure(
        self, mock_functions, mock_set_parameters
    ):
        """A Start up fallback failure retains its retry failure."""
        with pytest.raises(HomeAssistantError, match="failed after retries"):
            self.api.change_status(
                "inverter123",
                1,
                plant_id="station123",
                device_name="Inverter",
            )

        assert mock_functions.call_count == 2
        mock_set_parameters.assert_called_once()

    @patch.object(SemsApi, "setDeviceFunctionParameters")
    @patch.object(
        SemsApi,
        "getInverterControlFunctions",
        return_value={
            "functions": [
                {
                    "translateKey": "restart",
                    "address": "40332",
                    "id": "function123",
                    "controlAttr": "not-json",
                }
            ]
        },
    )
    def test_change_status_does_not_fallback_from_malformed_restart(
        self, mock_functions, mock_set_parameters
    ):
        """Malformed Restart metadata never sends Start up."""
        with pytest.raises(HomeAssistantError, match="control metadata was invalid"):
            self.api.change_status(
                "inverter123",
                1,
                plant_id="station123",
                device_name="Inverter",
            )

        mock_functions.assert_called_once()
        mock_set_parameters.assert_not_called()

    @patch.object(
        SemsApi,
        "getInverterControlFunctions",
        return_value={
            "functions": [
                {
                    "translateKey": "shutdown",
                    "address": "40331",
                    "id": "function123",
                    "controlAttr": '[{"transKey":"shutdown","value":"2"}]',
                }
            ]
        },
    )
    @pytest.mark.parametrize("status_code", [408, 503])
    def test_change_status_reports_http_server_failure(
        self, mock_functions, status_code
    ):
        """A control HTTP timeout or server error remains retryable."""
        response = requests.Response()
        response.status_code = status_code
        response.url = "https://sems.example/api/control"
        with (
            patch.object(
                self.api,
                "_get_authenticated_request_context",
                return_value=("https://sems.example/api/control", {}, 1),
            ),
            patch.object(
                self.api,
                "_make_http_request",
                side_effect=requests.HTTPError(
                    "service unavailable", response=response
                ),
            ),
            pytest.raises(HomeAssistantError, match="temporarily unreachable"),
        ):
            self.api.change_status(
                "inverter123",
                2,
                plant_id="station123",
                device_name="Inverter",
            )

        mock_functions.assert_called_once()

    @patch.object(
        SemsApi,
        "getInverterControlFunctions",
        return_value={
            "functions": [
                {
                    "translateKey": "shutdown",
                    "address": "40331",
                    "id": "function123",
                    "controlAttr": '[{"transKey":"shutdown","value":"2"}]',
                }
            ]
        },
    )
    def test_change_status_reports_ordinary_http_failure_as_permission(
        self, mock_functions
    ):
        """Ordinary HTTP failures keep the existing permission guidance."""
        response = requests.Response()
        response.status_code = 404
        response.url = "https://sems.example/api/control"
        with (
            patch.object(
                self.api,
                "_get_authenticated_request_context",
                return_value=("https://sems.example/api/control", {}, 1),
            ),
            patch.object(
                self.api,
                "_make_http_request",
                side_effect=requests.HTTPError("not found", response=response),
            ),
            pytest.raises(
                HomeAssistantError,
                match="remote-control permission",
            ),
        ):
            self.api.change_status(
                "inverter123",
                2,
                plant_id="station123",
                device_name="Inverter",
            )

        mock_functions.assert_called_once()

    @patch.object(SemsApi, "getInverterControlFunctions")
    def test_change_status_rejects_unsupported_web_status(self, mock_functions):
        with pytest.raises(HomeAssistantError, match="unsupported inverter status"):
            self.api.change_status(
                "inverter123",
                3,
                plant_id="station123",
                device_name="Inverter",
            )

        mock_functions.assert_not_called()

    @patch.object(SemsApi, "setDeviceFunctionParameters", return_value=True)
    @patch.object(
        SemsApi,
        "getInverterControlFunctions",
        return_value={
            "functions": [
                {
                    "translateKey": "start_up",
                    "address": "40330",
                    "id": "function123",
                    "controlAttr": '[{"transKey":"start_up","value":"0"}]',
                }
            ]
        },
    )
    def test_change_status_restart_falls_back_to_discovered_start_up(
        self, mock_functions, mock_set_parameters
    ):
        """Restart without a discovered restart action uses Start up."""
        self.api.change_status(
            "inverter123",
            1,
            plant_id="station123",
            device_name="Inverter",
        )

        assert mock_functions.call_count == 2
        mock_set_parameters.assert_called_once()
        assert mock_set_parameters.call_args.args[3] == {"40330": 0}

    @patch.object(SemsApi, "setDeviceFunctionParameters", return_value=False)
    @patch.object(
        SemsApi,
        "getInverterControlFunctions",
        return_value={
            "functions": [
                {
                    "translateKey": "restart",
                    "address": "40332",
                    "id": "function123",
                    "controlAttr": '[{"transKey":"restart","value":"1"}]',
                }
            ]
        },
    )
    def test_change_status_failed_discovered_restart_does_not_try_start_up(
        self, mock_functions, mock_set_parameters
    ):
        with pytest.raises(
            HomeAssistantError, match=r"SEMS\+ Web control was rejected"
        ):
            self.api.change_status(
                "inverter123",
                1,
                plant_id="station123",
                device_name="Inverter",
            )

        assert mock_functions.call_count == 1
        mock_set_parameters.assert_called_once()

    @patch.object(SemsApi, "setDeviceFunctionParameters")
    @patch.object(
        SemsApi,
        "getInverterControlFunctions",
        return_value={
            "functions": [
                {
                    "translateKey": "shutdown",
                    "address": "40331",
                    "id": "function123",
                    "controlAttr": "not-json",
                }
            ]
        },
    )
    def test_change_status_rejects_malformed_control_attributes(
        self, mock_functions, mock_web_control
    ):
        with pytest.raises(HomeAssistantError, match="control metadata was invalid"):
            self.api.change_status(
                "inverter123",
                2,
                plant_id="station123",
                device_name="Inverter",
            )

        mock_web_control.assert_not_called()

    @patch.object(SemsApi, "setDeviceFunctionParameters", return_value=True)
    @patch.object(
        SemsApi,
        "getInverterControlFunctions",
        return_value={
            "functions": [
                {
                    "translateKey": "shutdown",
                    "address": "40331",
                    "id": "function123",
                    "controlAttr": [{"transKey": "shutdown", "value": "2"}],
                }
            ]
        },
    )
    def test_change_status_accepts_list_control_attributes(
        self, mock_functions, mock_web_control
    ):
        self.api.change_status(
            "inverter123",
            2,
            plant_id="station123",
            device_name="Inverter",
        )

        mock_web_control.assert_called_once_with(
            "station123",
            "inverter123",
            "Inverter",
            {"40331": 2},
            {"shutdown": "shutdown"},
            {"40331": "function123"},
            renewToken=False,
            maxTokenRetries=2,
            virtual_sn="inverter123",
        )

    @patch.object(SemsApi, "setDeviceFunctionParameters")
    @patch.object(SemsApi, "getInverterControlFunctions", return_value={})
    def test_change_status_raises_when_web_command_is_unavailable(
        self, mock_functions, mock_web_control
    ):
        """Fail clearly when discovery has no matching Web command."""
        with pytest.raises(
            HomeAssistantError, match=r"SEMS\+ Web control was rejected"
        ):
            self.api.change_status(
                "inverter123",
                2,
                plant_id="station123",
                device_name="Inverter",
            )

        mock_functions.assert_called_once_with(
            "inverter123", renewToken=False, maxTokenRetries=2
        )
        mock_web_control.assert_not_called()

    @patch.object(SemsApi, "getInverterControlFunctions", return_value={})
    def test_change_status_failure(self, mock_functions, caplog):
        """Test change_status method with failure."""
        serial = "private-inverter-123"
        station = "private-station-456"
        device = "private-device-name"

        with pytest.raises(
            HomeAssistantError,
            match="Verify that the GoodWe account has remote-control permission",
        ) as err:
            self.api.change_status(serial, 1, station, device)

        assert mock_functions.call_count == 2
        assert serial not in str(err.value)
        assert station not in str(err.value)
        assert device not in str(err.value)
        assert serial not in caplog.text
        assert station not in caplog.text
        assert device not in caplog.text

    @pytest.mark.parametrize(
        ("method_name", "value", "address", "function_id", "control_log"),
        [
            (
                "stopImmediateCharging",
                0,
                "47545",
                "2013217017330515970",
                {"stop_charging": "remote_Switch_off"},
            ),
            (
                "startImmediateCharging",
                1,
                "47545",
                "1991791639537946634",
                {"immediate_charge": "on"},
            ),
            (
                "setImmediateChargingEndSoC",
                50,
                "47546",
                "1991791639537946635",
                {"end_charge_soc": 50},
            ),
            (
                "setImmediateChargingChargingPower",
                60,
                "47603",
                "1991791639537946636",
                {"bat_immediate_charge_power": 60},
            ),
        ],
    )
    @patch.object(SemsApi, "_make_api_call")
    def test_set_immediate_charging_parameter(
        self, mock_api_call, method_name, value, address, function_id, control_log
    ):
        """Test immediate-charging parameter updates."""
        method = getattr(self.api, method_name)
        arguments = ("teststation", "inverter123", "mppt1_battery")
        if method_name in {"stopImmediateCharging", "startImmediateCharging"}:
            method(*arguments, address, function_id)
        else:
            method(*arguments, value, address, function_id)

        mock_api_call.assert_called_once_with(
            "/sems-remote/api/v1/address/remote/setDeviceFunctionParameters",
            method="POST",
            data=json.dumps(
                {
                    "sn": "inverter123",
                    "addressMap": {address: value},
                    "addrFuncMap": {address: function_id},
                    "controlItemLogs": control_log,
                    "waitingForDevice": True,
                    "plantId": "teststation",
                    "deviceName": "mppt1_battery",
                }
            ),
            renewToken=False,
            maxTokenRetries=2,
            operation_name="setDeviceFunctionParameters API call",
            is_web=True,
        )

    @patch.object(SemsApi, "_get_web_energy_statistics", return_value=None)
    @patch.object(SemsApi, "getWebStationFlow", return_value={"pAc": 2.5, "pGrid": -1})
    @patch.object(SemsApi, "getWebInverterTelecounting", side_effect=OutOfRetries)
    @patch.object(SemsApi, "getWebInverterTelemetry", side_effect=OutOfRetries)
    @patch.object(SemsApi, "getWebInverterDevices")
    def test_get_web_data_keeps_device_when_telemetry_is_unavailable(
        self,
        mock_devices,
        mock_telemetry,
        mock_telecounting,
        mock_flow,
        mock_statistics,
    ):
        """Test station flow keeps a device usable when telemetry is forbidden."""
        mock_devices.return_value = [
            {
                "sn": "SN1",
                "name": "Zolder",
                "subtype": "grid",
                "deviceType": "INVERTER",
            }
        ]

        result = self.api.getWebData("station")
        inverter = result["inverter"][0]["invert_full"]

        assert inverter["pac"] == 2500
        assert inverter["pmeter"] == -1000
        assert result["unavailable_data_sources"] == {
            "inverters": {"SN1": {"telemetry", "counters"}},
            "homekit": set(),
        }
        mock_telemetry.assert_called_once_with(
            "station", "SN1", False, 2, device_type="INVERTER"
        )
        mock_telecounting.assert_called_once_with(
            "station", "SN1", False, 2, device_type="INVERTER"
        )
        mock_flow.assert_called_once_with("station", False, 2)

    @patch.object(SemsApi, "_get_web_energy_statistics", return_value=None)
    @patch.object(
        SemsApi, "getWebStationFlow", return_value={"pAc": 0, "pGrid": 0, "pConsum": 0}
    )
    @patch.object(SemsApi, "getWebInverterTelecounting", return_value={})
    @patch.object(
        SemsApi,
        "getWebInverterTelemetry",
        side_effect=[{"meter_power": 1234}, OutOfRetries],
    )
    @patch.object(SemsApi, "getWebInverterDevices")
    def test_get_web_data_does_not_reuse_failed_smart_meter_telemetry(
        self,
        mock_devices,
        mock_telemetry,
        mock_telecounting,
        mock_flow,
        mock_statistics,
    ):
        """Mark smart-meter telemetry unavailable instead of publishing cached data."""
        mock_devices.return_value = [
            {"sn": "METER1", "name": "Meter", "deviceType": "SMART_METER"},
        ]

        self.api.getWebData("station")
        result = self.api.getWebData("station")

        assert "meter_power" not in result["powerflow"]
        assert result["unavailable_data_sources"]["homekit"] == {"telemetry"}
        assert mock_telemetry.call_count == 2

    @patch.object(SemsApi, "_make_api_call")
    def test_get_web_battery_rack_telemetry_maps_existing_battery_entities(
        self, mock_api_call
    ):
        """Test BATTERY_RACK BMS fields use the existing battery entity shape."""
        mock_api_call.return_value = [
            {
                "code": "runtime",
                "factors": [
                    {"code": "soc", "data": "81"},
                    {"code": "soh", "data": "97"},
                    {"code": "pBat", "data": "1.25"},
                    {"code": "voltage", "data": "51.2"},
                    {"code": "a", "data": "24.4"},
                    {"code": "tempMaxCell", "data": "31.5"},
                    {"code": "aMaxChar", "data": "40"},
                    {"code": "aMaxDischar", "data": "50"},
                ],
            }
        ]

        assert self.api.getWebInverterTelemetry(
            "station", "BAT1", device_type="BATTERY_RACK"
        ) == {
            "soc": 81.0,
            "soh": 97.0,
            "pbattery": 1250.0,
            "vbattery": 51.2,
            "ibattery": 24.4,
            "bms_temperature": 31.5,
            "bms_charge_i_max": 40.0,
            "bms_discharge_i_max": 50.0,
        }

    @patch.object(SemsApi, "_get_web_energy_statistics", return_value=None)
    @patch.object(SemsApi, "getWebStationFlow", return_value={"pAc": 2.5, "pGrid": -1})
    @patch.object(SemsApi, "getWebInverterTelecounting", return_value={})
    @patch.object(SemsApi, "getWebInverterTelemetry", return_value={})
    @patch.object(SemsApi, "getWebInverterDevices")
    def test_get_web_data_preserves_battery_rack_and_dongle(
        self,
        mock_devices,
        mock_telemetry,
        mock_telecounting,
        mock_flow,
        mock_statistics,
    ):
        """Test non-inverter SEMS+ device groups remain available as entities."""
        mock_devices.return_value = [
            {"sn": "INV1", "name": "Inverter", "deviceType": "INVERTER"},
            {"sn": "BAT1", "name": "Battery", "deviceType": "BATTERY_RACK"},
            {"sn": "DONGLE1", "name": "Dongle", "deviceType": "DONGLE"},
        ]

        result = self.api.getWebData("station")

        assert [item["invert_full"]["deviceType"] for item in result["inverter"]] == [
            "INVERTER",
            "BATTERY_RACK",
            "DONGLE",
        ]
        assert result["inverter"][0]["invert_full"]["pac"] == 2500
        assert result["inverter"][0]["invert_full"]["pmeter"] == -1000
        battery_rack = result["inverter"][1]["invert_full"]
        assert battery_rack["battery_count"] == 1
        assert battery_rack["more_batterys"] == [{}]
        assert mock_telemetry.call_count == 2
        assert mock_telecounting.call_count == 2

    @patch.object(SemsApi, "_get_web_energy_statistics", return_value=None)
    @patch.object(SemsApi, "getWebStationFlow", return_value={})
    @patch.object(SemsApi, "getWebInverterTelecounting", return_value={})
    @patch.object(SemsApi, "getWebInverterTelemetry", return_value={"pac": 900.0})
    @patch.object(SemsApi, "getWebInverterDevices")
    def test_get_web_data_survives_denied_storage_lookup(
        self,
        mock_devices,
        mock_telemetry,
        mock_telecounting,
        mock_flow,
        mock_statistics,
    ):
        """A denied optional storage lookup must not fail the station refresh."""
        mock_devices.return_value = [
            {
                "sn": "INV1",
                "name": "Inverter",
                "subtype": "store",
                "deviceType": "INVERTER",
            }
        ]
        with patch.object(
            self.api,
            "getEnergyStorageIntegratedCabinets",
            side_effect=SemsPermissionError("relatedDevices", "denied"),
        ):
            result = self.api.getWebData("station")

        inverter = result["inverter"][0]["invert_full"]
        assert inverter["pac"] == 900.0
        assert "battery_count" not in inverter

    @patch.object(SemsApi, "getBatterySystemTelemetry")
    def test_web_batteries_skip_denied_battery_telemetry(self, mock_telemetry, caplog):
        """A denied BAT_SYS telemetry request preserves that battery position."""
        mock_telemetry.side_effect = [
            SemsPermissionError("BAT_SYS telemetry", "denied"),
            {"soc": 99.0, "power": 1.25},
        ]
        cabinets = [
            {"sn": "BAT_A", "type": "BAT_SYS"},
            {"sn": "BAT_B", "type": "BAT_SYS"},
        ]

        assert self.api._get_web_batteries("station", cabinets) == [
            {"sn": "BAT_A"},
            {"sn": "BAT_B", "soc": 99.0, "pbattery": 1250.0},
        ]
        assert "BAT_A" not in caplog.text
        assert redact_value("BAT_A") in caplog.text

    @patch.object(SemsApi, "_get_web_energy_statistics", return_value=None)
    @patch.object(SemsApi, "getWebStationFlow", return_value={"pSystem": 1.0})
    @patch.object(SemsApi, "getWebInverterTelecounting", return_value={})
    @patch.object(SemsApi, "getWebInverterTelemetry", return_value={"pac": 1000.0})
    @patch.object(SemsApi, "getWebInverterDevices")
    @patch.object(SemsApi, "getEnergyStorageIntegratedCabinets")
    @patch.object(SemsApi, "getBatterySystemTelemetry")
    def test_partial_rate_limit_preserves_discovered_entities(
        self,
        mock_battery_telemetry,
        mock_cabinets,
        mock_devices,
        _mock_telemetry,
        _mock_telecounting,
        _mock_flow,
        _mock_statistics,
    ):
        """Keep every discovered battery slot after partial rate limiting."""
        mock_devices.return_value = [
            {
                "sn": "INV1",
                "name": "Inverter",
                "deviceType": "INVERTER",
                "subtype": "store",
            }
        ]
        mock_cabinets.return_value = [
            {"sn": f"BAT{index}", "type": "BAT_SYS"} for index in range(6)
        ]
        mock_battery_telemetry.side_effect = [
            {"soc": float(index), "power": 0.5} for index in range(4)
        ] + [SemsRateLimitedError(300), SemsRateLimitedError(300)]

        result = self.api.getWebData("station")

        inverter = result["inverter"][0]["invert_full"]
        assert inverter["battery_count"] == 6
        assert [battery["sn"] for battery in inverter["more_batterys"]] == [
            f"BAT{index}" for index in range(6)
        ]
        options = sensor_options_for_data(
            SemsData(inverters={"INV1": inverter}),
            station_id="station",
        )
        unique_ids = {option.unique_id for option in options}
        assert {f"INV1-{index}-soc" for index in range(6)} <= unique_ids


class TestOutOfRetries:
    """Test OutOfRetries exception."""

    def test_out_of_retries_exception(self):
        """Test OutOfRetries exception creation."""
        exception = OutOfRetries("Test message")
        assert str(exception) == "Test message"
        assert isinstance(exception, Exception)


if __name__ == "__main__":
    pytest.main([__file__])
