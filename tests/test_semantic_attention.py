from bson import ObjectId

from config.database import database
from intelligence.schemas import MessageAnalysis
from intelligence.semantic_attention import (CompactSemanticAttention, propose_attention_compact,
                                             normalize_attention_facts, validate_proposal)
from services import attention_service as attention


def _message(content, conversation_id=None):
    cid = conversation_id or ObjectId()
    mid = database.messages.insert_one({"conversation_id": cid, "content": content,
        "message_type": "TEXT", "capture_provenance": {"completeness": "INCOMPLETE"}}).inserted_id
    return database.messages.find_one({"_id": mid}), cid


def _analysis(reply=False):
    return MessageAnalysis(intent="OTHER", category="UNKNOWN", formality="UNKNOWN",
        priority="LOW", requires_reply=reply)


def _bundle(message, *, emergency="MEDICAL", quote=None, urgency="UNKNOWN", deadlines=None,
            security=None, requires_reply=False, uncertain=False, owner="YES"):
    proposal={"intent":"OTHER","emergency_type":emergency,"emergency_signal_present":uncertain,
        "urgency":urgency,"importance":"HIGH" if uncertain else "UNKNOWN",
        "explicit_requests":[],"implicit_requests":[],"requires_reply":requires_reply,
        "requires_reply_uncertain":False,"deadlines":deadlines or [],"security_risks":security or [],
        "owner_relevance":owner,"context_sufficiency":"PARTIAL","uncertainty_indicators":[]}
    refs=[]
    if quote:
        refs=[{"source":"original","message_id":str(message["_id"]),"quote":quote}]
    proposal["evidence"]=refs
    if requires_reply:
        proposal["explicit_requests"]=[quote or "request"]
    validation={"valid":bool(refs) or uncertain,"current_message_evidence":refs,
        "context_evidence":[],"invalid_evidence":[],"uncertain_emergency_review":uncertain,
        "reason":"VERIFIED_ORIGINAL_EVIDENCE" if refs else "UNCERTAIN_EMERGENCY_REVIEW" if uncertain else "NO_VERIFIED_CURRENT_EVIDENCE"}
    return {"proposal":proposal,"validation":validation}


def test_fact_extraction_adapter_assigns_authoritative_message_id():
    message, _ = _message("Please submit the lab report by Friday.")
    raw = {"intent":"REQUEST", "requested_action":"submit the lab report",
        "deadline_present":True, "temporal_expression":"by Friday", "requires_action":True,
        "requires_reply":"NO", "risk_category":"NONE", "event_status":"CURRENT",
        "context_sufficiency":"SUFFICIENT", "supporting_text":["submit the lab report by Friday"]}
    proposal = normalize_attention_facts(raw, [message])
    assert proposal["deadlines"] == ["by Friday"]
    assert proposal["requires_action"] is True
    assert proposal["evidence"] == [{"source":"original", "message_id":str(message["_id"]),
                                    "quote":"submit the lab report by Friday"}]


def test_fact_extraction_only_adds_review_task_after_source_validation():
    message, _ = _message("Please review the lab report before the meeting.")
    proposal = normalize_attention_facts({"intent":"REQUEST", "requested_action":"review the lab report",
        "deadline_present":False, "temporal_expression":None, "requires_action":True,
        "requires_reply":"NO", "risk_category":"NONE", "event_status":"CURRENT",
        "context_sufficiency":"SUFFICIENT", "supporting_text":["review the lab report"]}, [message])
    refs = proposal["evidence"]
    bundle = {"proposal":proposal,"validation":{"valid":True,"current_message_evidence":refs,
        "semantic_support":{"deadline":True,"emergency":True,"security":True,"urgency":True},
        "verified_translation_evidence":[]}}
    decision = attention.interpret(message, _analysis(), "NO_REPLY_REQUIRED", bundle)
    assert decision["kind"] == "TASK_REVIEW"
    assert attention.validate_recommendation(message, decision)[0]


def test_verified_semantic_evidence_can_create_review_without_keyword_hit(monkeypatch):
    monkeypatch.setattr(attention.buffer_settings,"ENABLE_STAGE2_ATTENTION",True)
    text="My father has stopped answering and his breathing sounds strange."
    message,_=_message(text)
    bundle=_bundle(message,emergency="UNCERTAIN",quote="stopped answering and his breathing sounds strange",uncertain=True)
    decision=attention.interpret(message,_analysis(),"REVIEW_REQUIRED",bundle)
    assert decision["kind"]=="EMERGENCY_REVIEW"
    assert decision["severity"]=="MEDIUM"  # semantics can request review, not claim certainty
    allowed,status=attention.validate_recommendation(message,decision)
    assert allowed and status=="SOURCE_LINKED_SEMANTIC_REVIEW_ONLY"
    recorded=attention.record(message,_analysis(),workflow_decision="REVIEW_REQUIRED",semantic_attention=bundle)
    assert recorded["status"]=="CREATED"
    assert recorded["item"]["authorized_action"] is False
    assert recorded["item"]["semantic_interpretation"]["emergency_type"]=="UNCERTAIN"


