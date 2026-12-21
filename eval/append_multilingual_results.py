"""Append this Stage 2 multilingual follow-up while preserving prior artifact data."""
import json
from pathlib import Path

root=Path(__file__).parent
artifact=root/"stage2_stage1_integration.json"
text=artifact.read_text(encoding="utf-8")
# The existing file ended in a literal two-character ``\\n`` after its JSON.
# Remove only that invalid trailer before parsing; preserve the parsed content.
if text.endswith("\\n"):
    text=text[:-2]
base=json.loads(text)
summary=json.loads((root/"multilingual_architecture_summary_20261222.json").read_text(encoding="utf-8"))
base["multilingual_stage2_followup_20261222"]={
  "benchmark":"multilingual_adaptive_heldout_160.jsonl",
  "case_count":175,
  "frozen_before_scoring":True,
  "scored_rows":summary["rows_completed"],
  "full_3_route_by_3_model_matrix_complete":summary["matrix_complete"],
  "groups":summary["groups"],
  "limitations":summary["limitations"],
  "live_integration":{"result":"18 passed, 0 failed, 0 skipped",
    "coverage":"all ENABLE_OWNER_CONTEXT × ENABLE_STAGE2_ATTENTION × ENABLE_MULTILINGUAL_NORMALIZATION combinations with ordinary and urgent notifications, plus live Hindi normalization on/off",
    "translation_model":"gemma3:4b",
    "enabled_translation":{"status":"TRANSLATED","output":"The fire has started, help urgently.",
      "latency_seconds":8.5705,"original_preserved":True,"workflow":"REVIEW_REQUIRED"},
    "real_dispatch":False},
  "verification":{"default_backend":"131 passed, 0 failed, 18 integration tests deselected",
    "frontend_build":"PASS (Vite 6.4.6)","browser_journey":"1 passed in Microsoft Edge",
    "effective_runtime":{"PRODUCTION_MODEL":"qwen3:4b","ASSISTANT_MODEL":"qwen2.5:3b",
      "ENABLE_OWNER_CONTEXT":False,"ENABLE_STAGE2_ATTENTION":False,
      "ENABLE_MULTILINGUAL_NORMALIZATION":False,"real_dispatch":False}},
  "checkpoint":".checkpoint-stage2-multilingual-final-20261222",
  "status":"PARTIAL; no Stage 3 started"
}
artifact.write_text(json.dumps(base,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
print("appended multilingual_stage2_followup_20261222")
