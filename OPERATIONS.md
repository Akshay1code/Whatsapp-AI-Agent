# WhatsApp AI Agent local test guide

## Start for controlled owner testing (Windows PowerShell)

Use five separate PowerShell windows from the repository root. Keep every listener on `127.0.0.1`; do not expose Flask, Vite, MongoDB, Ollama, or the translator through a public tunnel for this test. Use an isolated local MongoDB database and vector path so existing owner data is not mixed with test records.

### 1. MongoDB

If MongoDB is installed as a Windows service, start it in the first window:

```powershell
Get-Service MongoDB
Start-Service MongoDB
Test-NetConnection 127.0.0.1 -Port 27017
```

`Start-Service` may require an elevated PowerShell window. If MongoDB is already running, leave it running.

### 2. Ollama and the configured models

In the second window, start the local Ollama server if it is not already running:

```powershell
ollama serve
```

In another PowerShell window, verify the model inventory and pull only a missing configured model:

```powershell
ollama list
ollama pull qwen3:4b
ollama pull qwen2.5:3b
```

`qwen3:4b` is the configured production message-analysis model. The default assistant profile is `development`, which uses `qwen2.5:3b`. Pulling a model already present is unnecessary.

### 3. Backend and local settings

Create a local-only config from the blank example and generate missing owner/device tokens without printing them:

```powershell
if (!(Test-Path .\backend\.env)) { Copy-Item .\backend\.env.example .\backend\.env }
& .\backend\venv\Scripts\python.exe .\backend\setup_owner.py
```

Keep these variables in `backend/.env`; do not paste their secret values into a terminal transcript or commit them. Set the following local values there when isolating the owner-test data:

```text
MONGODB_URI
MONGODB_DATABASE
VECTOR_DATABASE_PATH
BIND_HOST=127.0.0.1
OLLAMA_HOST=http://127.0.0.1:11434
PRODUCTION_MODEL=qwen3:4b
DEVELOPMENT_MODEL=qwen2.5:3b
ASSISTANT_MODEL_PROFILE=development
ENABLE_STAGE2_ATTENTION=true
ENABLE_SEMANTIC_ATTENTION=false
ENABLE_OWNER_CONTEXT=false
ENABLE_MULTILINGUAL_NORMALIZATION=false
ENABLE_ISOLATED_INDIC_TRANS2=false
USER_API_TOKEN=<generated locally>
DEVICE_TOKEN=<generated locally>
```

Keep `MONGODB_DATABASE` and `VECTOR_DATABASE_PATH` dedicated to owner testing. The deterministic attention baseline is opt-in with `ENABLE_STAGE2_ATTENTION=true`; semantic recommendation and translation remain off. `USER_API_TOKEN` and `DEVICE_TOKEN` must be distinct. `WEBHOOK_TOKEN` is only a legacy fallback when `DEVICE_TOKEN` is empty. Do not configure real dispatch; this project only supports simulated dispatch.

Start Flask in the third window:

```powershell
& .\backend\venv\Scripts\python.exe .\backend\app.py
Invoke-RestMethod http://127.0.0.1:5000/health
```

The app reads additional optional controls from `backend/.env`: `ENABLE_QUERY_REWRITE`, `BUFFER_DEBOUNCE_SECONDS`, `BUFFER_MAX_WAIT_SECONDS`, `BUFFER_MAX_MESSAGES`, `LLM_MAX_CONCURRENCY`, and the context token budget variables. Keep tracing variables false. Do not set the experimental flags to true during baseline owner evaluation.

### 4. React dashboard

In the fourth window:

```powershell
Set-Location .\frontend
npm ci
npm run dev
```

Open `http://127.0.0.1:5176` and authenticate with the locally generated owner token. Vite proxies `/api` to `http://127.0.0.1:5000`; `VITE_API_BASE_URL` is optional and should remain loopback-only.

### 5. Optional IndicTrans2 service

Translation is experimental and stays disabled unless explicitly enabled. In the fifth window:

```powershell
$env:HF_HOME = Join-Path $env:USERPROFILE ".cache\huggingface"
$env:INDICTRANS_SERVICE_HOST = "127.0.0.1"
$env:INDICTRANS_SERVICE_PORT = "5001"
& .\translation_service\.venv\Scripts\python.exe .\translation_service\service.py
```

