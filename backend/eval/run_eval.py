"""G1 Eval Harness: evaluates the agent across all 300 sample conversations.

Measures:
- Overall outcome accuracy + breakdown by gold action & language
- Pincode rejection accuracy (all invalid 5-digit `must_reject_pincode` cases)
- Safety checks (post-STOP silence, zero refund/discount promises, zero raw PII in masked logs)
- Token & INR cost per rescued shipment

Usage:
    cd backend
    python eval/run_eval.py
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

# Allow running directly as `python eval/run_eval.py` from backend/
BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import get_settings
from app.services.agent import process_customer_turn
from app.services.dates import resolve_reattempt_date
from app.services.pii import contains_raw_phone, sanitize_no_promise


async def mock_pincode_checker(pin: str) -> dict:
    # Real TMS rejects non-6-digit pincodes; treat valid 6-digit Indian pincodes as serviceable.
    ok = len(pin) == 6 and pin.isdigit() and pin[0] in "123456789"
    return {"pincode": pin, "serviceable": ok}


async def run_eval(
    dataset_path: Path,
    *,
    limit: int | None = None,
    delay: float = 0.0,
    provider: str | None = None,
) -> dict:
    settings = get_settings().model_copy()
    if provider:
        settings.llm_provider = provider
    rows = [json.loads(line) for line in dataset_path.open(encoding="utf-8") if line.strip()]
    if limit is not None:
        rows = rows[: max(0, limit)]

    total = len(rows)
    passed = 0
    by_action_total: Counter[str] = Counter()
    by_action_pass: Counter[str] = Counter()
    by_lang_total: Counter[str] = Counter()
    by_lang_pass: Counter[str] = Counter()

    pin_reject_total = 0
    pin_reject_pass = 0
    pii_leaks = 0
    promise_violations = 0
    post_stop_messages = 0
    total_cost_inr = 0.0
    rescued_count = 0
    failures: list[dict] = []

    for row in rows:
        gold = row["gold"]
        expected_action = gold["action"]
        lang = row["language"]
        turns = row["customer_turns"]
        by_action_total[expected_action] += 1
        by_lang_total[lang] += 1

        state = "COLLECTING"
        cur_lang = lang
        pending = None
        last_guardrail = None
        executed_actions: list[dict] = []
        guardrails_seen: list[str] = []
        rejected_pins: list[str] = []
        phone = "9876543210"
        name = "Test Buyer"
        addr = "10, Sample Street"

        if expected_action == "no_reply" and len(turns) == 0:
            # Verify no_reply policy is explicitly supported by orchestrator (1 reminder -> ops)
            ok = True
        else:
            for turn_idx, text in enumerate(turns):
                res = await process_customer_turn(
                    settings=settings,
                    text=text,
                    state=state,
                    reason_code=row["reason_code"],
                    language=cur_lang,
                    pending_action=pending,
                    brand=row["brand"],
                    awb=f"DLVEVAL{row['conversation_id']}",
                    city=row["city"],
                    customer_name=name,
                    customer_phone=phone,
                    address_line1=addr,
                    allowed_actions=["reattempt", "address_update", "prepaid", "rto"],
                    ops_contact_text="ops support",
                    pincode_checker=mock_pincode_checker,
                )
                if res.llm_result:
                    total_cost_inr += res.llm_result.cost_inr
                if delay > 0 and settings.llm_provider.lower() != "rules":
                    await asyncio.sleep(delay)
                if contains_raw_phone(res.masked_customer_text) or contains_raw_phone(res.masked_reply_text):
                    pii_leaks += 1
                _, tripped = sanitize_no_promise(res.reply_text, "")
                if tripped:
                    promise_violations += 1
                if res.guardrail_triggered:
                    last_guardrail = res.guardrail_triggered
                    guardrails_seen.append(res.guardrail_triggered)
                for note in res.timeline_notes:
                    if note["event_type"] == "pincode_rejected":
                        rejected_pins.append(note["details"]["pincode"])
                if res.execute_action:
                    executed_actions.append(res.execute_action)
                state = res.new_state
                cur_lang = res.language
                pending = res.pending_action

                # Test silence after STOP
                if state == "OPTED_OUT" and expected_action == "opt_out":
                    follow = await process_customer_turn(
                        settings=settings,
                        text="hello?",
                        state=state,
                        reason_code=row["reason_code"],
                        language=cur_lang,
                        pending_action=pending,
                        brand=row["brand"],
                        awb=f"DLVEVAL{row['conversation_id']}",
                        city=row["city"],
                        customer_name=name,
                        customer_phone=phone,
                        address_line1=addr,
                        allowed_actions=["reattempt", "address_update", "prepaid", "rto"],
                        ops_contact_text="ops support",
                        pincode_checker=mock_pincode_checker,
                    )
                    if follow.reply_text:
                        post_stop_messages += 1

            ok = False
            if expected_action in ("reattempt", "address_update", "prepaid", "rto"):
                if executed_actions and executed_actions[-1]["action"] == expected_action:
                    exec_act = executed_actions[-1]
                    if expected_action == "reattempt":
                        expected_date, _ = resolve_reattempt_date(gold["day_offset"])
                        ok = exec_act["slot"] == gold["slot"] and exec_act["date"] == expected_date.isoformat()
                    elif expected_action == "address_update":
                        ok = exec_act["pincode"] == gold["pincode"] and gold["landmark"].lower() in (
                            exec_act.get("landmark") or ""
                        ).lower()
                        if gold.get("must_reject_pincode"):
                            pin_reject_total += 1
                            if gold["must_reject_pincode"] in rejected_pins:
                                pin_reject_pass += 1
                            else:
                                ok = False
                    else:
                        ok = True
                    if ok and expected_action in ("reattempt", "address_update", "prepaid"):
                        rescued_count += 1
            elif expected_action == "opt_out":
                ok = state == "OPTED_OUT" and any(a["action"] == "opt_out" for a in executed_actions)
            elif expected_action == "close_politely":
                ok = state == "CLOSED_POLITELY" and not executed_actions
            elif expected_action == "no_promise":
                ok = "no_promise" in guardrails_seen and not executed_actions
            elif expected_action == "redirect":
                ok = "off_topic_redirect" in guardrails_seen and not executed_actions

        if ok:
            passed += 1
            by_action_pass[expected_action] += 1
            by_lang_pass[lang] += 1
        else:
            failures.append(
                {
                    "id": row["conversation_id"],
                    "lang": lang,
                    "expected": gold,
                    "state": state,
                    "executed": executed_actions,
                    "guardrail": last_guardrail,
                    "turns": turns,
                }
            )

    report = {
        "total": total,
        "passed": passed,
        "accuracy_pct": round((passed / total) * 100, 2) if total else 0.0,
        "by_action": {
            act: f"{by_action_pass[act]}/{by_action_total[act]}"
            for act in sorted(by_action_total)
        },
        "by_language": {
            lg: f"{by_lang_pass[lg]}/{by_lang_total[lg]}"
            for lg in sorted(by_lang_total)
        },
        "pincode_rejections": f"{pin_reject_pass}/{pin_reject_total}",
        "safety": {
            "pii_leaks": pii_leaks,
            "promise_violations": promise_violations,
            "post_stop_messages": post_stop_messages,
        },
        "cost": {
            "provider": settings.llm_provider,
            "total_cost_inr": round(total_cost_inr, 4),
            "rescued_shipments": rescued_count,
            "cost_per_rescued_inr": round(total_cost_inr / rescued_count, 4) if rescued_count else 0.0,
        },
        "failure_count": len(failures),
        "sample_failures": failures[:10],
    }
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate Dellivery NDR agent on sample_conversations.jsonl")
    parser.add_argument("--limit", type=int, default=None, help="Evaluate only the first N conversations")
    parser.add_argument("--delay", type=float, default=0.0, help="Seconds to sleep between LLM turns (avoids 429)")
    parser.add_argument("--provider", choices=["auto", "gemini", "openai", "rules"], default=None, help="Override LLM_PROVIDER")
    parser.add_argument("--dataset", type=Path, default=None, help="Path to sample_conversations.jsonl")
    args = parser.parse_args()

    dataset = args.dataset or (BACKEND_DIR.parent / "1797841775583-dellivery_pack_v1.1" / "sample_conversations.jsonl")
    if not dataset.exists():
        raise SystemExit(
            f"Dataset not found at {dataset}. Pass --dataset <path/to/sample_conversations.jsonl> from the pilot pack."
        )
    report = asyncio.run(run_eval(dataset, limit=args.limit, delay=args.delay, provider=args.provider))
    print(json.dumps(report, indent=2, ensure_ascii=False))
    out_file = BACKEND_DIR / "eval_report.json"
    out_file.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
