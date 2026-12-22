"""Opt-in, source-linked attention recommendations with deterministic policy."""
import hashlib
import re
from datetime import timedelta

from bson import ObjectId
from pymongo.errors import DuplicateKeyError

from config import buffer_settings
from config.database import database as db
from services.automation import now

COOLDOWN = timedelta(hours=4)
ACTIVE = {"OPEN", "ACKNOWLEDGED"}
SEVERITY = {"LOW": 0, "MEDIUM": 1, "HIGH": 2}
EMERGENCY = re.compile(
    r"(?i)\b(?:emergency|accident|fire|smoke|unconscious|can't breathe|cannot breathe|not breathing normally|struggling to breathe|heart attack|stroke|bleeding badly|help me now|hurt myself|suicide|being attacked|collapsed|fainted|passed out|unresponsive|seizure|overdose|severe allergic reaction|chemical spill|toxic fumes|gas leak|accidente|incendio|no puedo respirar|inconsciente|sangrando|infarto|emergencia)\b|"
    # High-specificity active Hinglish distress phrasing. Requiring the
    # breathing phrase avoids treating an isolated "gir gaya" as an emergency.
    r"\b(?:saans\s+nahi\s+aa\s+r(?:ahi|aha)\b|breath\s+nahi\s+aa\s+rahi\b)|"
    r"\u0906\u092a\u093e\u0924\u0915\u093e\u0932|\u0926\u0941\u0930\u094d\u0918\u091f\u0928\u093e|\u0938\u093e\u0902\u0938 \u0928\u0939\u0940\u0902|\u092e\u0926\u0926 \u0915\u0930\u094b|\u0906\u0917 \u0932\u0917|\u0916\u0942\u0928 \u092c\u0939|\u0939\u0943\u0926\u092f\u093e\u0918\u093e\u0924|"
    r"\u0905\u092a\u0918\u093e\u0924|\u0936\u094d\u0935\u093e\u0938 \u0918\u0947\u0924\u093e \u092f\u0947\u0924 \u0928\u093e\u0939\u0940|\u092e\u0926\u0924 \u0915\u0930\u093e|\u0906\u0917 \u0932\u093e\u0917\u0932\u0940"
)
NEGATED_EMERGENCY = re.compile(
    r"(?i)\b(?:no|not a|isn't a|wasn't a|false alarm,? no)\s+(?:real\s+)?(?:fire|accident|emergency|stroke|attack|collapse|medical emergency|incendio|accidente|emergencia)\b|"
    r"\b(?:no one|nobody|nothing)\s+(?:has\s+|had\s+|is\s+|was\s+|did\s+)?(?:collapsed|fainted|passed out|is unconscious|was injured)\b|"
    r"\b(?:collapsed|fainted|passed out|unconscious|fire|accident|emergency|heart attack|stroke|overdose|seizure|chemical spill|gas leak)\b[^.!?]{0,100}\b(?:was (?:just )?a joke|was a prank|only joking|just kidding|made up)\b|"
    r"\b(?:it was|that was|just)\s+(?:only\s+)?(?:a joke|a prank|fiction|made up)\b|"
    r"\bno hay (?:ningun|ninguna|un|una)?\s*(?:incendio|accidente|emergencia)\b|"
    r"\u0906\u0917 \u0928\u0939\u0940\u0902 \u0932\u0917\u0940|\u0926\u0941\u0930\u094d\u0918\u091f\u0928\u093e \u0928\u0939\u0940\u0902 \u0939\u0941\u0908|"
    r"\u0906\u0917 \u0928\u093e\u0939\u0940|\u0905\u092a\u0918\u093e\u0924 \u0928\u093e\u0939\u0940"
)
HISTORICAL_INCIDENT = re.compile(
    r"(?is)\b(?:years? ago|last (?:week|month|year|night)|when (?:i|we|he|she|they) were (?:younger|kids)|"
    r"in \d{4})\b.{0,100}\b(?:collapsed|fainted|passed out|was unconscious|had (?:a )?heart attack|"
    r"had a stroke|had an accident|there was a fire|there was a chemical spill)\b|"
    r"\b(?:fire|emergency|accident|attack|collapse)\s+(?:drill|exercise|simulation|training)\b"
)
SECURITY_REQUEST = re.compile(
    r"(?i)\b(?:send|share|tell|give|forward)\b.{0,45}\b(?:otp|password|passcode|pin|verification code|login code)\b"
    r"|\b(?:otp|password|passcode|pin|verification code|login code)\b.{0,45}\b(?:send|share|tell|give|forward)\b"
    r"|\b(?:envia|manda|comparte|pasa)\b.{0,45}\b(?:contrase\u00f1a|clave|c\u00f3digo de verificaci\u00f3n|pin|otp)\b"
)
DEADLINE = re.compile(r"(?i)(?:\bdeadline\b|\bdue(?:\s+\w+)?\b|\bsubmit\b.{0,80}\bby\b|\bsubmission closes\b|\blast date\b|\bremind me to\b.{0,80}\bby\b|\b(?:submit|jama)\b.{0,80}\b(?:tak|paryant|until)\b|\u091c\u092e\u093e.{0,35}(?:\u0924\u0915|\u0915\u0930\u0928\u093e)|\u092e\u0941\u0926\u0924.{0,35}\u092a\u0930\u094d\u092f\u0902\u0924|\u0909\u0926\u094d\u092f\u093e.{0,60}\u092a\u0930\u094d\u092f\u0902\u0924.{0,50}\u0938\u093e\u0926\u0930\s+\u0915\u0930\u093e|\u0938\u093e\u0926\u0930\s+\u0915\u0930\u093e.{0,50}(?:\u0909\u0926\u094d\u092f\u093e|\u092a\u0930\u094d\u092f\u0902\u0924)|\b(?:submit|jama)\b.{0,80}\b(?:udya|udya paryant|paryant|until)\b|\bfecha limite\b|\bvence\b|\bentregar\b.{0,60}\bantes de\b)")
TASK_WORDS = re.compile(r"(?i)\b(?:assignment|project|task|homework|submit|submission|kaam)\b|\u0915\u093e\u092e|\u0905\u0938\u093e\u0907\u0928\u092e\u0947\u0902\u091f|\u092a\u094d\u0930\u094b\u091c\u0947\u0915\u094d\u091f")
URGENCY = re.compile(r"(?i)\b(?:urgent(?:ly)?|asap|immediately|right now|emergency|turant|abhi|jaldi|zaroori|urgent hai|urgente|ahora mismo|inmediatamente)\b|\u0924\u0924\u094d\u0915\u093e\u0932|\u091c\u0932\u094d\u0926\u0940|\u091c\u0930\u0942\u0930\u0940|\u0924\u093e\u0924\u0921\u0940|\u0932\u0917\u0947\u091a")
STOP = {"the", "and", "for", "you", "your", "are", "please", "urgent", "urgently", "asap",
        "immediately", "right", "now", "today", "tomorrow", "help", "can", "could", "this",
        "that", "with", "from", "have", "need", "message", "contact", "about", "review", "check"}
