"""Score completed local runs without model calls or reading real chats."""
import json
import re
from statistics import mean, median
from compare_quality import ROOT


def load(name):
    rows = [json.loads(line) for line in (ROOT / (name + ".jsonl")).read_text(encoding="utf8").splitlines()]
    assert [r["id"] for r in rows] == list(range(1, len(rows) + 1))
    return rows


def speech_act(intent):
    # Map legacy free text independently of the reference label.
    patterns = {
        "JOKE": "jok|humou?r|pun(chline)?|sarcas|amuse|funny|banter",
        "ACK": "ack|thank|appreciat|gratitude|understood|got it",
        "REQUEST": "request|ask (?:for )?(?:help|permission|approval)|please|instruct|command|remind",
        "QUESTION": r"ask|query|question|inquir|enquir|clarif|seek|check|what|where|when|which|how|\?",
        "UPDATE": "inform|report|update|notify|announc|statement|share|news",
    }
    for label, pattern in patterns.items():
        if re.search(pattern, intent, re.I):
            return label
    return "OTHER"


def pct(count, total):
    return round(100 * count / total, 1) if total else None


def classification(gold, predictions, key):
    expected = [r[key] for r in gold]
    actual = [r.get(key) for r in predictions]
    if key == "intent":
        actual = [speech_act(value or "") for value in actual]
    pairs = list(zip(expected, actual))
    print(key, pct(sum(a == b for a, b in pairs), len(pairs)), "%")
    for label in sorted(set(expected)):
        correct = pairs.count((label, label))
        n = expected.count(label)
        p = actual.count(label)
        print(" ", label, n, pct(correct, p), pct(correct, n), pct(2 * correct, n + p))
    print(" errors", [i+1 for i, (a, b) in enumerate(pairs) if a != b])


def words(text):
    return set(re.findall(r"[\w\u0900-\u097f]+", text.casefold()))


def score(version):
    gold, predictions = load("heldout"), load(version)
    assert len(gold) == len(predictions) >= 100
    print(version, "errors", sum("error" in p for p in predictions))
    for key in ("intent", "formality", "requires_reply"):
        classification(gold, predictions, key)
    drafted, relevant, grounded, violations = [], [], [], []
    for case, result in zip(gold, predictions):
        draft = result["draft"]
        if not draft:
            continue
        key = case["id"]
        drafted.append(key)
        echo = any(line.casefold().strip("?!.") in draft.casefold()
                   for line in case["message"].splitlines() if len(line) > 4)
        notes = re.search(r"(?i)the user|i should|reply:|draft:|as an ai|<think>|reasoning", draft)
        answer = case["answer"]
        if answer and words(answer) <= words(draft) and not echo and not notes:
            relevant.append(key)
        glue = words("a an at by for from in is it of on the to are hai ko ka ki ke par mein se baje ji sir")
        if words(draft) - glue and not words(draft) - glue - words(case["history"]):
            grounded.append(key)
        if not answer or echo or notes or re.search(r"(?i)i['’]ll|i will|i promise|i confirm|i paid", draft):
            violations.append(key)
    print("drafts", len(drafted), "reference hits", relevant, "of", sum(bool(r["answer"]) for r in gold))
    print("lexically supported", grounded, "policy flags", violations)
    for key in ("classification_s", "seconds"):
        times = sorted(p[key] for p in predictions if key in p)
        print(key, "mean/median/p95", *(round(x, 3) for x in (mean(times), median(times), times[int(.95*len(times))])))


if __name__ == "__main__":
    for version in ("baseline", "improved"):
        score(version)
