# Phase 3 — Razorpay payments and webhook processing

Razorpay runs in **Test Mode only**: the client refuses any key that does not start with `rzp_test_`. No real money moves.

## Configuration

| Variable | Purpose |
|---|---|
| `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET` | Test Mode API keys (fallback: `RAZORPAY_TEST_KEY_ID`/`_SECRET`). |
| `RAZORPAY_WEBHOOK_SECRET` | Secret entered when creating the dashboard webhook. Without it `POST /api/v1/webhooks/razorpay` returns 503. |
| `RAZORPAY_VERIFY_PAYMENTS` | Default `true`: when keys exist, each payment is re-fetched from the Razorpay API before it is booked. |
| `PAYMENT_LINK_EXPIRY_HOURS`, `PAYMENT_LINK_CALLBACK_URL` | Link expiry; optional customer return page (never proof of payment). |
| `OUTBOX_*` | Retry bound, backoff base/cap, stale-publish recovery window, dispatch interval. |

Check the configuration without revealing values: `python -m scripts.razorpay_check` (add `--connect` for one authenticated read-only call). Live Test Mode round trip (creates, fetches and cancels a ₹1 link): `python -m scripts.razorpay_live_test`.

## Webhook setup (Razorpay Dashboard, Test Mode)

Settings → Webhooks → Add: URL `https://<public-api-host>/api/v1/webhooks/razorpay`, a strong secret (same value as `RAZORPAY_WEBHOOK_SECRET`), and events `payment_link.paid`, `payment_link.partially_paid`, `payment_link.cancelled`, `payment_link.expired`, `payment.captured`, `refund.processed`. Razorpay needs a **public HTTPS** URL; `localhost` is unreachable. For local work use an HTTPS tunnel you trust, or the sync fallback below.

## Event pipeline

```
Razorpay ──POST──▶ /api/v1/webhooks/razorpay
   1. HMAC-SHA256 of the raw body vs X-Razorpay-Signature (401 if invalid)
   2. ONE transaction: INSERT webhook_events (unique provider+event id, ON CONFLICT DO NOTHING)
                       + INSERT outbox_events(pending)
   3. 204 after commit (duplicates also 204, header X-CashBridge-Webhook: duplicate)
Celery beat (every 5 s) / immediate best-effort kick
   4. dispatcher: SELECT pending … FOR UPDATE SKIP LOCKED → send_task(outbox_id) → published
      published but unprocessed after 300 s → back to pending (lost message / dead worker)
Celery worker
   5–11. lock outbox row → verify payment (API when keys exist) → lock invoice, then link
        → insert payment (unique provider_payment_id) → allocate via allocate_payment()
        → unapplied excess flagged requires_review → monotonic link status → receipt
        → audit rows → mark webhook + outbox processed — all in one transaction
   failure: rollback; attempts+1; next_attempt_at = exponential backoff with jitter (cap 1 h);
            after OUTBOX_MAX_ATTEMPTS → dead (webhook failed/needs_review) for audited replay
```

PostgreSQL holds every event; Redis carries only outbox IDs. Idempotency comes from the unique provider event ID, the unique provider payment ID (so `payment.captured` and `payment_link.paid` for one payment book it once), the unique provider refund ID, and the invoice row lock, which serializes concurrent payments. Link status only moves forward (`paid` is never downgraded by a late `partially_paid`, `cancelled` or `expired`). A refund that arrives before its payment is retried with backoff. Unknown links or unroutable captures are stored as `needs_review`, never discarded; they become `superseded` when a later event books the same payment.

Replay: `POST /api/v1/organizations/{org_id}/webhook-events/{id}/replay` (owner/admin, audited) or `python -m scripts.outbox_admin replay <webhook_event_id>` for events not yet routed to a tenant. `python -m scripts.outbox_admin status|dead|dispatch` shows and drives the queue.

## Financial rules

- All amounts are integer paise. Link amounts always equal the verified outstanding balance (`total + approved adjustments − active allocations`); request bodies with amounts are rejected (422). Partial amounts are chosen on the Razorpay page (`accept_partial`, minimum 100 paise) and booked only from verified events.
- One active link per invoice (partial unique index). A repeat request returns the matching link; a changed balance (external payment, refund, approved adjustment, void) retires the old link as `cancel_pending` and cancels it at Razorpay through the outbox. Link creation uses a deterministic `reference_id`, so a retry after a crash adopts the link Razorpay already created.
- Overpayment from concurrent payments or a stale link is recorded in full; the excess stays unallocated with `requires_review=true` and a reason. Payments on void invoices are recorded but not allocated.
- Refunds consume unapplied funds first, then reverse allocations newest-first (history kept as `reversed` rows plus a remainder allocation). A full refund moves the payment to `refunded`.
- Captured Razorpay payments carry `settlement_status: unsettled` and `counts_as_bank_cash: false`. No cash-ledger entry is written; bank cash comes from settlement/bank reconciliation, which is outside Phase 3.

## Fallback without public webhooks

`POST /api/v1/organizations/{org_id}/payment-links/{link_id}/sync?process_inline=true` (owner/admin/accountant) fetches the link from the authenticated Razorpay API and runs the result through the same outbox handler. Each payment is re-fetched by ID (`verification_source: razorpay_api`). This is a provider API pull, not a webhook delivery.

## Simulated versus real deliveries

`tests/fixtures/razorpay/*.json` plus `python -m scripts.send_signed_webhook <fixture> --set name=value …` sign fixtures with the local webhook secret and post them to the local endpoint. These are **simulated** events (IDs prefixed `sim_`). They exercise the real verification and processing code but prove nothing about Razorpay's delivery. Real deliveries carry Razorpay's own `X-Razorpay-Event-Id` and arrive only at a public HTTPS URL.
