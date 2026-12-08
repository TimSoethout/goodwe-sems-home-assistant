# Stacked pull requests

Use the follow-up branch unchanged until the parent PR is merged.

## Before rebasing

1. Fetch `master`, the parent branch, and the follow-up branch.
2. If the parent branch tip is already an ancestor of `master`, the base is stale.
3. Run:

```bash
python3 scripts/stacked_pr.py rebase \
  --old-base "<old-base>" \
  --followup "<followup>" \
  --new-base master
```

The command replays only commits unique to the follow-up branch onto the new base.

## After rebasing

1. Run `git status` and the relevant tests.
2. Force-push the follow-up branch with `git push --force-with-lease`.
3. Retarget the GitHub PR to `master`.
