"""Small deterministic style summary from verified outgoing messages only."""
import re
from collections import Counter
from statistics import median

EMOJI = re.compile(r"[\U0001f000-\U0001faff\u2600-\u27bf]")
GREETING = re.compile(r"(?i)^\s*(hi|hello|hey|namaste|नमस्ते|good morning|good evening|yo)(?!\w)")
SIGNOFF = re.compile(r"(?i)(?<!\w)(thanks|thank you|regards|take care|bye|gn|good night|धन्यवाद|shukriya)[^\w]*$")


def language(text):
    words = set(re.findall("[a-z]+", text.lower()))
    roman_hindi = words.intersection("hai haan hain kal kya nahi aap bhai tu tum mujhe kaise kab milte ji theek kar bata batao milenge achha".split())
    hindi = roman_hindi or re.search("[\u0900-\u097f]", text)
    if hindi and words - roman_hindi:
        return "Hinglish"
    return "Hindi" if hindi else "English"


def analyze_outgoing_style(messages):
    usable = [item for item in messages
              if item.get("direction") == "outgoing" and
              (item.get("source") == "whatsapp_export" or item.get("outgoing_verified"))]
    if not usable:
        return {}
    from intelligence.retrieval.context_builder import redact
    contents = [item["content"].strip() for item in usable if item.get("content", "")
                and item["content"].strip() and redact(item["content"]) == item["content"]]
    if not contents:
        return {}
    counts = Counter(language(text) for text in contents)
    def phrases(pattern):
        return dict(Counter(match[1].lower() for text in contents
                            if (match := pattern.search(text))).most_common(5))
    greetings = phrases(GREETING)
    joined = " ".join(contents).casefold()
    return {
        "samples": len(contents),
        "language_mix": {key: round(100 * counts[key] / len(contents), 1)
                         for key in ("English", "Hindi", "Hinglish")},
        "preferred_language": counts.most_common(1)[0][0],
        "formality": "FORMAL" if any("please" in text.casefold() for text in contents) else "INFORMAL",
        "typical_message_length": round(median(map(len, contents))),
        "emoji_usage": bool(EMOJI.search(joined)),
        "emoji_percent": round(100 * sum(bool(EMOJI.search(t)) for t in contents) / len(contents)),
        "punctuation": dict(Counter(re.findall(r"[.!?।,…]", joined))),
        "greeting_patterns": list(greetings), "greetings": greetings, "signoffs": phrases(SIGNOFF),
    }
