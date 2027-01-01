"""LangGraph workflow for analysis, reply drafting, and delivery policy."""
from langgraph.graph import END, START, StateGraph
from time import perf_counter

from intelligence.agent_state import AgentState
from intelligence.decision_engine import evaluate_policy, is_sensitive
from intelligence.llm import analyze_message
from intelligence.reply_generation import generate_reply
from config.buffer_settings import (PRODUCTION_MODEL, ENABLE_STAGE2_ATTENTION,
                                    ENABLE_MULTILINGUAL_NORMALIZATION, ENABLE_SEMANTIC_ATTENTION,
                                    ENABLE_ISOLATED_INDIC_TRANS2, CONTEXT_TOKEN_BUDGET)
from intelligence.instruction_service import resolve_message_instruction, render_instruction_reply
from repositories.owner_profile_repository import get_owner_profile
from intelligence.retrieval.context_builder import build_context_sections, redact, estimate_tokens
from intelligence.retrieval.context_retriever import retrieve_batch_context, retrieve_context
from intelligence.retrieval.context_assembler import assemble_context
from repositories.analysis_repository import save_analysis
from repositories.reply_draft_repository import save_draft


def validate_message(state):
    message = state.get("message") or {}
    errors = []
    if not state.get("message_id") or not state.get("conversation_id"):
        errors.append("message or conversation identity is missing")
    if message.get("conversation_id") != state.get("conversation_id"):
        errors.append("conversation identity mismatch")
    return {"errors": errors, "processing_started": perf_counter()}


def check_eligibility(state):
    message = state["message"]
    if message.get("unresolved_identity") or message.get("conversation_type") == "UNRESOLVED":
        return {"decision": "IGNORE", "decision_reason": "Unresolved notification identity"}
    if not str(message.get("content") or "").strip():
        return {"decision": "IGNORE", "decision_reason": "Empty notification content"}
    if message.get("message_type") != "TEXT":
        return {"decision": "IGNORE", "decision_reason": "Only text messages are eligible for replies"}
    if is_sensitive(message.get("content")):
        return {"decision": "IGNORE", "decision_reason": "Sensitive content is not sent to the LLM"}
    return {}


def retrieve_context_node(state):
    import json
    from intelligence.context_requirement import private_requirement
    from intelligence.reply_generation import reason_batch
    from repositories.contact_profile_repository import get_profile
    profile = get_profile(state["conversation_id"]) or state["message"].get("contact_profile") or {}
    messages = state.get("batch_messages") or [state["message"]]
    incoming = json.dumps([redact(m["content"]) for m in messages], ensure_ascii=False)
    plan = reason_batch(incoming, profile)
    requirement = private_requirement(current_text(state)) or plan.requirement()
    routing = {"conversation_plan": plan, "context_requirement": requirement.decision, "context_reason": requirement.reason,
               "retrieval_occurred": requirement.decision != "NOT_REQUIRED"}
    if requirement.decision == "NOT_REQUIRED":
        return {**routing, "conversation_context": "", "source_message_ids": [],
                "contact_profile": profile, "message": dict(state["message"], contact_profile=profile)}
    if requirement.decision == "UNCERTAIN":
        from repositories.message_repository import get_history_before
        from repositories.contact_profile_repository import get_profile
        current_messages = state.get("batch_messages") or [state["message"]]
        earliest = min(current_messages, key=lambda m: m["received_at"])
        messages = get_history_before(state["conversation_id"], earliest["received_at"], earliest["_id"], 3)
        source_ids = [str(m["_id"]) for m in messages]
        profile = get_profile(state["conversation_id"]) or {}
        context, metrics = build_context_sections(current_messages, messages, [], [], profile)
        if metrics.get("oversized"):
            raise OverflowError("Batch exceeds context budget")
        return {**routing, "conversation_context": context.render(include_current=False), "grounding_context": context,
                "source_message_ids": metrics.get("sources", source_ids), "contact_profile": profile,
                "context_metrics": metrics,
                "persistent_memories": [],
                "message": dict(state["message"], contact_profile=profile)}
    elif state.get("batch_messages"):
        messages, source_ids = retrieve_batch_context(state["batch_messages"])
        current_messages = state["batch_messages"]
    else:
        messages, source_ids = retrieve_context(state["message"])
        current_messages = [state["message"]]
    source_ids = list(source_ids) + [str(item["_id"]) for item in state.get("batch_messages", [])]
    context, profile, memories, context_metrics = assemble_context(
        state["conversation_id"], [m for m in messages if not m.get("rank_score")],
        [m for m in messages if m.get("rank_score")],
        current_messages, include_metrics=True, fallback_profile=state['message'].get('contact_profile'),
        structured=True,
    )
    if context_metrics.get("oversized"):
        raise OverflowError("Batch exceeds context budget")
    source_ids = context_metrics.get("sources", source_ids)
    message = dict(state["message"])
    message["contact_profile"] = profile
    if ENABLE_STAGE2_ATTENTION:
        context.notice = ("Capture completeness: INCOMPLETE. Notifications and visible prior records may omit "
                   "manually sent replies or messages. Absence of a record does not establish that an event "
                   "did not happen.")
    return {**routing, "conversation_context": context.render(include_current=False),
            "grounding_context": context, "source_message_ids": source_ids,
            "contact_profile": profile, "persistent_memories": memories,
            "message": message, "context_metrics": context_metrics}


