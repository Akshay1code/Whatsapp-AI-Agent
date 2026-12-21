# Stage 2: context aware attention and policy validated recommendations

## Architecture and opt in

`ENABLE_STAGE2_ATTENTION` is a separate opt in flag and defaults to `false`.
When false, message processing does not persist attention items and the
dashboard hides them. Context capture provenance is still recorded because it
describes ingestion, not a recommendation. When true, the existing message
analysis output supplies the raw model interpretation; deterministic signals
and a source check independently validate recommendations. There is no extra
model call. This flag does not depend on `ENABLE_OWNER_CONTEXT`: either flag
can be enabled independently. Owner instructions and existing reply policy
remain authoritative; an attention recommendation never authorizes a reply,
task, reminder, or security action.

## Persistence

MongoDB `attention_items` is additive and indexed by lifecycle/severity/time,
conversation/matter/lifecycle, and source message IDs. Items contain:

- `conversation_id`, stable `matter_key`, kind, severity, status and confidence
- raw structured analysis fields, deterministic signal identifiers, and
  source message IDs
- `context_completeness`, explicit uncertainty indicators and explanation
- review-only recommendation, `policy_status`, `authorized_action: false`
- timestamps, occurrence count, cooldown, escalation count and reason

Lifecycle states are `OPEN`, `ACKNOWLEDGED`, `DISMISSED`, and `RESOLVED`.
Repeated evidence for an active matter adds source IDs and increments its
occurrence count. A four hour cooldown avoids repeated attention. Higher
severity or newly observed credible emergency evidence can reopen/escalate an
item during cooldown. Resolved or dismissed records and all original messages
remain available.

Notification messages carry `capture_provenance.source=android_notification`
and `completeness=INCOMPLETE`. Historical imports carry
`source=whatsapp_export`, `completeness=UNKNOWN`, source filename and the
existing import fingerprint. Conversation capture metadata never marks an
archive complete unless a future explicit completeness workflow establishes
that claim. No implementation assumes that a notification stream includes
every incoming message or manually sent owner reply.

Message record kinds distinguish `notification_message` and
`historical_import`. Draft records begin as `generated_draft`, become
`approved_draft` only after owner approval, and `simulated_dispatch` only after
the simulated outbox result. Provenance history records those transitions.
No simulated send creates a verified outgoing message.

## Policy and user experience

Formality alone produces no attention item. Explicit urgency is bounded by
matter deduplication and cooldown. Emergency language is assessed independently
of historical casual behavior. Credential/code requests get a verification
recommendation without labeling an unknown contact malicious. Task, deadline,
reminder and approval recommendations ask the owner to review/confirm; no task
or reminder is created from an attention item. Recommendations require a
persisted source message in the same conversation. The dashboard and Alerts
view show source links, uncertainty, acknowledgement, dismissal and resolution.
These lifecycle actions do not delete or mutate original messages.

## Verification

Run the default backend suite, live Stage 1/2 integration tests, held-out
evaluation, browser journey and frontend build with:

```powershell
backend\venv\Scripts\python.exe -m pytest -q
backend\venv\Scripts\python.exe -m pytest -q -m integration -s tests/test_live_integration.py
backend\venv\Scripts\python.exe eval/stage2_attention_eval.py
$env:BROWSER_CHANNEL = 'msedge'
cd frontend
npx playwright test tests/integration.spec.js
npm run build
```

`eval/stage2_attention_heldout_v3.jsonl` contains 130 UTF-8 synthetic cases. The
raw 24-case Stage 2 results are preserved at
`eval/stage2_attention_results_original24.json`. The invalid PowerShell-encoded
v2 attempt is separately preserved and excluded. Raw model classification,
deterministic severity, and final recommendation scores are recorded in
`eval/stage2_attention_results_v3.json`, with category denominators, source-link
integrity, semantic signal checks, mean/P95 latency, and representative failures.
The set is synthetic and not independently blinded. Its semantic check validates
source-linked rule support, not general natural-language entailment. Lifecycle
and deduplication regressions additionally cover paraphrase merging, different
matters, escalation, resolved-item reopening, duplicate message IDs, and six
concurrent writes. These results are not production-rate estimates.

## Migration and rollback

The collection and indexes are additive and are created by `create_indexes()`.
No backfill is needed. Roll back by setting `ENABLE_STAGE2_ATTENTION=false` or
deploying the preceding application version. Existing attention items and
provenance fields remain intact; messages are not deleted. Production model
settings and real dispatch remain unchanged.


## Acceptance follow-up