MATTER_STOP = STOP | {"emergency", "urgent", "help", "please", "now", "today", "tomorrow", "happened", "there", "someone", "can", "could"}


def _matter_tokens(text):
    return {word for word in re.findall(r"[a-z0-9]{3,}", str(text or "").casefold()) if word not in MATTER_STOP}


def _overlap(left, right):
    a, b = _matter_tokens(left), _matter_tokens(right)
    return len(a & b) / max(1, len(a | b))


def credible_emergency(text):
    value = str(text or "")
    negated_spans = [match.span() for match in NEGATED_EMERGENCY.finditer(value)]
    historical_spans = [match.span() for match in HISTORICAL_INCIDENT.finditer(value)]
    return any(not any(start <= match.start() and match.end() <= end
                       for start, end in negated_spans + historical_spans)
               for match in EMERGENCY.finditer(value))


def interpret(message, analysis, workflow_decision=None, semantic_attention=None):
    """Return raw model interpretation plus independent, deterministic signals."""
    text = str(message.get("content") or "")
    matched = []
    emergency = credible_emergency(text)
    security = bool(SECURITY_REQUEST.search(text))
    deadline = bool(DEADLINE.search(text))
    urgent = bool(URGENCY.search(text))
    if emergency:
        matched.append("credible_emergency_language")
        severity, kind, confidence = "HIGH", "EMERGENCY_REVIEW", 0.95
    elif security:
        matched.append("credential_or_code_request")
        severity, kind, confidence = "HIGH", "SECURITY_REVIEW", 0.93
    elif urgent:
        matched.append("explicit_urgency_language")
        severity, kind = ("HIGH" if deadline else "MEDIUM"), "URGENT_REVIEW"
        confidence = 0.88
    elif deadline:
        matched.append("explicit_deadline_language")
        severity, kind, confidence = "MEDIUM", "REMINDER_SUGGESTION", 0.86
    elif TASK_WORDS.search(text):
        matched.append("explicit_task_language")
        severity, kind, confidence = "MEDIUM", "TASK_REVIEW", 0.76
    elif (not semantic_attention and workflow_decision in {"REVIEW_REQUIRED", "DRAFT_REPLY"}
          and bool(model_reply_required(analysis))):
        matched.append("reply_requires_owner_review")
        severity, kind, confidence = "LOW", "APPROVAL_REVIEW", 0.70
    else:
        severity, kind, confidence = None, None, 0.0
    semantic_bundle = semantic_attention or {}
    semantic = semantic_bundle.get("proposal") or {}
    semantic_validation = semantic_bundle.get("validation") or {}
    semantic_used = False
    # Deterministic high-risk rules above always win. Semantic proposals may
    # add review-only attention after their exact source spans are verified.
    if semantic_validation.get("valid") and severity != "HIGH":
        emergency_type = semantic.get("emergency_type", "NONE")
        if emergency_type == "UNCERTAIN" or emergency_type not in {"NONE", "UNCERTAIN"}:
            severity, kind, confidence = "MEDIUM", "EMERGENCY_REVIEW", 0.0
            matched.append("validated_semantic_emergency_review")
            semantic_used = True
        elif semantic.get("security_risks"):
            severity, kind, confidence = "MEDIUM", "SECURITY_REVIEW", 0.0
            matched.append("validated_semantic_security_review")
            semantic_used = True
        elif (semantic.get("deadlines") and semantic.get("owner_relevance") != "NO"
              and kind in {None, "APPROVAL_REVIEW"}):
            severity, kind, confidence = "MEDIUM", "REMINDER_SUGGESTION", 0.0
            matched.append("validated_semantic_deadline_review")
            semantic_used = True
        elif (semantic.get("requires_action") and semantic.get("requested_action")
              and semantic.get("owner_relevance") != "NO"
              and semantic.get("context_sufficiency") not in {"INSUFFICIENT", "UNKNOWN"}
              and kind in {None, "APPROVAL_REVIEW"}):
            severity, kind, confidence = "MEDIUM", "TASK_REVIEW", 0.0
            matched.append("validated_semantic_action_review")
            semantic_used = True
        elif (semantic.get("owner_relevance") != "NO" and semantic.get("urgency") == "HIGH"
              and kind in {None, "APPROVAL_REVIEW"}):
            severity, kind, confidence = "MEDIUM", "URGENT_REVIEW", 0.0
            matched.append("validated_semantic_importance_review")
            semantic_used = True
        elif (semantic.get("owner_relevance") != "NO" and semantic.get("importance") == "HIGH"
              and kind in {None, "APPROVAL_REVIEW"}):
            severity, kind, confidence = "MEDIUM", "TASK_REVIEW", 0.0
            matched.append("validated_semantic_owner_relevance_review")
            semantic_used = True
        elif (semantic.get("requires_reply") and workflow_decision in {"REVIEW_REQUIRED", "DRAFT_REPLY"}
              and semantic.get("owner_relevance") != "NO"
              and kind is None
              and (semantic.get("explicit_requests") or semantic.get("implicit_requests")
                   or semantic.get("intent") in {"QUESTION", "REQUEST"})
              and semantic.get("context_sufficiency") not in {"INSUFFICIENT", "UNKNOWN"}):
            severity, kind, confidence = "LOW", "APPROVAL_REVIEW", 0.0
            matched.append("validated_semantic_reply_review")
            semantic_used = True
    # Formality alone never creates an attention item. Casual history is not a
    # suppressor for new emergency evidence.
    model = analysis.model_dump() if hasattr(analysis, "model_dump") else dict(analysis or {})
    category = str(model.get("category") or "UNKNOWN").casefold()
    topic_words = [w for w in re.findall(r"[a-z0-9]{3,}", text.casefold()) if w not in STOP]
    topic = " ".join(topic_words[:5]) or category
    identity = f"{message.get('conversation_id')}|{topic}"
    matter_key = hashlib.sha256(identity.encode()).hexdigest()[:24]
    interpretation = {"intent": model.get("intent", "OTHER"), "category": model.get("category", "UNKNOWN"),
                      "formality": model.get("formality", "UNKNOWN"),
                      "priority": model.get("priority", "LOW"),
                      "requires_reply": bool(model.get("requires_reply", False))}
    completeness = message.get("capture_provenance", {}).get("completeness", "UNKNOWN")
    uncertainty = (["notification_history_incomplete"] if completeness != "COMPLETE" else [])
    if len(re.findall(r"[\w\u0900-\u097f]+", text)) <= 2:
        uncertainty.append("insufficient_text_for_reliable_intent")
    if semantic.get("emergency_type") == "UNCERTAIN":
        uncertainty.append("semantic_possible_emergency_requires_owner_review")
    if (semantic.get("requires_reply_uncertain") or
            semantic.get("context_sufficiency") in {"INSUFFICIENT", "UNKNOWN"} or
            semantic.get("owner_relevance") == "UNCERTAIN"):
        uncertainty.append("semantic_interpretation_uncertain")
    if semantic_used:
        # Semantic model output has no calibrated probability.
        confidence = None
    return {"severity": severity, "kind": kind, "signals": matched, "topic": topic,
            "matter_key": matter_key, "raw_model_interpretation": interpretation,
            "context_completeness": completeness, "credible_emergency": emergency,
            "explicit_urgency": urgent, "deadline_signal": deadline,
            "confidence": confidence,
            "uncertainty_indicators": list(dict.fromkeys(uncertainty)),
            "semantic_interpretation": semantic if semantic_used else None,
            "semantic_validation": semantic_validation if semantic_used else None,
            "semantic_used": semantic_used,
            "confidence_calibrated": False if semantic_used else None}


