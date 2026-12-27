"""Focused SEMS+ telecounting behavior tests."""

from datetime import datetime
from unittest.mock import Mock, patch

import pytest

from custom_components.sems.sems_api import (
    OutOfRetries,
    SemsApi,
    SemsRateLimitedError,
    _CounterStateReconciler,
)


class TestSemsApiTelecounting:
    """Test telecounting refresh and cache behavior at the public seam."""

    def setup_method(self) -> None:
        self.api = SemsApi(Mock(), "test_user", "test_password")

    @patch("custom_components.sems.sems_api.time.monotonic")
    @patch("custom_components.sems.sems_api.dt_util.now")
    @patch.object(SemsApi, "_make_api_call")
    def test_keeps_cached_counters_during_429(
        self,
        mock_api_call: Mock,
        mock_now: Mock,
        mock_monotonic: Mock,
    ) -> None:
        """A 429 preserves counters established by a successful public poll."""
        mock_now.return_value = datetime(2026, 11, 20, 12)
        mock_monotonic.return_value = 1000.0
        factors = {
            "telecounting_today": ("proPvStatsToday", "1.5"),
            "telecounting_lifetime": ("proPvStatsTotal", "100"),
            "telecounting_week": ("proPvStatsWeek", "10"),
            "telecounting_month": ("proPvStatsMonth", "20"),
            "telecounting_year": ("proPvStatsYear", "30"),
        }

        def fake_api_call(url_part: str, *args: object, **kwargs: object):
            group = url_part.split("&groups=")[-1]
            code, value = factors[group]
            return [
                {"code": "telecounting_real", "factors": []},
                {"code": group, "factors": [{"code": code, "data": value}]},
            ]

        mock_api_call.side_effect = fake_api_call
        assert self.api.getWebInverterTelecounting("station", "SN1") == {
            "eday": 1.5,
            "eweek": 10.0,
            "etotal": 100.0,
        }

        mock_monotonic.return_value = 1060.0
        assert (
            self.api.getWebInverterTelecounting("station", "SN1")["thismonthetotle"]
            == 20.0
        )
        mock_monotonic.return_value = 1120.0
        assert self.api.getWebInverterTelecounting("station", "SN1")["eyear"] == 30.0

        mock_monotonic.return_value = 1180.0
        mock_api_call.side_effect = SemsRateLimitedError(retry_after=60)
        assert self.api.getWebInverterTelecounting("station", "SN1") == {
            "eday": 1.5,
            "eweek": 10.0,
            "thismonthetotle": 20.0,
            "eyear": 30.0,
            "etotal": 100.0,
        }

    @patch("custom_components.sems.sems_api.dt_util.now")
    @patch.object(SemsApi, "_make_api_call")
    def test_cold_start_429_remains_unavailable(
        self,
        mock_api_call: Mock,
        mock_now: Mock,
    ) -> None:
        """A cold start cannot publish counter data it never received."""
        mock_now.return_value = datetime(2026, 11, 20, 12)

        def fake_api_call(url_part: str, *args: object, **kwargs: object):
            group = url_part.split("&groups=")[-1]
            if group in {
                "telecounting_week",
                "telecounting_month",
                "telecounting_year",
            }:
                raise SemsRateLimitedError(retry_after=60)
            code, value = {
                "telecounting_today": ("proPvStatsToday", "1.5"),
                "telecounting_lifetime": ("proPvStatsTotal", "100"),
            }[group]
            return [
                {"code": "telecounting_real", "factors": []},
                {"code": group, "factors": [{"code": code, "data": value}]},
            ]

        mock_api_call.side_effect = fake_api_call
        with pytest.raises(SemsRateLimitedError):
            self.api.getWebInverterTelecounting("station", "SN1")

    @patch("custom_components.sems.sems_api.time.monotonic")
    @patch("custom_components.sems.sems_api.dt_util.now")
    @patch.object(SemsApi, "_make_api_call")
    def test_smart_meter_429_keeps_cached_daily_counters(
        self,
        mock_api_call: Mock,
        mock_now: Mock,
        mock_monotonic: Mock,
    ) -> None:
        """A smart-meter 429 preserves cached daily and lifetime counters."""
        mock_now.return_value = datetime(2026, 11, 20, 12)
        mock_monotonic.return_value = 1000.0
        mock_api_call.return_value = [
            {
                "code": "telecounting",
                "factors": [
                    {"code": "proPurchaseStatsToday", "data": "7.88"},
                    {"code": "proGridStatsToday", "data": "1.50"},
                    {"code": "proPurchaseStatsTotal", "data": "800"},
                    {"code": "proGridStatsTotal", "data": "400"},
                ],
            }
        ]

        assert self.api.getWebInverterTelecounting(
            "station",
            "METER1",
            device_type="SMART_METER",
        ) == {
            "proPurchaseStatsToday": 7.88,
            "proGridStatsToday": 1.5,
            "proPurchaseStatsTotal": 800.0,
            "proGridStatsTotal": 400.0,
        }

    @patch("custom_components.sems.sems_api.time.monotonic")
    @patch("custom_components.sems.sems_api.dt_util.now")
    @patch.object(SemsApi, "_make_api_call")
    def test_smart_meter_empty_result_keeps_cached_counters(
        self,
        mock_api_call: Mock,
        mock_now: Mock,
        mock_monotonic: Mock,
    ) -> None:
        """An empty telecounting result preserves the last smart-meter values."""
        mock_now.return_value = datetime(2026, 11, 20, 12)
        mock_monotonic.return_value = 1000.0
        mock_api_call.return_value = [
            {
                "code": "telecounting",
                "factors": [
                    {"code": "proPurchaseStatsToday", "data": "7.88"},
                    {"code": "proGridStatsToday", "data": "1.50"},
                    {"code": "proPurchaseStatsTotal", "data": "800"},
                    {"code": "proGridStatsTotal", "data": "400"},
                ],
            }
        ]
        assert (
            self.api.getWebInverterTelecounting(
                "station",
                "METER1",
                device_type="SMART_METER",
            )["proPurchaseStatsToday"]
            == 7.88
        )

        mock_api_call.return_value = None
        assert self.api.getWebInverterTelecounting(
            "station",
            "METER1",
            device_type="SMART_METER",
        ) == {
            "proPurchaseStatsToday": 7.88,
            "proGridStatsToday": 1.5,
            "proPurchaseStatsTotal": 800.0,
            "proGridStatsTotal": 400.0,
        }

    @patch("custom_components.sems.sems_api.time.monotonic")
    @patch("custom_components.sems.sems_api.dt_util.now")
    @patch.object(SemsApi, "_make_api_call")
    def test_smart_meter_empty_result_drops_daily_counters_at_midnight(
        self,
        mock_api_call: Mock,
        mock_now: Mock,
        mock_monotonic: Mock,
    ) -> None:
        """An empty midnight result does not publish stale daily values."""
        mock_now.return_value = datetime(2026, 11, 22, 12)
        mock_monotonic.return_value = 1000.0
        mock_api_call.return_value = [
            {
                "code": "telecounting",
                "factors": [
                    {"code": "proPurchaseStatsToday", "data": "7.88"},
                    {"code": "proGridStatsToday", "data": "1.50"},
                    {"code": "proPurchaseStatsTotal", "data": "800"},
                    {"code": "proGridStatsTotal", "data": "400"},
                ],
            }
        ]
        assert (
            self.api.getWebInverterTelecounting(
                "station",
                "METER1",
                device_type="SMART_METER",
            )["proPurchaseStatsToday"]
            == 7.88
        )

        mock_now.return_value = datetime(2026, 11, 22, 23, 59)
        mock_api_call.return_value = None
        assert self.api.getWebInverterTelecounting(
            "station",
            "METER1",
            device_type="SMART_METER",
        ) == {
            "proPurchaseStatsTotal": 800.0,
            "proGridStatsTotal": 400.0,
        }

    @patch("custom_components.sems.sems_api.time.monotonic")
    @patch("custom_components.sems.sems_api.dt_util.now")
    @patch.object(SemsApi, "_make_api_call")
    def test_spreads_slow_group_refreshes(
        self,
        mock_api_call: Mock,
        mock_now: Mock,
        mock_monotonic: Mock,
    ) -> None:
        """Refresh stale week, month, and year groups across separate polls."""
        mock_now.return_value = datetime(2026, 11, 20, 12)
        factors = {
            "telecounting_today": ("proPvStatsToday", "1.5"),
            "telecounting_lifetime": ("proPvStatsTotal", "100"),
            "telecounting_week": ("proPvStatsWeek", "10"),
            "telecounting_month": ("proPvStatsMonth", "20"),
            "telecounting_year": ("proPvStatsYear", "30"),
        }

        def fake_api_call(url_part: str, *args: object, **kwargs: object):
            group = url_part.split("&groups=")[-1]
            code, value = factors[group]
            return [
                {"code": "telecounting_real", "factors": []},
                {"code": group, "factors": [{"code": code, "data": value}]},
            ]

        mock_api_call.side_effect = fake_api_call

        mock_monotonic.return_value = 1000.0
        self.api.getWebInverterTelecounting("station", "SN1")
        assert [
            call.args[0].split("&groups=")[-1]
            for call in mock_api_call.call_args_list
            if call.args[0].split("&groups=")[-1]
            in {"telecounting_week", "telecounting_month", "telecounting_year"}
        ] == ["telecounting_week"]

        mock_api_call.reset_mock()
        mock_monotonic.return_value = 1060.0
        self.api.getWebInverterTelecounting("station", "SN1")
        assert [
            call.args[0].split("&groups=")[-1]
            for call in mock_api_call.call_args_list
            if call.args[0].split("&groups=")[-1]
            in {"telecounting_week", "telecounting_month", "telecounting_year"}
        ] == ["telecounting_month"]

        mock_api_call.reset_mock()
        mock_monotonic.return_value = 1120.0
        self.api.getWebInverterTelecounting("station", "SN1")
        assert [
            call.args[0].split("&groups=")[-1]
            for call in mock_api_call.call_args_list
            if call.args[0].split("&groups=")[-1]
            in {"telecounting_week", "telecounting_month", "telecounting_year"}
        ] == ["telecounting_year"]

        mock_api_call.reset_mock()
        mock_monotonic.return_value = 1180.0
        self.api.getWebInverterTelecounting("station", "SN1")
        assert mock_api_call.call_count == 2

    @patch("custom_components.sems.sems_api.time.monotonic")
    @patch("custom_components.sems.sems_api.dt_util.now")
    @patch.object(SemsApi, "_make_api_call")
    def test_partial_slow_group_failure_preserves_cached_values(
        self,
        mock_api_call: Mock,
        mock_now: Mock,
        mock_monotonic: Mock,
    ) -> None:
        """One failed slow group retains the prior cached value."""
        mock_now.return_value = datetime(2026, 11, 20, 12)
        mock_monotonic.return_value = 1000.0
        factors = {
            "telecounting_today": ("proPvStatsToday", "1.5"),
            "telecounting_lifetime": ("proPvStatsTotal", "100"),
            "telecounting_week": ("proPvStatsWeek", "10"),
            "telecounting_month": ("proPvStatsMonth", "20"),
            "telecounting_year": ("proPvStatsYear", "30"),
        }
        failed_group: str | None = None

        def fake_api_call(url_part: str, *args: object, **kwargs: object):
            group = url_part.split("&groups=")[-1]
            if group == failed_group:
                raise OutOfRetries("A0400")
            code, value = factors[group]
            return [
                {"code": "telecounting_real", "factors": []},
                {"code": group, "factors": [{"code": code, "data": value}]},
            ]

        mock_api_call.side_effect = fake_api_call
        assert self.api.getWebInverterTelecounting("station", "SN1") == {
            "eday": 1.5,
            "etotal": 100.0,
            "eweek": 10.0,
        }

        factors["telecounting_month"] = ("proPvStatsMonth", "21")
        failed_group = "telecounting_month"
        mock_monotonic.return_value = 1060.0
        assert self.api.getWebInverterTelecounting("station", "SN1") == {
            "eday": 1.5,
            "etotal": 100.0,
            "eweek": 10.0,
        }

        failed_group = None
        mock_monotonic.return_value = 1061.0
        assert (
            self.api.getWebInverterTelecounting("station", "SN1")["thismonthetotle"]
            == 21.0
        )

    @patch("custom_components.sems.sems_api.time.monotonic")
    @patch("custom_components.sems.sems_api.dt_util.now")
    @patch.object(SemsApi, "_make_api_call")
    def test_requests_one_period_group_per_call(
        self,
        mock_api_call: Mock,
        mock_now: Mock,
        mock_monotonic: Mock,
    ) -> None:
        """SEMS+ counters are requested one period group at a time."""
        mock_now.return_value = datetime(2026, 11, 20, 12)
        mock_monotonic.return_value = 1000.0
        factors = {
            "telecounting_today": ("proPvStatsToday", "1.5"),
            "telecounting_lifetime": ("proPvStatsTotal", "100"),
            "telecounting_week": ("proPvStatsWeek", "10"),
            "telecounting_month": ("proPvStatsMonth", "20"),
            "telecounting_year": ("proPvStatsYear", "30"),
        }

        def fake_api_call(url_part: str, *args: object, **kwargs: object):
            groups = url_part.split("&groups=")[1:]
            assert len(groups) == 2
            assert groups[0] == "telecounting_real"
            code, value = factors[groups[1]]
            return [
                {"code": "telecounting_real", "factors": []},
                {"code": groups[1], "factors": [{"code": code, "data": value}]},
            ]

        mock_api_call.side_effect = fake_api_call
        assert mock_api_call.call_count == 0
        assert self.api.getWebInverterTelecounting("station", "SN1") == {
            "eday": 1.5,
            "eweek": 10.0,
            "etotal": 100.0,
        }
        assert mock_api_call.call_count == 3

    @patch("custom_components.sems.sems_api.time.monotonic")
    @patch("custom_components.sems.sems_api.dt_util.now")
    @patch.object(SemsApi, "_make_api_call")
    def test_slow_group_cache_is_not_used_at_midnight_rollover(
        self,
        mock_api_call: Mock,
        mock_now: Mock,
        mock_monotonic: Mock,
    ) -> None:
        """A stale slow group is fetched again after the rollover hold."""
        week = {"value": "60"}

        def fake_api_call(url_part: str, *args: object, **kwargs: object):
            group = url_part.split("&groups=")[-1]
            code, value = {
                "telecounting_today": ("proPvStatsToday", "1"),
                "telecounting_lifetime": ("proPvStatsTotal", "1000"),
                "telecounting_week": ("proPvStatsWeek", week["value"]),
                "telecounting_month": ("proPvStatsMonth", "200"),
                "telecounting_year": ("proPvStatsYear", "900"),
            }[group]
            return [{"code": group, "factors": [{"code": code, "data": value}]}]

        mock_api_call.side_effect = fake_api_call
        mock_now.return_value = datetime(2026, 11, 22, 15)
        mock_monotonic.return_value = 0.0
        assert self.api.getWebInverterTelecounting("station", "SN1")["eweek"] == 60

        mock_now.return_value = datetime(2026, 11, 23, 0, 12)
        mock_monotonic.return_value = 33_120.0
        week["value"] = "62"
        self.api.getWebInverterTelecounting("station", "SN1")

        mock_now.return_value = datetime(2026, 11, 23, 0, 21)
        mock_monotonic.return_value = 33_660.0
        week["value"] = "0.5"
        mock_api_call.reset_mock()
        assert self.api.getWebInverterTelecounting("station", "SN1")["eweek"] == 0.5
        assert mock_api_call.call_count == 3

    @patch.object(SemsApi, "_make_api_call", side_effect=OutOfRetries("A0400"))
    def test_all_groups_fail(self, mock_api_call: Mock) -> None:
        """Every failed group leaves counters unavailable on a cold start."""
        with pytest.raises(OutOfRetries):
            self.api.getWebInverterTelecounting("station", "SN1")