All four combinations of `ENABLE_OWNER_CONTEXT` and `ENABLE_STAGE2_ATTENTION`
were exercised with ordinary and urgent messages. A policy-required review may
correctly stop before draft/outbox creation. The live matrix passed 8/8.
Reliability remains partial: the corrected 130-case evaluation measured 80%
important-message recall, 3.75% false HIGH alerts, and 68.46% recommendation
accuracy. Hindi/Marathi emergency, group, faculty, and short ambiguous cases
remain weak. Keep the feature opt-in and do not infer production readiness from
these synthetic results.

## Opt-in multilingual normalization

`ENABLE_MULTILINGUAL_NORMALIZATION` defaults to `false` and is independent of
`ENABLE_OWNER_CONTEXT` and `ENABLE_STAGE2_ATTENTION`. When enabled, the input
message remains authoritative and unchanged. The analysis prompt receives the
original text alongside a clearly labeled untrusted English normalization.
Only Hindi and Marathi written in Devanagari are routed to translation today;
English, Hinglish, Romanized Marathi and Spanish use direct classification.
Unknown language routes directly with an uncertainty marker. Failed or
rejected normalization requires owner review. The versioned MongoDB
`language_normalizations` cache is keyed by conversation, source text,
language, model and model version, and links metadata back to the original
message.

Gemma 3 4B is the installed, local prompt-based translation candidate, not a
dedicated translation checkpoint. IndicTrans2 (200M) could not be fetched in
this environment because the repository requires gated access; NLLB-200
distilled 600M is research-only/non-commercial under its model card. Network
download access was unavailable, with 16.85 GB total RAM, 3.78 GB free RAM and
an RTX 3050 Laptop GPU with 6 GiB. No new model was installed. Existing
qwen3:4b remains the production message model, and qwen2.5:3b remains the
effective assistant model.

The separate fresh 175-case multilingual benchmark is frozen at
`eval/multilingual_adaptive_heldout_160.jsonl`; its generator is
`eval/generate_multilingual_benchmark.py`. The comparative evaluator records
model `requires_reply`, deterministic severity and final policy-validated
recommendations separately for direct, translation-assisted and adaptive
routes across qwen3:4b, qwen2.5:3b and gemma3:4b. Translation status and
latency are recorded per case. These synthetic references are not blinded
human ratings and cannot establish broad semantic translation quality. The
actual scored results and completion status are in
`eval/multilingual_architecture_results_20261222.json`.

An explicit live integration test runs the real batch workflow with the
normalization flag on and off, verifies persisted metadata, and confirms that
the original Hindi notification remains byte-for-byte unchanged. The cache and
translation route do not change reply policy, dispatch state or model
configuration.

### Multilingual follow-up (2026-12-22)

The frozen 175-case controlled benchmark completed direct classification for
all three installed models, but not the full nine-group route/model matrix.
The direct deterministic severity accuracy was 57.7% (101/175), important
message recall was 43.4% (46/106), and false HIGH rate was 3/79 (3.8%).
Recommendation accuracy was 56.6% (99/175). Recall was 5/20 for Hindi, 6/20
for Marathi, 1/10 for Romanized Marathi, and 4/10 for Spanish emergencies.
The direct raw requires-reply scores were 64.0% for qwen3:4b, 70.3% for
qwen2.5:3b and 70.9% for gemma3:4b. Deterministic severity and recommendation
results are shared across those model groups because policy signals read the
original message. These numbers show material language coverage gaps and are
not acceptance for broader rollout.

Only 111/175 translation-assisted qwen3:4b cases completed before the matrix
was stopped for runtime. That partial, order-biased slice had 79.3%
requires-reply accuracy, 47.7% severity accuracy, 46.8% recommendation
accuracy, 15/69 translation rejects/failures, and 11.36 second mean / 25.52
second P95 latency. No adaptive group or translation-assisted group for the
other reasoning models completed. Do not compare this partial slice as if it
were a full held-out architecture result. Exact rows and denominators are in
`eval/multilingual_architecture_summary_20261222.json` and
`eval/multilingual_architecture_results_20261222.json`.

The live 18-case feature-flag and normalization integration suite passed. A
real Hindi notification was translated by Gemma 3 4B in 8.57 seconds, the
source text remained unchanged, and the workflow required owner review. The
default suite passed 131 tests; the frontend production build and Edge browser
journey passed. Stage 2 remains partial because of the measured held-out
recall gap and incomplete route/model matrix. Keep all three flags off by
default and do not claim production readiness.