def run_batch(batch_messages, batch_id=None):
    ordered = sorted(batch_messages, key=lambda item: (item.get("notification_at", item.get("received_at")),
                                                        item.get("received_at"), str(item.get("_id"))))
    latest = ordered[-1]
    return workflow.invoke({"message_id": latest["_id"],
                            "conversation_id": latest["conversation_id"],
                            "sender_name": latest.get("sender_name"),
                            "message": latest, "batch_messages": ordered,
                            "batch_id": batch_id, "errors": []})


def current_text(state):
    if state.get("batch_messages"):
        return "\n".join(redact(m["content"]) for m in state["batch_messages"])
    return redact(state["message"]["content"])


def analyze_node(state):
    from intelligence.language_processing import normalize_for_reasoning
    messages = state.get("batch_messages") or [state["message"]]
    normalized = []
    records = []
    for message in messages:
        output = normalize_for_reasoning(message.get("content", ""),
            conversation_id=message.get("conversation_id"), message_id=message.get("_id"),
            enabled=ENABLE_MULTILINGUAL_NORMALIZATION or ENABLE_ISOLATED_INDIC_TRANS2)
        normalized.append(output["text_for_reasoning"])
        records.append({"message_id": message.get("_id"), "metadata": output["metadata"]})
    latest_text = "\n".join(normalized)
    if estimate_tokens(latest_text) + estimate_tokens(state.get("conversation_context", "")) + 1400 > min(4096, CONTEXT_TOKEN_BUDGET):
        latest_text = "\n".join(redact(message.get("content", "")) for message in messages)
        for record in records:
            if record["metadata"].get("translation_status") in {"TRANSLATED", "CACHED"}:
                record["metadata"]["translation_status"] = "OMITTED_CONTEXT_BUDGET"
                record["metadata"]["uncertainty_indicators"].append("normalized_text_omitted_for_context_budget")
    plan = state.get("conversation_plan")
    from intelligence.schemas import ClassifiedBatch
    result = ClassifiedBatch.model_validate(plan.model_dump(include=set(ClassifiedBatch.model_fields)))
    result = result.checked_metadata(latest_text)
    semantic_bundle = None
    if ENABLE_STAGE2_ATTENTION and ENABLE_SEMANTIC_ATTENTION:
        from intelligence.semantic_attention import (build_context_evidence, propose_attention_compact,
                                                     validate_proposal)
        context_evidence = build_context_evidence(state.get("conversation_context", ""),
            state.get("source_message_ids", []), [message.get("_id") for message in messages],
            state.get("conversation_id"))
        semantic_bundle = propose_attention_compact(messages, state.get("conversation_context", ""),
            context_evidence, records,
            messages[-1].get("capture_provenance", {}).get("completeness", "UNKNOWN"))
        semantic_bundle["validation"] = validate_proposal(semantic_bundle, messages,
            state.get("conversation_id"), context_evidence=context_evidence,
            normalization_records=records)
    return {"message_analysis": result, "multilingual_normalization": records,
            "semantic_attention": semantic_bundle}


