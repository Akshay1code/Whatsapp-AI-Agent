# Backend implementation and readiness

**Local simulation is ready for integration testing. Real delivery is disabled.** See [API contract](API.md) and [setup, device, backup and deployment guide](OPERATIONS.md).

## Architecture

~~~mermaid
flowchart TD
    A[Device webhook] --> B[Device authentication and identity]
    B --> C[(MongoDB messages and pending flags)]
    C --> D[Per-conversation buffer]
    D --> E[Leased analysis batches]
    C --> F[CPU MiniLM worker]
    F --> G[(Chroma)]
    G --> H[Hybrid retrieval and budgeted context]
    E --> H
    H --> I[LangGraph and local Qwen3 4b]
    I --> J[Risk and permission policy]
    J --> K[Validated draft or neutral fallback]
    J --> L[Review task or alert]
    I --> M[Memory and summary worker]
    M --> N[(Memories and inferred tasks)]
    N --> L
    O[Owner API] --> P[Exact text and version approval]
    K --> P
    P --> Q[(MongoDB embedded outbox)]
    Q --> R[Device claim with exact match]
    R --> S[Simulated acknowledgement]
    R --> T[Cancel or quarantine uncertain delivery]
~~~

## Implementation

* Existing analysis workers, repositories, LangGraph, context retrieval, CPU embeddings and inference semaphore remain in use. The risk engine checks raw eligible texts across the batch, relationship, permissions, formality, intent, and risk markers. Ineligible messages receive an IGNORE record. No OTP or credential response is intended.
* Classification now distinguishes information questions from action requests and suppresses unnecessary standalone acknowledgements and jokes. A small synonym map permits equivalent supported wording. Negated evidence receives an extra check. Inadequate support results in review. Fallback is restricted to three neutral acknowledgements with an alert and owner approval. It cannot autonomously promise future action.
* services/reminders.py creates source-linked, inferred academic, deadline and commitment tasks from actual message wording behind event or commitment memories. Pending important replies can create review tasks. No deadline is inferred from relative language. Confirm and schedule via the API. UTC storage, Kolkata display, MongoDB alerts and idempotent reminder keys. The worker checks approximately once per minute when available and also on alert listing. No push notifications.
* services/automation.py embeds the outbox in reply_drafts. One conditional MongoDB write approves the immutable version and queues it. A single claim is accepted. Policies, age, latest notification and binding are rechecked. Jobs cannot return to QUEUED after claim. Lease expiry quarantines uncertainty. No Telegram, WhatsApp, accessibility, click automation or real dispatcher is installed. DISPATCHED is reserved. There is no simulated outgoing message insertion.
* api.py and app.py separate user and device access. Output filtering masks recognized secrets, and configured tokens are removed from text. Real raw conversations remain sensitive at rest. Queue intake has soft capacity limits, pagination bounds reads, indexes enforce identities, and settings default to human approval. Group claims need two permissions. One process is required for shared locks, quota checks and inference.
* Deployment changes include backend/.env.example, requirements.txt, init_db.py, .gitignore and loopback binding. No frontend changes or public deployment.

## Evidence

| Check | Result |
|---|---|
| Regression suite | 73 passed in 23.60 seconds, isolated local MongoDB |
| Live pipeline | Passed, final run 28.37 seconds including startup and cached CPU model load |
| Live synthetic evaluation | 12 real Qwen cases, 11 correct intents and 10 correct reply decisions |
| Mean live case time | 1.82 seconds including one 8.09-second cold case |
| Fresh answer coverage | 1 of 3 supported questions produced a draft. No draft on the other 9 cases without a reference answer |
| Database bootstrap | Two successive runs succeeded in a disposable database |
| Installed dependencies | pip check passed |
| Physical device, real sends, backup restoration | Not executed |

[Fresh cases](backend/fresh_eval.py) and [raw results](backend/quality/fresh.jsonl) are independent of the unchanged historical held-out set. The laptop joke was mistaken for a question and a campus update was flagged for reply. The validated paraphrase was “Yoga begins at sunrise.” The auditorium and pickup questions were withheld. These are automatic checks, without independent human ratings or evidence of general coverage improvement.

The live script uses a Flask test client and worker functions in sequence. It exercised a synthetic webhook, real MongoDB, buffering, batch claiming, Chroma vector retrieval, context assembly, LangGraph, Qwen, policy, draft, scripted human-approval API call, device queue, atomic claim, simulation report and absence of confirmed outgoing messages. Separate tests covered authentication, same-name contacts, races, revoked permission, expiry, duplicate events and approvals, uncertainty, restart recovery in a new interpreter, quiet hours, rate limits, an unreachable local Ollama endpoint, reminders and imports. This does not establish actual Android delivery or sustained-load capacity.

## Production-readiness checklist

- [x] Local-only default, separate credential roles, simulation enforced and exact-version approval.
- [x] Synthetic end-to-end run and automated recovery checks.
- [x] Setup, API, backup procedure and future architecture documented.
- [ ] Validate device-specific notification identity, replacement, group handling and reliable execution receipts on physical hardware.
- [ ] Obtain explicit activation and perform a separate real-transport safety review. No live activation switch exists here.
- [ ] Independently review classifier accuracy, redaction, prompts and reply quality on fresh multilingual cases. Rules can miss sensitive phrases or hide harmless text. Low draft coverage remains a limitation.
- [ ] Add production identity management, encrypted storage, secret rotation, TLS, retention policy and audited restore rehearsal. The single-owner credentials are local development credentials.
- [ ] Load-test queues, add durable scheduling and monitoring, and coordinate quotas across processes before scaling. Historical collections grow over time. Manual-review tasks and uncertain deliveries require reconciliation. Alert timing depends on worker availability.
- [ ] Confirm legacy data mapping. Missing device identity isolates webhook events. Name-based historical imports are separate from bound conversations. Legacy drafts without version or recipient evidence cannot be dispatched.
