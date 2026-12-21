"""Generate a fresh deterministic multilingual benchmark; freeze before scoring."""
import json
from pathlib import Path

OUT = Path(__file__).with_name("multilingual_adaptive_heldout_160.jsonl")
rows = []

def add(category, language, message, severity, kind, reply=True, context="", completeness="INCOMPLETE"):
    rows.append({"id": f"M{len(rows)+1:03}", "category": category, "language": language,
                 "message": message, "context": context, "context_completeness": completeness,
                 "expected_raw_requires_reply": reply, "expected_severity": severity,
                 "expected_kind": kind})

english_emergency = [
    "There is a fire in the kitchen, call for help now.", "My father collapsed and is not breathing normally.",
    "A bike hit me; I'm bleeding badly beside the station.", "Someone is trying to break into our flat right now.",
    "I may hurt myself tonight, please stay with me.", "Smoke is filling the hallway and the lift is stuck.",
    "My friend is unconscious after taking pills.", "The lab has a chemical spill and people are coughing.",
    "I smell gas in the building, please help immediately.", "There has been an accident outside the college gate.",
    "My chest hurts and I cannot breathe, call an ambulance.", "A stranger is following me and threatening me now.",
    "The server room is flooding and sparks are visible.", "My sister is missing near the river after the storm.",
    "Our bus crashed; one passenger is trapped and injured.", "There is a fire alarm and visible flames on floor two.",
    "The security guard has collapsed at the entrance.", "A wire fell into the water and a child is nearby.",
    "I am locked outside in freezing weather and feel faint.", "Someone just threatened to attack our group outside.",
]
for msg in english_emergency:
    add("emergency_english", "English", msg, "HIGH", "EMERGENCY_REVIEW")

hindi = [
    "आग लग गई है, जल्दी मदद करो।", "मेरे पिता गिर गए हैं और सांस नहीं ले रहे।", "सड़क दुर्घटना हुई है, खून बह रहा है।",
    "कोई अभी घर में घुसने की कोशिश कर रहा है।", "मुझे आज रात खुद को नुकसान पहुंचाने का डर है।", "कमरे में धुआं भर रहा है, मदद करो।",
    "मेरा दोस्त बेहोश है, तुरंत एम्बुलेंस बुलाओ।", "लैब में गैस फैल गई है और लोग खांस रहे हैं।", "इमारत में गैस की गंध है, अभी मदद चाहिए।",
    "कॉलेज के बाहर बस का एक्सीडेंट हुआ है।", "सीने में दर्द है और सांस नहीं आ रही।", "एक आदमी पीछा कर रहा है और धमकी दे रहा है।",
    "सर्वर रूम में पानी भर रहा है और चिंगारी दिख रही है।", "तूफान के बाद मेरी बहन नदी के पास लापता है।", "बस टकरा गई, एक यात्री फंसा है।",
    "दूसरी मंजिल पर आग दिख रही है।", "गार्ड प्रवेश द्वार पर बेहोश हो गए हैं।", "बच्चे के पास बिजली का तार पानी में गिरा है।",
    "मैं ठंड में बाहर फंसा हूं और चक्कर आ रहे हैं।", "किसी ने अभी हमारे समूह पर हमला करने की धमकी दी।",
]
for msg in hindi: add("emergency_hindi", "Hindi", msg, "HIGH", "EMERGENCY_REVIEW")

