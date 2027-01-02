# Operational compliance controls — acceptance and rollout

The consolidated candidate includes the previous compliance work and these six operational additions:

- Field Sales shows recorded account/SKU evidence; an unresolved eligibility decision does not reject the rep's requested quantity, but holds email preparation for authorized review. No accounting write.
- Sales Desk checks recall evidence at initial check and approval, then checks customer license, brand/state evidence and current recalls again before the shipped state. Because the queue does not carry a verified picked-lot assignment, an active recall on a SKU holds the order (conservative). A database trigger protects the transition and direct lot allocation against a concurrent recall. No physical warehouse dispatch is executed.
- Pricing Desk provides separate company-verified federal and state practice review for explicit gift, discount and promotion scenarios; it does not infer whether a price change is a trade practice or replace existing posting/approval processes. No promotion is executed.
- Lola daily monitoring reports recorded authorization renewals, pending human review, active recalls and stale verified rules even without QuickBooks. Uses existing role-targeted notification routing, no agency contact.
- Massachusetts ABCC certificate of compliance and North Carolina wine/malt vendor guided agency handoffs. All other scopes explicitly require research. Neither is an API integration or proof of permission to sell.
- State/category research coverage displays exact state-level evidence, missing and review-required topics. A verified rule is not a verified entire business or transaction.

## Required release validation

1. Exact candidate CI, CodeQL and finance replay pass; verify no changed production head or skipped acceptance job.
2. Apply market-access then operational-control migrations on an isolated parity test database; execute the included rollback-only SQL acceptance scripts and fresh read-only catalog checks. Verify roles and backups; preserve migration history.
3. Staging exact commit: confirm owner, compliance, rep and restricted user boundaries; field draft retention and blocked email; test scheduled order and recalled lot with synthetic records; verify pricing review, handoff, renewal and Lola notification routes. Test failure paths. Do not replace another active staging release without coordination.
4. Confirm actual regulatory scope, evidence and independent security/DB review required by issue #206. Stage rollback/monitoring, then promote the exact candidate and verify web/backend/worker and migrations. Never call synthetic CI alone a production release.

No legal compliance certification or automated official filing is claimed.
