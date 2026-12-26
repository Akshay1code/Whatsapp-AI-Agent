"""Synthetic Playwright fixture. No workers or device calls."""
import os
import tempfile
from uuid import uuid4
name = "browser_" + uuid4().hex
os.environ.update(MONGODB_DATABASE=name, MONGODB_URI="mongodb://127.0.0.1:27017",
                  VECTOR_DATABASE_PATH=tempfile.mkdtemp(), USER_API_TOKEN=os.environ["TEST_OWNER"],
                  DEVICE_TOKEN=os.environ.get("TEST_DEVICE", uuid4().hex), HF_HUB_OFFLINE="1")
from app import app, database, create_indexes
import app as module
assert database.name == name
create_indexes()
from services.assistant_service import assistant_workflow
assistant_workflow.invoke = lambda *args: {"answer":"Synthetic answer","tools_used":["test"],"source_message_ids":[]}
from services.automation import now
from repositories.reply_draft_repository import save_draft
from repositories.memory_repository import upsert_memory
from services.reminders import alert
cid = database.conversations.insert_one(dict(conversation_type="PERSONAL",conversation_name="Test contact",last_message_at=now())).inserted_id
refs = dict(recipient_reference="testcontact",notification_id="testnote")
mid = database.messages.insert_one(dict(conversation_id=cid,sender_name="Test contact",content="Which day?",message_type="TEXT",received_at=now(),**refs)).inserted_id
context_mid = database.messages.insert_one(dict(conversation_id=cid,sender_name="Test contact",
    content="Synthetic context: the group discussed Saturday.",message_type="TEXT",received_at=now())).inserted_id
batch_id = "browser-synthetic-review-batch"
database.analysis_batches.insert_one(dict(batch_id=batch_id,conversation_id=cid,message_ids=[mid],status="COMPLETED",
    metrics=dict(queue_wait_seconds=0.2,llm_inference_seconds=0.8,total_processing_seconds=1.2,
                 context=dict(context_tokens=45))))
database.message_analysis.insert_one(dict(message_id=mid,incoming_ids=[mid],conversation_id=cid,batch_id=batch_id,
    source_message_ids=[str(context_mid)],model_name="synthetic-model",
    analysis=dict(intent="QUESTION",category="Question",priority="LOW",requires_reply=True),
    decision="REVIEW_REQUIRED",decision_reason="Ambiguous context; held for owner review.",
    approval_status="MANUAL_REVIEW"))
save_draft(mid,cid,"Sunday","Review this reply",metadata=dict(incoming_ids=[mid],**refs))
upsert_memory(cid,dict(memory_type="FACT",content="Test fact"))
alert("test","Review link",cid,[mid])
database.attention_items.insert_one(dict(conversation_id=cid,matter_key="browser-synthetic-emergency",
    kind="EMERGENCY_REVIEW",severity="HIGH",status="OPEN",
    recommendation="Review this potentially urgent message now.",
    policy_status="SOURCE_LINKED_REVIEW_ONLY",source_message_ids=[str(mid)],
    deterministic_signals=["credible_emergency_language"],uncertainty_indicators=["notification_history_incomplete"],
    uncertainty="Notification capture may omit messages and manually sent replies.",
    context_completeness="INCOMPLETE",authorized_action=False,
    created_at=now(),updated_at=now(),last_signal_at=now(),occurrences=1,escalation_count=0))
try:
    from werkzeug.serving import make_server
    from threading import Thread
    import sys
    server = make_server("127.0.0.1",0,app,threaded=True)
    Thread(target=server.serve_forever,daemon=True).start()
    print("READY",server.server_port,flush=True)
    sys.stdin.readline()
    server.shutdown()
finally:
    database.client.drop_database(name)
