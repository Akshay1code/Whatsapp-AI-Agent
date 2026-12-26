# Stage 3.1: notification routing and reply drafts

## Flow

Authenticated notification POST → deterministic system filter → parser → existing
conversation resolution/deduplication/persistence → existing worker/LangGraph
eligibility → context requirement → existing intent/attention analysis → existing
policy → route-specific draft → human approval.

The filter runs before conversation creation, dedup reservation, persistence or
background work. Only generic WhatsApp/WhatsApp Business titles with exact known
status text, count summaries, or anchored progress formats are ignored. Identical
text from a named sender or group remains a message. Unknown app-title content is
retained unresolved rather than discarded. No model participates in filtering.

Special reply/mention titles can reveal the sender through `Name: content`, but
that does not identify whether the original conversation was a group. The sender
is retained separately; conversation identity stays UNRESOLVED and reply
eligibility rejects it. Raw notification title and text remain unchanged in the
existing message fields used by dispatch. No quoted message is fabricated.

## Context and generation

- NOT_REQUIRED: obvious greetings, bounded arithmetic and a small number of
  unambiguous public-question forms. Other public questions can take the structured
  model classifier. No historical, vector, summary or memory retrieval. Only
  contact settings and confirmed owner communication/language preferences guide
  public generation.
- REQUIRED: private history, owner information, commitments or safety-sensitive
  requests. Uses existing conversation-scoped retrieval and strict evidence
  validation. Existing policy can still prohibit drafting.
- UNCERTAIN: ambiguous follow-ups or classifier failure. Reads at most three
  previous messages in the same conversation, under the existing context budget;
  no vector search, summaries or persistent memories.

The calculator accepts two bounded integer operands and addition, subtraction or
multiplication. It never evaluates code. It returns a concise numeric answer.
Public answers use existing structured Ollama generation without a private-history
evidence requirement. Sensitive-output, control-character and personal-claim
checks apply. Unsupported private answers fall back to a language-aware generic
clarification for human approval, not an unrestricted second generation attempt.

No dynamic tools or dashboard-wide access were added. Intent, attention, policy,
contact verification and approval checks remain in their existing positions.
Public questions no longer trigger the selective-mode “missing history” fallback;
they still produce only a pending draft.

## Observability

The batch's latest message stores `routing.context_requirement`, `context_reason`,
`retrieval_occurred`, `reply_strategy`, `validation_rejection_reason`, and
`processing_latency_seconds`. Draft metadata also includes routing. Latency covers
the graph, not queue waiting or device delivery. Fields can be null when eligibility
or policy prevents that stage from running. Retrieval describes conversation-data
retrieval, not loading owner/contact configuration. Exceptions that terminate the
graph before persistence still use the existing worker error path.

## Files

- `backend/preprocessing/notification_parser.py`: conservative status filtering,
  special-title sender metadata, unresolved identity, view-once precedence.
- `backend/app.py`: preserve extracted sender for unresolved notifications.
- `backend/intelligence/context_requirement.py`: structured routing and calculator.
- `backend/intelligence/agent_state.py`: routing state.
- `backend/intelligence/workflow.py`: retrieval branches, generation and metrics.
- `backend/intelligence/reply_generation.py`: public generation and safe clarification.
- `backend/intelligence/decision_engine.py`: public-question history exemption only.
- `tests/test_stage31.py`, `tests/test_context_requirement.py`,
  `tests/test_notification_sender.py`: regression coverage.

Local runtime configuration: real test dispatch disabled in `backend/.env`;
local MongoDB `settings/global.simulation` enabled. Restart an already-running
backend to load the environment change. No tokens, source data, indexes or model
files were removed. Regression tests use a separate disposable database.

## Remaining limitations and device samples needed

- Need actual device payloads for group mentions with separate group/sender fields,
  localized status titles, multi-line notification stacks and OEM-specific call,
  sticker, GIF and view-once formats. Unsupported ambiguous forms remain unresolved.
- `Group: Sender` remains the established group-title format. A name extracted from
  a special title alone never proves personal versus group identity, even if that
  name exists in the contact book.
- Unknown system statuses are intentionally retained unresolved; conservative
  matching may miss new WhatsApp status variants.
- Public factual accuracy, language matching and semantic routing depend on the
  configured local model. There is no web fact-checking. Output checks are safeguards,
  not a semantic guarantee; human approval remains required.
- The existing private evidence validator is intentionally strict and can reject
  valid paraphrases. Clarifications may be generic. Numeric arithmetic does not
  add conversational filler.
- Existing ingestion/deduplication contracts and raw dispatch matching are reused;
  this change does not restore dismissed Android notifications or verify delivery.

## Verification

150 regression tests passed across Stage 3.1, context routing, notification parsing
and deduplication, the graph, MacroDroid/outbox safeguards, semantic attention,
attention management, batching and language processing. Tests cover ignored POSTs
having no downstream records and a public arithmetic question persisting only a
pending-approval draft. The final case-insensitive calculator adjustment was also
checked with the focused routing tests.

Live local Ollama smoke checks used synthetic chemistry and capital-city questions,
empty owner preferences and no private history. They produced supported public
answers, including a Hindi-script answer; Hinglish responses sometimes remained
English. No live WhatsApp send was attempted. These checks demonstrate local model
connectivity and draft generation, not general factual accuracy or delivery.
