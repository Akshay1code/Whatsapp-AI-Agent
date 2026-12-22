"""Warm, single-model compact-schema replay on the frozen 14-case diagnostic."""
import json, os, statistics, sys, time
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'backend'))
os.environ['MONGODB_DATABASE']='compact_replay_'+uuid4().hex
from bson import ObjectId
from config.database import database,mongo_client
from intelligence.schemas import MessageAnalysis
from intelligence.semantic_attention import propose_attention_compact,validate_proposal
from services import attention_service
EVAL=ROOT/'eval';CASES=EVAL/'semantic_lite_diagnostic_cases_20261222.jsonl'
BASE=EVAL/'attention_paired_diagnostic_results_20261222.jsonl'
OUT=EVAL/'compact_semantic_profile_results_20261222.jsonl'
SUMMARY=EVAL/'compact_semantic_profile_summary_20261222.json'
MODEL='qwen3:4b'
def p95(xs):
 xs=sorted(xs);return round(xs[max(0,min(len(xs)-1,int(.95*len(xs)+.999)-1))],4) if xs else None
def main():
 cases=[json.loads(x) for x in CASES.read_text(encoding='utf8').splitlines() if x]
 baselines={(r['id'],r['model']):r for r in (json.loads(x) for x in BASE.read_text(encoding='utf8').splitlines() if x) if r['route']=='deterministic_baseline'}
 done={}
 if OUT.exists():
  for x in OUT.read_text(encoding='utf8').splitlines():
   if x.strip():r=json.loads(x);done[r['id']]=r
 try:
  for c in cases:
   if c['id'] in done:continue
   cid,mid=ObjectId(),ObjectId();msg={'_id':mid,'conversation_id':cid,'content':c['message'],'message_type':'TEXT','capture_provenance':{'source':'synthetic_notification','completeness':c['completeness']}}
   persist_start=time.perf_counter();database.messages.insert_one(msg);persist_seconds=time.perf_counter()-persist_start
   b=baselines[(c['id'],MODEL)]['analysis']
   analysis=MessageAnalysis(intent=b['intent'],category=b['category'],formality=b['formality'],priority=b['priority'],requires_reply=b['requires_reply'])
   bundle=propose_attention_compact([msg],c['context'],[],context_completeness=c['completeness'],model=MODEL)
   bundle['validation']=validate_proposal(bundle,[msg],cid,context_evidence=[])
   start=time.perf_counter();decision=attention_service.interpret(msg,analysis,'REVIEW_REQUIRED' if analysis.requires_reply else 'NO_REPLY_REQUIRED',bundle)
   allowed,reason=attention_service.validate_recommendation(msg,decision) if decision.get('kind') else (True,'NO_RECOMMENDATION')
   policy_seconds=time.perf_counter()-start
   row={'id':c['id'],'model':MODEL,'raw_output':bundle['raw_proposal'],'schema_valid':True,'validation':bundle['validation'],
    'semantic_used':decision['semantic_used'],'final_kind':decision.get('kind') if allowed else None,'severity':decision.get('severity') or 'NONE',
    'policy_valid':allowed,'policy_reason':reason,'expected':{k:c[k] for k in ('kind','severity','emergency','security','deadline','requires_reply')},
    'latency':{'semantic_wall_seconds':bundle['latency_seconds'],'validation_policy_seconds':policy_seconds,
      'message_persistence_seconds':round(persist_seconds,6),'model_timings':bundle.get('model_timings'),
      'total_semantic_path_seconds':bundle['latency_seconds']+policy_seconds}}
   with OUT.open('a',encoding='utf8') as f:f.write(json.dumps(row,ensure_ascii=True)+'\n');f.flush();os.fsync(f.fileno())
   done[c['id']]=row;print('saved',len(done),c['id'],round(bundle['latency_seconds'],2),flush=True)
 finally:mongo_client.drop_database(database.name)
 rows=[done[c['id']] for c in cases];times=[r['latency']['total_semantic_path_seconds'] for r in rows]
 summary={'model':MODEL,'cases':len(cases),'rows':len(rows),'complete':len(rows)==len(cases),
  'schema_valid':sum(r['schema_valid'] for r in rows),'evidence_valid':sum(r['validation']['valid'] for r in rows),
  'semantic_accepted':sum(r['semantic_used'] for r in rows),'recommendation_accuracy':[sum(r['final_kind']==r['expected']['kind'] for r in rows),len(rows)],
  'critical_emergency_recall':[sum(r['final_kind']=='EMERGENCY_REVIEW' for r in rows if r['expected']['emergency']),sum(r['expected']['emergency'] for r in rows)],
  'false_high':sum(r['severity']=='HIGH' and r['expected']['severity']!='HIGH' for r in rows),
  'total_semantic_path_mean_p95_seconds':[round(statistics.mean(times),4),p95(times)],
  'semantic_call_mean_seconds':round(statistics.mean(r['latency']['semantic_wall_seconds'] for r in rows),4),
  'model_component_means':{k:round(statistics.mean((r['latency'].get('model_timings') or {}).get(k,0) for r in rows),4) for k in ('model_load_seconds','prompt_eval_seconds','generation_seconds')},
  'validation_policy_mean_seconds':round(statistics.mean(r['latency']['validation_policy_seconds'] for r in rows),6),
  'measurement_note':'Single qwen3:4b tag; kept resident across this replay. This is semantic path latency only; it excludes the separate baseline message-analysis call.'}
 SUMMARY.write_text(json.dumps(summary,ensure_ascii=True,indent=2),encoding='utf8');print(json.dumps(summary,ensure_ascii=True,indent=2))
if __name__=='__main__':main()
