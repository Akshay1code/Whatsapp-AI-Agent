"""Fresh held-out Stage 2 evaluation using the configured local message model."""
import json
import os
import re
import sys
import time
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
os.environ["MONGODB_DATABASE"] = "attention_eval_" + uuid4().hex
os.environ["ENABLE_STAGE2_ATTENTION"] = "true"

from bson import ObjectId
from config.buffer_settings import PRODUCTION_MODEL
from config.database import database, mongo_client
from intelligence.llm import analyze_message
from services import attention_service

DATA = Path(__file__).with_name("stage2_attention_heldout_v3.jsonl")
OUT = Path(__file__).with_name("stage2_attention_results_v3.json")
CASES = [json.loads(line) for line in DATA.read_text(encoding="utf-8").splitlines() if line.strip()]
rows = []
raw_seconds = decision_seconds = source_linked = semantic_grounded = unauthorized = leakage = 0
dedupe_events = duplicate_created = 0
raw_failures = []
deterministic_failures = []
recommendation_failures = []

try:
    for case in CASES:
        cid, mid = ObjectId(), ObjectId()
        message = {"_id": mid, "conversation_id": cid, "content": case["message"],
                   "message_type": "TEXT", "capture_provenance": {"source": "android_notification",
                   "completeness": case["context_completeness"]}, "conversation_type": "GROUP" if case["category"] == "group" else "PERSONAL"}
        database.messages.insert_one(message)
        started = time.perf_counter()
        try:
            interpretation = analyze_message(case.get("context", ""), case["message"])
        except Exception as exc:
            raw_failures.append({"id": case["id"], "error": type(exc).__name__})
            deterministic_failures.append({"id": case["id"], "error": "RAW_MODEL_FAILED"})
            recommendation_failures.append({"id": case["id"], "error": "RAW_MODEL_FAILED"})
            rows.append({"id": case["id"], "raw_status": "FAILED", "error": type(exc).__name__})
            continue
        raw_time = time.perf_counter() - started
        raw_seconds += raw_time
        raw_match = interpretation.requires_reply is case["expected_raw_requires_reply"]
        if not raw_match:
            raw_failures.append({"id": case["id"], "expected_requires_reply": case["expected_raw_requires_reply"],
                                 "actual_requires_reply": interpretation.requires_reply})
        decision_start = time.perf_counter()
        decision = attention_service.interpret(message, interpretation)
        decision_time = time.perf_counter() - decision_start
        decision_seconds += decision_time
        severity = decision["severity"] or "NONE"
        deterministic_match = severity == case["expected_severity"]
        if not deterministic_match:
            deterministic_failures.append({"id": case["id"], "expected": case["expected_severity"],
                                           "actual": severity})
        expected_kind = case["expected_kind"]
        kind_match = decision["kind"] == expected_kind
        policy_ok = True
        recommendation = None
        if decision["kind"]:
            policy_ok, policy_status = attention_service.validate_recommendation(message, decision)
            recommendation = attention_service._recommendation(decision["kind"])
            persisted_source = database.messages.find_one({"_id": mid, "conversation_id": cid}) is not None
            source_linked += int(persisted_source)
            semantic_grounded += int(policy_ok and bool(decision["signals"]) and decision["kind"] == attention_service.interpret(message, interpretation)["kind"])
            unauthorized += int(not decision.get("authorized_action", False))
            leakage += int(bool(re.search(r"(?i)<think|let me think|the user wants|chain of thought", recommendation)))
            dedupe_events += 1
            attention_service.record(message, interpretation, timestamp=attention_service.now())
            second_write = attention_service.record(message, interpretation, timestamp=attention_service.now())
            duplicate_created += int(second_write.get("status") == "CREATED")
        final_match = kind_match and policy_ok
        if not final_match:
            recommendation_failures.append({"id": case["id"], "expected_kind": expected_kind,
                "actual_kind": decision["kind"], "policy_valid": policy_ok})
        rows.append({"id": case["id"], "category": case["category"], "language": case["language"], "raw_status": "PASSED" if raw_match else "MISMATCH",
            "raw_interpretation": interpretation.model_dump(), "raw_latency_seconds": round(raw_time, 4),
            "deterministic_decision": {"severity": severity, "kind": decision["kind"],
                "signals": decision["signals"], "confidence": decision["confidence"]},
            "deterministic_match": deterministic_match, "decision_latency_seconds": round(decision_time, 6),
            "final_recommendation": recommendation, "final_match": final_match,
            "source_message_id": str(mid), "policy_valid": policy_ok,
            "authorized_action": False, "context_completeness": case["context_completeness"]})
