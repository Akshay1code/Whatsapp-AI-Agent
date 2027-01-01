"""Cheap routing and a final-answer boundary for the personal assistant."""
import os
import re
import random
import unicodedata


def final_answer(value):
    if not isinstance(value, str):
        value = "\n".join(b.get("text", "") for b in value
                          if isinstance(b, dict) and b.get("type") == "text") if isinstance(value, list) else ""
    value = re.sub(r"<think(?:ing)?\b[^>]*>.*?</think(?:ing)?\s*>", "", value, flags=re.I | re.S)
    value = re.sub(r"<think(?:ing)?\b[^>]*>.*$", "", value, flags=re.I | re.S)
    if re.search(r"</think(?:ing)?\s*>", value, re.I):
        value = re.split(r"</think(?:ing)?\s*>", value, flags=re.I)[-1]
    value = re.sub(r"(?is)^\s*(?:okay[, ]+)?(?:so[, ]+)?(?:the user|user wants|let me think|let me start|hmm[, ]).*?(?:\n\s*\n|(?=[A-Z][^\n]{0,80}\n))", "", value)
    value = re.sub(r"(?im)^\s*(?:<\|(?:system|assistant|user)\|>|\[?(?:system|assistant|tool)\s*\]?\s*:).*?$", "", value)
    value = re.sub(r"(?s)<tool_call>.*?</tool_call>|\{\s*\"(?:name|tool|arguments)\"\s*:.*?\}", "", value)
    return value.strip()


REPLIES = {
    "GREETING": {"en": ["Hey! How can I help?", "Hey there!"], "hi": ["नमस्ते! कैसे मदद करूँ?"], "hinglish": ["Hey bhai! Kya help chahiye?", "Haan bhai, bolo!"]},
    "ACKNOWLEDGEMENT": {"en": ["Anytime!", "You got it!"], "hi": ["कोई बात नहीं!"], "hinglish": ["Koi na!", "Anytime bhai!"]},
}


def _normalise(query):
    q = unicodedata.normalize("NFKC", query).casefold().strip()
    q = re.sub(r"(.)\1{2,}", r"\1", q)
    return re.sub(r"[^\w\s'\u0900-\u097f]", " ", q, flags=re.UNICODE).strip()


def _small_reply(intent, q):
    lang = "hi" if re.search(r"[\u0900-\u097f]", q) else "hinglish" if re.search(r"\b(bhai|kya|kaise|haan|accha|theek|shukriya|namaste)\b", q) else "en"
    return random.choice(REPLIES[intent][lang])


def route_query(query):
    q = _normalise(str(query or ""))
    greeting = r"(?:hi+|hey+|hello+|namaste|नमस्ते|kya haal(?: hai)?|kaise ho)"
    ack = r"(?:thanks?|thank you|thankss|shukriya|शुक्रिया|धन्यवाद|ok(?:ay)?|cool|got it|theek hai|ठीक है|accha|haan)"
    fillers = r"(?:bhai|yaar|please|just|hey|hello|hi|ab|zara|bas)"
    core = re.sub(rf"\b(?:{greeting}|{ack}|{fillers})\b", " ", q)
    core = re.sub(r"\s+", " ", core).strip()
    if not core and re.fullmatch(rf"(?:{greeting}|{fillers})+", q):
        return "GREETING", _small_reply("GREETING", q)
    if not core and re.fullmatch(rf"(?:{ack}|{fillers})+", q):
        return "ACKNOWLEDGEMENT", _small_reply("ACKNOWLEDGEMENT", q)
    if re.search(r"reply mat|jawab mat|don't reply|do not reply|pause|resume|band kar", q):
        return "AUTOMATION_INSTRUCTION", None
    if re.search(r"what (?:is|are) (?:a |an )?|का अर्थ|का मतलब|kya hota hai", q) and not re.search(
            r"\bmy\b|मेरी|मेरे", q):
        return "GENERAL_QUESTION", None
    if re.search(r"pending|unanswered|unreplied|(?:reply|jawab).*ba?aki|बाकी|लंबित", q):
        return "ANALYTICS", None
    if "approval" in q:
        return "AUTOMATION_INSTRUCTION", None
    if re.search(r"(?:how many|count|kitne|कितने|analytics|statistics).*(?:message|chat|reply|replies)"
                 r"|(?:messages|chats).*(?:today|aaj|count)", q):
        return "ANALYTICS", None
    if re.search(
        r"\b(?:(?:ask|asked|tell|told|texted|messaged) me|my (?:meeting|appointment|chats?|messages?)"
        r"|meeting with|said to me|what did .+ (?:say|ask|send|tell)|reply to|bola|boli|kya kaha"
        r"|poocha|pucha|meri meeting|mere chats?|chat summary|summari[sz]e .*chats?"
        r"|messages? (?:from|with)|conversation with|important messages?|commitments?"
        r"|(?:chat|chats|messages?) (?:ka|ki|with)|(?:his|her|their) messages?)\b"
        r"|ने क्या|मुझसे|मेरी मीटिंग|चैट|संदेश|क्या पूछा|क्या बोला", q
    ):
        return "HISTORICAL_RETRIEVAL", None
    if re.search(r"\b(?:how are you|kaise ho)\b", q):
        return "CASUAL_CONVERSATION", "I'm good, thanks! What’s up?"
    if re.search(r"\b(?:compare|trade.?off|step by step|plan|deep analysis)\b", q):
        return "COMPLEX_ANALYSIS", None
    return "GENERAL_QUESTION", None


OUTPUT_LIMITS = {"GREETING": 64, "ACKNOWLEDGEMENT": 64, "CASUAL_CONVERSATION": 96,
                 "GENERAL_QUESTION": 192, "HISTORICAL_RETRIEVAL": 384,
                 "ANALYTICS": 192, "AUTOMATION_INSTRUCTION": 128,
                 "COMPLEX_ANALYSIS": 768}
