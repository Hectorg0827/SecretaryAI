# CLAUDE.md

Lion BI (repository name `SecretaryAI`). The engineering rules for every AI
session live in `GEMINI.md`. Follow them in full: safety and least privilege,
no unapproved changes to live databases or deployments, exact money
arithmetic, and truthful test reporting. The current launch plan is
`docs/ACTION_PLAN_TO_LAUNCH.md`. Detailed engineering state is in
`docs/LION_BI_ENGINEERING_HANDOFF.md`.

## One branch of truth (from 2026-11-30, plan step 1.7)

- **Source of truth:** the default branch `claude/secretaryai-tech-spec-lqBZj`.
  Until consolidation PR #235 merges, start from its head branch
  `claude/elegant-keller-br7hif`. After that, start every change from the
  latest default branch.
- **Where PRs go:** open each pull request directly against the default branch.
- **No stacking:** never stack a pull request on another unmerged pull request
  branch, and don't create new long-lived `integrate/*`, `rc/*` or
  `release-candidate/*` branches.
- **Small PRs:** keep each pull request small and independently mergeable.
  Merge or close it before building more on the same area.
- **Staging:** staging deploys come from the default branch, so what is tested
  is what ships.

The owner is not a developer. Explain results in plain language, and write
the owner's own steps as numbered clicks.
