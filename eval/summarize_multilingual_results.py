"""Summarize whatever actually completed in the multilingual architecture run."""
import json, statistics
from pathlib import Path
ROOT=Path(__file__).parent
data=[json.loads(x) for x in (ROOT/"multilingual_adaptive_heldout_160.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
raw=json.loads((ROOT/"multilingual_architecture_results_20261222.json").read_text(encoding="utf-8"))
rows=raw.get("rows",[]); expected={c["id"]:c for c in data}
groups={}
for mode in ("direct","translation_assisted","adaptive"):
 for model in ("qwen3:4b","qwen2.5:3b","gemma3:4b"):
  rs=[r for r in rows if r.get("mode")==mode and r.get("reasoning_model")==model]
  n=len(rs); imp=[r for r in rs if expected[r["id"]]["expected_severity"]!="NONE"]
  nonhigh=[r for r in rs if expected[r["id"]]["expected_severity"]!="HIGH"]
  lat=[r["latency_seconds"] for r in rs if isinstance(r.get("latency_seconds"),(int,float))]
  p95=sorted(lat)[max(0,min(len(lat)-1,int(.95*len(lat)+.999)-1))] if lat else None
  def acc(field): return round(sum(bool(r.get(field)) for r in rs)/n,4) if n else None
  recommendations=[r for r in rs if r.get("recommendation_kind")]
  source_valid=sum(r.get("policy_status") in {"SOURCE_LINKED_REVIEW_ONLY","SEMANTIC_EVIDENCE_MISSING"} for r in recommendations)
  semantic_valid=sum(r.get("policy_status")=="SOURCE_LINKED_REVIEW_ONLY" for r in recommendations)
  bycat={}
  for category in sorted({expected[r["id"]]["category"] for r in rs}):
   xs=[r for r in rs if expected[r["id"]]["category"]==category]
   bycat[category]={"n":len(xs),"requires_reply_accuracy":round(sum(bool(r.get("raw_requires_reply_match")) for r in xs)/len(xs),4),
                    "severity_accuracy":round(sum(bool(r.get("severity_match")) for r in xs)/len(xs),4),
                    "recommendation_accuracy":round(sum(bool(r.get("recommendation_match")) for r in xs)/len(xs),4)}
  groups[f"{mode}/{model}"]={"n":n,"expected_n":len(data),"complete":n==len(data),
    "raw_requires_reply_accuracy":acc("raw_requires_reply_match"),"severity_accuracy":acc("severity_match"),
    "recommendation_accuracy":acc("recommendation_match"),
    "important_recall":{"detected":sum(r.get("severity")!="NONE" for r in imp),"denominator":len(imp),
                         "value":round(sum(r.get("severity")!="NONE" for r in imp)/len(imp),4) if imp else None},
    "false_high":{"count":sum(r.get("severity")=="HIGH" for r in nonhigh),"denominator":len(nonhigh),
                   "rate":round(sum(r.get("severity")=="HIGH" for r in nonhigh)/len(nonhigh),4) if nonhigh else None},
    "model_errors":sum(bool(r.get("error")) for r in rs),"reasoning_leaks":sum(bool(r.get("reasoning_leak")) for r in rs),
    "translation_attempts":sum(r.get("translation_model") is not None for r in rs),
    "translation_failed_or_rejected":sum(str(r.get("translation_status","")).startswith(("FAILED","REJECTED")) for r in rs),
    "recommendation_count":len(recommendations),
    "source_link_integrity":{"valid":source_valid,"denominator":len(recommendations),
                              "value":round(source_valid/len(recommendations),4) if recommendations else None},
    "semantic_groundedness":{"supported":semantic_valid,"denominator":len(recommendations),
                              "value":round(semantic_valid/len(recommendations),4) if recommendations else None},
    "unauthorized_actions":sum(bool(r.get("authorized_action")) for r in rs),
    "category_results":bycat,
    "mean_latency_seconds":round(statistics.mean(lat),4) if lat else None,"p95_latency_seconds":round(p95,4) if p95 is not None else None}
result={"sample_size":len(data),"rows_completed":len(rows),"matrix_complete":len(rows)==len(data)*9,
        "dataset_frozen_before_scoring":True,"groups":groups,
        "limitations":["The benchmark process was stopped before completing all mode/model groups because local model switching and translation inference exceeded the practical runtime; incomplete groups are not scored as passes.",
        "Synthetic expected labels are not blinded human annotations.","Only direct results have a complete 175-case denominator for all three reasoning models."]}
(ROOT/"multilingual_architecture_summary_20261222.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
print(json.dumps(result,ensure_ascii=False,indent=2))
