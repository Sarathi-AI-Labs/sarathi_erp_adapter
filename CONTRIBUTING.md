# Contributing

Thank you for helping. This repository is open source; changes come in as pull requests into `develop`.

## Sign off every commit (DCO)

We use the [Developer Certificate of Origin](https://developercertificate.org/). By signing off you state that you wrote the change or have the right to submit it under this repository's licence. A CI check named **DCO** fails a pull request if any commit lacks the sign-off.

Add `-s` when you commit:

```bash
git commit -s -m "feat(adapter): add a thing"
```

That appends a line to the commit message, using your Git name and email:

```
Signed-off-by: Your Name <you@example.com>
```

The email must match the commit's author email. Check yours with `git config user.name` and `git config user.email`.

### The check failed: fix the commits you already made

Sign off the whole branch and push again:

```bash
git rebase --signoff origin/develop
git push --force-with-lease
```

Only the last commit: `git commit --amend -s --no-edit`, then `git push --force-with-lease`.

## Workflow

1. Branch from `develop`: `git switch develop && git pull && git switch -c feature/<short-name>`.
2. Make the change with tests, using Conventional Commits (`feat:`, `fix:`, `docs:`, `test:`, `chore:`).
3. Open a pull request into `develop`. Merge commits are not checked, but every other commit must be signed off.
