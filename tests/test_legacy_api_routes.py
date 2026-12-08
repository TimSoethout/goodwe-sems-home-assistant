"""Guard the SEMS API against restoration of removed runtime fallbacks."""

from pathlib import Path

import pytest

LEGACY_RUNTIME_NAMES = (
    "SaveRemoteControlInverter",
    "GetMonitorDetailByPowerstationId",
    "GetPowerStationIdByOwner",
    "_make_control_api_call",
)
SEMS_API_PATH = (
    Path(__file__).resolve().parents[1] / "custom_components" / "sems" / "sems_api.py"
)


def assert_no_legacy_runtime_names(source: str) -> None:
    """Reject removed SEMS route names and control helper names."""
    found = sorted(name for name in LEGACY_RUNTIME_NAMES if name in source)
    assert not found, "Legacy SEMS runtime names are forbidden: " + ", ".join(found)


def test_sems_api_has_no_legacy_runtime_names() -> None:
    """The shipped API module contains none of the removed runtime names."""
    assert_no_legacy_runtime_names(SEMS_API_PATH.read_text(encoding="utf-8"))


@pytest.mark.parametrize("legacy_name", LEGACY_RUNTIME_NAMES)
def test_guardrail_rejects_source_fixture(tmp_path: Path, legacy_name: str) -> None:
    """A source fixture containing a banned name is rejected by the guardrail."""
    source_fixture = tmp_path / "sems_api.py"
    source_fixture.write_text(f'LEGACY_NAME = "{legacy_name}"\n', encoding="utf-8")

    with pytest.raises(AssertionError, match=legacy_name):
        assert_no_legacy_runtime_names(source_fixture.read_text(encoding="utf-8"))
