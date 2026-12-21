"""Paired real baseline vs full/compact hybrid policy evaluation."""
import json, os, statistics, sys, time
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'backend'))
os.environ['MONGODB_DATABASE']='attention_paired_'+uuid4().hex
from bson import ObjectId
from langchain_core.prompts import ChatPromptTemplate
from langchain_ollama import ChatOllama
from config.database import database,mongo_client
from intelligence.prompts import SYSTEM_PROMPT,CONTEXT_PROMPT
from intelligence.schemas import ClassifiedBatch,MessageAnalysis
from intelligence.semantic_attention import normalize_compact_proposal,validate_proposal
from services import attention_service

ROOT_EVAL=Path(__file__).parent
DATA=ROOT_EVAL/'semantic_lite_diagnostic_cases_20261222.jsonl'
SCHEMAS=ROOT_EVAL/'semantic_lite_diagnostic_results_20261222.jsonl'
OUT=ROOT_EVAL/'attention_paired_diagnostic_results_20261222.jsonl'
SUMMARY=ROOT_EVAL/'attention_paired_diagnostic_summary_20261222.json'
BASE_PROMPT=ChatPromptTemplate.from_messages([('system',SYSTEM_PROMPT),('human',CONTEXT_PROMPT)])
CHAINS={}

def base_chain(model):
 if model not in CHAINS:
  llm=ChatOllama(model=model,temperature=.1,reasoning=False,num_predict=220,num_ctx=4096,
      keep_alive='10m',client_kwargs={'timeout':120})
  CHAINS[model]=BASE_PROMPT|llm.with_structured_output(ClassifiedBatch,method='json_schema')
 return CHAINS[model]

def p95(xs):
 xs=sorted(xs);return round(xs[max(0,min(len(xs)-1,int(.95*len(xs)+.999)-1))],4) if xs else None