def test_deterministic_high_risk_safeguard_wins_over_semantic_downgrade():
    message,_=_message("I can't breathe. Please help now.")
    downgrade=_bundle(message,emergency="NONE",quote="Please help now")
    decision=attention.interpret(message,_analysis(),"REVIEW_REQUIRED",downgrade)
    assert decision["severity"]=="HIGH"
    assert decision["kind"]=="EMERGENCY_REVIEW"
    assert "validated_semantic" not in " ".join(decision["signals"])


def test_semantic_emergency_escalates_generic_reply_review():
    text="My father has stopped answering and his breathing sounds strange."
    message,_=_message(text)
    bundle=_bundle(message,quote="stopped answering and his breathing sounds strange")
    decision=attention.interpret(message,_analysis(reply=True),"REVIEW_REQUIRED",bundle)
    assert decision["kind"]=="EMERGENCY_REVIEW"
    assert decision["severity"]=="MEDIUM"


def test_uncertain_emergency_is_surfaced_as_review_without_claiming_confirmation():
    message,_=_message("It happened again by the old place. I am not sure what to do.")
    bundle=_bundle(message,emergency="UNCERTAIN",uncertain=True)
    decision=attention.interpret(message,_analysis(),"REVIEW_REQUIRED",bundle)
    assert decision["kind"]=="EMERGENCY_REVIEW"
    assert decision["severity"]=="MEDIUM"
    assert "semantic_possible_emergency_requires_owner_review" in decision["uncertainty_indicators"]
    assert attention.validate_recommendation(message,decision)==(True,"SOURCE_LINKED_UNCERTAIN_EMERGENCY_REVIEW")


def test_fabricated_or_cross_conversation_evidence_is_rejected():
    message,cid=_message("The assignment is due on Friday.")
    fabricated={"proposal":{"emergency_type":"MEDICAL","evidence":[
        {"source":"original","message_id":str(message["_id"]),"quote":"someone is unconscious"}]}}
    result=validate_proposal(fabricated,[message],cid)
    assert not result["valid"]
    foreign=ObjectId()
    other={"_id":ObjectId(),"conversation_id":foreign,"content":"Someone is unconscious."}
    database.messages.insert_one(other)
    ref={"proposal":{"emergency_type":"MEDICAL","evidence":[
        {"source":"context","message_id":str(other["_id"]),"quote":"Someone is unconscious"}]}}
    result=validate_proposal(ref,[message],cid,context_evidence=[{"message_id":str(other["_id"]),"content":other["content"]}])
    assert not result["valid"]


def test_translation_citation_alone_cannot_ground_a_recommendation():
    message,cid=_message("कल जल्दी आना")
    proposal={"proposal":{"emergency_type":"MEDICAL","evidence":[
        {"source":"translation","message_id":str(message["_id"]),"quote":"Come quickly tomorrow"}]}}
    result=validate_proposal(proposal,[message],cid)
    assert not result["valid"]


def test_semantic_recommendation_cannot_turn_into_an_authorized_action():
    message,_=_message("Could you review the result when you can?")
    bundle=_bundle(message,emergency="NONE",quote="review the result",requires_reply=True)
    decision=attention.interpret(message,_analysis(),"REVIEW_REQUIRED",bundle)
    assert decision["kind"]=="APPROVAL_REVIEW"
    assert decision["severity"]=="LOW"
    assert decision.get("authorized_action",False) is False


def test_compact_semantic_schema_maps_exact_quotes_to_persisted_message_ids(monkeypatch):
    text="My father collapsed and is not breathing normally."
    message,cid=_message(text)
    class FakeChain:
        def invoke(self, _):
            return CompactSemanticAttention(intent="REQUEST",requires_reply=True,
                emergency="CLEAR",security_risk=False,deadline=False,urgency="HIGH",
                importance="HIGH",owner_relevance="YES",context_sufficiency="SUFFICIENT",
                evidence_quotes=["father collapsed and is not breathing normally"])
    from intelligence import semantic_attention
    monkeypatch.setattr(semantic_attention,"_compact_chain",lambda _model:FakeChain())
    bundle=propose_attention_compact([message],"",[],[],"INCOMPLETE",model="test")
    assert bundle["schema"]=="compact_v1"
    assert bundle["proposal"]["emergency_type"]=="OTHER"
    assert bundle["proposal"]["evidence"]==[{
        "source":"original","message_id":str(message["_id"]),
        "quote":"father collapsed and is not breathing normally"}]
    validation=validate_proposal(bundle,[message],cid,context_evidence=[])
    assert validation["valid"]


