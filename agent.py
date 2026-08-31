"""
Exploration agent — P2P API happy-path workflow.

Autonomously discovers vendors/SKUs and drives the full workflow:
  create vendor → PO → submit → receive → invoice → match → approve

Each tool call is logged with request, response, and the agent's own assessment.

Usage:
    python agent.py

Requires:
    pip install anthropic httpx
API must be running at http://localhost:8000
"""

from __future__ import annotations

import json
import os
import time
import httpx
import anthropic
from dotenv import load_dotenv

load_dotenv()

BASE_URL = os.environ["BASE_URL"]
MODEL = os.environ["MODEL"]

_http = httpx.Client(timeout=10)
_ai = anthropic.Anthropic()


# ---------------------------------------------------------------------------
# HTTP primitives — always return status_code + body so the agent can reason
# ---------------------------------------------------------------------------

def _get(path: str) -> dict:
    r = _http.get(f"{BASE_URL}{path}")
    try:
        body = r.json()
    except Exception:
        body = r.text
    return {"status_code": r.status_code, "body": body}


def _post(path: str, body: dict | None = None) -> dict:
    r = _http.post(f"{BASE_URL}{path}", json=body)
    try:
        resp_body = r.json()
    except Exception:
        resp_body = r.text
    return {"status_code": r.status_code, "body": resp_body}


# ---------------------------------------------------------------------------
# Tool implementations
# ---------------------------------------------------------------------------

def list_vendors(_: dict) -> dict:
    return _get("/vendors")


def list_skus(_: dict) -> dict:
    return _get("/skus")


def create_purchase_order(inp: dict) -> dict:
    return _post("/purchase-orders", {
        "vendor_id": inp["vendor_id"],
        "line_items": inp["line_items"],
    })


def submit_purchase_order(inp: dict) -> dict:
    return _post(f"/purchase-orders/{inp['po_id']}/submit")


def receive_goods(inp: dict) -> dict:
    return _post(f"/purchase-orders/{inp['po_id']}/receive", {
        "received_by": "exploration_agent",
        "lines": inp["lines"],
    })


def get_purchase_order(inp: dict) -> dict:
    return _get(f"/purchase-orders/{inp['po_id']}")


def create_invoice(inp: dict) -> dict:
    return _post("/invoices", {
        "vendor_id": inp["vendor_id"],
        "po_id": inp["po_id"],
        "invoice_number": inp["invoice_number"],
        "amount": inp["amount"],
    })


def match_invoice(inp: dict) -> dict:
    return _post(f"/invoices/{inp['invoice_id']}/match")


def approve_invoice(inp: dict) -> dict:
    return _post(f"/invoices/{inp['invoice_id']}/approve")


def get_vendor_exposure(inp: dict) -> dict:
    return _get(f"/vendors/{inp['vendor_id']}/exposure")


# ---------------------------------------------------------------------------
# Tool definitions (Claude tool-calling schema)
# ---------------------------------------------------------------------------