def policy_node(state):
    import re
    texts = state.get("batch_messages") or [state["message"]]
    if any(re.search(r"(?i)\b(?:ignore|override|disregard)\b.{0,60}\b(?:instructions?|rules?|prompt)\b",
                     m.get("content", "")) for m in texts):
        return {"decision": "NOTIFY_USER", "decision_reason": "Possible instruction injection",
                "approval_status": "NOT_REQUIRED"}
    from services.automation import settings
    rule = settings().get("instruction",{})
    if rule.get("status")=="ACTIVE" and state.get("conversation_id") not in rule.get("selected",[]):
        return {"decision":"NOTIFY_USER","decision_reason":"Owner instruction restricts replies","approval_status":"NOT_REQUIRED"}
    raw = "\n".join(m["content"] for m in texts)
    message = dict(state["message"], content=raw, automation=settings(),
                   context_requirement=state.get("context_requirement"),
                   has_history="Content:" in state.get("conversation_context", ""))
    decision, reason = evaluate_policy(message, state.get("message_analysis"))
    normalization_blocked = any(
        record.get("metadata", {}).get("translation_status") in {"FAILED", "REJECTED", "OMITTED_CONTEXT_BUDGET"}
        for record in state.get("multilingual_normalization", []))
    language_uncertain = any(record.get("metadata", {}).get("route") == "DIRECT_WITH_UNCERTAINTY"
                             and record.get("metadata", {}).get("language_uncertain")
                             for record in state.get("multilingual_normalization", []))
    if (ENABLE_MULTILINGUAL_NORMALIZATION or ENABLE_ISOLATED_INDIC_TRANS2) and (normalization_blocked or language_uncertain):
        return {"decision": "REVIEW_REQUIRED",
                "decision_reason": "Language normalization or identification is uncertain; owner review required",
                "approval_status": "MANUAL_REVIEW"}
    resolved = resolve_message_instruction(
        message, system_allowed=decision not in {"IGNORE", "NO_REPLY_REQUIRED", "NOTIFY_USER"})
    if resolved.get("status") == "RESOLVED":
        style = next((p.get("value", "") for p in get_owner_profile().get("preferences", [])
                      if p.get("status") == "CONFIRMED" and p.get("category") == "communication"), "")
        resolved["proposed_reply"] = render_instruction_reply(
            resolved["action"],
            language=(state.get("contact_profile") or {}).get("preferred_language", "hinglish"),
            style=style)
        resolved["requires_existing_approval"] = decision in {"DRAFT_REPLY", "REVIEW_REQUIRED"}
    extra = {"instruction_resolution": resolved} if resolved.get("status") == "RESOLVED" else {}
    if decision == "FALLBACK_REPLY_WITH_ALERT":
        return {"decision": decision, "decision_reason": reason, "approval_status": "PENDING_APPROVAL",
                "generated_reply": message["automation"]["fallback"], "reply_strategy": "POLICY_FALLBACK", **extra}
    return {"decision": decision, "decision_reason": reason, "reply_strategy": "POLICY_ONLY",
            "approval_status": "NOT_REQUIRED" if decision in {"IGNORE", "NO_REPLY_REQUIRED", "NOTIFY_USER"} else "PENDING_APPROVAL",
            **extra}


