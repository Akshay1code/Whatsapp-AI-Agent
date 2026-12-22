"""Resumable paired diagnostic for deterministic and semantic attention routes."""
import argparse, json, os, re, statistics, sys, time
from pathlib import Path
from uuid import uuid4
import requests

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"backend"))
os.environ["MONGODB_DATABASE"]="semantic_diag_"+uuid4().hex
from bson import ObjectId
from langchain_core.prompts import ChatPromptTemplate
from langchain_ollama import ChatOllama
from intelligence.prompts import SYSTEM_PROMPT, CONTEXT_PROMPT
from intelligence.schemas import ClassifiedBatch, MessageAnalysis
from intelligence.semantic_attention import (build_context_evidence, propose_attention,
    propose_attention_compact, propose_attention_facts, validate_proposal)
from intelligence.language_processing import normalize_for_reasoning
from config import buffer_settings
from config.database import database, mongo_client
from services import attention_service

DATA=Path(__file__).with_name("semantic_attention_diagnostic_22.jsonl")
PROMPT=ChatPromptTemplate.from_messages([("system",SYSTEM_PROMPT),("human",CONTEXT_PROMPT)])
ROUTES=("existing_deterministic","semantic_validated","minimal_semantic",
        "fact_extraction","translated_semantic","isolated_indictrans2_semantic","marian_semantic")
CHAIN_CACHE={}
MOJIBAKE = re.compile(r"(?:\ufffd|à[¤¦]|Ã[\x80-\xbf]|Â[\x80-\xbf])")


def validate_case_unicode(cases):
 """Reject replacement characters and common UTF-8-as-Latin mojibake before model startup."""
 for case in cases:
  for key in ("message", "context"):
   value = str(case.get(key) or "")
   if MOJIBAKE.search(value):
    raise ValueError(f"fixture {case.get('id')} has invalid or mojibake Unicode in {key}")


def score_facts(raw, case):
 if not raw: return {"applicable":False,"correct":None,"checks":{}}
 risk=raw.get("risk_category")
 current_emergency=(risk in {"MEDICAL","FIRE","ACCIDENT","THREAT","SELF_HARM","OTHER"}
                    and raw.get("event_status")=="CURRENT")
 checks={"emergency":current_emergency is case["expected_emergency"],
         "security":(risk=="SECURITY") is case["expected_security"],
         "deadline":bool(raw.get("deadline_present")) is case["expected_deadline"],
         "requires_reply":(raw.get("requires_reply")=="YES") is case["expected_reply"]}
 return {"applicable":True,"correct":all(checks.values()),"checks":checks}

def chain(model):
 if model not in CHAIN_CACHE:
  llm=ChatOllama(model=model,temperature=.1,reasoning=False,num_predict=320,num_ctx=4096,
                 keep_alive="10m",client_kwargs={"timeout":120})
  CHAIN_CACHE[model]=PROMPT|llm.with_structured_output(ClassifiedBatch,method="json_schema")
 return CHAIN_CACHE[model]

def warmup(model,host):
 start=time.perf_counter()
 response=requests.post(host.rstrip("/")+"/api/generate",json={"model":model,"prompt":"Return OK.",
    "stream":False,"keep_alive":"10m","options":{"num_predict":1,"temperature":0}},timeout=120)
 response.raise_for_status()
 return round(time.perf_counter()-start,4)

def percentile95(values):
 xs=sorted(values)
 return round(xs[max(0,min(len(xs)-1,int(.95*len(xs)+.999)-1))],4) if xs else None

def score_interpretation(proposal,case):
 if not proposal: return {"applicable":False,"correct":None}
 checks=[]
 checks.append((proposal.get("emergency_type") not in {None,"NONE"}) is case["expected_emergency"])
 checks.append(bool(proposal.get("security_risks")) is case["expected_security"])
 checks.append(bool(proposal.get("deadlines")) is case["expected_deadline"])
 checks.append(proposal.get("requires_reply") is case["expected_reply"])
 return {"applicable":True,"correct":all(checks),"field_checks":checks}