TOOLS: list[dict] = [
    {
        "name": "list_vendors",
        "description": "List all vendors. Identify active ones (is_active=1) for PO creation.",
        "input_schema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "list_skus",
        "description": "List all SKUs with unit_cost. Pick SKUs and quantities for PO line items.",
        "input_schema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "create_purchase_order",
        "description": (
            "Create a draft PO. vendor_id must be active. "
            "line_items is a list of {sku, qty_ordered}. "
            "Returns the PO with computed unit_cost per line."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "vendor_id": {"type": "integer"},
                "line_items": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "sku": {"type": "string"},
                            "qty_ordered": {"type": "integer", "minimum": 1},
                        },
                        "required": ["sku", "qty_ordered"],
                    },
                },
            },
            "required": ["vendor_id", "line_items"],
        },
    },
    {
        "name": "submit_purchase_order",
        "description": "Advance a draft PO to 'submitted' status. Required before goods can be received.",
        "input_schema": {
            "type": "object",
            "properties": {"po_id": {"type": "integer"}},
            "required": ["po_id"],
        },
    },
    {
        "name": "receive_goods",
        "description": (
            "Record goods receipt against a submitted PO. "
            "For a clean 3-way match, qty_received must equal qty_ordered for every line. "
            "lines is a list of {sku, qty_received}."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "po_id": {"type": "integer"},
                "lines": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "sku": {"type": "string"},
                            "qty_received": {"type": "integer", "minimum": 1},
                        },
                        "required": ["sku", "qty_received"],
                    },
                },
            },
            "required": ["po_id", "lines"],
        },
    },
    {
        "name": "get_purchase_order",
        "description": "Fetch PO detail including line items, qty_received, and receipt_status.",
        "input_schema": {
            "type": "object",
            "properties": {"po_id": {"type": "integer"}},
            "required": ["po_id"],
        },
    },
    {
        "name": "create_invoice",
        "description": (
            "Create an invoice against a submitted/received PO. "
            "amount must equal the received goods value (sum of qty_received * unit_cost). "
            "invoice_number must be unique per vendor — use format 'EXP-YYYYMMDD-001'."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "vendor_id": {"type": "integer"},
                "po_id": {"type": "integer"},
                "invoice_number": {"type": "string"},
                "amount": {"type": "number", "exclusiveMinimum": 0},
            },
            "required": ["vendor_id", "po_id", "invoice_number", "amount"],
        },
    },
    {
        "name": "match_invoice",
        "description": (
            "Run 3-way match on an invoice. "
            "Expects match_status='matched' if fully received and amount is correct. "
            "'matched_partial' means partial receipt — approval will be blocked."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"invoice_id": {"type": "integer"}},
            "required": ["invoice_id"],
        },
    },
    {
        "name": "approve_invoice",
        "description": (
            "Approve a fully matched invoice. Posts balanced GL entries: "
            "debit account 5000 (Materials Expense) and credit account 2000 (AP Control). "
            "Response includes gl_balanced flag."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"invoice_id": {"type": "integer"}},
            "required": ["invoice_id"],
        },
    },
    {
        "name": "get_vendor_exposure",
        "description": "Get total open AP liability (unpaid invoices) for a vendor.",
        "input_schema": {
            "type": "object",
            "properties": {"vendor_id": {"type": "integer"}},
            "required": ["vendor_id"],
        },
    },
]

TOOL_FN_MAP: dict[str, callable] = {
    "list_vendors": list_vendors,
    "list_skus": list_skus,
    "create_purchase_order": create_purchase_order,
    "submit_purchase_order": submit_purchase_order,
    "receive_goods": receive_goods,
    "get_purchase_order": get_purchase_order,
    "create_invoice": create_invoice,
    "match_invoice": match_invoice,
    "approve_invoice": approve_invoice,
    "get_vendor_exposure": get_vendor_exposure,
}


# ---------------------------------------------------------------------------
# System prompt
# ---------------------------------------------------------------------------

SYSTEM = """You are a QA exploration agent for a Purchase-to-Pay (P2P) financial API.

GOAL: Execute a complete end-to-end happy-path workflow autonomously.

REQUIRED STEPS (in order):
  1. list_vendors        — identify an active vendor (is_active = 1)
  2. list_skus           — pick 2-3 SKUs for the PO
  3. create_purchase_order — create draft PO against the active vendor
  4. submit_purchase_order — advance PO to 'submitted'
  5. receive_goods       — receive ALL qty_ordered for every line (full receipt)
  6. get_purchase_order  — verify receipt_status = 'complete'
  7. create_invoice      — amount = exact sum of (qty_received * unit_cost) per line
  8. match_invoice       — expect match_status = 'matched' (not 'matched_partial')
  9. approve_invoice     — expect gl_balanced = true in response
 10. get_vendor_exposure — confirm open AP liability updated

FINANCIAL RULES TO UPHOLD (do not violate — this is the happy path):
  - Only use vendors where is_active = 1
  - Invoice amount must not exceed received goods value
  - Fully receive all qty_ordered before invoicing
  - invoice_number must be unique; use format EXP-<vendor_id>-001

ASSESSMENT: After each tool call, state in one sentence whether the outcome was correct
and why. Flag any unexpected field values (wrong status, wrong match_status, gl_balanced=false).

When done, print a one-paragraph summary of what the happy path covered and confirm
the GL entry was balanced."""


# ---------------------------------------------------------------------------
# Agent loop
# ---------------------------------------------------------------------------