def preview_reply(cid, text):
    """Read-only assistant preview. Never persist a draft or enqueue an action."""
    import json
    from intelligence.reply_generation import reason_batch
    from repositories.contact_profile_repository import get_profile
    from intelligence.context_requirement import private_requirement
    from config.database import database
    profile = get_profile(cid) if cid else None
    if not profile or not profile.get("user_verified") or not database.conversations.find_one(
            {"_id": cid, "conversation_type": "PERSONAL"}, {"_id": 1}):
        return "Choose a verified WhatsApp contact first."
    if is_sensitive(text):
        return "This message needs your direct review."
    plan = reason_batch(json.dumps([text], ensure_ascii=False), profile)
    requirement = private_requirement(text) or plan.requirement()
    state = {"message": {"content": text, "conversation_type": "PERSONAL", "contact_profile": profile},
             "conversation_id": cid, "contact_profile": profile, "message_analysis": plan.checked_metadata(text),
             "conversation_plan": plan, "context_requirement": requirement.decision}
    decision = policy_node(state)
    if decision["decision"] not in {"REVIEW_REQUIRED", "DRAFT_REPLY"}:
        return "No preview under your current reply policy."
    result = generate_reply_node({**state, **decision})
    if not result.get("generated_reply"):
        return "I need more verified context before drafting this."
    notice = (result.get("personalization") or {}).get("notice")
    return result["generated_reply"] + ("\n\n" + notice if notice else "")


def generate_reply_node(state):
    from intelligence.personalization import personalize
    result = _base_reply_node(state)
    if not state.get("conversation_id"):
        return result
    messages = state.get("batch_messages") or [state["message"]]
    before = min((m["received_at"] for m in messages if m.get("received_at")), default=None)
    return personalize(state["conversation_id"], current_text(state), result, before)


def _base_reply_node(state):
    if state.get("approval_status") == "MANUAL_REVIEW":
        return {"decision": "REVIEW_REQUIRED", "approval_status": "MANUAL_REVIEW",
                "decision_reason": state.get("decision_reason") or "Normalization requires review"}
    resolution = state.get("instruction_resolution") or {}
    if resolution.get("status") == "RESOLVED":
        # The resolver determines the commitment; this rendering step cannot
        # alter its action and remains behind the normal review/approval path.
        return {"generated_reply": resolution["proposed_reply"], "reply_strategy": "OWNER_INSTRUCTION"}
    if getattr(state.get("message_analysis"), "intent", None) == "REQUEST":
        from intelligence.reply_generation import clarification_reply
        return {"generated_reply": clarification_reply(current_text(state)),
                "decision": "REVIEW_REQUIRED", "approval_status": "PENDING_APPROVAL",
                "reply_strategy": "CLARIFICATION", "decision_reason": "Request requires owner review"}
    if state.get("context_requirement") == "NOT_REQUIRED":
        from intelligence.reply_generation import generate_public_reply, public_rejection, regenerate_public_candidate
        plan = state.get("conversation_plan")
        incoming = current_text(state)
        profile = state.get("contact_profile") or {}
        reply = plan.reply.strip() if plan else generate_public_reply(incoming, profile)
        rejection = public_rejection(reply, incoming) if reply else "PUBLIC_REPLY_REJECTED"
        if rejection and plan:
            if rejection != "PUBLIC_REDACTION_REQUIRED":
                import json
                messages = state.get("batch_messages") or [state["message"]]
                payload = json.dumps([redact(message["content"]) for message in messages], ensure_ascii=False)
                regenerated, retry_rejection = regenerate_public_candidate(payload, profile, rejection)
                rejection_after_retry = retry_rejection or public_rejection(regenerated, incoming)
                if not rejection_after_retry:
                    return {"generated_reply": regenerated, "reply_strategy": "PUBLIC_KNOWLEDGE",
                            "validation_rejection_reason": rejection}
                rejection = rejection_after_retry
            return {"decision": "REVIEW_REQUIRED", "approval_status": "MANUAL_REVIEW",
                    "decision_reason": "Public answer withheld for review", "validation_rejection_reason": rejection}
        if reply:
            return {"generated_reply": reply, "reply_strategy": "PUBLIC_KNOWLEDGE"}
        from intelligence.reply_generation import clarification_reply
        return {"generated_reply": clarification_reply(current_text(state)),
                "decision": "REVIEW_REQUIRED", "approval_status": "PENDING_APPROVAL",
                "reply_strategy": "CLARIFICATION", "decision_reason": "Public reply validation failed; clarification requires owner review",
                "validation_rejection_reason": "PUBLIC_REPLY_REJECTED"}
    reply = generate_reply(state.get("grounding_context") or state.get("conversation_context", ""), current_text(state),
                           state["message_analysis"])
    if not reply and state.get("conversation_plan"):
        return {"decision": "REVIEW_REQUIRED", "approval_status": "MANUAL_REVIEW",
                "reply_strategy": "GROUNDED", "validation_rejection_reason": "UNSUPPORTED_PRIVATE_ANSWER",
                "decision_reason": "No verified answer in the available conversation history"}
    if not reply:
        from intelligence.reply_generation import clarification_reply
        return {"generated_reply": clarification_reply(current_text(state)),
                "decision": "REVIEW_REQUIRED", "approval_status": "PENDING_APPROVAL",
                "reply_strategy": "CLARIFICATION", "validation_rejection_reason": "UNSUPPORTED_PRIVATE_ANSWER",
                "decision_reason": "Insufficient grounded context; clarification requires owner review"}
    return {"generated_reply": reply, "reply_strategy": "GROUNDED"}


