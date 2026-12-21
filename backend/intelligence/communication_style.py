"""Small deterministic style summary from verified outgoing messages only."""
import re


def analyze_outgoing_style(messages):
    usable = [item for item in messages
              if item.get("direction") == "outgoing" and
              (item.get("source") == "whatsapp_export" or item.get("outgoing_verified"))]
    if not usable:
        return {}
    contents = [str(item.get("content") or "") for item in usable]
    joined = " ".join(contents).casefold()
    hindi = len(re.findall(r"\b(hai|haan|kal|kya|nahi|aap)\b", joined))
    english = len(re.findall(r"\b(the|is|are|can|please|tomorrow)\b", joined))
    greetings = [text for text in contents if re.match(r"(?i)\s*(hi|hello|hey|namaste)\b", text)]
    return {
        "preferred_language": "Hinglish" if hindi and english else ("Hindi" if hindi else "English"),
        "formality": "FORMAL" if any("please" in text.casefold() for text in contents) else "INFORMAL",
        "typical_message_length": round(sum(len(text) for text in contents) / len(contents)),
        "emoji_usage": any(any(ord(char) > 0x1F000 for char in text) for text in contents),
        "greeting_patterns": sorted({text.split()[0] for text in greetings if text.split()}),
    }