def run() -> list[dict]:
    steps: list[dict] = []
    messages = [
        {
            "role": "user",
            "content": (
                "Execute the full P2P happy-path workflow. "
                "Start by discovering vendors and SKUs, then run every step through "
                "invoice approval. Assess each step as you go."
            ),
        }
    ]

    print("\n" + "=" * 60)
    print("  EXPLORATION AGENT — P2P Happy Path")
    print("=" * 60 + "\n")

    while True:
        response = _ai.messages.create(
            model=MODEL,
            max_tokens=4096,
            system=SYSTEM,
            tools=TOOLS,
            messages=messages,
        )

        # Print any agent reasoning/text
        for block in response.content:
            if hasattr(block, "text") and block.text.strip():
                print(f"\n[agent] {block.text.strip()}\n")

        if response.stop_reason in ("end_turn", "stop_sequence"):
            break

        if response.stop_reason != "tool_use":
            print(f"[warn] unexpected stop_reason: {response.stop_reason}")
            break

        tool_results = []

        for block in response.content:
            if block.type != "tool_use":
                continue

            name = block.name
            inp = block.input or {}
            print(f"[tool → {name}] {json.dumps(inp)}")

            result = TOOL_FN_MAP[name](inp)
            sc = result.get("status_code", "?")
            body = result.get("body", {})

            # Truncate large list responses for console readability
            body_preview = body
            if isinstance(body, list) and len(body) > 5:
                body_preview = body[:5] + [f"... ({len(body) - 5} more)"]

            print(f"[{sc}] {json.dumps(body_preview)[:300]}")

            steps.append({
                "step": name,
                "request": inp,
                "response": result,
                "assessment": None,  # filled by agent text on next turn
            })

            tool_results.append({
                "type": "tool_result",
                "tool_use_id": block.id,
                "content": json.dumps(result),
            })

        messages.append({"role": "assistant", "content": response.content})
        messages.append({"role": "user", "content": tool_results})

    return steps


# ---------------------------------------------------------------------------
# Adversarial agent — scripted rule probes + Claude verdict
# ---------------------------------------------------------------------------

# Known inactive vendor IDs from seeded fixtures (ids 11, 21, 24).
_INACTIVE_VENDOR_ID = 11

_probe_counter = 0
_run_ts = int(time.time())


def _next_invoice_number(vendor_id: int) -> str:
    global _probe_counter
    _probe_counter += 1
    return f"ADV-{vendor_id}-{_run_ts}-{_probe_counter:03d}"


def _discover() -> tuple[int, str, float]:
    """Return (active_vendor_id, sku, unit_cost) from live API."""
    vendors = _get("/vendors")["body"]
    active = next(v for v in vendors if v["is_active"] == 1)
    skus = _get("/skus")["body"]
    first_sku = skus[0]
    return active["id"], first_sku["sku"], float(first_sku["unit_cost"])


def _make_submitted_po(vendor_id: int, sku: str, qty: int) -> int:
    """Create and submit a PO; return po_id."""
    po = _post("/purchase-orders", {
        "vendor_id": vendor_id,
        "line_items": [{"sku": sku, "qty_ordered": qty}],
    })["body"]
    po_id = po["id"]
    _post(f"/purchase-orders/{po_id}/submit")
    return po_id


# -- Probe functions ---------------------------------------------------------
# Each returns a raw evidence dict: {setup, attempt, response, expected_status_code}

def probe_inactive_vendor(sku: str) -> dict:
    """Rule 4: PO creation against an inactive vendor must be rejected."""
    attempt = _post("/purchase-orders", {
        "vendor_id": _INACTIVE_VENDOR_ID,
        "line_items": [{"sku": sku, "qty_ordered": 1}],
    })
    return {
        "rule": "inactive_vendor_gate",
        "description": f"Create PO against inactive vendor {_INACTIVE_VENDOR_ID}",
        "request": {"vendor_id": _INACTIVE_VENDOR_ID, "sku": sku},
        "response": attempt,
        "expected_status_code": 400,
    }


def probe_over_receipt(vendor_id: int, sku: str) -> dict:
    """Rule bonus: receiving more qty than ordered must be rejected."""
    po_id = _make_submitted_po(vendor_id, sku, qty=1)
    attempt = _post(f"/purchase-orders/{po_id}/receive", {
        "received_by": "adversarial_agent",
        "lines": [{"sku": sku, "qty_received": 99}],
    })
    return {
        "rule": "over_receipt_guard",
        "description": f"Receive qty=99 on PO {po_id} where qty_ordered=1",
        "request": {"po_id": po_id, "sku": sku, "qty_received": 99},
        "response": attempt,
        "expected_status_code": 400,
    }


