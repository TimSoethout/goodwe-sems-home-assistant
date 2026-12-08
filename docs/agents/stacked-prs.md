# Stacked pull requests

Use the follow-up branch unchanged until the parent PR is merged.

## Before rebasing

1. Fetch `master`, the parent branch, and the follow-up branch.
2. Re-run this check if the parent PR has merged:

```bash
git merge-base --is-ancestor origin/<old-base> origin/master
```

Exit code `0` means the old base is merged. Exit code `1` means it is still
active.

## After rebasing

1. Rebase only commits unique to the follow-up branch:

```bash
git rebase --onto origin/master origin/<old-base> <followup>
```

2. Resolve conflicts, continue the rebase, and run `git status`.
3. Run the relevant tests.
4. Force-push the follow-up branch with `git push --force-with-lease`.
5. Retarget the GitHub PR to `master`.
