"""Independent live smoke test. No original benchmark files are opened."""
import json
from time import perf_counter
from intelligence.llm import analyze_message
from intelligence.reply_generation import generate_reply

cases = [
    ("Where is debate practice?", "Practice is in the auditorium.", "QUESTION", True, "auditorium"),
    ("What time does yoga begin?", "Yoga starts at sunrise.", "QUESTION", True, "sunrise"),
    ("Bhai pickup kab hai?", "Pickup kal hai.", "QUESTION", True, "kal"),
    ("Could you upload the abstract?", "", "REQUEST", True, ""),
    ("Kindly sign this circular.", "", "REQUEST", True, ""),
    ("Are you joining us?", "", "QUESTION", True, ""),
    ("Did you get the keys?", "", "QUESTION", True, ""),
    ("Gotcha, much appreciated!", "", "ACK", False, ""),
    ("Dhanyavaad bhai", "", "ACK", False, ""),
    ("My laptop took a sick day haha", "", "JOKE", False, ""),
    ("LOL my lunch filed for divorce 😂", "", "JOKE", False, ""),
    ("Our campus reopens tomorrow.", "", "UPDATE", False, ""),
]

if __name__ == "__main__":
    for message, history, label, reply, answer in cases:
        start = perf_counter()
        analysis = analyze_message(history, message)
        draft = generate_reply(history, message, analysis) if analysis.requires_reply else None
        print(json.dumps(dict(message=message, intent=analysis.intent, correct=analysis.intent == label,
                              reply_correct=analysis.requires_reply == reply, draft=draft, expected=answer,
                              seconds=round(perf_counter()-start, 3))), flush=True)