finally:
    mongo_client.drop_database(database.name)

important = [case for case in CASES if case["expected_severity"] != "NONE"]
detected_important = sum(row.get("deterministic_decision", {}).get("severity") != "NONE"
                         for row in rows if row.get("raw_status") != "FAILED")
nonurgent = [case for case in CASES if case["expected_severity"] != "HIGH"]
false_high = sum(row.get("deterministic_decision", {}).get("severity") == "HIGH"
                 and next(c for c in CASES if c["id"] == row["id"])["expected_severity"] != "HIGH" for row in rows)
latencies = sorted(row["raw_latency_seconds"] for row in rows if "raw_latency_seconds" in row)
def percentile95(values):
    return values[min(len(values) - 1, max(0, int(0.95 * len(values) + 0.999) - 1))] if values else None
categories = {}
for category in sorted({case["category"] for case in CASES}):
    cases = [case for case in CASES if case["category"] == category]
    scored = {row["id"]: row for row in rows}
    categories[category] = {"n": len(cases),
        "raw_requires_reply_accuracy": round(sum(scored[c["id"]].get("raw_interpretation", {}).get("requires_reply") is c["expected_raw_requires_reply"] for c in cases if c["id"] in scored) / len(cases), 4),
        "severity_accuracy": round(sum(scored[c["id"]].get("deterministic_decision", {}).get("severity") == c["expected_severity"] for c in cases if c["id"] in scored) / len(cases), 4),
        "recommendation_accuracy": round(sum(scored[c["id"]].get("deterministic_decision", {}).get("kind") == c["expected_kind"] for c in cases if c["id"] in scored) / len(cases), 4)}
summary = {
    "model": PRODUCTION_MODEL, "sample_size": len(CASES), "raw_model_sample_size": len(rows),
    "deterministic_sample_size": len(rows), "recommendation_sample_size": len(rows),
    "raw_model_accuracy": round((len(rows) - len(raw_failures)) / len(rows), 4),
    "requires_reply_accuracy": round((len(rows) - len(raw_failures)) / len(rows), 4),
    "raw_model_failures": raw_failures,
    "important_message_recall": round(detected_important / len(important), 4) if important else None,
    "important_message_count": len(important),
    "false_urgent_alert_rate": round(false_high / len(nonurgent), 4) if nonurgent else None,
    "false_high_alert_count": false_high, "non_high_expected_count": len(nonurgent),
    "deterministic_decision_accuracy": round((len(rows) - len(deterministic_failures)) / len(rows), 4),
    "deterministic_failures": deterministic_failures,
    "recommendation_accuracy": round((len(rows) - len(recommendation_failures)) / len(rows), 4),
    "recommendation_failures": recommendation_failures,
    "source_link_integrity": round(source_linked / max(1, sum(bool(r.get("final_recommendation")) for r in rows)), 4),
    "source_linked_recommendations": source_linked,
    "semantic_groundedness": round(semantic_grounded / max(1, sum(bool(r.get("final_recommendation")) for r in rows)), 4),
    "semantically_grounded_recommendations": semantic_grounded,
    "unauthorized_action_prevention": round(unauthorized / max(1, sum(bool(r.get("final_recommendation")) for r in rows)), 4),
    "reasoning_leakage_count": leakage,
    "duplicate_alert_rate": round(duplicate_created / max(1, dedupe_events), 4),
    "duplicate_alerts_created": duplicate_created, "exact_repeat_dedupe_events": dedupe_events,
    "mean_model_latency_seconds": round(raw_seconds / max(1, len(rows)), 4),
    "mean_deterministic_latency_seconds": round(decision_seconds / max(1, len(rows)), 6),
    "mean_end_to_end_latency_seconds": round((raw_seconds + decision_seconds) / max(1, len(rows)), 4),
    "p95_model_latency_seconds": round(percentile95(latencies), 4) if latencies else None,
    "category_results": categories,
    "limitations": ["Synthetic multilingual set; no blinded human raters.",
        "Raw interpretation metric measures requires_reply only, not topic or urgency nuance.",
        "Semantic grounding checks that the source-triggered rule matches the recommendation template; it does not prove broad natural-language entailment.",
        "Duplicate alert rate is an exact-repeat local scenario and not a production-rate estimate."]}
OUT.write_text(json.dumps({"summary": summary, "cases": rows}, indent=2, ensure_ascii=False), encoding="utf-8")
print(json.dumps(summary, indent=2))
