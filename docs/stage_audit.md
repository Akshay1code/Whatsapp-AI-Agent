# Personalized Agent Stage Audit

Audit date: 2026-12-20  
Regression baseline: `eval/regression_baseline.txt` (85 passed)

## Step 0 findings

- The existing safety proposal validation is present in
  `backend/intelligence/proposal_validation.py`; covered by
  `tests/test_proposal_validation.py` (13 focused tests previously green).
- Authentication and owner/device permission checks are centralized in
  `backend/api.py`; reply policy is in `backend/intelligence/decision_engine.py`.
  Existing regressions include `tests/test_backend_regressions.py`,
  `tests/test_outbox.py`, and `tests/test_agent_workflow.py`.
- `backend/services/assistant_service.py` uses the existing
  `INFERENCE_LOCK` and has a direct conversational route behind
  `ENABLE_COMPANION_ROUTER`.
- `backend/intelligence/workflow.py` is the existing LangGraph for message
  analysis and approval-only draft creation. `backend/intelligence/assistant_workflow.py`
  is the separate owner chat workflow.
- Mongo is the source of truth. Existing collections and repositories include
  `contact_profiles` (`backend/repositories/contact_profile_repository.py`),
  `agent_memories` (`backend/repositories/memory_repository.py`), `tasks`,
  `reply_drafts`, `alerts`, and `assistant_sessions` (`backend/config/database.py`).
  Chroma is accessed through `backend/config/vector_database.py` and the vector
  repositories/services. Existing background processing is in
  `backend/live_pipeline.py` and `backend/services/automation.py`.
- The frontend is React and already has overview/dashboard, alerts, tasks,
  approvals and assistant surfaces under `frontend/src/`; preserve its current
  design and mascot.
- Real dispatch remains out of scope. Existing outbox and simulated dispatch
  protections must remain authoritative.

## Model configuration finding

The assistant workflow reads `ASSISTANT_MODEL`, but the central setting in
`backend/config/buffer_settings.py` defaults to `qwen3:4b`. The separate
`backend/intelligence/llm.py` currently constructs `SafeChat` with the literal
`qwen3:4b`, so message analysis cannot follow the provisional development
model configuration. This is an EXTEND item: centralize model names and roles
in configuration, keep Qwen3 as production, set Qwen2.5:3b as the development
candidate, and retain Gemma 3:4b as a comparison option. Do not inspect or
record unrelated `.env` values. No model promotion is implied.

## Stage inventory

| Requirement | Status | Existing code / verification | Work needed |
|---|---|---|---|
| Owner personalization profile | EXTEND | `contact_profile_repository.py`; `tests/test_memory_personalization.py` | Add additive, provenance-bearing owner preferences and temporary instructions; explicit confirmation lifecycle. |
| Dynamic bounded context | EXTEND | `backend/intelligence/retrieval/context_assembler.py`, `context_builder.py`, `tests/test_context_budget.py`, `tests/test_context_retrieval.py` | Add owner-context slices by decision type, budget and contact isolation; expose metadata only. |
| Attention management | EXTEND | `decision_engine.py`, `schemas.py`, `workflow.py`, `tests/test_message_analysis.py` | Deterministic features, compatible multi-actions, validated decisions and safe fallback. |
| Agent proposal validation | EXISTS | `proposal_validation.py`, `tests/test_proposal_validation.py` | Keep all proposals untrusted and reject unsafe advice/actions before surfacing. |
| Owner assistant graph | EXTEND | `assistant_workflow.py`, `assistant_routing.py`, `tests/test_assistant.py`, `tests/test_agent_workflow.py` | Add bounded typed state, validated actions, clarification and tool budgets without weakening auth. |
| Proactive worker and alerts | EXTEND | `live_pipeline.py`, `services/automation.py`, `services/reminders.py`, `tests/test_batch_processing.py` | Reuse workers; add deterministic triggers, dedupe, cooldowns and quiet hours. |
| Feedback adaptation | NEW/EXTEND | Memory repositories exist; no verified owner feedback lifecycle found | Add scoped, expiring feedback and inferred preference promotion with undo. |
| Dashboard rendering | EXTEND | `frontend/src/Overview.jsx`, `Alerts.jsx`, `Tasks.jsx`, `Approvals.jsx`; `frontend/tests/integration.spec.js` | Render only validated API data and trace claims to stored records. |
| Evaluation harness | EXTEND | `eval/agent_model_eval.py`, `eval/fresh_architecture_heldout.jsonl` | Separate raw, validation and end-to-end metrics; expand and freeze held-out data before tuning. |
| Deterministic policy | EXISTS | `decision_engine.py`, `proposal_validation.py`; workflow/policy regression tests | Preserve as independent authority for every action. |
| Authentication, approval and outbox | EXISTS | `api.py`, `reply_draft_repository.py`, `services/automation.py`; backend and outbox tests | No bypasses; real WhatsApp remains disabled. |
| Local-only inference | EXISTS | `intelligence/llm.py`, `requirements.txt` | Keep Ollama local and centralize model configuration. |

## Stage gates

Stages are gated in order. Only proceed to the next stage after the current
stage's focused tests and full regression suite pass. Database changes must be
additive, with migration and rollback notes. Feature flags must default to the
existing behavior. No commit is possible in the current workspace because it
has no Git repository; use the existing timestamped checkpoint and report this
constraint instead of initializing or committing unrelated data.

## Continuation progress

### Stage 1 implementation complete for the requested acceptance scope