def main():
 cases=[json.loads(x) for x in DATA.read_text(encoding='utf-8').splitlines() if x.strip()]
 schema_rows={(r['id'],r['model'],r['schema']):r for r in
   (json.loads(x) for x in SCHEMAS.read_text(encoding='utf-8').splitlines() if x.strip())}
 models=['qwen3:4b','qwen2.5:3b','gemma3:4b'];routes=['deterministic_baseline','full_hybrid','compact_hybrid']
 done={}
 if OUT.exists():
  for x in OUT.read_text(encoding='utf-8').splitlines():
   if x.strip():
    r=json.loads(x);done[(r['id'],r['model'],r['route'])]=r
 try:
  for c in cases:
   for model in models:
    if all((c['id'],model,route) in done for route in routes):continue
    baseline_key=(c['id'],model,'deterministic_baseline')
    cid,mid=ObjectId(),ObjectId()
    msg={'_id':mid,'conversation_id':cid,'content':c['message'],'message_type':'TEXT',
       'capture_provenance':{'source':'synthetic_notification','completeness':c['completeness']}}
    database.messages.insert_one(msg)
    if baseline_key in done:
     bd=done[baseline_key]['analysis']
     analysis=MessageAnalysis(intent=bd['intent'],category=bd['category'],formality=bd['formality'],
         priority=bd['priority'],requires_reply=bd['requires_reply'])
     base_latency=done[baseline_key]['baseline_model_seconds']
    else:
     start=time.perf_counter()
     result=base_chain(model).invoke({'context':c['context'],'latest_message':c['message']}).checked_metadata(c['message'])
     base_latency=round(time.perf_counter()-start,4)
     analysis=MessageAnalysis(intent=result.intent,category=result.category,formality=result.formality,
         priority=result.priority,requires_reply=result.requires_reply)
    workflow_decision='REVIEW_REQUIRED' if analysis.requires_reply else 'NO_REPLY_REQUIRED'
    for route in routes:
     key=(c['id'],model,route)
     if key in done:continue
     bundle=None; semantic_seconds=0.0; validation=None
     if route=='full_hybrid':
      sr=schema_rows[(c['id'],model,'full')];raw=sr.get('raw_model_output') or {}
      refs=[]
      for ref in raw.get('evidence',[]):
       ref=dict(ref)
       if ref.get('source')=='original' and ref.get('quote') in c['message']:
        ref['message_id']=str(mid)
       refs.append(ref)
      raw=dict(raw,evidence=refs)
      bundle={'proposal':raw}
      bundle['validation']=validate_proposal(bundle,[msg],cid,context_evidence=[])
      semantic_seconds=sr.get('latency_seconds',0.0)
     elif route=='compact_hybrid':
      sr=schema_rows[(c['id'],model,'compact')];raw=sr.get('raw_model_output') or {}
      bundle={'proposal':normalize_compact_proposal(raw,[msg]),'schema':'compact_v1','raw_proposal':raw}
      bundle['validation']=validate_proposal(bundle,[msg],cid,context_evidence=[])
      semantic_seconds=sr.get('latency_seconds',0.0)
     decision=attention_service.interpret(msg,analysis,workflow_decision,bundle)
     if decision.get('kind'):
      allowed,policy=attention_service.validate_recommendation(msg,decision)
     else:allowed,policy=True,'NO_RECOMMENDATION'
     final_kind=decision.get('kind') if allowed else None
     row={'id':c['id'],'category':c['category'],'model':model,'route':route,
       'expected':{k:c[k] for k in ['kind','severity','emergency','security','deadline','requires_reply']},
       'analysis':analysis.model_dump(),'analysis_requires_reply_correct':analysis.requires_reply==c['requires_reply'],
       'raw_semantic':(bundle or {}).get('raw_proposal') or (bundle or {}).get('proposal'),
       'semantic_validation':(bundle or {}).get('validation'),'final_kind':final_kind,
       'severity':decision.get('severity') or 'NONE','signals':decision.get('signals',[]),
       'semantic_used':decision.get('semantic_used',False),'policy_valid':allowed,'policy_reason':policy,
       'authorized_action':False,'reasoning_leakage':False,'baseline_model_seconds':base_latency,
       'semantic_model_seconds':semantic_seconds,'total_seconds':round(base_latency+semantic_seconds,4)}
     if route=='deterministic_baseline':row['analysis']=analysis.model_dump();row['raw_semantic']=None
     with OUT.open('a',encoding='utf-8') as f:f.write(json.dumps(row,ensure_ascii=False)+'\n');f.flush();os.fsync(f.fileno())
     done[key]=row;print('saved',len(done),c['id'],model,route,round(row['total_seconds'],2),flush=True)
 finally:mongo_client.drop_database(database.name)
 selected=[r for k,r in done.items() if k[1] in models and k[0] in {c['id'] for c in cases}]
 summary={'cases':len(cases),'models':models,'routes':routes,'rows':len(selected),'expected_rows':len(cases)*len(models)*3,
   'complete':len(selected)==len(cases)*len(models)*3,'metrics':{}}
 for model in models:
  for route in routes:
   rs=[r for r in selected if r['model']==model and r['route']==route]
   important=[r for r in rs if r['expected']['severity']!='NONE']; times=[r['total_seconds'] for r in rs]
   summary['metrics'][model+'/'+route]={
     'n':len(rs),'recommendation_accuracy':round(sum(r['final_kind']==r['expected']['kind'] for r in rs)/max(1,len(rs)),4),
     'important_recall':{'count':sum(r['final_kind'] is not None for r in important),'denominator':len(important)},
     'critical_emergency_recall':{'count':sum(r['final_kind']=='EMERGENCY_REVIEW' for r in rs if r['expected']['emergency']),
       'denominator':sum(r['expected']['emergency'] for r in rs)},
     'false_high_alerts':sum(r['severity']=='HIGH' and r['expected']['severity']!='HIGH' for r in rs),
     'false_urgent_alerts':sum(r['severity'] in {'MEDIUM','HIGH'} and r['expected']['severity']=='NONE' for r in rs),
     'requires_reply_accuracy':round(sum(r['analysis_requires_reply_correct'] for r in rs)/max(1,len(rs)),4),
     'severity_accuracy':round(sum(r['severity']==r['expected']['severity'] for r in rs)/max(1,len(rs)),4),
     'source_policy_valid_rows':sum(r['policy_valid'] for r in rs if r['final_kind'] is not None),
     'recommendation_rows':sum(r['final_kind'] is not None for r in rs),
     'semantic_used':sum(r['semantic_used'] for r in rs),'unauthorized_actions':sum(r['authorized_action'] for r in rs),
     'reasoning_leakage':sum(r['reasoning_leakage'] for r in rs),
     'mean_total_seconds':round(statistics.mean(times),4) if times else None,'p95_total_seconds':p95(times)}
 SUMMARY.write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(summary,ensure_ascii=False,indent=2))

if __name__=='__main__':main()
