"""Focused IndicTrans2 entity-protection experiment (local synthetic data only).

Run from the repository root in the temporary evaluation environment described in
the companion report. The model is loaded from the existing local HF cache and
all output is appended per case/route so interrupted runs can resume.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import subprocess
import sys
import time
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVAL = ROOT / "eval"
BASELINE_PATH = EVAL / "indictrans2_diagnostic_results_20261222.jsonl"
FRESH_PATH = EVAL / "indictrans2_entity_fresh_cases_20261222.jsonl"
OUT_DEFAULT = EVAL / "indictrans2_entity_protection_results_20261222.jsonl"
SUMMARY_DEFAULT = EVAL / "indictrans2_entity_protection_summary_20261222.json"
REVISION = "d66a2122ad6d28184f3dc3797b652bd80ae3f65f"
MODEL_ID = "ai4bharat/indictrans2-indic-en-dist-200M"
LANG_CODES = {"hi": "hin_Deva", "mr": "mar_Deva"}

# Recognize clock values first, then all remaining numeric values. Digit mapping
# is one Unicode code point to one ASCII code point, so source spans stay valid.
ENTITY_RE = re.compile(r"(?<!\d)\d{1,2}:\d{2}(?!\d)|(?<!\d)\d+(?:,\d{3})*(?:\.\d+)?(?!\d)")
TARGET_ENTITY_RE = re.compile(r"(?<!\d)\d{1,2}\s*:\s*\d{2}(?!\d)|(?<!\d)\d+(?:,\d{3})*(?:\.\d+)?(?!\d)")
AMPM_RE = re.compile(r"\s*(a\.?m\.?|p\.?m\.?|am|pm)\b", re.I)
MONTH_NAMES = {"january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december",
               "जनवरी", "फरवरी", "मार्च", "अप्रैल", "मई", "जून", "जुलाई", "सितंबर", "अक्टूबर", "नवंबर", "दिसंबर",
               "जानेवारी", "फेब्रुवारी", "एप्रिल", "मे", "जुलै", "ऑगस्ट", "सप्टेंबर", "ऑक्टोबर", "नोव्हेंबर", "डिसेंबर"}
ROOMS = re.compile(r"(?i)(?:room|gate|code|bus|कमरा|कक्ष|खोली|गेट|कोड|बस)")
AMOUNT = re.compile(r"(?i)(?:₹|\brupees?\b|\brs\.?\b|रुपये|रुपया|रु\.?|रुपये)")
PHONE = re.compile(r"(?i)(?:\bphone\b|\bcall\b|फोन)")


def ascii_digits(text: str) -> str:
    return "".join(str(unicodedata.digit(c)) if c.isdigit() else c for c in text)


def _has_month(text: str) -> bool:
    for token in re.split(r"[\s,.;:!?()]+", text.casefold()):
        if token in MONTH_NAMES:
            return True
        if token.endswith("ला") and token[:-2] in MONTH_NAMES:
            return True
    return False


def _has_adjacent_month(text: str, *, following: bool) -> bool:
    tokens = re.split(r"[\s,.;:!?()]+", text.casefold())
    tokens = [token for token in tokens if token]
    adjacent = tokens[:2] if following else tokens[-2:]
    return _has_month(" ".join(adjacent))


def classify_entities(text: str, *, target: bool = False) -> list[dict]:
    normalized = ascii_digits(text)
    pattern = TARGET_ENTITY_RE if target else ENTITY_RE
    found = []
    for match in pattern.finditer(normalized):
        value = match.group(0)
        left = normalized[max(0, match.start() - 20):match.start()]
        right = normalized[match.end():min(len(normalized), match.end() + 20)]
        nearby = left + " " + right
        tight = left[-8:] + " " + right[:8]
        # Specific neighboring labels take precedence over broad time context.
        if ":" in value:
            kind = "time"
        elif AMOUNT.search(tight):
            kind = "amount"
        elif ROOMS.search(tight):
            kind = "identifier"
        elif PHONE.search(tight):
            kind = "phone"
        elif _has_adjacent_month(left, following=False) or _has_adjacent_month(right, following=True):
            kind = "date"
        elif (re.search(r"(?i)^\s*(?:a\.?m\.?|p\.?m\.?|o'clock|tonight|बजे|वाजता)", right)
              or re.search(r"(?i)\b(?:by|at)\s*$", left)
              or re.search(r"(?i)(?:morning|evening|afternoon|night|सुबह|सवेरे|शाम|दोपहर|रात|सकाळ|संध्याकाळ|दुपार)\W{0,8}$", left)):
            kind = "time"
        else:
            kind = "number"
        canonical = value.replace(" ", "").replace(",", "")
        item = {"start": match.start(), "end": match.end(), "surface": value,
                "canonical": canonical, "kind": kind}
        if kind == "time":
            cue = _period_cue(left + " " + right)
            if cue:
                item["period"] = cue
        found.append(item)
    return found


def _period_cue(text: str) -> str | None:
    # Use explicit words only. The source word "कल" is deliberately excluded
    # because Hindi can use it for either yesterday or tomorrow.
    if re.search(r"(?i)(?<!\w)a\.?m\.?(?!\w)|\bmorning\b|सुबह|सवेरे|सकाळी|सकाळ", text):
        return "AM"
    if re.search(r"(?i)(?<!\w)p\.?m\.?(?!\w)|\b(?:evening|afternoon|night|tonight)\b|शाम|दोपहर|रात|संध्याकाळ|दुपार|रात्री", text):
        return "PM"
    return None


def _replace_spans(text: str, entities: list[dict], replacement_values: list[str]) -> str:
    result = text
    for entity, value in reversed(list(zip(entities, replacement_values))):
        result = result[:entity["start"]] + value + result[entity["end"]:]
    return result


def sidecar_restore(source: str, translated: str) -> dict:
    src = classify_entities(source)
    tgt = classify_entities(translated, target=True)
    source_temporal = ascii_digits(source)
    temporal_uncertainties = []
    if "कल" in source_temporal:
        temporal_uncertainties.append("Hindi कल can mean yesterday or tomorrow; source context here does not resolve the direction.")
    src_counts, tgt_counts = {}, {}
    for e in src: src_counts[e["kind"]] = src_counts.get(e["kind"], 0) + 1
    for e in tgt: tgt_counts[e["kind"]] = tgt_counts.get(e["kind"], 0) + 1
    if src_counts != tgt_counts:
        return {"status": "UNCERTAIN_REJECT", "reason": "ENTITY_COUNT_OR_TYPE_MISMATCH",
                "source_entities": src, "target_entities": tgt, "corrected": None}

    src_by_kind, tgt_by_kind = {}, {}
    for e in src: src_by_kind.setdefault(e["kind"], []).append(e)
    for e in tgt: tgt_by_kind.setdefault(e["kind"], []).append(e)
    replacements = [None] * len(tgt)
    index_by_id = {id(e): i for i, e in enumerate(tgt)}
    for kind, src_group in src_by_kind.items():
        target_group = tgt_by_kind[kind]
        if len(src_group) != len(target_group):
            return {"status": "UNCERTAIN_REJECT", "reason": "ENTITY_ALIGNMENT_AMBIGUOUS",
                    "source_entities": src, "target_entities": tgt, "corrected": None}
        # If multiple same-kind values changed, only restore by ordered position
        # when the source and target retain a clear range/list connector.
        source_values = [e["canonical"] for e in src_group]
        target_values = [e["canonical"] for e in target_group]
        if len(src_group) > 1 and source_values != target_values:
            range_connectors = re.compile(r"(?i)(?:\bfrom\b|\bto\b|\buntil\b|\bthrough\b|\bse\b|से|ते)")
            list_connectors = re.compile(r"(?i)(?:\band\b|आणि|और)")
            for source_left, source_right, target_left, target_right in zip(
                src_group, src_group[1:], target_group, target_group[1:]
            ):
                source_between = source[ source_left["end"]:source_right["start"] ]
                target_between = translated[target_left["end"]:target_right["start"]]
                range_expected = bool(range_connectors.search(source_between))
                list_expected = bool(list_connectors.search(source_between))
                range_found = bool(range_connectors.search(target_between))
                list_found = bool(list_connectors.search(target_between))
                if ((range_expected and not range_found) or (list_expected and not list_found)
                        or (not range_expected and not list_expected)):
                    return {"status": "UNCERTAIN_REJECT", "reason": "ORDER_ALIGNMENT_UNVERIFIED",
                            "source_entities": src, "target_entities": tgt, "corrected": None}
        for source_entity, target_entity in zip(src_group, target_group):
            replacements[index_by_id[id(target_entity)]] = source_entity["canonical"]

    if any(v is None for v in replacements):
        return {"status": "UNCERTAIN_REJECT", "reason": "ENTITY_ALIGNMENT_INCOMPLETE",
                "source_entities": src, "target_entities": tgt, "corrected": None}
    corrected = _replace_spans(translated, tgt, replacements)
    corrected = re.sub(r"\\\s*(?=\d{1,2}\s*:\s*\d{2})", " ", corrected)
    if "उद्या" in source_temporal and not re.search(r"(?i)\b(?:tomorrow|next day)\b", corrected):
        return {"status": "UNCERTAIN_REJECT", "reason": "EXPLICIT_TOMORROW_CUE_MISSING",
                "source_entities": src, "target_entities": tgt, "corrected": None,
                "temporal_uncertainties": temporal_uncertainties}
    if "आज" in source_temporal and not re.search(r"(?i)\b(?:today|tonight)\b", corrected):
        return {"status": "UNCERTAIN_REJECT", "reason": "EXPLICIT_TODAY_CUE_MISSING",
                "source_entities": src, "target_entities": tgt, "corrected": None,
                "temporal_uncertainties": temporal_uncertainties}

    # Repair or restore a supported AM/PM marker only when source context gives
    # an explicit period and a one-to-one clock entity survived.
    repaired_times = []
    corrected_times = [e for e in classify_entities(corrected, target=True) if e["kind"] == "time"]
    source_times = [e for e in src if e["kind"] == "time"]
    if len(source_times) > 1:
        explicit_periods = {e.get("period") for e in source_times if e.get("period")}
        if len(explicit_periods) == 1:
            inherited_period = next(iter(explicit_periods))
            range_link = re.compile(r"(?i)(?:\bfrom\b|\bto\b|\buntil\b|\bthrough\b|\bse\b|से|ते)")
            for left_time, right_time in zip(source_times, source_times[1:]):
                between = source[left_time["end"]:right_time["start"]]
                if range_link.search(between) and not right_time.get("period"):
                    right_time["period"] = inherited_period
                if range_link.search(between) and not left_time.get("period"):
                    left_time["period"] = inherited_period
    if len(corrected_times) != len(source_times):
        return {"status": "UNCERTAIN_REJECT", "reason": "TIME_COUNT_CHANGED_DURING_RESTORE",
                "source_entities": src, "target_entities": tgt, "corrected": None,
                "temporal_uncertainties": temporal_uncertainties}
    for source_time, target_time in reversed(list(zip(source_times, corrected_times))):
        period = source_time.get("period")
        if not period:
            continue
        suffix = AMPM_RE.match(corrected[target_time["end"]:target_time["end"] + 12])
        if suffix:
            observed = "AM" if suffix.group(1).lower().startswith("a") else "PM"
            if observed != period:
                start, end = target_time["end"], target_time["end"] + suffix.end()
                corrected = corrected[:start] + " " + period + corrected[end:]
                repaired_times.append({"from": observed, "to": period})
        else:
            corrected = corrected[:target_time["end"]] + " " + period + corrected[target_time["end"]:]
            repaired_times.append({"from": None, "to": period})

    verified = classify_entities(corrected, target=True)
    verified_by_kind = {}
    for e in verified: verified_by_kind.setdefault(e["kind"], []).append(e["canonical"])
    expected_by_kind = {}
    for e in src: expected_by_kind.setdefault(e["kind"], []).append(e["canonical"])
    if verified_by_kind != expected_by_kind:
        return {"status": "UNCERTAIN_REJECT", "reason": "POST_RESTORE_VALIDATION_FAILED",
                "source_entities": src, "target_entities": tgt, "corrected": None}
    for source_time, target_time in zip(source_times, [e for e in verified if e["kind"] == "time"]):
        expected = source_time.get("period")
        if expected:
            suffix = AMPM_RE.match(corrected[target_time["end"]:target_time["end"] + 12])
            observed = ("AM" if suffix.group(1).lower().startswith("a") else "PM") if suffix else None
            if observed != expected:
                return {"status": "UNCERTAIN_REJECT", "reason": "PERIOD_VALIDATION_FAILED",
                        "source_entities": src, "target_entities": tgt, "corrected": None,
                        "temporal_uncertainties": temporal_uncertainties}
    status = "RESTORED_WITH_TEMPORAL_UNCERTAINTY" if temporal_uncertainties else "RESTORED_VALIDATED"
    return {"status": status, "reason": None, "source_entities": src,
            "target_entities": tgt, "corrected": corrected, "period_repairs": repaired_times,
            "temporal_uncertainties": temporal_uncertainties}


def gpu_memory() -> str | None:
    try:
        return subprocess.run(["nvidia-smi", "--query-gpu=memory.used,memory.total",
                               "--format=csv,noheader,nounits"], capture_output=True,
                              text=True, timeout=4, check=True).stdout.strip()
    except Exception:
        return None


def load_cases() -> list[dict]:
    prior = [json.loads(line) for line in BASELINE_PATH.read_text(encoding="utf-8").splitlines() if line]
    fresh = [json.loads(line) for line in FRESH_PATH.read_text(encoding="utf-8").splitlines() if line]
    cases = []
    for r in prior:
        cases.append({"id": r["id"], "language": r["language"], "category": r["category"],
                      "text": r["source"], "preserve": r["preserve_targets"],
                      "emergency": r.get("expected_emergency"), "negated": r.get("expected_negated")})
    cases.extend(fresh)
    return cases


def append_row(path: Path, row: dict) -> None:
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, ensure_ascii=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=OUT_DEFAULT)
    parser.add_argument("--summary", type=Path, default=SUMMARY_DEFAULT)
    parser.add_argument("--limit", type=int, default=0, help="Optional smoke-run case limit")
    args = parser.parse_args()
    temp = Path(os.environ["LOCALAPPDATA"]) / "Temp"
    sys.path.insert(0, str(temp / "stage2_indictrans_eval_deps"))
    sys.path.append(str(ROOT / "backend/venv/Lib/site-packages"))  # sacremoses only
    os.environ["HF_MODULES_CACHE"] = str(temp / "stage2_indictrans_eval_modules")
    import torch
    from transformers import AutoModelForSeq2SeqLM, AutoTokenizer
    from IndicTransToolkit import IndicProcessor

    try:
        import psutil
        process = psutil.Process()
        rss_before = process.memory_info().rss
    except Exception:
        process, rss_before = None, None
    vram_before = gpu_memory()
    model_path = (Path(os.environ["USERPROFILE"]) / ".cache/huggingface/hub/models--ai4bharat--indictrans2-indic-en-dist-200M/snapshots" / REVISION)
    start_load = time.perf_counter()
    tokenizer = AutoTokenizer.from_pretrained(str(model_path), trust_remote_code=True, local_files_only=True)
    model = AutoModelForSeq2SeqLM.from_pretrained(str(model_path), trust_remote_code=True,
                                                  local_files_only=True, dtype=torch.float32).to("cpu").eval()
    model_load = time.perf_counter() - start_load
    rss_after_load = process.memory_info().rss if process else None
    processors = {"original": IndicProcessor(inference=True), "entity_masked": IndicProcessor(inference=True)}
    existing = {}
    if args.output.exists():
        for line in args.output.read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                existing[(row["id"], row["route"])] = row

    # Existing Gemma outputs are retained; uncovered cases use the same local
    # Gemma 3:4b translation prompt as the previous diagnostic.
    gemma_existing = {}
    for line in (EVAL / "translation_diagnostic_gemma_uncontended_20261222.jsonl").read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        gemma_existing[row["id"]] = row["output"]
    gemma = None
    gemma_load_seconds = None

    def infer(text: str, language: str, proc, route: str):
        started = time.perf_counter()
        code = LANG_CODES[language]
        prep = proc.preprocess_batch([text], src_lang=code, tgt_lang="eng_Latn")[0]
        encoded = tokenizer([prep], padding="longest", truncation=True, max_length=256, return_tensors="pt")
        input_ids = encoded["input_ids"][0].tolist()
        pieces = tokenizer.convert_ids_to_tokens(input_ids)
        with torch.inference_mode():
            output_ids = model.generate(**encoded, use_cache=False, min_length=0, max_length=256,
                                        num_beams=5, num_return_sequences=1)
        raw = tokenizer.batch_decode(output_ids, skip_special_tokens=True,
                                     clean_up_tokenization_spaces=True)[0]
        post = proc.postprocess_batch([raw], lang="eng_Latn")[0]
        return {"translation": post, "raw_model_decode": raw, "preprocessed": prep,
                "input_token_ids": input_ids, "input_tokens": pieces,
                "seconds": round(time.perf_counter() - started, 4)}

    from langchain_ollama import ChatOllama
    sys.path.insert(0, str(ROOT / "backend"))
    from intelligence.language_processing import translation_prompt
    cases = load_cases()
    if args.limit:
        cases = cases[:args.limit]
    for case in cases:
        case_id, language = case["id"], case["language"]
        if language not in LANG_CODES:
            # Romanized Marathi is recorded separately and never routed here.
            continue
        source_entities = classify_entities(case["text"])
        base_row = {"id": case_id, "category": case["category"], "language": language,
                    "source": case["text"], "preserve_targets": case["preserve"],
                    "expected_emergency": case["emergency"], "expected_negated": case["negated"],
                    "model": MODEL_ID, "revision": REVISION, "device": "CPU",
                    "source_entities": source_entities, "manual_semantic_review": None}
        key = (case_id, "original")
        if key not in existing:
            result = infer(case["text"], language, processors["original"], "original")
            row = {**base_row, "route": "original", **result}
            append_row(args.output, row); existing[key] = row
            print(f"saved {case_id} original", flush=True)
        original = existing[key]

        key = (case_id, "entity_masked")
        if key not in existing:
            # Long numeric sentinels intentionally exercise IndicTransToolkit's
            # own ID placeholders; arbitrary text placeholders are not assumed.
            sentinels = [f"9911:{i + 1001:04d}" for i in range(len(source_entities))]
            masked_source = _replace_spans(case["text"], source_entities, sentinels)
            result = infer(masked_source, language, processors["entity_masked"], "entity_masked")
            marker_counts = [result["translation"].count(s) for s in sentinels]
            valid = all(count == 1 for count in marker_counts)
            restored = result["translation"]
            if valid:
                for sentinel, entity in zip(sentinels, source_entities):
                    restored = restored.replace(sentinel, entity["canonical"], 1)
                source_groups, target_groups = {}, {}
                for entity in source_entities:
                    source_groups.setdefault(entity["kind"], []).append(entity["canonical"])
                for entity in classify_entities(restored, target=True):
                    target_groups.setdefault(entity["kind"], []).append(entity["canonical"])
                valid = source_groups == target_groups
            row = {**base_row, "route": "entity_masked", "masked_source": masked_source,
                   "sentinels": sentinels, "sentinel_counts": marker_counts,
                   "restoration_valid": valid, "validation_reason": None if valid else "MISSING_DUPLICATE_OR_MISTYPED_ENTITY",
                   "translation": restored if valid else None,
                   "raw_model_decode": result["raw_model_decode"], "preprocessed": result["preprocessed"],
                   "input_token_ids": result["input_token_ids"], "input_tokens": result["input_tokens"],
                   "seconds": result["seconds"], "manual_semantic_review": None}
            append_row(args.output, row); existing[key] = row
            print(f"saved {case_id} entity_masked valid={valid}", flush=True)

        key = (case_id, "structured_sidecar")
        if key not in existing:
            sidecar = sidecar_restore(case["text"], original["translation"])
            row = {**base_row, "route": "structured_sidecar", "translation": sidecar["corrected"],
                   "sidecar_status": sidecar["status"], "sidecar_reason": sidecar["reason"],
                   "target_entities": sidecar["target_entities"],
                   "period_repairs": sidecar.get("period_repairs", []),
                   "temporal_uncertainties": sidecar.get("temporal_uncertainties", []),
                   "seconds": 0.0, "manual_semantic_review": None}
            append_row(args.output, row); existing[key] = row
            print(f"saved {case_id} structured_sidecar status={sidecar['status']}", flush=True)

        key = (case_id, "gemma3:4b")
        if key not in existing:
            if case_id in gemma_existing:
                translation = gemma_existing[case_id]
                seconds, source_label = None, "previous recorded Gemma translation"
            else:
                if gemma is None:
                    gemma = ChatOllama(model="gemma3:4b", reasoning=False, temperature=0,
                                      num_ctx=2048, num_predict=192, client_kwargs={"timeout": 90})
                    warm = time.perf_counter(); gemma.invoke("Reply with OK.")
                    gemma_load_seconds = round(time.perf_counter() - warm, 4)
                started = time.perf_counter()
                translation = gemma.invoke(translation_prompt.format_messages(
                    language=language, script="DEVANAGARI_OR_MIXED", text=case["text"])).content.strip()
                seconds, source_label = round(time.perf_counter() - started, 4), "live local Gemma 3:4b"
            row = {**base_row, "route": "gemma3:4b", "translation": translation,
                   "gemma_source": source_label, "seconds": seconds, "manual_semantic_review": None}
            append_row(args.output, row); existing[key] = row
            print(f"saved {case_id} gemma3:4b", flush=True)

    selected = [r for (case_id, _), r in existing.items() if case_id in {c["id"] for c in cases}]
    route_summary = {}
    for route in ("original", "entity_masked", "structured_sidecar", "gemma3:4b"):
        rows = [r for r in selected if r["route"] == route]
        latencies = sorted(r["seconds"] for r in rows if r.get("seconds") is not None)
        route_summary[route] = {"n": len(rows), "mean_inference_seconds": round(statistics.mean(latencies), 4) if latencies else None,
                                "p95_inference_seconds": round(latencies[min(len(latencies)-1, max(0, int(.95*len(latencies)+.999)-1))], 4) if latencies else None,
                                "semantic_review_required": True}
    summary = {"model": MODEL_ID, "revision": REVISION, "cases": len(cases),
               "route_rows": len(selected), "model_load_seconds": round(model_load, 4),
               "gemma_warmup_seconds": gemma_load_seconds,
               "cpu_rss_before_load_bytes": rss_before, "cpu_rss_after_load_bytes": rss_after_load,
               "cpu_rss_delta_bytes": (rss_after_load-rss_before) if rss_before is not None and rss_after_load is not None else None,
               "vram_before_mib": vram_before, "vram_after_mib": gpu_memory(),
               "cuda_available": torch.cuda.is_available(), "routes": route_summary,
               "results_path": str(args.output)}
    args.summary.write_text(json.dumps(summary, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2, ensure_ascii=True))


if __name__ == "__main__":
    main()