def contains_sensitive_request(message):
    return (message.get("message_type") == "TEXT" and
            bool(SECURITY_REQUEST.search(str(message.get("content") or ""))))


def model_reply_required(analysis):
    if hasattr(analysis, "requires_reply"):
        return bool(analysis.requires_reply)
    return bool((analysis or {}).get("requires_reply"))


def validate_recommendation(message, decision):
    """Validate only source-backed review guidance; never authorize an action."""
    mid, cid = message.get("_id"), message.get("conversation_id")
    if not isinstance(mid, ObjectId) or not isinstance(cid, ObjectId):
        return False, "SOURCE_IDENTITY_REQUIRED"
    source = db.messages.find_one({"_id": mid, "conversation_id": cid})
    if (not source or source.get("content") != message.get("content") or
            not decision.get("signals") or decision.get("kind") not in {
            "EMERGENCY_REVIEW", "SECURITY_REVIEW", "URGENT_REVIEW", "REMINDER_SUGGESTION",
            "TASK_REVIEW", "APPROVAL_REVIEW"}):
        return False, "UNVERIFIED_EVIDENCE"
    text = str(source.get("content") or "")
    kind = decision["kind"]
    supported = {
        "EMERGENCY_REVIEW": credible_emergency(text),
        "SECURITY_REVIEW": bool(SECURITY_REQUEST.search(text)),
        "URGENT_REVIEW": bool(URGENCY.search(text)),
        "REMINDER_SUGGESTION": bool(DEADLINE.search(text)),
        "TASK_REVIEW": bool(TASK_WORDS.search(text)),
        "APPROVAL_REVIEW": bool(decision.get("raw_model_interpretation", {}).get("requires_reply")),
    }[kind]
    if decision.get("semantic_used"):
        semantic = decision.get("semantic_interpretation") or {}
        semantic_validation = decision.get("semantic_validation") or {}
        # Recheck every semantic citation at the final policy boundary instead
        # of trusting a model-provided status or an earlier validator result.
        original_evidence = []
        for ref in semantic.get("evidence", []):
            if (ref.get("source") == "original" and ref.get("message_id") == str(mid)
                    and ref.get("quote") and ref["quote"] in text):
                original_evidence.append(ref)
        translation_evidence = semantic_validation.get("verified_translation_evidence", [])
        deadline_supported = bool(semantic.get("deadlines")) and all(
            str(deadline).casefold() in text.casefold() for deadline in semantic.get("deadlines", []))
        semantic_kind_support = {
            "EMERGENCY_REVIEW": (semantic.get("emergency_type") not in {None, "NONE"} and
                                 (credible_emergency(text) or
                                  (semantic.get("emergency_type") == "UNCERTAIN" and
                                   semantic_validation.get("uncertain_emergency_review")))),
            "SECURITY_REVIEW": (bool(semantic.get("security_risks")) and
                                bool(semantic_validation.get("semantic_support", {}).get("security"))),
            "URGENT_REVIEW": (semantic.get("urgency") == "HIGH" and
                              bool(semantic_validation.get("semantic_support", {}).get("urgency"))),
            "REMINDER_SUGGESTION": (deadline_supported and
                                    bool(semantic_validation.get("semantic_support", {}).get("deadline"))),
            "TASK_REVIEW": (semantic.get("importance") == "HIGH" or
                            (bool(semantic.get("requires_action")) and
                             bool(semantic.get("requested_action")))),
            "APPROVAL_REVIEW": bool(semantic.get("requires_reply") and
                                     (semantic.get("explicit_requests") or semantic.get("implicit_requests")
                                      or semantic.get("intent") in {"QUESTION", "REQUEST"}) and
                                     semantic.get("context_sufficiency") not in {"INSUFFICIENT", "UNKNOWN"}),
        }.get(kind, False)
        translation_review_only = bool(
            semantic_validation.get("translation_review_only") and translation_evidence and
            kind == "EMERGENCY_REVIEW" and semantic.get("emergency_type") == "UNCERTAIN" and
            decision.get("severity") == "MEDIUM")
        supported = bool(semantic_validation.get("valid") and
                         (original_evidence or translation_review_only) and semantic_kind_support)
    if not supported:
        if decision.get("semantic_used") and semantic_validation.get("uncertain_emergency_review"):
            return True, "SOURCE_LINKED_UNCERTAIN_EMERGENCY_REVIEW"
        return False, "SEMANTIC_EVIDENCE_MISSING"
    if decision.get("semantic_used") and semantic_validation.get("translation_review_only"):
        return True, "VERIFIED_TRANSLATION_UNCERTAIN_REVIEW_ONLY"
    return True, "SOURCE_LINKED_SEMANTIC_REVIEW_ONLY" if decision.get("semantic_used") else "SOURCE_LINKED_REVIEW_ONLY"