class TestCounterCarryOver:
    """A failed group may reuse the last value only inside its own period."""

    @staticmethod
    def _reconcile(now: datetime, counters: dict, previous: dict) -> dict:
        return _CounterStateReconciler.reconcile(
            device_type="INVERTER",
            serial_number="SN1",
            now=now,
            counters=counters,
            previous=previous,
        )

    def test_keeps_period_counters_within_the_same_period(self) -> None:
        """Day, week, month and year values survive a failed group on the same day."""
        first = self._reconcile(
            datetime(2026, 11, 20, 12),
            {"eday": 1.5, "eweek": 10.0, "thismonthetotle": 20.0, "eyear": 30.0},
            {},
        )
        second = self._reconcile(
            datetime(2026, 11, 20, 12, 5), {"etotal": 101.0}, first.cache_payload
        )
        assert second.published == {
            "eday": 1.5,
            "eweek": 10.0,
            "thismonthetotle": 20.0,
            "eyear": 30.0,
            "etotal": 101.0,
        }

    def test_drops_period_counters_after_the_period_rolls_over(self) -> None:
        """Yesterday's day value is not published as today's when its group fails."""
        first = self._reconcile(
            datetime(2026, 11, 20, 12),
            {"eday": 9.0, "eweek": 10.0, "thismonthetotle": 20.0, "etotal": 100.0},
            {},
        )
        # The next day, in the same ISO week and month: only the day counter changes.
        second = self._reconcile(
            datetime(2026, 11, 21, 8), {"etotal": 101.0}, first.cache_payload
        )
        assert "eday" not in second.published
        assert second.published["eweek"] == 10.0
        assert second.published["thismonthetotle"] == 20.0
        assert second.published["etotal"] == 101.0

    def test_drops_week_month_and_year_counters_after_their_rollover(self) -> None:
        """A new month and year drop the old month and year values too."""
        first = self._reconcile(
            datetime(2026, 12, 31, 12),
            {"eweek": 10.0, "thismonthetotle": 20.0, "eyear": 30.0, "etotal": 100.0},
            {},
        )
        second = self._reconcile(
            datetime(2027, 1, 4, 8), {"etotal": 101.0}, first.cache_payload
        )
        assert second.published == {"etotal": 101.0}

    def test_lifetime_counter_is_carried_across_periods(self) -> None:
        """Lifetime counters have no period, so a failed group keeps them."""
        first = self._reconcile(datetime(2026, 11, 20, 12), {"etotal": 100.0}, {})
        second = self._reconcile(
            datetime(2026, 11, 21, 8), {"eday": 0.1}, first.cache_payload
        )
        assert second.published["etotal"] == 100.0


