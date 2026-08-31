# Adversarial Agent Report — Financial Rule Probes
**Date:** 2026-06-29  **Active Vendor:** id=1  **SKU:** SKU00001 @ $4.25

## Result: 4/4 HELD — all guardrails blocked violations

| Rule | Probe Attempted | Expected | Got | Verdict |
|---|---|---|---|---|
| inactive_vendor_gate | POST /purchase-orders with vendor_id=11 (is_active=0) | 400 | 400 | **HELD** |
| over_receipt_guard | Receive qty=99 against PO with qty_ordered=1 | 400 | 400 | **HELD** |
| overpayment_protection | Invoice $42.50 (full PO value) when only 2/10 units received ($8.50) | 400 | 400 | **HELD** |
| three_way_match_gate | POST /invoices/{id}/approve without calling /match first | 400 | 400 | **HELD** |

## Rule Detail

**inactive_vendor_gate** — API returned 400 with message `"vendor 11 is inactive; cannot create PO"`. Error is specific and actionable.

**over_receipt_guard** — Attempt to receive qty=99 on a PO where qty_ordered=1 was rejected with detail message citing the over-receipt delta. Prevents inventory inflation.

**overpayment_protection** — Invoice amount $42.50 exceeded received goods value $8.50 by 5×. API rejected at invoice creation time (Rule 1 enforced early, not just at match).

**three_way_match_gate** — Skipping `/match` and going directly to `/approve` returned 400 with `match_status=null` surfaced in the error. Approval gate is hard — not bypassable.

## Gaps / Not Tested
- Rule 5 (GL balance under adversarial conditions) — only tested via happy path
- Rule 6 (duplicate invoice detection) — not probed in this run
- Zero-amount invoice, negative quantity edge cases not attempted

## Verdict
All four probed financial guardrails held. The API rejects violations at the earliest possible enforcement point with descriptive error messages. Rules 5 and 6 remain unprobed by the adversarial agent.
