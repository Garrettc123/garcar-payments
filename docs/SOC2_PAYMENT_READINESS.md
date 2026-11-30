# Payment service: SOC 2 readiness remediation

Status: **Proposed controls; not a SOC 2 report or attestation**. Owner must review this change and retain CI evidence after merge.

## Changes proposed in this branch

1. Preserve the corrected `.github/workflows/deploy-payments.yml` from `main` as a real test-running release preflight. Its former fake-deploy steps were already replaced on `main`, so deleting the corrected preflight would remove a working control. The separate manual `.github/workflows/deploy.yml` remains, subject to real environment approval and independent post-deployment health checks. **Do not infer that GitHub environment approval rules are configured merely from the YAML `environment: production` declaration.**
2. Remove `.github/workflows/keyless-secret-rotation.yml`. The former implementation generated a private signing key in ephemeral CI and discarded it; changing Stripe webhook event subscriptions does not rotate the Stripe webhook signing secret. Its push-triggered side effects and completion messages were not reliable rotation evidence. Keep live Stripe credentials and endpoints unchanged while designing an audited, dual-secret cutover and rollback process.
3. Make `.github/workflows/db-backup.yml` fail if database or encryption credentials are absent, instead of succeeding while skipping the backup. Require successful `pg_dump`, archive validation, decryption verification, and upload of encrypted artifacts. **Archive validation is not a successful restore drill**. GitHub Actions artifact retention is 30 days; this does not establish backup retention, immutability, offsite resilience, or a tested RPO/RTO.

## Required follow-up verification (not completed by this PR)

- [ ] Confirm the actual production payment service, custom domain and deployed commit; prove a deployed endpoint responds correctly.
- [ ] Configure GitHub production environment required reviewers and deployment branch restrictions; retrieve a screenshot or API evidence. Manual workflow alone is insufficient.
- [ ] Require passing CI, dependency/security scanning, and owner review on protected default branch. Verify branch protection/ruleset settings via GitHub administration.
- [ ] Prove live Stripe signature validation on raw request bytes, replay/idempotency controls, least-privilege secret access, and alerting on rejected events.
- [ ] Prove payment and customer records are never logged or committed with secrets or unnecessary personal data.
- [ ] Configure and test a separately isolated encrypted backup location, periodic real restore to an isolated database, documented recovery objectives, and backup alerting.
- [ ] Implement actual webhook-signing secret rotation with overlap, verification, and rollback; evidence success from Stripe and the service, not a log statement.
- [ ] Preserve evidence of CI checks, reviewed pull requests, access reviews, incident handling, and production releases for the auditor.

**Evidence rule:** An output log is evidence of the command that ran, not proof of an external action unless the target service independently confirms the result. Do not mark a control effective on an unverified or skipped run.

## Queue and fulfillment safety gate — proposed, 2026-11-30

- The Cloudflare Python queue consumer now explicitly retries any event that was not persisted in D1; previously a normal handler return acknowledged it even when the database was unavailable.
- The edge verifies the Stripe signature and timestamp when receiving the request; the private queue re-verifies HMAC using the saved edge ingress timestamp, so ordinary processing delays beyond five minutes do not invalidate legitimate events. Future-dated signatures beyond the tolerance are rejected.
- Completed Checkout Sessions with `payment_status` other than `paid` are audit-only. Delayed-payment `checkout.session.async_payment_succeeded` is a separately accepted paid event; fulfillment additionally requires approved SKU metadata, email, and a checkout-session identifier. Never issue a downloadable entitlement solely because an event was `checkout.session.completed`.
- `scripts/check_cloudflare_fulfillment_gate.py` now runs before the manual Cloudflare production deploy. It blocks unless `wrangler.toml` explicitly binds a non-placeholder D1 `DB` database, `STRIPE_QUEUE` producer, a consumer, retries and a dedicated DLQ. `pywrangler sync` must now succeed, and the deploy ref must equal the reviewed main HEAD. **Current `wrangler.toml` D1 binding is commented out, so a release remains intentionally blocked.**
- These are source and simulated CI controls, not independently verified production deliveries. Cloudflare retries are finite; inspect DLQ events and provision alerts before release. A valid config does not establish that a D1 resource or its schema actually exists.

### Additional live-provider release risks observed 2026-11-30

- Connected Garcar livemode Stripe account exposed 15 webhook endpoints: six enabled, nine disabled. Multiple enabled endpoints subscribe to checkout and invoice events. Do not disable or consolidate until delivery logs, downstream idempotency, and canonical fulfillment ownership are independently reconciled.
- The live $497 one-time Lead Follow-Up Review Payment Link `plink_1UEcv4FKGbk21LK57hRic0dR` has a $497 price but link metadata keyed by `sku`/`offer`, not the `garcar_plan` allowlist used by this service. This code deliberately HOLDS automatic fulfillment of unrecognized SKUs. Owner must reconcile paid orders manually until an approved, tested product->fulfillment mapping is released.
- The connected account showed zero successful PaymentIntents in the complete returned set as of November 30. No actual paid customer order was available for an end-to-end production delivery drill.

### Remaining release acceptance

- [ ] Verify which enabled Stripe destination is canonical and durable, using provider delivery results and order-ledger receipts.
- [ ] Confirm this Worker is actually deployed at an enabled endpoint before making claims about customer protection.
- [ ] Configure and verify the D1 binding, schema, unique Stripe event IDs, checkout session idempotency, DLQ, and monitoring, with explicit provisioning/cost authorization where required.
- [ ] Run real Stripe TEST-MODE signed Checkout webhook -> queue -> D1 record -> paid-only fulfillment decision -> independently verified retrieval, then failed-write retry and replay; do not create a live payment.
- [ ] Validate manual fulfillment for live `MLS-497` orders until a correct SKU mapping and buyer delivery contract are approved.
- [ ] Keep runtime and checkout changes in the PR and unmerged until the full acceptance path is satisfied.
