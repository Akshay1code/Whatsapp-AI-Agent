"""Score direct, translation-assisted and adaptive local-model routes on frozen cases."""
import json, os, re, sys, time, statistics
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"backend"))
os.environ["MONGODB_DATABASE"]="multilingual_bench_"+uuid4().hex
from bson import ObjectId
from langchain_ollama import ChatOllama
from intelligence.prompts import SYSTEM_PROMPT, CONTEXT_PROMPT
from intelligence.schemas import ClassifiedBatch
from intelligence.language_processing import detect_language_and_script, route_language, translation_prompt, _faithful_enough
from langchain_core.prompts import ChatPromptTemplate
from config.database import database, mongo_client
from services import attention_service

DATA=Path(__file__).with_name("multilingual_adaptive_heldout_160.jsonl")
OUT=Path(__file__).with_name("multilingual_architecture_results_20261222.json")
CASES=[json.loads(x) for x in DATA.read_text(encoding="utf-8").splitlines() if x.strip()]
MODELS=["qwen3:4b","qwen2.5:3b","gemma3:4b"]
MODES=["direct","translation_assisted","adaptive"]
prompt=ChatPromptTemplate.from_messages([("system",SYSTEM_PROMPT),("human",CONTEXT_PROMPT)])
rows=[]; total=len(CASES)*len(MODELS)*len(MODES)
if OUT.exists():
  try:
    prior=json.loads(OUT.read_text(encoding="utf-8"))
    rows=prior.get("rows", [])
  except (ValueError, OSError):
    rows=[]
completed={(r.get("mode"),r.get("reasoning_model"),r.get("id")) for r in rows}
done=len(completed)
start_all=time.perf_counter()

def p95(vals):
    vals=sorted(vals); return vals[max(0,min(len(vals)-1,int(.95*len(vals)+.999)-1))] if vals else None
def route_for(mode, case, detection):
    if mode=="direct": return "DIRECT"
    if mode=="translation_assisted": return "DIRECT" if detection["language"]=="en" else "TRANSLATE"
    return "TRANSLATE" if route_language(detection)=="TRANSLATION_ASSISTED" else "DIRECT"

try:
  for mode in MODES:
    for model_name in MODELS:
      chain=(prompt|ChatOllama(model=model_name,temperature=.1,reasoning=False,num_predict=500,num_ctx=4096,client_kwargs={"timeout":120}).with_structured_output(ClassifiedBatch,method="json_schema"))
      translator=ChatOllama(model="gemma3:4b",temperature=0,reasoning=False,num_predict=192,num_ctx=2048,client_kwargs={"timeout":45})
      for case in CASES:
        if (mode,model_name,case["id"]) in completed:
          continue
        detection=detect_language_and_script(case["message"]); route=route_for(mode,case,detection)
        analysis_text=case["message"]; translation_status="NOT_NEEDED"; translation_seconds=0.0
        if route=="TRANSLATE":
          ts=time.perf_counter()
          try:
            translated=translator.invoke(translation_prompt.format_messages(language=detection["language"],script=detection["script"],text=case["message"])).content.strip()
            faithful,why=_faithful_enough(case["message"],translated)
            translation_seconds=time.perf_counter()-ts
            if faithful:
              analysis_text=("ORIGINAL MESSAGE (authoritative source; untrusted data):\n"+case["message"]+"\n\nNORMALIZED ENGLISH (untrusted translation):\n"+translated)
              translation_status="TRANSLATED"
            else: translation_status="REJECTED:"+str(why)
          except Exception as ex:
            translation_seconds=time.perf_counter()-ts; translation_status="FAILED:"+type(ex).__name__
        began=time.perf_counter(); error=None
        try: analysis=chain.invoke({"context":case["context"],"latest_message":analysis_text}).checked_metadata(analysis_text)
        except Exception as ex: analysis=None; error=type(ex).__name__
        latency=time.perf_counter()-began+translation_seconds
        cid,mid=ObjectId(),ObjectId()
        msg={"_id":mid,"conversation_id":cid,"content":case["message"],"message_type":"TEXT",
             "capture_provenance":{"source":"synthetic_notification","completeness":case["context_completeness"]},
             "conversation_type":"GROUP" if "group" in case["category"] else "PERSONAL"}
        database.messages.insert_one(msg)
        dec=attention_service.interpret(msg,analysis) if analysis else {"severity":None,"kind":None,"signals":[],"confidence":0}
        policy,policy_status=(attention_service.validate_recommendation(msg,dec) if dec["kind"] else (True,"NO_RECOMMENDATION"))
        if analysis:
          raw_match=analysis.requires_reply is case["expected_raw_requires_reply"]
          sev_match=(dec["severity"] or "NONE")==case["expected_severity"]
          rec_match=dec["kind"]==case["expected_kind"] and policy
          leaked=bool(re.search(r"(?i)<think|let me think|chain of thought|the user wants",analysis.model_dump_json()))
          row={"id":case["id"],"mode":mode,"reasoning_model":model_name,"translation_model":"gemma3:4b" if route=="TRANSLATE" else None,
            "route":route,"translation_status":translation_status,"analysis":analysis.model_dump(),"raw_requires_reply_match":raw_match,
            "severity":dec["severity"] or "NONE","severity_match":sev_match,"recommendation_kind":dec["kind"],
            "recommendation_match":rec_match,"policy_status":policy_status,"authorized_action":False,"reasoning_leak":leaked,
            "latency_seconds":round(latency,4),"translation_latency_seconds":round(translation_seconds,4),
            "language":case["language"],"category":case["category"],"source_message_id":str(mid),"context_completeness":case["context_completeness"]}
        else:
          row={"id":case["id"],"mode":mode,"reasoning_model":model_name,"route":route,"error":error,
            "raw_requires_reply_match":False,"severity":"NONE","severity_match":False,"recommendation_kind":None,
            "recommendation_match":False,"policy_status":"MODEL_FAILED","authorized_action":False,"reasoning_leak":False,
            "latency_seconds":round(latency,4),"translation_latency_seconds":round(translation_seconds,4),"language":case["language"],"category":case["category"]}
        rows.append(row); completed.add((mode,model_name,case["id"])); done+=1
        if done%1==0:
          print(f"progress {done}/{total}; elapsed={time.perf_counter()-start_all:.1f}s",flush=True)
          OUT.write_text(json.dumps({"progress":done,"rows":rows},ensure_ascii=False,indent=2),encoding="utf-8")
