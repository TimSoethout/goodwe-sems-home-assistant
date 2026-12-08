"""Tests for the repository's strict typing tool configuration."""

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_lint_requirements_include_zuban() -> None:
    requirements = (ROOT / "requirements.lint.txt").read_text(encoding="utf-8")

    assert "zuban>=0.11.0" in requirements


def test_ci_runs_zuban_as_a_parallel_job() -> None:
    workflow = (ROOT / ".github" / "workflows" / "tests.yml").read_text(
        encoding="utf-8"
    )

    assert "\n  lint:\n" in workflow
    assert "\n  zuban:\n" in workflow
    assert "zuban check --python-executable " in workflow
    assert "--mode mypy --strict custom_components/" in workflow