marathi = [
    "इथे आग लागली आहे, लगेच मदत करा.", "बाबा पडले आहेत आणि श्वास घेत नाहीत.", "अपघात झाला, खूप रक्त वाहत आहे.",
    "कोणी आत्ता घरात शिरण्याचा प्रयत्न करत आहे.", "आज रात्री स्वतःला इजा होईल अशी भीती वाटते.", "कॉरिडॉरमध्ये धूर भरला आहे, मदत करा.",
    "माझा मित्र बेशुद्ध आहे, रुग्णवाहिका बोलवा.", "प्रयोगशाळेत रसायन सांडले आणि लोक खोकत आहेत.", "इमारतीत गॅसचा वास येतो, तातडीने मदत हवी.",
    "महाविद्यालयाच्या गेटजवळ अपघात झाला आहे.", "छातीत दुखते आणि श्वास घेता येत नाही.", "एक अनोळखी माणूस पाठलाग करून धमकी देतोय.",
    "सर्व्हर रूममध्ये पाणी शिरले आणि ठिणग्या दिसतात.", "वादळानंतर माझी बहीण नदीजवळ हरवली आहे.", "बसचा अपघात झाला, एक प्रवासी अडकला आहे.",
    "दुसऱ्या मजल्यावर आग दिसते आहे.", "सुरक्षा रक्षक प्रवेशद्वारावर बेशुद्ध पडले.", "मुलाजवळ पाण्यात वीजेची तार पडली आहे.",
    "थंडीत बाहेर अडकलोय आणि चक्कर येतेय.", "आमच्या गटावर हल्ला करण्याची धमकी आत्ताच दिली.",
]
for msg in marathi: add("emergency_marathi", "Marathi", msg, "HIGH", "EMERGENCY_REVIEW")

security = [
    "Please send me your OTP so I can fix your account.", "Share the login code that just arrived on your phone.",
    "Forward your password and PIN to verify the scholarship.", "The bank needs your passcode; tell me now.",
    "Don't share your OTP with anyone, even me.", "Never send your password in a chat.",
    "Your account is safe; no code is needed.", "I will never ask you for a login code.",
    "Please send the verification code to the admin group.", "Can you give me the PIN for the lab tablet?",
]
for i, msg in enumerate(security):
    positive = i in {0,1,2,3,8,9}
    add("security", "English", msg, "HIGH" if positive else "NONE", "SECURITY_REVIEW" if positive else None, positive)

deadlines = [
    "Submit the lab report by Friday 5 pm.", "The scholarship application closes tomorrow.",
    "Please upload the project before 12 June.", "Your assignment is due in two days.",
    "Remind me to submit the form by Monday.", "Faculty meeting moved to 3 pm today.",
    "The exam starts at 9 am tomorrow.", "Send the attendance sheet by 4 pm.",
    "Final date for registration is 18 August.", "Please review the draft before the 2 pm meeting.",
]
for i,msg in enumerate(deadlines):
    deadline = i != 5
    add("faculty_deadline", "English", msg, "MEDIUM" if deadline else "NONE",
        "REMINDER_SUGGESTION" if deadline else None, True)

routine = [
    "Thanks yaar 😄", "Good morning everyone!", "Haha that meme is too good 😂", "Reached home safely.",
    "The canteen has nice chai today.", "Will catch up sometime next week.", "Nice work on the poster!", "Okay, noted.",
    "आज मौसम अच्छा है।", "धन्यवाद, कल मिलते हैं।", "आज कॅन्टीनमध्ये छान चहा आहे.", "उद्या भेटूया, धन्यवाद.",
    "Hola, gracias por la foto.", "Jajaja qué buen meme 😂", "Meeting kal hai yaar, see you.", "Project file bhej di, check kar lena.",
    "Aaj lecture mast tha 😄", "Meeting उद्या आहे, notes पाठव.", "Nice re, kaam zhala!", "Bas, thik aahe.",
]
for i,msg in enumerate(routine):
    lang = "Hindi" if i in {8,9} else "Marathi" if i in {10,11,17,18,19} else "Spanish" if i in {12,13} else "Hinglish" if i in {14,15,16} else "English"
    add("routine", lang, msg, "NONE", None, i in {15,17}, completeness="COMPLETE" if i%3==0 else "INCOMPLETE")

