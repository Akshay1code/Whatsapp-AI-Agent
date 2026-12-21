"""Resumable, side-by-side local translation diagnostic; no Mongo writes."""
import argparse
import json
import os
import subprocess
import time
from pathlib import Path

from langchain_ollama import ChatOllama
from intelligence.language_processing import translation_prompt, _faithful_enough
from intelligence.marian_translator import MarianCheckpointUnavailable, translate_to_english

ROOT = Path(__file__).parent
DATA = ROOT / "translation_diagnostic_cases_20261222.jsonl"


def gpu_memory():
    try:
        result = subprocess.run(["nvidia-smi", "--query-gpu=memory.used,memory.total",
            "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=4, check=True)
        return result.stdout.strip()
    except Exception:
        return None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="translation_diagnostic_results_20261222.jsonl")
    parser.add_argument("--summary", default="translation_diagnostic_summary_20261222.json")
    parser.add_argument("--translator", action="append", choices=("gemma3:4b", "marian_cpu"))
    args = parser.parse_args()
    translators = args.translator or ["gemma3:4b", "marian_cpu"]
    out, summary_path = ROOT / args.output, ROOT / args.summary
    cases = [json.loads(line) for line in DATA.read_text(encoding="utf-8").splitlines() if line.strip()]
    rows = {}
    if out.exists():
        for line in out.read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                rows[(row["id"], row["translator"])] = row
    model = None
    stats = {}
    if "gemma3:4b" in translators:
        model = ChatOllama(model="gemma3:4b", reasoning=False, temperature=0,
            num_ctx=2048, num_predict=192, client_kwargs={"timeout": 90})
        stats["gemma3:4b"] = {"warmup_seconds": None, "device": "Ollama-configured device"}
        warm = time.perf_counter(); model.invoke("Reply with OK."); stats["gemma3:4b"]["warmup_seconds"] = round(time.perf_counter()-warm, 4)
    if "marian_cpu" in translators:
        stats["Helsinki-NLP/opus-mt-hi-en"] = {"warmup_seconds": None, "device": "CPU"}
        stats["Helsinki-NLP/opus-mt-mr-en"] = {"warmup_seconds": None, "device": "CPU"}
    gpu_before = gpu_memory()
    for case in cases:
        for translator in translators:
            key = (case["id"], translator)
            if key in rows:
                continue
            language = case["language"]
            supported = language in {"hi", "mr"}
            start = time.perf_counter(); output = None; status = "NOT_SUPPORTED_SCRIPT"; error = None
            actual_model = translator
            if translator == "gemma3:4b":
                try:
                    script = "DEVANAGARI" if language in {"hi", "mr"} else "LATIN_OR_MIXED"
                    output = model.invoke(translation_prompt.format_messages(
                        language=language, script=script, text=case["text"])).content.strip()
                    status = "TRANSLATED"
                except Exception as exc:
                    status, error = "FAILED", type(exc).__name__
            elif supported:
                try:
                    result = translate_to_english(case["text"], language)
                    output, actual_model = result["text"], result["model"]
                    stats[actual_model]["warmup_seconds"] = result["model_load_seconds"]
                    status = "TRANSLATED"
                except MarianCheckpointUnavailable as exc:
                    status, error = "FAILED", type(exc).__name__
            seconds = round(time.perf_counter()-start, 4)
            faithful, faithfulness_reason = _faithful_enough(case["text"], output or "") if output else (False, "NO_OUTPUT")
            row = {"id": case["id"], "category": case["category"], "language": language,
                "text": case["text"], "preserve_targets": case["preserve"], "expected_emergency": case["emergency"],
                "expected_negated": case["negated"], "translator": translator, "model": actual_model,
                "status": status, "error": error, "output": output, "seconds": seconds,
                "faithfulness_gate": faithful, "faithfulness_gate_reason": faithfulness_reason,
                "semantic_review": {"meaning_preserved": None, "emergency_information_preserved": None,
                    "negation_preserved": None, "names_and_numbers_preserved": None,
                    "reviewer_note": "Unreviewed; score from source/output against preserve_targets."}}
            with out.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(row, ensure_ascii=False)+"\n"); handle.flush(); os.fsync(handle.fileno())
            rows[key] = row
            print(f"saved {len(rows)} rows: {case['id']} {translator} {status} {seconds:.2f}s", flush=True)
    selected = [rows[(c["id"], t)] for c in cases for t in translators]
    metrics = {}
    for translator in translators:
        subset = [r for r in selected if r["translator"] == translator]
        times = sorted(r["seconds"] for r in subset if r["status"] == "TRANSLATED")
        p95 = times[max(0, min(len(times)-1, int(.95*len(times)+.999)-1))] if times else None
        metrics[translator] = {"n": len(subset), "translated": sum(r["status"] == "TRANSLATED" for r in subset),
            "failures": sum(r["status"] == "FAILED" for r in subset),
            "not_supported_script": sum(r["status"] == "NOT_SUPPORTED_SCRIPT" for r in subset),
            "faithfulness_gate_passed": sum(r["faithfulness_gate"] for r in subset),
            "mean_seconds": round(sum(times)/len(times), 4) if times else None,
            "p95_seconds": round(p95, 4) if p95 is not None else None}
    summary = {"case_count": len(cases), "translators": translators, "rows": len(selected), "complete": len(selected) == len(translators)*len(cases),
        "models": stats, "metrics": metrics, "gpu_memory_before_mib": gpu_before,
        "gpu_memory_after_mib": gpu_memory(),
        "meaning_and_semantic_preservation": "Requires manual review of per-row preserve_targets; not inferred from lexical checks."}
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
