from typing import Any, TypedDict


class AgentState(TypedDict, total=False):
    message_id: Any
    conversation_id: Any
    sender_name: str
    message: dict
    conversation_context: str
    grounding_context: Any
    contact_profile: dict
    personalization: dict
    persistent_memories: list
    batch_id: str
    context_metrics: dict
    batch_messages: list
    source_message_ids: list[str]
    message_analysis: Any
    decision: str
    decision_reason: str
    generated_reply: str
    approval_status: str
    errors: list[str]
    instruction_resolution: dict
    multilingual_normalization: list[dict]
    semantic_attention: dict
    context_requirement: str
    context_reason: str
    retrieval_occurred: bool
    reply_strategy: str
    validation_rejection_reason: str
    processing_started: float
    conversation_plan: Any
