import re
from typing import Literal

from pydantic import BaseModel, Field


class MessageAnalysis(BaseModel):
    intent: str = Field(description="Main communicative purpose across all current texts")
    category: str = Field(description="Short topic, e.g. Academic, Official, Work, Sports, Casual")
    formality: Literal["FORMAL", "INFORMAL", "UNKNOWN"] = Field(
        description="Incoming register based on wording, relationship and recent conversation")
    priority: Literal["LOW", "MEDIUM", "HIGH"] = Field(
        description="HIGH for urgent deadlines, MEDIUM for tasks and plans, LOW for social chat")
    requires_reply: bool = Field(
        description="True if an answer or action is expected, false for standalone thanks, jokes or FYI")
    uncertainty_indicators: list[str] = Field(default_factory=list,
        description="Use insufficient_context for a very short or ambiguous message; do not guess its intent")


class ClassifiedBatch(MessageAnalysis):
    # Keep previously stored free-text intents readable through MessageAnalysis.
    intent: Literal["QUESTION", "REQUEST", "ACK", "JOKE", "UPDATE", "GREETING", "OTHER"] = Field(
        description="Primary speech act. Prefer an unresolved question or request over an acknowledgment.")

    def checked_metadata(self, incoming):
        """Avoid treating a speech act as a topic or raising unsupported alarms."""
        category = self.category.strip()
        reserved = {"FORMAL", "INFORMAL", "QUESTION", "REQUEST", "UPDATE", "ACK",
                    "GREETING", "JOKE", "OTHER", "ACTION", "HIGH", "MEDIUM", "LOW"}
        if not category or category.upper() in reserved:
            category = "UNKNOWN"
        priority = self.priority
        if priority == "HIGH" and not URGENCY.search(incoming):
            priority = "MEDIUM" if self.intent in {"REQUEST", "QUESTION", "UPDATE"} else "LOW"
        intent = self.intent
        uncertainty = list(self.uncertainty_indicators)
        if len(re.findall(r"[\w\u0900-\u097f]+", incoming)) <= 2:
            if "insufficient_context" not in uncertainty:
                uncertainty.append("insufficient_context")
        # Information questions can be polite without asking for an action.
        if re.search(r"(?i)\b(what|where|which|when|how many|kitne|kab|kahan|are you|did you)\b", incoming) and "?" in incoming:
            if not re.search(r"(?i)\b(send|bring|sign|pay|approve|submit|book)\b", incoming):
                intent = "QUESTION"
        elif re.search(r"(?i)\b(?:please|kindly|can you|could you)\s+(?:send|bring|sign|pay|approve|submit|book|upload)\b", incoming):
            intent = "REQUEST"
        reply = self.requires_reply
        # A standalone status/FYI statement does not ask the recipient to act.
        # Preserve explicit questions and imperatives, including emergencies.
        standalone_update = re.search(
            r"(?i)\b(?:your .{0,80}\bdue\b|please find .{0,40}attached|"
            r"we(?:'re| are) meeting .{0,80}|there has been an accident .{0,100})", incoming)
        explicit_request = re.search(r"(?i)\b(?:can you|could you|please call|please help|help me|call emergency)\b", incoming)
        if standalone_update and not explicit_request:
            reply = bool(re.search(r"(?i)\b(?:accident|bleeding|fire|unconscious|can't breathe|cannot breathe)\b", incoming))
        if intent in {"ACK", "JOKE"} and not re.search(r"(?i)\b(please|can you|could you|kindly|batao)\b", incoming):
            if "?" not in incoming or (intent == "JOKE" and re.search(r"(?i)lol|haha|\U0001f602", incoming)):
                reply = False
        if intent in {"QUESTION", "REQUEST"}:
            reply = True
        if standalone_update and not explicit_request:
            reply = bool(re.search(r"(?i)\b(?:accident|bleeding|fire|unconscious|can't breathe|cannot breathe)\b", incoming))
        return self.model_copy(update={"priority": priority, "category": category,
                                       "intent": intent, "requires_reply": reply,
                                       "uncertainty_indicators": uncertainty})


URGENCY = re.compile(
    r"(?i)\b(?:urgent(?:ly)?|asap|emergency|immediately|right now|deadline|"
    r"today|minutes?|abhi|jaldi|turant|aaj)\b|\u0924\u0941\u0930\u0902\u0924|"
    r"\u0905\u092d\u0940|\u0906\u091c|\u091c\u0932\u094d\u0926\u0940"
)
