#!/usr/bin/env python3
"""Check and rebase stacked pull-request branches."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path


class StackedPrError(RuntimeError):
    """A stacked-PR operation could not be completed."""


def _git(
    args: list[str],
    *,
    cwd: Path | None = None,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        ["git", *args],
        cwd=cwd,
        text=True,
        capture_output=True,
        check=False,
    )
    if check and result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip()
        raise StackedPrError(detail or f"git {' '.join(args)} failed")
    return result


def _validate_branch(ref: str) -> str:
    ref = ref.strip()
    if not ref:
        raise StackedPrError("Branch name cannot be empty")
    _git(["check-ref-format", "--branch", ref], check=True)
    return ref


def _fetch_branch(ref: str, cwd: Path | None = None) -> None:
    _git(
        [
            "fetch",
            "--quiet",
            "origin",
            f"+refs/heads/{ref}:refs/remotes/origin/{ref}",
        ],
        cwd=cwd,
    )


def check_stale_base(
    base_ref: str,
    target_ref: str = "master",
    *,
    cwd: Path | None = None,
) -> bool:
    """Return True when the base branch is already contained by the target."""
    base_ref = _validate_branch(base_ref)
    target_ref = _validate_branch(target_ref)
    if base_ref == target_ref:
        return False

    _fetch_branch(base_ref, cwd)
    _fetch_branch(target_ref, cwd)
    result = _git(
        [
            "merge-base",
            "--is-ancestor",
            f"origin/{base_ref}",
            f"origin/{target_ref}",
        ],
        cwd=cwd,
        check=False,
    )
    if result.returncode == 0:
        return True
    if result.returncode == 1:
        return False
    raise StackedPrError(result.stderr.strip() or "Could not compare branch refs")


def rebase_followup(
    old_base: str,
    followup: str,
    new_base: str = "master",
    *,
    cwd: Path | None = None,
) -> None:
    """Rebase only follow-up commits onto the new base."""
    old_base = _validate_branch(old_base)
    followup = _validate_branch(followup)
    new_base = _validate_branch(new_base)

    _fetch_branch(old_base, cwd)
    _fetch_branch(followup, cwd)
    _fetch_branch(new_base, cwd)
    _git(
        [
            "rebase",
            "--onto",
            f"origin/{new_base}",
            f"origin/{old_base}",
            f"origin/{followup}",
        ],
        cwd=cwd,
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    check_parser = subparsers.add_parser(
        "check", help="Fail when a stacked PR base is already in the target"
    )
    check_parser.add_argument("--base-ref", required=True)
    check_parser.add_argument("--target-ref", default="master")

    rebase_parser = subparsers.add_parser(
        "rebase", help="Rebase a follow-up branch onto a new base"
    )
    rebase_parser.add_argument("--old-base", required=True)
    rebase_parser.add_argument("--followup", required=True)
    rebase_parser.add_argument("--new-base", default="master")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "check":
            if check_stale_base(args.base_ref, args.target_ref):
                print(
                    f"::error::Base branch '{args.base_ref}' is already contained "
                    f"in '{args.target_ref}'. Retarget this PR and rebase the "
                    "follow-up branch onto the new base.",
                    file=sys.stderr,
                )
                return 1
            return 0

        rebase_followup(args.old_base, args.followup, args.new_base)
        return 0
    except StackedPrError as err:
        print(f"::error::{err}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