This uses the existing pinned local snapshot and does not download weights. Set `ENABLE_ISOLATED_INDIC_TRANS2=true` only for a separate experimental run; optional client controls are `INDICTRANS_SERVICE_URL`, `INDICTRANS_SERVICE_TIMEOUT_SECONDS`, and `INDICTRANS_SERVICE_MAX_CONCURRENCY`. A missing local model snapshot or stopped service must leave the original message intact and produce an uncertainty-aware fallback.

The dashboard can inspect original messages, their recorded interpretation and workflow decision, retrieved context source messages, attention rationale/evidence/uncertainty, and batch latency. There is no recommendation feedback endpoint today; memory correction is separate and does not train a model. Keep owner observations and all message data in the local database. Never add real conversation text, contacts, or credentials to evaluation artifacts or Git.

## Setup

Use Python 3.11 and one local backend process. Run PowerShell in the project root. Keep the existing virtual environment if present. On a fresh machine, create it with `py -3.11 -m venv backend\venv`. Install MongoDB, Ollama and the existing Qwen3 model locally. The multilingual embedding model downloads on first use if uncached. The live pipeline test requires a cached copy.

~~~powershell
$py = ".\backend\venv\Scripts\python.exe"
& $py -m pip install -r backend/requirements.txt
& $py -m pip check
if (!(Test-Path backend/.env)) { Copy-Item backend/.env.example backend/.env }
ollama list
~~~

Set two different, random 32-byte secrets as USER_API_TOKEN and DEVICE_TOKEN in backend/.env using a password manager. Keep MongoDB, Chroma and Ollama local. Existing installations need the new variables even when WEBHOOK_TOKEN is already set. Leave tracing disabled. Use `ollama serve` if the local server is stopped and `ollama pull qwen3:4b` only if the model is missing. Use one LLM slot. Keep Qwen at 4096 tokens and embeddings on CPU.

Back up existing data before initializing indexes. For an empty sandbox set MONGODB_DATABASE and VECTOR_DATABASE_PATH in the shell before starting.

~~~powershell
$env:MONGODB_DATABASE = "manual_" + [guid]::NewGuid().ToString("N")
$env:VECTOR_DATABASE_PATH = Join-Path $env:TEMP $env:MONGODB_DATABASE
& $py backend/init_db.py
& $py backend/app.py
~~~

Stop with Ctrl+C. Health checks MongoDB only. Open another terminal and run `Invoke-RestMethod http://127.0.0.1:5000/health`. The API listens on loopback by default. Do not expose Flask directly to the internet. The manual database and vector directory persist until explicitly removed. Keep them separate from personal data.

## Reproducible tests

~~~powershell
& $py -m pytest tests -q
& $py backend/fresh_eval.py
& $py backend/live_pipeline.py
~~~

The first command runs deterministic checks with genuine isolated MongoDB and controlled inference substitutes. The outage case uses an unreachable loopback service. The second calls the real Qwen model on fresh synthetic examples. The last uses real MongoDB, cached CPU MiniLM, local Chroma and Ollama. It invokes the existing worker functions synchronously with debounce disabled and simulates owner approval of a synthetic draft. No live Android transport exists. If the model withholds the draft, the test fails visibly. Generated databases are dropped in cleanup. Windows temporary vector directories can remain. Use the [API contract](API.md) for manual requests.

## MacroDroid simulation contract

For a trusted private Wi-Fi network only, keep Flask on loopback and start the optional HTTP listener in another PowerShell terminal from the project root. HTTP carries the token and message in clear text. Use a private tunnel on untrusted networks. Never port-forward this listener.

```powershell
backend\venv\Scripts\python.exe backend/phone_listener.py 192.168.1.3/24 --phone 192.168.1.5
```

Replace the addresses with the current PC Wi-Fi address and subnet prefix, then the phone address. Omitting `--phone` allows clients on that subnet. The listener runs independently of Flask. Restart it after a PC reboot or Wi-Fi address change. Stop with Ctrl+C when running interactively.

Open `http://192.168.1.3:5000/health` from the phone. Configure MacroDroid to POST JSON to `http://192.168.1.3:5000/api/notification` with the device header described below. A 401 indicates failed authentication, 415 indicates a missing or incorrect JSON content type and 502 means the relay could not complete the local Flask request.

These are required adapter capabilities, not a claim that a particular Android version exposes them. Start with synthetic local notifications. Use a private authenticated tunnel or a controlled HTTPS gateway to the loopback backend. Never put either credential in a URL, log, public macro or screenshot.