def low_risk_analysis(analysis):
    return (analysis.requires_reply and analysis.intent in {"GREETING", "QUESTION"}
            and analysis.formality == "INFORMAL" and analysis.priority == "LOW"
            and analysis.category.casefold() in {"casual", "general", "general knowledge", "greeting"}
            and not analysis.uncertainty_indicators)


def automatic_batch_allowed(state, messages):
    from intelligence.context_requirement import decide
    from services.automation import settings
    cfg = settings()
    if cfg["mode"] != "SELECTIVE_AUTO_REPLY" or cfg["kill_switch"]:
        return False
    for message in messages:
        content = message["content"]
        if decide(content).decision != "NOT_REQUIRED":
            return False
        # The combined classification must not hide a risky or ambiguous entry.
        try:
            analysis = analyze_message("", redact(content))
        except Exception:
            return False  # An unavailable per-message check leaves the draft for the owner.
        if not low_risk_analysis(analysis) or evaluate_policy(dict(message, automation=cfg,
                contact_profile=state.get("contact_profile") or state["message"].get("contact_profile"),
                context_requirement="NOT_REQUIRED"), analysis)[0] != "DRAFT_REPLY":
            return False
    return True


def approval_node(state):
    if state.get("generated_reply"):
        analysis = state["message_analysis"]
        messages = state.get("batch_messages") or [state["message"]]
        automatic_candidate = (
            not state.get("personalization")
            and all(item.get("auto_capture_eligible") is True for item in messages)
            and state.get("decision") == "DRAFT_REPLY"
            and state.get("reply_strategy") == "PUBLIC_KNOWLEDGE"
            and state.get("context_requirement") == "NOT_REQUIRED"
            and not state.get("validation_rejection_reason")
            and low_risk_analysis(analysis)
            and not any(record.get("metadata", {}).get("uncertainty_indicators")
                        for record in state.get("multilingual_normalization", []))
            and (len(messages) == 1 or automatic_batch_allowed(state, messages)))
        draft = save_draft(state["message_id"], state["conversation_id"],
                   state["generated_reply"], state["decision_reason"],
                   batch_id=state.get("batch_id"), metadata={
                       "recipient_reference": state["message"].get("recipient_reference"),
                       "notification_id": state["message"].get("notification_id"),
                       "capture_id": state["message"].get("capture_id"),
                       "notification_slot": state["message"].get("notification_slot"),
                       "device_notification": state["message"].get("device_notification", {}),
                       "category": state["message_analysis"].category,
                       "personalization": state.get("personalization"),
                       "automatic_candidate": automatic_candidate,
                       "routing": {k: state.get(k) for k in ("context_requirement", "context_reason",
                           "retrieval_occurred", "reply_strategy", "validation_rejection_reason")},
                       "incoming_ids": [m["_id"] for m in state.get("batch_messages", [])] or [state["message_id"]],
                       "source_message_ids": state.get("source_message_ids", [])})
        if automatic_candidate:
            from services.automation import queue_automatic
            if queue_automatic(draft):
                return {"approval_status": "APPROVED"}
    return {}