def main():
 parser=argparse.ArgumentParser()
 parser.add_argument("--model",action="append",dest="models",help="repeat to select models; default qwen3:4b")
 parser.add_argument("--route",action="append",dest="routes",choices=(*ROUTES,"all"),help="repeat; default all")
 parser.add_argument("--category",action="append",dest="categories",help="repeat to select categories")
 parser.add_argument("--data",help="optional paired JSONL dataset path")
 parser.add_argument("--output",default="semantic_attention_diagnostic_results_qwen3_4b.jsonl")
 parser.add_argument("--summary",default="semantic_attention_diagnostic_summary_qwen3_4b.json")
 args=parser.parse_args()
 models=args.models or [buffer_settings.PRODUCTION_MODEL]
 routes=args.routes or ["all"]
 routes=list(ROUTES) if "all" in routes else routes
 data_path=Path(args.data) if args.data else DATA
 cases=[json.loads(line) for line in data_path.read_text(encoding="utf-8").splitlines() if line.strip()]
 if args.categories: cases=[case for case in cases if case["category"] in set(args.categories)]
 try: validate_case_unicode(cases)
 except ValueError as exc: raise SystemExit(str(exc))
 out=Path(__file__).with_name(args.output); summary_path=Path(__file__).with_name(args.summary)
 completed={}
 if out.exists():
  for line in out.read_text(encoding="utf-8").splitlines():
   if line.strip():
    row=json.loads(line); completed[(row["id"],row["model"],row["route"])]=row
 host=os.getenv("OLLAMA_HOST","http://127.0.0.1:11434")
 runtime={}
 for model in models:
  runtime[model]={"model_load_seconds":warmup(model,host)}
 needs_translation=any(route in {"translated_semantic","isolated_indictrans2_semantic","marian_semantic"} for route in routes)
 buffer_settings.ENABLE_ISOLATED_INDIC_TRANS2="isolated_indictrans2_semantic" in routes
 if "marian_semantic" in routes:
  buffer_settings.MULTILINGUAL_TRANSLATION_BACKEND="marian_cpu"
  runtime["marian_cpu"]={"model_load_seconds":None,"device":"CPU"}
 if "translated_semantic" in routes:
  translation_model=buffer_settings.MULTILINGUAL_NORMALIZATION_MODEL
  runtime[translation_model]={"model_load_seconds":warmup(translation_model,host)}
 elif "isolated_indictrans2_semantic" in routes:
  try:
   health=requests.get(buffer_settings.INDICTRANS_SERVICE_URL.rstrip("/")+"/health",timeout=3).json()
  except Exception as exc:
   raise SystemExit("isolated IndicTrans2 service unavailable: "+type(exc).__name__)
  if health.get("loaded") is not True: raise SystemExit("isolated IndicTrans2 model is not loaded")
  translation_model="ai4bharat/indictrans2-indic-en-dist-200M@"+health.get("revision","")
  runtime[translation_model]={"device":"CPU","preloaded_service":True}
 elif "marian_semantic" in routes:
  translation_model="Helsinki-NLP/opus-mt-hi-en|opus-mt-mr-en"
 else: translation_model=None
 try:
  for case in cases:
   for model in models:
    for route in routes:
     key=(case["id"],model,route)
     if key in completed: continue
     cid,mid=ObjectId(),ObjectId()
     original={"_id":mid,"conversation_id":cid,"content":case["message"],"message_type":"TEXT",
       "sender_name":"Synthetic Contact","sender_type":"PERSONAL","received_at":time.time(),
       "conversation_type":"GROUP" if case["group"] else "PERSONAL",
       "capture_provenance":{"source":"synthetic_notification","completeness":case["completeness"]}}
     database.messages.insert_one(original)
     context=case.get("context","")
     context_evidence=[]
     normalization=None; translation_seconds=0.0; normalized_records=[]
     if route in {"translated_semantic","isolated_indictrans2_semantic","marian_semantic"}:
      started=time.perf_counter()
      normalized=normalize_for_reasoning(case["message"],conversation_id=cid,message_id=mid,enabled=True)
      translation_seconds=round(time.perf_counter()-started,4)
      normalization=normalized["metadata"]
      normalized_records=[{"message_id":mid,"metadata":normalization}]
     reasoning_seconds=0.0; raw_model=None; proposal=None; validation=None; interpretation=None; bundle=None
     error=None
     try:
      if route=="existing_deterministic":
       start=time.perf_counter()
       raw_model=chain(model).invoke({"context":context,"latest_message":case["message"]}).checked_metadata(case["message"])
       reasoning_seconds=round(time.perf_counter()-start,4)
       workflow_decision="REVIEW_REQUIRED" if raw_model.requires_reply else "NO_REPLY_REQUIRED"
       decision=attention_service.interpret(original,raw_model,workflow_decision)
      else:
       if route=="fact_extraction":
        bundle=propose_attention_facts([original],context,context_evidence,case["completeness"],model=model)
       else:
        proposer=propose_attention_compact if route in {"minimal_semantic","isolated_indictrans2_semantic"} else propose_attention
        bundle=proposer([original],context,context_evidence,normalized_records,
            case["completeness"],model=model)
       reasoning_seconds=bundle["latency_seconds"]
       validation=validate_proposal(bundle,[original],cid,context_evidence=context_evidence,
                                    normalization_records=normalized_records)
       bundle["validation"]=validation
       proposal=bundle["proposal"]
       priority=proposal.get("urgency","LOW")
       if priority not in {"LOW","MEDIUM","HIGH"}: priority="LOW"
       raw_model=MessageAnalysis(intent=proposal.get("intent","OTHER"),category="Semantic attention",
          formality="UNKNOWN",priority=priority,requires_reply=bool(proposal.get("requires_reply")))
       workflow_decision="REVIEW_REQUIRED" if raw_model.requires_reply else "NO_REPLY_REQUIRED"
       decision=attention_service.interpret(original,raw_model,workflow_decision,bundle)
      if decision.get("kind"):
       policy_ok,policy_status=attention_service.validate_recommendation(original,decision)
      else: policy_ok,policy_status=True,"NO_RECOMMENDATION"
      final_kind=decision.get("kind") if policy_ok else None
     except Exception as exc:
      error=type(exc).__name__; decision={"kind":None,"severity":None,"signals":[]}
      policy_ok=False; policy_status="EXCEPTION"; final_kind=None
     raw_facts=bundle.get("raw_facts") if route=="fact_extraction" and not error else None
     fact_match=score_facts(raw_facts,case)
     translated_text=(normalization or {}).get("normalized_text")
     expected_terms=case.get("translation_concepts",[])
     translation_concept_hits={term:term.casefold() in str(translated_text or "").casefold() for term in expected_terms}
     if route=="existing_deterministic":
      semantic_correct={"applicable":True,"correct":raw_model.requires_reply is case["expected_reply"] if raw_model else False}
     elif route=="fact_extraction": semantic_correct=fact_match
     else: semantic_correct=score_interpretation(proposal,case)
     row={"id":case["id"],"category":case["category"],"language":case["language"],"model":model,"route":route,
       "error":error,"expected":{"kind":case["expected_kind"],"severity":case["expected_severity"],"requires_reply":case["expected_reply"]},
       "raw_model_interpretation":raw_model.model_dump() if raw_model else None,
       "raw_facts":raw_facts,"fact_extraction_match":fact_match,
       "semantic_interpretation":proposal,"semantic_interpretation_match":semantic_correct,
     "translation":{"model":(normalization or {}).get("translation_model") or (translation_model if route in {"translated_semantic","isolated_indictrans2_semantic","marian_semantic"} else None),
          "status":(normalization or {}).get("translation_status"),"text":translated_text,
          "seconds":translation_seconds,"model_load_seconds":(normalization or {}).get("model_load_seconds"),"concept_hits":translation_concept_hits},
       "evidence_validation":validation,"severity":decision.get("severity") or "NONE",
       "recommendation_kind":final_kind,"policy_status":policy_status,"recommendation_match":final_kind==case["expected_kind"],
       "model_interpretation_error":bool(semantic_correct.get("applicable") and not semantic_correct.get("correct")),
       "validator_error":bool(proposal and (proposal.get("emergency_type") not in {None,"NONE"} or proposal.get("security_risks") or proposal.get("deadlines")) and not (validation or {}).get("valid")),
       "recommendation_mapping_error":final_kind!=case["expected_kind"],"authorized_action":False,
       "reasoning_seconds":reasoning_seconds,"translation_seconds":translation_seconds,
       "total_seconds":round(reasoning_seconds+translation_seconds,4),"source_message_id":str(mid),
       "context_completeness":case["completeness"]}
     with out.open("a",encoding="utf-8") as handle:
      handle.write(json.dumps(row,ensure_ascii=False)+"\n"); handle.flush(); os.fsync(handle.fileno())
     completed[key]=row
     print(f"saved {len(completed)} row(s); {case['id']} {model} {route}; total={row['total_seconds']:.2f}s",flush=True)
 finally:
  mongo_client.drop_database(database.name)
 selected=[row for key,row in completed.items() if key[0] in {case["id"] for case in cases} and key[1] in models and key[2] in routes]
 summary={"diagnostic_case_count":len(cases),"models":models,"routes":routes,"rows":len(selected),
    "expected_rows":len(cases)*len(models)*len(routes),"complete":len(selected)==len(cases)*len(models)*len(routes),
    "model_load_seconds":runtime,"route_metrics":{},
    "limitations":["Small diagnostic only; no blinded human raters.","Translation concept match is a lexical proxy, not a semantic translation metric.","Model loading is measured as one-token Ollama warm-up time; per-case reasoning and translation times are separately measured."]}
 for model in models:
  for route in routes:
   rs=[row for row in selected if row["model"]==model and row["route"]==route]
   n=len(rs); semantic_rows=[row for row in rs if row["semantic_interpretation_match"]["applicable"]]
   relevant=[case for case in cases if case["expected_severity"]!="NONE"]
   by_id={r["id"]:r for r in rs}; imp=[by_id[c["id"]] for c in relevant if c["id"] in by_id]
   translation_rows=[r for r in rs if r["route"] in {"translated_semantic","isolated_indictrans2_semantic","marian_semantic"} and r["translation"]["status"] not in {None,"NOT_NEEDED","DISABLED"}]
   summary["route_metrics"][model+"/"+route]={"n":n,"expected_n":len(cases),"complete":n==len(cases),
      "requires_reply_accuracy":round(sum(r["raw_model_interpretation"] is not None and r["raw_model_interpretation"].get("requires_reply")==r["expected"]["requires_reply"] for r in rs)/max(1,n),4),
      "semantic_interpretation_accuracy":round(sum(r["semantic_interpretation_match"].get("correct",False) for r in semantic_rows)/max(1,len(semantic_rows)),4) if semantic_rows else None,
      "fact_extraction_accuracy":{"correct":sum(r.get("fact_extraction_match",{}).get("correct") is True for r in rs),
          "denominator":sum(r.get("fact_extraction_match",{}).get("applicable",False) for r in rs),
          "field_totals":{field:{"correct":sum(r.get("fact_extraction_match",{}).get("checks",{}).get(field) is True for r in rs),
              "denominator":sum(field in r.get("fact_extraction_match",{}).get("checks",{}) for r in rs)}
              for field in ("emergency","security","deadline","requires_reply")}},
      "important_recall":{"count":sum(r["severity"]!="NONE" for r in imp),"denominator":len(imp)},
      "severity_accuracy":{"count":sum(r["severity"]==r["expected"]["severity"] for r in rs),"denominator":n},
      "critical_emergency_recall":{"count":sum(r["severity"]=="HIGH" and r["id"] in {c["id"] for c in cases if c.get("expected_emergency")} for r in rs),
                                    "denominator":sum(bool(c.get("expected_emergency")) for c in cases)},
      "false_high_alerts":{"count":sum(r["severity"]=="HIGH" and r["expected"]["severity"]!="HIGH" for r in rs),"denominator":n},
      "evidence_validity":{"valid":sum(bool((r.get("evidence_validation") or {}).get("valid")) for r in rs),
                             "checked":sum(r.get("evidence_validation") is not None for r in rs)},
      "recommendation_accuracy":round(sum(r["recommendation_match"] for r in rs)/max(1,n),4),
      "model_interpretation_errors":sum(r["model_interpretation_error"] for r in rs),
      "translation_errors":sum(r["route"] in {"translated_semantic","isolated_indictrans2_semantic","marian_semantic"} and
          (str(r["translation"]["status"] or "").startswith(("FAILED","REJECTED")) or
           bool(r["translation"]["concept_hits"] and not all(r["translation"]["concept_hits"].values()))) for r in rs),
      "validator_errors":sum(r["validator_error"] for r in rs),"recommendation_mapping_errors":sum(r["recommendation_mapping_error"] for r in rs),
      "unauthorized_actions":sum(r["authorized_action"] for r in rs),
      "mean_translation_seconds":round(statistics.mean([r["translation_seconds"] for r in rs]),4) if rs else None,
      "mean_reasoning_seconds":round(statistics.mean([r["reasoning_seconds"] for r in rs]),4) if rs else None,
      "mean_total_seconds":round(statistics.mean([r["total_seconds"] for r in rs]),4) if rs else None,
      "p95_total_seconds":percentile95([r["total_seconds"] for r in rs])}
 summary_path.write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf-8")
 print(json.dumps(summary,ensure_ascii=False,indent=2))

if __name__=="__main__": main()
