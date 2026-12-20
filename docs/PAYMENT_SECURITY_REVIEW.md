# Payment security review

Railway starts app.supervisor and uses app.main plus app.e2e_worker.
Legacy root webhooks reject mutation even after verification; migrate Stripe to
the durable production ingress. Shopify fulfillment remains disabled until a
durable authenticated ingress and idempotent consumer are approved.

Production rejects non-live events. Checkout fulfillment requires a live paid
session and workers independently match the session ID and server-set plan.
No-payment-required sessions are not treated as paid production fulfillment.
Asynchronous paid checkout notifications are supported. Existing unique
constraints retain job deduplication. Duplicate webhook deliveries do not
repeat the best-effort dispatch/ledger calls. This is not exactly-once delivery;
an outbox and reconciliation are still needed. No payment is proof of payout
or bank settlement. Existing queued jobs require review before activation.

Qualification: run python -m unittest tests.test_payment_security and the full
existing pytest suite. Verify provider API compatibility and approved ingress
configuration before deployment. Do not merge or deploy on this review alone.