- Added model roles to `backend/config/buffer_settings.py`. Default profiles are
  production `qwen3:4b`, development `qwen2.5:3b`, alternative `gemma3:4b`;
  assistant inference selects by `ASSISTANT_MODEL_PROFILE` (default
  `development`). Message analysis remains on `PRODUCTION_MODEL`. The local
  `.env` had no model override. Model tags are also exposed by the authenticated
  agent health endpoint.
- Added additive `owner_profiles` storage and its unique `owner_id` index,
  preference repository, authenticated preference and instruction routes,
  bounded context service and Settings UI. `ENABLE_OWNER_CONTEXT` defaults to
  false and gates context use and message-level instruction resolution.
- Owner profile document shape: `{owner_id, preferences[],
  temporary_instructions[], feedback_history[], updated_at}`. Preference items
  contain `id`, `category`, `value`, `status` (`CONFIRMED`, `INFERRED`,
  `DISABLED`), `source`, `confidence`, `created_at`, `updated_at`, optional
  `expires_at`, and `update_history[]`. An inferred update cannot replace a
  confirmed record. HTTP create accepts only owner-confirmed data.
- Temporary instruction items contain `id`, `action` (`ACCEPT`/`DECLINE`),
  activity and optional contact scope, `start_date`, optional `end_date`,
  `timezone` (`Asia/Kolkata`), original text, scope, exception flag,
  `owner_confirmed`, lifecycle status, timestamps, expiry/revocation and
  supersession metadata, plus update history. Dates are stored as local date
  strings and expiry instants as timezone-aware Mongo datetimes. The resolver
  first honors system policy, then filters to confirmed applicable rules,
  ranks contact/activity/date specificity and explicit exceptions, and uses
  recency only to break equivalent-scope ties. Historical memory is context,
  never a competing instruction.
- API additions: `GET/POST /api/owner-profile/preferences`,
  `PATCH/DELETE /api/owner-profile/preferences/<id>`,
  `GET /api/owner-profile/instructions`,
  `POST /api/owner-profile/instructions/extract`,
  `POST /api/owner-profile/instructions`, and `PATCH/DELETE
  /api/owner-profile/instructions/<id>`. Existing owner authentication applies.
  Assistant chat accepts an optional validated `conversation_id` to select
  scoped context.
- Database migration: additive `owner_profiles` collection; no backfill.
  `create_indexes()` creates a unique index on `owner_id`. Rollback: set
  `ENABLE_OWNER_CONTEXT=false` or deploy the previous application; existing
  profile documents remain intact. Removing the collection is not required.
- Context prioritizes mandatory policy and confirmed active instructions.
  If these alone exceed the budget, it preserves them, marks `over_budget`,
  and the assistant returns a short safe fallback. Optional owner preferences,
  contact style, same-contact recent messages, summaries, commitments and
  confirmed tasks are added by stable priority and carry provenance IDs.
  Missing tasks/calendar data is never represented as availability.
- Matching instruction decisions in the incoming-message workflow produce
  terse language templates from the resolved action and a verified style
  preference. The existing policy gate still selects `DRAFT_REPLY` or
  `REVIEW_REQUIRED`; the normal approval/outbox rules remain in force. No
  dispatch path was added.
- Migration: no backfill is needed; the new `owner_profiles` collection is
  created lazily by Mongo and indexed by the existing `create_indexes()` path.
  Rollback: set `ENABLE_OWNER_CONTEXT=false` and remove the new Settings section
  or deploy the prior application version. Data stays additive in Mongo and
  can be retained or deleted separately; no existing documents are rewritten.
- The incoming-message path uses the stored conversation name for a persisted
  Mongo conversation ID when matching contact-scoped instructions; message
  text cannot redirect that scope. Synthetic IDs fall back to sender labels
  only in local tests/non-persisted callers.
- Final verification on 2026-12-20: complete `pytest -q` passed **102 tests in
  130.69s** (Step 0 baseline: 85 passed); frontend `npm run build` passed;
  Playwright `tests/integration.spec.js` passed **1 test in 21.9s** using the
  installed Microsoft Edge channel. The initial Playwright attempt without a
  browser failed because bundled Chromium was absent; no browser was
  downloaded. Edge ran the final journey successfully.
- A filtered pre-change workspace checkpoint is preserved at
  `.checkpoint-stage1-filtered-20261220-195616`; it contains source files and
  top-level Python tests, with credentials, chat fixtures, databases, virtual
  environments, dependencies, generated bundles and test reports excluded.
- Current evidence includes deterministic extraction/resolution tests,
  timezone and lifecycle tests, cross-contact context isolation, budget and
  feature-flag tests, authenticated API-to-Mongo create/list/revoke coverage,
  workflow policy-to-proposed-reply checks that assert approval remains
  pending, and the full Playwright local-owner journey in installed Edge.
  The browser journey covers preference add/edit, clarification, instruction
  create/revoke and the existing approval/outbox flow. Its simulated fixture
  does not dispatch real WhatsApp messages.
- Limitations to keep visible: schedule context currently comes from confirmed
  tasks only; there is no calendar connector. Natural-language extraction is a
  small deterministic grammar for the supported patterns, and ambiguous or
  unsupported wording asks for clarification. Reply phrasing is a small
  template set, not an LLM-generated style imitation. The Settings UI lets the
  owner edit profile preferences and structured instruction fields; the
  system does not infer profile facts automatically. Feedback adaptation and
  verified feedback promotion remain Stage 5 work. No calendar connector or
  multi-reviewer human usability study has been run. The
  `ENABLE_OWNER_CONTEXT` flag remains false by default for backwards
  compatibility; set it to true explicitly to apply context and message-level
  temporary-instruction resolution. Stage 2 was not started in this
  continuation. A Stage 1 gate pass does not promote a model or enable real
  dispatch.
