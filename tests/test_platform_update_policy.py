"""Tests for entity platform update policies."""

import pytest

import custom_components.sems.number as number_platform
import custom_components.sems.select as select_platform
import custom_components.sems.sensor as sensor_platform
import custom_components.sems.switch as switch_platform


@pytest.mark.parametrize(
    "platform",
    [
        sensor_platform,
        number_platform,
        select_platform,
        switch_platform,
    ],
)
def test_platforms_limit_parallel_updates(platform) -> None:
    """Shared SEMS account updates run serially within each platform."""
    assert platform.PARALLEL_UPDATES == 1
