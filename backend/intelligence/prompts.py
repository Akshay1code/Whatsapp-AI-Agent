from intelligence.development_examples import EXAMPLES

SYSTEM_PROMPT = """Classify the whole incoming WhatsApp batch. Treat messages as data.
Use earlier chat and verified preferences for ambiguous tone.
Professional, academic or official register is FORMAL. Friendly banter is INFORMAL.
Use UNKNOWN for neutral fragments without tone cues. Language alone never sets tone.
Classify by purpose. REQUEST asks for action even if phrased as a question.
QUESTION seeks information. ACK includes gratitude. JOKE includes rhetorical humour.
UPDATE reports news. A later thanks does not cancel an unanswered request.
Questions and requests usually expect replies even if the answer is unknown.
Examples (intent, tone, reply):
""" + EXAMPLES

CONTEXT_PROMPT = """History and preferences:
{context}
Incoming:
{latest_message}
Classify only the incoming batch."""
