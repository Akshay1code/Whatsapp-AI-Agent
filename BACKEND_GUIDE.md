# Backend guide

Run from the project root in PowerShell. Keep MongoDB on localhost. Set USER_API_TOKEN and DEVICE_TOKEN in backend/.env before running the API. Keep one backend process and LLM_MAX_CONCURRENCY=1 on the 4 GB GPU. Ollama uses qwen3:4b with thinking disabled and num_ctx=4096. The existing multilingual encoder stays on CPU.

## Import a real export

Export without media in WhatsApp, unzip locally and use the UTF-8 .txt file. Keep private exports outside the repository. Use the exact owner label from the transcript and the exact conversation name seen by the webhook. Repeat --owner for aliases. Add --type GROUP for groups. Use --month-first for US numeric dates.

~~~powershell
$python = ".\backend\venv\Scripts\python.exe"
$chat = "D:\Private\WhatsApp Chat with Sam.txt"
& $python backend/import_chat.py $chat --owner "My Name" --name "Sam"
~~~

Check the database, total and outgoing counts against the export. Only then run the same command with --commit. The command writes originals to MongoDB, updates imported_style from up to 200 outgoing records, and queues indexing. Start the backend to drain the queue. Imports do not create reply batches. Reuse the same filename and mapping for duplicate detection. Equal sender, timestamp and content in the same export collapse to one record. A renamed export can duplicate records. Dates are naive local wall times. Bracketed iOS headers, system events and attachment markers may need cleanup. No actual chats were imported during development.

## Reproduce checks

~~~powershell
& $python -m pytest tests -q
ollama list
& $python backend/evaluate_local.py
~~~

Tests use a fresh local MongoDB database and temporary vector directory. Summary checkpoint and model boundary tests substitute deterministic functions. The separate live evaluation needs a cached multilingual MiniLM model, local Ollama and local MongoDB. Both suites drop their generated database on normal exit. Temporary Chroma directories may remain on Windows. The evaluation prints synthetic data only. The row columns are case index, elapsed seconds, model seconds, estimated context size, intent match, formality match, reply requirement match, intent, decision and draft. P@1 checks the last history item. Grade drafts manually for useful answers or clarifications, unsupported claims and policy breaches.

For current authorization, sandbox setup and simulated delivery, follow [Operations](OPERATIONS.md) and the [API contract](API.md).

## How it works

* The message itself carries a pending_buffer flag. A worker can restart after insertion and retry adding its ID to the conversation buffer. MongoDB set insertion prevents duplicate IDs. Flushing freezes a list of IDs and creates a repeatable batch key. Claim attempts protect completion writes from an older worker.
* The workflow analyzes eligible texts as one request. The analysis is keyed by the last eligible message. Source IDs preserve the other messages. Generated memories start as INFERRED and keep batch provenance.
* Query expansion appends nearby text without calling Qwen or translating. Retrieval adds weighted reciprocal ranks from original and expanded vector searches, keywords and recent messages. Explicit corrections get extra weight. HYBRID_MIN_SCORE defaults to 0.15, RECENCY_WEIGHT to 2 and VECTOR_DISTANCE_THRESHOLD to 0.75. Recent history can also enter independently of ranked hits.
* CONTEXT_TOKEN_BUDGET defaults to 4096. CONTEXT_SYSTEM_RESERVE defaults to 1400 and CONTEXT_OUTPUT_RESERVE to 500. The planner counts UTF-8 bytes as a conservative token upper estimate. Current messages go first. History, memory, summary and profile take turns using remaining space. Omitted rows are counted. Oversized batches enter MANUAL_REVIEW and remain in MongoDB. SafeChat redacts the final prompt and rejects oversized prompts and incomplete generation.
* The idle memory worker checks summaries every SUMMARY_INTERVAL_SECONDS (default 3600). It retains ten recent records outside the summary, folds a bounded prefix into the previous inferred summary, and checkpoints only included IDs. MongoDB keeps all originals. The checkpoint list grows with history. Large backlogs need multiple intervals. A single oversized summary record can stall progress.
* The assistant router has read-only tools. Approval stays outside the model. Regex redaction and instruction detection are heuristic. Keep database files, local logs, exports and the API private. Disable external tracing. Worker concurrency is process-local. Each model call may take up to the configured client timeout. Recovery is idempotent at individual writes, without a distributed transaction.

## Changed files

All names below have the .py extension unless specified.

* backend/ app, evaluate_local, import_chat
* backend/config/ buffer_settings, database
* backend/intelligence/ agent_state, assistant_workflow, llm, prompts, reply_generation, schemas, workflow
* backend/intelligence/retrieval/ context_assembler, context_builder, context_retriever, query_rewrite
* backend/preprocessing/ historical_importer
* backend/repositories/ analysis_repository, batch_repository, buffer_repository, contact_profile_repository, memory_job_repository, memory_repository, message_repository, reply_draft_repository, summary_repository, vector_job_repository
* backend/services/ assistant_service, assistant_tools, memory_service, message_analysis_service, summary_service, vector_index_service
* tests/ conftest, test_backend_regressions
* BACKEND_GUIDE.md
