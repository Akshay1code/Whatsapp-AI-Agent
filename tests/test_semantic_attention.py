from bson import ObjectId

from config.database import database
from intelligence.schemas import MessageAnalysis
from intelligence.semantic_attention import validate_proposal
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


def test_verified_semantic_evidence_can_create_review_without_keyword_hit(monkeypatch):
    monkeypatch.setattr(attention.buffer_settings,"ENABLE_STAGE2_ATTENTION",True)
    text="My dad collapsed and says breathing feels very strange."
    message,_=_message(text)
    bundle=_bundle(message,quote="dad collapsed and says breathing feels very strange")
    decision=attention.interpret(message,_analysis(),"REVIEW_REQUIRED",bundle)
    assert decision["kind"]=="EMERGENCY_REVIEW"
    assert decision["severity"]=="MEDIUM"  # semantics can request review, not claim certainty
    allowed,status=attention.validate_recommendation(message,decision)
    assert allowed and status=="SOURCE_LINKED_SEMANTIC_REVIEW_ONLY"
    recorded=attention.record(message,_analysis(),workflow_decision="REVIEW_REQUIRED",semantic_attention=bundle)
    assert recorded["status"]=="CREATED"
    assert recorded["item"]["authorized_action"] is False
    assert recorded["item"]["semantic_interpretation"]["emergency_type"]=="MEDICAL"


def test_deterministic_high_risk_safeguard_wins_over_semantic_downgrade():
    message,_=_message("I can't breathe. Please help now.")
    downgrade=_bundle(message,emergency="NONE",quote="Please help now")
    decision=attention.interpret(message,_analysis(),"REVIEW_REQUIRED",downgrade)
    assert decision["severity"]=="HIGH"
    assert decision["kind"]=="EMERGENCY_REVIEW"
    assert "validated_semantic" not in " ".join(decision["signals"])


def test_semantic_emergency_escalates_generic_reply_review():
    text="My dad collapsed and says breathing feels very strange."
    message,_=_message(text)
    bundle=_bundle(message,quote="dad collapsed and says breathing feels very strange")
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
