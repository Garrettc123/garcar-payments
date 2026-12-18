# GARCAR-FULFILLMENT-P0-20261218 — isolated review-only repair

**Owner authorization:** bounded GitHub branch + regression tests + draft PR only. This is
not an approval to merge, deploy, change Stripe, send mail, upload buyer assets, or spend.

## Verified defects and changed paths

- \`app/main.py\`: signed checkout events no longer enqueue fulfillment on blank/unknown
  plan, absent buyer, unpaid status, wrong account mode or unverified price. Exact
  provider Session + one Price + PaymentIntent + Charge are fetched read-only.
- Digital Payment Link sessions without \`garcar_plan\` metadata resolve **only** by a
  unique, explicitly configured Payment Link ID; a link match alone is insufficient.
- \`app/worker.py\` and \`app/e2e_worker.py\`: no download entitlement, email or
  integration call on an unpaid, mismatched or unavailable digital asset.
- \`/download\`: no more JSON success placeholder. Requires valid unexpired HMAC,
  matching local entitlement **and** matching fulfillment job, refreshed paid Stripe
  receipt (including no refund or dispute), and private SHA-256-pinned asset.
  Returns actual ZIP bytes with \`no-store\`/attachment headers, or fails closed.
- Missing/corrupt private digital asset returns an error rather than silently
  acknowledging a signed paid webhook with no fulfillment.

## Configuration and release gate

Digital delivery is **disabled** when \`GARCAR_PAID_ASSETS_JSON\` is absent.
Only a trusted operator may set it on an authorized runtime. Map each intended
plan to a JSON object containing all of:
\`name\`, \`price_id\`, \`payment_link_id\`, \`filename\`, and \`sha256\`.
\`filename\` must be one basename ending in \`.zip\`; the file must reside inside
the private, nonpublic \`GARCAR_PRIVATE_ASSET_DIR\` mount. No keys, ZIPs, emails,
buyer records or environment values are committed.

The existing five non-digital catalog SKUs do **not** become downloadable
products. Service intake, subscriptions, and legacy paid-audit pricing are
separate commercialization reviews. Do not route these through digital checkout
without their own scope/authorization. A service job cannot be treated as
delivery of a private ZIP.

This patch intentionally requires exactly one quantity-one Stripe line item,
an exact Price, a completed paid one-time Session, a succeeded PaymentIntent,
a captured undisputed and unrefunded Charge, matching buyer identity, and
correct live/test mode. Unsupported tax/discount/multi-line configurations are
denied rather than guessed. All provider lookups are read-only.

## Test receipts and remaining work

- Local, no-network: \`PYTHONPATH=. pytest -q tests/test_paid_delivery_p0.py\`
  **26 passed**, using mock Stripe objects and synthetic test ZIP bytes.
- Recheck checked-in module and test source blob SHA against the locally tested
  copies before trusting this evidence.
- Full repository integration suite **not yet run** in this environment: Stripe,
  Resend and psycopg modules are not installed; no remote CI dispatch authorized.
- No real test-mode Checkout, webhook receipt, transactional email, buyer download,
  refund/revocation drill, durable hosted asset mount, customer acceptance or
  production deployment has been verified.
- Worker send-outcome recovery and existing non-digital onboarding routes require
  independent integration acceptance. No revenue or fulfillment is inferred.

**Release acceptance:** provide the exact private ZIPs and their SHA-256 digests
to authorized storage, verify product/customer descriptions and provider terms,
exercise an actual Stripe test-mode purchase through signed webhook, one private
download, verified mail sender, expired/invalid/refunded/disputed test cases,
and review retry/idempotency/rollback. Only after those independent receipts
may the owner separately authorize any release. Existing issue #20 remains open.

Related existing draft PRs: #19, #27 and #38 overlap aspects of paid webhook
validation; review for conflicts and wrong-account configuration before merging.