1. Use a notification trigger scoped to WhatsApp. Grant notification access only on a test device. Provide the sender, text, stable opaque conversation identifier, and a notification-instance identifier. Maintain a local mapping to the exact original notification and account. Never derive identity from a display name. A reused Android notification slot is insufficient. Include a unique event_id that stays constant across webhook retries.
2. Configure HTTP requests with X-Webhook-Token set from a protected device variable. Use application/json. POST /api/notification with sample body `{"sender":"Sample","message":"What time does yoga begin?","recipient_reference":"samplePerson","notification_id":"sampleInstance","event_id":"sampleEvent"}`. Do not install a WhatsApp reply action.
3. On the owner side use Bearer authentication. Verify the contact identity before PATCHing its profile with `{"user_verified":true,"reply_allowed":true}`. Default mode is HUMAN_APPROVAL. Inspect the decision, evidence and exact draft. Approve its version per API.md. The automated synthetic test provides a known history item for this exercise.
4. Poll GET /api/device/pending at a modest interval, e.g. 30 seconds. Parse items. Require exactly one active notification with the same recipient, account, package, notification instance and an available inline reply capability. If any check fails, POST /api/device/{dispatch_id}/claim with match MISSING, EXPIRED or AMBIGUOUS. Stop immediately. If the device cannot provide stable IDs, disable dispatch polling and keep ingestion unbound.
5. On an exact match POST the claim with `{"match":"EXACT","recipient_reference":"samplePerson","notification_id":"sampleInstance"}`. Continue only on CLAIMED and simulation true. **Do not send anything.** Recheck the mapping and POST /api/device/{dispatch_id}/report with the same fields plus claim_id and result SIMULATED. Confirm the owner history shows SIMULATED and no outgoing message was created.
6. For a definite simulated failure use FAILED. For uncertainty report UNKNOWN_DELIVERY or let the lease expire. Never repeat an execution after a timeout. Reconcile manually. Test cancellation, replaced notifications, duplicate names, multiple WhatsApp accounts, grouped notifications, a locked phone, process restart and offline operation.
7. Real dispatch requires a separate implementation, explicit owner activation, device capability validation and independent reliable execution receipts. No setting here can enable it. No unofficial clients, screen clicks or accessibility automation are used.

## Backup and recovery

Stop workers, disable intake and turn on kill_switch before taking a consistent backup. Use MongoDB Database Tools and a private encrypted volume. Replace the database name and target path below with your own. Keep credentials separate and protected. Never restore over the only copy.

~~~powershell
mongodump --db whatsapp_agent --archive=D:\Private\agent.archive --gzip
mongorestore --archive=D:\Private\agent.archive --gzip --nsFrom="whatsapp_agent.*" --nsTo="agent_recovery.*"
$env:MONGODB_DATABASE = "agent_recovery"
$env:VECTOR_DATABASE_PATH = "D:\Private\recovered-index"
& $py backend/init_db.py
& $py scripts/backfill_embeddings.py
~~~

Back up the original .env via a secret manager. MongoDB is canonical. Rebuild vectors into an empty private directory. Review any index errors and resolve duplicate identities before starting workers. Keep device polling off, rotate keys, review queued jobs, cancel obsolete work, and leave UNKNOWN_DELIVERY untouched. Verify counts and history in isolation before switching databases. Never replay old dispatch records. On a normal restart the same database retains reminders, leases, approvals and idempotency keys.

## Future deployment

Keep the phone adapter and inference private. Put a TLS gateway with per-device identity, owner sessions, request limits and audit controls ahead of a production WSGI service. Separate scheduled jobs and inference into dedicated processes with central leases and quotas before scaling. Use encrypted MongoDB with point-in-time restores, a private embedding index and monitored GPU workers. Replace the current process-local limits and single-owner assumptions before allowing multiple replicas or tenants. No cloud resources were provisioned.

## Browser startup

From the project root run `backend\venv\Scripts\python.exe backend/setup_owner.py` to fill missing credentials without printing them. Run `backend\venv\Scripts\python.exe backend/app.py` once. Use a second PowerShell window in frontend for `npm ci` followed by `npm run dev`. Open http://127.0.0.1:5176 and use USER_API_TOKEN. The Vite proxy forwards /api to local Flask. Keep both listeners on loopback. The browser never needs a device credential.

See [the integration guide](frontend/README.md) for architecture, fixture isolation, the manual checklist and known limitations.

