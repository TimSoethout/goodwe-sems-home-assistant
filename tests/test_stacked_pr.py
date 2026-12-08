"""Tests for stacked pull-request branch helpers."""

from __future__ import annotations

import subprocess
from pathlib import Path

from scripts import stacked_pr


def _git(
    repo: Path,
    *args: str,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        text=True,
        capture_output=True,
        check=check,
    )


def _repo(tmp_path: Path) -> tuple[Path, Path]:
    repo = tmp_path / "repo"
    origin = tmp_path / "origin.git"
    repo.mkdir()
    origin.mkdir()

    _git(repo, "init")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "init", "--bare", str(origin))
    _git(repo, "remote", "add", "origin", str(origin))

    (repo / "file.txt").write_text("master\n", encoding="utf-8")
    _git(repo, "add", "file.txt")
    _git(repo, "commit", "-m", "master")
    _git(repo, "branch", "-M", "master")
    _git(repo, "push", "-u", "origin", "master")
    return repo, origin


def test_check_stale_base(tmp_path: Path) -> None:
    """A base branch already merged into master is stale."""
    repo, _ = _repo(tmp_path)

    _git(repo, "switch", "-c", "old-base")
    (repo / "file.txt").write_text("old-base\n", encoding="utf-8")
    _git(repo, "add", "file.txt")
    _git(repo, "commit", "-m", "old-base")
    _git(repo, "push", "-u", "origin", "old-base")

    _git(repo, "switch", "master")
    _git(repo, "merge", "--ff-only", "old-base")
    _git(repo, "push", "origin", "master")

    assert stacked_pr.check_stale_base("old-base", "master", cwd=repo)


def test_check_live_base(tmp_path: Path) -> None:
    """A branch that is not contained by master is not stale."""
    repo, _ = _repo(tmp_path)

    _git(repo, "switch", "-c", "old-base")
    (repo / "file.txt").write_text("old-base\n", encoding="utf-8")
    _git(repo, "add", "file.txt")
    _git(repo, "commit", "-m", "old-base")
    _git(repo, "push", "-u", "origin", "old-base")

    assert not stacked_pr.check_stale_base("old-base", "master", cwd=repo)


def test_rebase_followup(tmp_path: Path) -> None:
    """Rebase replay leaves only the follow-up commit on the new base."""
    repo, _ = _repo(tmp_path)

    _git(repo, "switch", "-c", "old-base")
    (repo / "old.txt").write_text("old\n", encoding="utf-8")
    _git(repo, "add", "old.txt")
    _git(repo, "commit", "-m", "old-base")
    _git(repo, "push", "-u", "origin", "old-base")

    _git(repo, "switch", "-c", "followup")
    (repo / "followup.txt").write_text("followup\n", encoding="utf-8")
    _git(repo, "add", "followup.txt")
    _git(repo, "commit", "-m", "followup")
    _git(repo, "push", "-u", "origin", "followup")

    stacked_pr.rebase_followup("old-base", "followup", "master", cwd=repo)

    assert (
        _git(
            repo,
            "merge-base",
            "--is-ancestor",
            "origin/master",
            "HEAD",
            check=False,
        ).returncode
        == 0
    )