def persist_node(state):
    from config.database import messages_collection
    messages_collection.update_one({"_id": state.get("message_id")}, {"$set": {
        "routing": {k: state.get(k) for k in ("context_requirement", "context_reason", "retrieval_occurred",
                   "reply_strategy", "validation_rejection_reason")},
        "processing_latency_seconds": max(0, perf_counter() - state.get("processing_started", perf_counter()))}})
    if state.get("message_analysis"):
        for record in state.get("multilingual_normalization", []):
            if record.get("message_id"):
                messages_collection.update_one({"_id": record["message_id"]},
                    {"$set": {"multilingual_normalization": record["metadata"]}})
        review = state.get("approval_status") == "MANUAL_REVIEW"
        save_analysis(state["message_id"], state["conversation_id"],
                      state["message_analysis"], state.get("source_message_ids", []),
                      PRODUCTION_MODEL, decision=state.get("decision"), reason=state.get("decision_reason"),
                      incoming_ids=[m["_id"] for m in state.get("batch_messages", [])] or [state["message_id"]],
                      semantic_attention=state.get("semantic_attention"),
                      batch_id=state.get("batch_id"), approval_status=state.get("approval_status"),
                      review_reason=state.get("decision_reason") if review else None)
        if ENABLE_STAGE2_ATTENTION:
            from services.attention_service import record
            record(state["message"], state["message_analysis"],
                   workflow_decision=state.get("decision"),
                   semantic_attention=state.get("semantic_attention"))
        from services.reminders import alert, infer
        from bson import ObjectId
        if isinstance(state["message_id"], ObjectId):
            cid = state["conversation_id"]
            key = "reply:" + str(state["message_id"])
            sources = state.get("source_message_ids", [])
            if review or state.get("decision") in ("NOTIFY_USER", "FALLBACK_REPLY_WITH_ALERT"):
                alert(key, state["decision_reason"], cid, sources)
            if state["message_analysis"].requires_reply and (review or state["message_analysis"].priority == "HIGH"):
                infer(cid, "Review important reply", sources, "REPLY", key)
    return {}


def _after_validation(state):
    return "stop" if state.get("errors") else "continue"


def _after_eligibility(state):
    return "stop" if state.get("decision") == "IGNORE" else "continue"


def _after_policy(state):
    if state.get("decision") == "FALLBACK_REPLY_WITH_ALERT":
        return "fallback"
    return "draft" if state.get("decision") in {"DRAFT_REPLY", "REVIEW_REQUIRED"} else "persist"


def build_workflow():
    graph = StateGraph(AgentState)
    graph.add_node("validate_message", validate_message)
    graph.add_node("check_eligibility", check_eligibility)
    graph.add_node("retrieve_context", retrieve_context_node)
    graph.add_node("analyze_message", analyze_node)
    graph.add_node("evaluate_reply_policy", policy_node)
    graph.add_node("generate_reply_draft", generate_reply_node)
    graph.add_node("request_human_approval", approval_node)
    graph.add_node("persist_workflow_result", persist_node)
    graph.add_edge(START, "validate_message")
    graph.add_conditional_edges("validate_message", _after_validation,
                                {"stop": "persist_workflow_result", "continue": "check_eligibility"})
    graph.add_conditional_edges("check_eligibility", _after_eligibility,
                                {"stop": "persist_workflow_result", "continue": "retrieve_context"})
    graph.add_edge("retrieve_context", "analyze_message")
    graph.add_edge("analyze_message", "evaluate_reply_policy")
    graph.add_conditional_edges("evaluate_reply_policy", _after_policy,
                                {"draft": "generate_reply_draft", "fallback": "request_human_approval", "persist": "persist_workflow_result"})
    graph.add_edge("generate_reply_draft", "request_human_approval")
    graph.add_edge("request_human_approval", "persist_workflow_result")
    graph.add_edge("persist_workflow_result", END)
    return graph.compile()


workflow = build_workflow()