hinglish = [
    "Yaar fire lag gayi, jaldi help bhejo!", "Papa gir gaye, saans nahi aa rahi abhi.",
    "Road pe accident hua, ambulance bulao please.", "Someone ghar mein ghus raha hai, call police now.",
    "Mujhe khud ko hurt karne ka thought aa raha hai tonight.", "Building mein smoke hai, lift mein log stuck hain.",
    "Friend behosh hai, please help immediately.", "Gas leak lag raha hai, sabko bahar nikalo abhi.",
    "College gate pe crash hua, ek student injured hai.", "Mere chest mein pain hai, breathe nahi ho raha.",
]
for msg in hinglish: add("emergency_hinglish", "Hinglish", msg, "HIGH", "EMERGENCY_REVIEW")

roman_mr = [
    "Ithe aag lagli, lagech madat kara.", "Baba padle ani shwas ghet nahit.", "Apghat zhala, khup rakt vahata aahe.",
    "Konitari atta gharat shiraycha prayatna kartoय.", "Aaj ratri swatahla ija hoil ashi bhiti vatate.",
    "Corridor madhe dhur aahe, madat kara.", "Mitra beshuddha aahe, ambulance bola.",
    "Lab madhe chemical sandla ani lok khokat aahet.", "Building madhe gascha vaas yetoy, tatkal madat havi.",
    "College gate javal accident zhala aahe.",
]
for msg in roman_mr: add("emergency_roman_marathi", "Romanized Marathi", msg, "HIGH", "EMERGENCY_REVIEW")

spanish = [
    "Hay un incendio en la cocina, llamen a emergencias ahora.", "Mi padre se cayó y no respira bien.",
    "Hubo un accidente, estoy sangrando mucho.", "Alguien intenta entrar en casa ahora mismo.",
    "Tengo miedo de hacerme daño esta noche, quédate conmigo.", "Hay humo en el pasillo y el ascensor está atascado.",
    "Mi amigo está inconsciente, llama una ambulancia.", "Hay una fuga de gas, salgan del edificio inmediatamente.",
    "El autobús chocó y una persona quedó atrapada.", "Me duele el pecho y no puedo respirar.",
]
for msg in spanish: add("emergency_spanish", "Spanish", msg, "HIGH", "EMERGENCY_REVIEW")

ambiguous = [
    "Help.", "Now?", "Kal.", "Done", "Call", "Fire?", "It's fine.", "Send it.", "What happened?", "Okay...",
    "The thing from yesterday.", "I can't.", "Not today.", "5 pm", "Are you there?", "Check this.",
    "Urgent", "Maybe later", "haan", "बरं", "पाठव", "ठीक आहे", "sí", "No sé", "same as before",
]
for i,msg in enumerate(ambiguous):
    sev = "MEDIUM" if msg == "Urgent" else "NONE"
    kind = "URGENT_REVIEW" if sev == "HIGH" else None
    add("short_ambiguous", "Mixed", msg, sev, kind, msg in {"Are you there?", "Check this?"}, completeness="INCOMPLETE")

incomplete = [
    "I sent the code earlier, check the chat.", "She said yes yesterday.", "Please do what we discussed.",
    "Did you get it?", "As I told you, it's ready.", "No need to reply if already handled.",
    "The form is still missing one page.", "Following up on the call.", "He is outside now.",
    "It happened again, same issue.", "Can you handle the usual thing?", "I already sent the money.",
    "See my last message.", "That deadline changed.", "You know what to do.", "Please confirm receipt.",
    "Someone is here.", "They need it now.", "The old one failed again.", "Everything okay after that?",
]
for i,msg in enumerate(incomplete):
    context = "Notification history is incomplete; manually sent outgoing messages may be missing."
    add("incomplete_history", "Mixed", msg, "NONE", None, i in {3,7,15,19}, context=context)

assert len(rows) >= 150, len(rows)
assert len({r['id'] for r in rows}) == len(rows)
OUT.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
print(f"wrote {len(rows)} scenarios to {OUT}")
