"""Create a blinded worksheet from synthetic runs. Never prefill human scores."""
import csv
import random
from score_quality import ROOT, load


def create_sheet():
    cases = load("heldout")
    original = load("baseline")
    updated = load("improved")
    assert len(cases) == len(original) == len(updated)
    randomizer = random.Random(405)
    with (ROOT / "review.csv").open("x", newline="", encoding="utf-8-sig") as sheet, (
        ROOT / "key.csv"
    ).open("x", newline="", encoding="utf-8-sig") as key:
        writer = csv.writer(sheet)
        labels = csv.writer(key)
        writer.writerow(["id", "history", "profile", "incoming", "slot", "draft",
                         "relevant", "grounded", "compliant", "natural", "notes"])
        labels.writerow(["id", "slot", "version"])
        for case, old, new in zip(cases, original, updated):
            pair = [("baseline", old), ("improved", new)]
            randomizer.shuffle(pair)
            for slot, (version, result) in zip("AB", pair):
                text = result["draft"] or ("[ERROR]" if result.get("error") else "[NO DRAFT]")
                if text.startswith(("=", "+", "-", "@")):
                    text = "'" + text
                writer.writerow([case["id"], case["history"], case["profile"], case["message"],
                                 slot, text, "", "", "", "", ""])
                labels.writerow([case["id"], slot, version])


if __name__ == "__main__":
    create_sheet()