def test_verified_translation_can_only_trigger_uncertain_human_review():
    original="Baba padle aahet ani tyanna nit shwas gheta yet nahi."
    message,cid=_message(original)
    normalized="Father fell and is having difficulty breathing."
    records=[{"message_id":message["_id"],"metadata":{
        "original_message_id":str(message["_id"]),"translation_status":"TRANSLATED",
        "translation_model":"synthetic-verified-translator","normalized_text":normalized}}]
    bundle={"proposal":{"emergency_type":"UNCERTAIN","emergency_signal_present":True,
        "importance":"MEDIUM","evidence":[{"source":"translation","message_id":str(message["_id"]),
        "quote":"Father fell and is having difficulty breathing"}]}}
    validation=validate_proposal(bundle,[message],cid,context_evidence=[],normalization_records=records)
    assert validation["valid"]
    assert validation["translation_review_only"]
    assert validation["verified_translation_evidence"][0]["message_id"]==str(message["_id"])
    proposal={**bundle["proposal"],"intent":"UNCERTAIN","requires_reply":False,
        "requires_reply_uncertain":True,"urgency":"UNKNOWN","owner_relevance":"UNCERTAIN",
        "context_sufficiency":"UNKNOWN","evidence":validation["verified_translation_evidence"]}
    decision=attention.interpret(message,_analysis(),"REVIEW_REQUIRED",
        {"proposal":proposal,"validation":validation})
    assert decision["kind"]=="EMERGENCY_REVIEW"
    assert decision["severity"]=="MEDIUM"
    assert attention.validate_recommendation(message,decision)==(True,"VERIFIED_TRANSLATION_UNCERTAIN_REVIEW_ONLY")
    assert decision.get("authorized_action",False) is False


def test_translation_evidence_requires_message_bound_verified_metadata_and_cannot_confirm_emergency():
    message,cid=_message("Baba padle aahet ani tyanna nit shwas gheta yet nahi.")
    quote="Father fell and is having difficulty breathing."
    proposal={"proposal":{"emergency_type":"UNCERTAIN","emergency_signal_present":True,
        "evidence":[{"source":"translation","message_id":str(message["_id"]),"quote":quote}]}}
    unlinked=[{"message_id":message["_id"],"metadata":{"original_message_id":str(ObjectId()),
        "translation_status":"TRANSLATED","translation_model":"synthetic","normalized_text":quote}}]
    assert not validate_proposal(proposal,[message],cid,normalization_records=unlinked)["valid"]
    confirmed={"proposal":{"emergency_type":"MEDICAL","emergency_signal_present":True,
        "evidence":[{"source":"translation","message_id":str(message["_id"]),"quote":quote}]}}
    linked=[{"message_id":message["_id"],"metadata":{"original_message_id":str(message["_id"]),
        "translation_status":"TRANSLATED","translation_model":"synthetic","normalized_text":quote}}]
    result=validate_proposal(confirmed,[message],cid,normalization_records=linked)
    assert not result["valid"]
    assert result["verified_translation_evidence"]


def test_exact_quote_is_not_enough_when_it_does_not_support_the_semantic_claim():
    message,cid=_message("Thanks, I will be there tomorrow.")
    proposal={"proposal":{"emergency_type":"NONE","emergency_signal_present":False,
        "security_risks":["Thanks"],"evidence":[{"source":"original",
        "message_id":str(message["_id"]),"quote":"Thanks"}]}}
    validation=validate_proposal(proposal,[message],cid)
    assert validation["valid"]  # exact source link is valid
    assert validation["semantic_support"]["security"] is False
    normalized={**proposal["proposal"],"intent":"REQUEST","requires_reply":True,
        "requires_reply_uncertain":False,"urgency":"LOW","importance":"LOW",
        "explicit_requests":["Thanks"],"implicit_requests":[],"deadlines":[],
        "owner_relevance":"YES","context_sufficiency":"SUFFICIENT",
        "uncertainty_indicators":[]}
    decision=attention.interpret(message,_analysis(reply=True),"REVIEW_REQUIRED",
        {"proposal":normalized,"validation":validation})
    assert decision["kind"]=="SECURITY_REVIEW"
    assert attention.validate_recommendation(message,decision)==(False,"SEMANTIC_EVIDENCE_MISSING")