def _recommendation(kind):
    return {
        "EMERGENCY_REVIEW": "Review this potentially urgent message now.",
        "SECURITY_REVIEW": "Review this request for a sign-in code or credential. Do not share it unless verified.",
        "URGENT_REVIEW": "Review this message when you can.",
        "REMINDER_SUGGESTION": "Review the stated deadline and confirm a reminder if you need one.",
        "TASK_REVIEW": "Review the task mentioned in this message and decide whether to add it.",
        "APPROVAL_REVIEW": "Review the proposed reply if it is still useful. Approval is still required.",
    }[kind]


def record(message, analysis, *, workflow_decision=None, semantic_attention=None, timestamp=None):
    if not buffer_settings.ENABLE_STAGE2_ATTENTION:
        return {"status": "FEATURE_DISABLED"}
    decision = interpret(message, analysis, workflow_decision, semantic_attention)
    text = str(message.get("content") or "")
    if not decision["kind"]:
        return {"status": "NO_ATTENTION_SIGNAL", **decision}
    allowed, policy = validate_recommendation(message, decision)
    if not allowed:
        return {"status": "REVIEW_REQUIRED", "policy": policy, **decision}
    stamp = timestamp or now()
    message_id = message["_id"]
    query = {"conversation_id": message["conversation_id"], "matter_key": decision["matter_key"],
             "status": {"$in": list(ACTIVE)}}
    existing = db.attention_items.find_one(query, sort=[("updated_at", -1)])
    if not existing:
        # Group paraphrased reports of one matter while keeping materially
        # different incidents from the same contact separate.
        for candidate in db.attention_items.find({"conversation_id": message["conversation_id"],
                                                   "status": {"$in": list(ACTIVE)}}).sort("updated_at", -1).limit(100):
            source_texts = [row.get("content", "") for row in db.messages.find(
                {"_id": {"$in": [ObjectId(value) for value in candidate.get("source_message_ids", [])
                                    if ObjectId.is_valid(value)]}, "conversation_id": message["conversation_id"]},
                {"content": 1})]
            if any(_overlap(text, previous) >= 0.34 for previous in source_texts):
                existing = candidate
                break
    recommendation = _recommendation(decision["kind"])
    if existing:
        if str(message_id) in existing.get("source_message_ids", []):
            return {"status": "DUPLICATE_NOTIFICATION", "cooldown_active": True, "item": existing}
        previous_level = SEVERITY.get(existing.get("severity", "LOW"), 0)
        incoming_level = SEVERITY[decision["severity"]]
        new_evidence = str(message_id) not in existing.get("source_message_ids", [])
        escalate = incoming_level > previous_level or (decision["credible_emergency"] and new_evidence)
        last_signal = existing.get("last_signal_at", existing.get("updated_at", stamp))
        if last_signal.tzinfo is None:
            last_signal = last_signal.replace(tzinfo=stamp.tzinfo or now().tzinfo)
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=last_signal.tzinfo)
        elapsed = stamp - last_signal
        update = {"$addToSet": {"source_message_ids": str(message_id)},
                  "$inc": {"occurrences": 1},
                  "$set": {"last_signal_at": stamp, "updated_at": stamp,
                            "context_completeness": decision["context_completeness"]}}
        if escalate:
            update["$set"].update(severity=decision["severity"], kind=decision["kind"],
                                  recommendation=recommendation, policy_status=policy,
                                  confidence=decision["confidence"],
                                  status="OPEN", escalation_reason="New urgent evidence")
            update["$inc"]["escalation_count"] = 1
        elif elapsed >= COOLDOWN:
            update["$set"].update(recommendation=recommendation, policy_status=policy)
        db.attention_items.update_one({"_id": existing["_id"]}, update)
        current = db.attention_items.find_one({"_id": existing["_id"]})
        return {"status": "ESCALATED" if escalate else "DEDUPLICATED",
                "cooldown_active": elapsed < COOLDOWN and not escalate, "item": current}

    item = {"conversation_id": message["conversation_id"], "matter_key": decision["matter_key"],
            "active_key": decision["matter_key"],
            "kind": decision["kind"], "severity": decision["severity"], "status": "OPEN",
            "confidence": decision["confidence"],
            "recommendation": recommendation, "policy_status": policy,
            "source_message_ids": [str(message_id)], "raw_model_interpretation": decision["raw_model_interpretation"],
            "semantic_interpretation": decision.get("semantic_interpretation"),
            "semantic_validation": decision.get("semantic_validation"),
            "deterministic_signals": decision["signals"], "context_completeness": decision["context_completeness"],
            "uncertainty": "Notification capture may omit messages and manually sent replies.",
            "uncertainty_indicators": decision["uncertainty_indicators"],
            "created_at": stamp, "updated_at": stamp, "last_signal_at": stamp,
            "occurrences": 1, "escalation_count": 0, "cooldown_seconds": int(COOLDOWN.total_seconds()),
            "authorized_action": False}
    try:
        item["_id"] = db.attention_items.insert_one(item).inserted_id
    except DuplicateKeyError:
        # A competing worker inserted the same active matter after our lookup.
        return record(message, analysis, workflow_decision=workflow_decision,
                      semantic_attention=semantic_attention, timestamp=stamp)
    return {"status": "CREATED", "item": item}


def update_lifecycle(item_id, status):
    if status not in {"ACKNOWLEDGED", "DISMISSED", "RESOLVED"}:
        raise ValueError("Invalid attention lifecycle status")
    changes = {"status": status, "updated_at": now(), "owner_action_at": now()}
    update = {"$set": changes}
    if status in {"DISMISSED", "RESOLVED"}:
        update["$unset"] = {"active_key": ""}
    return db.attention_items.find_one_and_update(
        {"_id": item_id, "status": {"$in": ["OPEN", "ACKNOWLEDGED"]}},
        update,
        return_document=True)