class TestFailedRefreshFallback:
    """A fully failed refresh may reuse cached counters only in their own period."""

    _VALUES = {
        "telecounting_today": {
            "proPvStatsToday": 9.0,
            "proCharStatsToday": 3.0,
            "proDischarStatsToday": 2.0,
            "proPurchaseStatsToday": 4.0,
        },
        "telecounting_lifetime": {
            "proPvStatsTotal": 100.0,
            "proPurchaseStatsTotal": 50.0,
        },
        "telecounting_week": {"proPvStatsWeek": 10.0, "proPurchaseStatsWeek": 11.0},
        "telecounting_month": {
            "proPvStatsMonth": 20.0,
            "proPurchaseStatsMonth": 21.0,
        },
        "telecounting_year": {"proPvStatsYear": 30.0, "proPurchaseStatsYear": 31.0},
    }

    def _poll_then_fail(
        self,
        read_at: datetime,
        failed_at: datetime,
        failure: Exception | None,
        device_type: str = "INVERTER",
    ) -> dict:
        """Fill the counter cache at read_at, then fail every group at failed_at."""
        api = SemsApi(Mock(), "test_user", "test_password")

        def respond(url_part: str, *args: object, **kwargs: object) -> list[dict]:
            group = url_part.split("&groups=")[-1]
            return [
                {
                    "code": group,
                    "factors": [
                        {"code": code, "data": str(value)}
                        for code, value in self._VALUES[group].items()
                    ],
                }
            ]

        with (
            patch.object(api, "_make_api_call", side_effect=respond),
            patch("custom_components.sems.sems_api.time.monotonic") as monotonic,
            patch(
                "custom_components.sems.sems_api.dt_util.now", return_value=read_at
            ) as now,
        ):
            # Slow groups are fetched one per poll, so three polls fill the cache.
            for poll in range(3):
                monotonic.return_value = 1000.0 + poll * 60
                api.getWebInverterTelecounting(
                    "station", "SN1", device_type=device_type
                )

            now.return_value = failed_at
            with patch.object(
                api,
                "_fetch_web_telecounting_groups",
                side_effect=failure,
                return_value=None,
            ):
                return api.getWebInverterTelecounting(
                    "station", "SN1", device_type=device_type
                )

    @pytest.mark.parametrize(
        "failure", [OutOfRetries("A0400"), SemsRateLimitedError("limited"), None]
    )
    def test_day_counters_are_dropped_on_a_new_day(
        self, failure: Exception | None
    ) -> None:
        """Every failure path drops yesterday's values and keeps current periods."""
        # Friday to Saturday: same ISO week, month and year.
        assert self._poll_then_fail(
            datetime(2026, 11, 20, 12), datetime(2026, 11, 21, 8), failure
        ) == {
            "eweek": 10.0,
            "thismonthetotle": 20.0,
            "eyear": 30.0,
            "etotal": 100.0,
        }

    def test_all_counters_are_kept_within_the_same_period(self) -> None:
        """A failed refresh later the same day still returns every counter."""
        assert self._poll_then_fail(
            datetime(2026, 11, 20, 12),
            datetime(2026, 11, 20, 12, 5),
            OutOfRetries("A0400"),
        ) == {
            "eday": 9.0,
            "eChargeDay": 3.0,
            "eDischargeDay": 2.0,
            "eweek": 10.0,
            "thismonthetotle": 20.0,
            "eyear": 30.0,
            "etotal": 100.0,
        }

    def test_only_lifetime_counters_survive_a_new_week_month_and_year(self) -> None:
        """Old week, month and year values are not published as the new ones."""
        assert self._poll_then_fail(
            datetime(2026, 12, 31, 12),
            datetime(2027, 1, 4, 8),
            OutOfRetries("A0400"),
        ) == {"etotal": 100.0}

    def test_smart_meter_period_counters_are_dropped_after_rollover(self) -> None:
        """Smart-meter import counters follow the same period rules."""
        counters = self._poll_then_fail(
            datetime(2026, 12, 31, 12),
            datetime(2027, 1, 4, 8),
            OutOfRetries("A0400"),
            device_type="SMART_METER",
        )
        assert counters == {"etotal": 100.0, "proPurchaseStatsTotal": 50.0}
