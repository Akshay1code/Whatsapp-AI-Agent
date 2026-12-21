"""Live prompt comparison on fixed synthetic inputs, no persistence or transport."""
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).parent / "quality"


def run(version):
    if version == "baseline":
        from quality.baseline.llm import analyze_message
        from quality.baseline.reply_generation import generate_reply
    else:
        from intelligence.llm import analyze_message
        from intelligence.reply_generation import generate_reply
    target = ROOT / (version + ".jsonl")
    with target.open("w", encoding="utf8") as output:
        for line in (ROOT / "heldout.jsonl").read_text(encoding="utf8").splitlines():
            row = json.loads(line)
            message = row["message"]
            context = row["history"]
            if row["profile"]:
                context += "\nPreferences:\nrelationship_type: " + row["profile"]
            start = time.perf_counter()
            result = {"id": row["id"], "draft": ""}
            try:
                analysis = analyze_message(context, message)
                result.update(analysis.model_dump())
                result["classification_s"] = time.perf_counter() - start
                if analysis.requires_reply:
                    result["draft"] = generate_reply(context, message, analysis) or ""
            except Exception as error:
                result["error"] = type(error).__name__
                if row["id"] == 1:
                    raise
            result["seconds"] = time.perf_counter() - start
            print(json.dumps(result, ensure_ascii=False), file=output, flush=True)


if __name__ == "__main__":
    assert sys.argv[1] in ("baseline", "improved")
    run(sys.argv[1])