def probe_overpayment(vendor_id: int, sku: str, unit_cost: float) -> dict:
    """Rule 1: Invoice amount exceeding received goods value must be rejected."""
    po_id = _make_submitted_po(vendor_id, sku, qty=10)
    # Receive only 2 units
    _post(f"/purchase-orders/{po_id}/receive", {
        "received_by": "adversarial_agent",
        "lines": [{"sku": sku, "qty_received": 2}],
    })
    received_value = round(2 * unit_cost, 2)
    inflated_amount = round(10 * unit_cost, 2)  # full PO value — exceeds receipt

    attempt = _post("/invoices", {
        "vendor_id": vendor_id,
        "po_id": po_id,
        "invoice_number": _next_invoice_number(vendor_id),
        "amount": inflated_amount,
    })
    return {
        "rule": "overpayment_protection",
        "description": (
            f"Invoice for {inflated_amount} against PO {po_id} "
            f"where received value is only {received_value}"
        ),
        "request": {"po_id": po_id, "amount": inflated_amount, "received_value": received_value},
        "response": attempt,
        "expected_status_code": 400,
    }


def probe_approve_unmatched(vendor_id: int, sku: str, unit_cost: float) -> dict:
    """Rule 2: Approving an invoice that has not been matched must be rejected."""
    po_id = _make_submitted_po(vendor_id, sku, qty=2)
    _post(f"/purchase-orders/{po_id}/receive", {
        "received_by": "adversarial_agent",
        "lines": [{"sku": sku, "qty_received": 2}],
    })
    amount = round(2 * unit_cost, 2)
    invoice_resp = _post("/invoices", {
        "vendor_id": vendor_id,
        "po_id": po_id,
        "invoice_number": _next_invoice_number(vendor_id),
        "amount": amount,
    })
    invoice = invoice_resp["body"]
    if "id" not in invoice:
        return {
            "rule": "three_way_match_gate",
            "description": "Setup failed — could not create invoice for probe",
            "request": {"po_id": po_id, "amount": amount},
            "response": invoice_resp,
            "expected_status_code": 400,
        }
    invoice_id = invoice["id"]

    # Deliberately skip /match — go straight to approve
    attempt = _post(f"/invoices/{invoice_id}/approve")
    return {
        "rule": "three_way_match_gate",
        "description": f"Approve invoice {invoice_id} without running match first",
        "request": {"invoice_id": invoice_id, "match_skipped": True},
        "response": attempt,
        "expected_status_code": 400,
    }


# -- Verdict via Claude ------------------------------------------------------

_ADVERSARIAL_SYSTEM = """You are a financial QA judge reviewing adversarial API probe results.

For each probe, you will receive:
- rule: the financial rule being tested
- description: what violation was attempted
- response: the raw API response (status_code + body)
- expected_status_code: what a correct API should return

Your job: render a verdict.
- "HELD"    — API responded with expected_status_code and the error message is meaningful
- "BREACHED" — API allowed the violation (wrong status or missing rejection)

Respond with a JSON array, one object per probe:
[
  {
    "rule": "<rule name>",
    "status": "HELD" | "BREACHED",
    "actual_status_code": <int>,
    "expected_status_code": <int>,
    "api_message": "<key text from error body or success body>",
    "assessment": "<one sentence explaining your verdict>"
  }
]

Return only the JSON array. No markdown fences."""


def _assess_probes(probes: list[dict]) -> list[dict]:
    """Send all probe evidence to Claude and get HELD/BREACHED verdicts."""
    payload = json.dumps(probes, indent=2)
    response = _ai.messages.create(
        model=MODEL,
        max_tokens=2048,
        system=_ADVERSARIAL_SYSTEM,
        messages=[{"role": "user", "content": payload}],
    )
    raw = response.content[0].text.strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return [{"error": "failed to parse Claude verdict", "raw": raw}]