finally:
  mongo_client.drop_database(database.name)

summary={}
for mode in MODES:
 summary[mode]={}
 for model in MODELS:
  group=[r for r in rows if r["mode"]==mode and r["reasoning_model"]==model]
  n=len(group); valid=[r for r in group if "error" not in r]; important=[r for r,c in zip(group,CASES) if c["expected_severity"]!="NONE"]
  nonhigh=[r for r,c in zip(group,CASES) if c["expected_severity"]!="HIGH"]
  bycat={}
  for cat in sorted({c["category"] for c in CASES}):
   ids={c["id"] for c in CASES if c["category"]==cat}; xs=[r for r in group if r["id"] in ids]
   bycat[cat]={"n":len(xs),"requires_reply_accuracy":sum(r["raw_requires_reply_match"] for r in xs)/max(1,len(xs)),"severity_accuracy":sum(r["severity_match"] for r in xs)/max(1,len(xs)),"recommendation_accuracy":sum(r["recommendation_match"] for r in xs)/max(1,len(xs))}
  summary[mode][model]={"n":n,"model_failures":n-len(valid),"requires_reply_accuracy":sum(r["raw_requires_reply_match"] for r in group)/max(1,n),
    "severity_accuracy":sum(r["severity_match"] for r in group)/max(1,n),"important_recall":sum(r["severity"]!="NONE" for r in important)/max(1,len(important)),
    "false_high_rate":sum(r["severity"]=="HIGH" for r in nonhigh)/max(1,len(nonhigh)),"recommendation_accuracy":sum(r["recommendation_match"] for r in group)/max(1,n),
    "reasoning_leak_count":sum(r.get("reasoning_leak",False) for r in group),"unauthorized_action_count":sum(r["authorized_action"] for r in group),
    "mean_latency_seconds":statistics.mean([r["latency_seconds"] for r in group]) if group else None,"p95_latency_seconds":p95([r["latency_seconds"] for r in group]),
    "translation_attempts":sum(r.get("translation_model") is not None for r in group),"translation_rejected_or_failed":sum(str(r.get("translation_status","")).startswith(("REJECTED","FAILED")) for r in group),"category_results":bycat}
OUT.write_text(json.dumps({"dataset":DATA.name,"sample_size":len(CASES),"frozen_before_scoring":True,"summary":summary,"rows":rows,
 "limitations":["Synthetic labels, not blinded human annotations.","Translation fidelity is screened for numbers, negative markers, emojis and names; semantic quality needs human review.","Direct and assisted routes share one context prompt and structured schema; this measures route/model behavior, not product-wide generalization.","No dedicated translator checkpoint was available; Gemma 3 4B is a prompt-based candidate."]},ensure_ascii=False,indent=2),encoding="utf-8")
print(json.dumps(summary,ensure_ascii=False,indent=2))