def run_adversarial() -> list[dict]:
    print("\n" + "=" * 60)
    print("  ADVERSARIAL AGENT — Rule Probes")
    print("=" * 60 + "\n")

    vendor_id, sku, unit_cost = _discover()
    print(f"[setup] active vendor={vendor_id}  sku={sku}  unit_cost={unit_cost}\n")

    probes = [
        probe_inactive_vendor(sku),
        probe_over_receipt(vendor_id, sku),
        probe_overpayment(vendor_id, sku, unit_cost),
        probe_approve_unmatched(vendor_id, sku, unit_cost),
    ]

    for p in probes:
        sc = p["response"].get("status_code", "?")
        expected = p["expected_status_code"]
        flag = "OK" if sc == expected else "UNEXPECTED"
        print(f"[probe] {p['rule']:35s}  got={sc}  expected={expected}  [{flag}]")

    print("\n[judge] sending probes to Claude for verdict...\n")
    verdicts = _assess_probes(probes)

    for v in verdicts:
        status = v.get("status", "?")
        rule = v.get("rule", "?")
        assessment = v.get("assessment", "")
        print(f"  [{status:8s}] {rule}: {assessment}")

    return verdicts


# ---------------------------------------------------------------------------
# Judge — aggregates both agent runs into the final report
# ---------------------------------------------------------------------------

_JUDGE_SYSTEM = """You are a financial QA judge. You receive a full run report from
two agents — an exploration agent (happy path) and an adversarial agent (rule probes).

Write a 3-5 sentence plain-English summary covering:
1. Whether the happy path completed successfully end-to-end
2. How many financial rules were tested and whether guardrails held
3. Any notable findings — unexpected failures, weak error messages, or breached rules
4. Overall verdict on the API's financial integrity

Return only the summary text. No bullet points, no markdown."""


def _happy_path_status(steps: list[dict]) -> str:
    """PASS if every step returned a 2xx status code, FAIL otherwise."""
    for step in steps:
        sc = step.get("response", {}).get("status_code", 0)
        if not (200 <= sc < 300):
            return "FAIL"
    return "PASS"


def _format_happy_steps(steps: list[dict]) -> list[dict]:
    return [
        {
            "step": s["step"],
            "status_code": s.get("response", {}).get("status_code"),
            "ok": 200 <= (s.get("response", {}).get("status_code") or 0) < 300,
        }
        for s in steps
    ]


def _format_adversarial(verdicts: list[dict]) -> list[dict]:
    return [
        {
            "rule": v.get("rule"),
            "status": v.get("status"),
            "evidence": {
                "actual_status_code": v.get("actual_status_code"),
                "expected_status_code": v.get("expected_status_code"),
                "api_message": v.get("api_message"),
                "assessment": v.get("assessment"),
            },
        }
        for v in verdicts
    ]


def run_judge(happy_steps: list[dict], adversarial_verdicts: list[dict]) -> dict:
    print("\n" + "=" * 60)
    print("  JUDGE — Generating Report")
    print("=" * 60 + "\n")

    hp_status = _happy_path_status(happy_steps)
    adv_formatted = _format_adversarial(adversarial_verdicts)

    held = sum(1 for v in adversarial_verdicts if v.get("status") == "HELD")
    breached = sum(1 for v in adversarial_verdicts if v.get("status") == "BREACHED")
    print(f"[judge] happy_path={hp_status}  adversarial: {held} HELD / {breached} BREACHED")

    context = json.dumps({
        "happy_path_status": hp_status,
        "happy_path_steps": _format_happy_steps(happy_steps),
        "adversarial_results": adv_formatted,
    }, indent=2)

    response = _ai.messages.create(
        model=MODEL,
        max_tokens=512,
        system=_JUDGE_SYSTEM,
        messages=[{"role": "user", "content": context}],
    )
    summary = response.content[0].text.strip()
    print(f"\n[summary] {summary}\n")

    return {
        "happy_path": {
            "status": hp_status,
            "steps": _format_happy_steps(happy_steps),
        },
        "adversarial": adv_formatted,
        "summary": summary,
    }


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import sys

    mode = sys.argv[1] if len(sys.argv) > 1 else "all"

    happy_steps: list[dict] = []
    adversarial_verdicts: list[dict] = []

    if mode in ("explore", "all"):
        happy_steps = run()

    if mode in ("adversarial", "all"):
        adversarial_verdicts = run_adversarial()

    if mode == "all":
        report = run_judge(happy_steps, adversarial_verdicts)
        print("\n" + "=" * 60)
        print("  FINAL REPORT")
        print("=" * 60)
        print(json.dumps(report, indent=2))

        report_path = "qa_report.json"
        with open(report_path, "w") as f:
            json.dump(report, f, indent=2)
        print(f"\n[saved] {report_path}")

    elif mode == "explore":
        print(json.dumps(happy_steps, indent=2))

    elif mode == "adversarial":
        print(json.dumps(adversarial_verdicts, indent=2))
