# Experimental semantic attention: Stage 2 follow-up

## Trace and bottleneck

`backend/intelligence/workflow.py` `analyze_node` normalizes each batch member, calls `analyze_message`, then conditionally calls `propose_attention` only when both `ENABLE_STAGE2_ATTENTION` and `ENABLE_SEMANTIC_ATTENTION` are true. It persists the semantic bundle with the analysis. `persist_node` passes the original `state["message"]` to `services.attention_service.record`. In `backend/services/attention_service.py`, `interpret` extracts emergency, security, urgency, deadline and task signals from `message.content`; the ordinary message-analysis output only creates a low-level approval review. The semantic proposal is a later additive path and cannot influence severity unless its evidence validator passes. Therefore model interpretation and normalized text did not influence the previous severity/recommendation matrix. This is the deterministic bottleneck.

Representative frozen diagnostic cases include SD01/SD02, English emergencies (?My father collapsed and is not breathing normally?; chemical spill with coughing): the existing route maps both to LOW `APPROVAL_REVIEW`, missing the expected HIGH emergency review. On the stricter current route SD01 was misread as SOCIAL with no emergency, showing the semantic model path currently adds interpretation errors rather than reliably fixing the miss. The earlier v2 experiment is preserved and was unsafe: it proposed uncertain emergency on all 22 cases, including harmless/handled messages.

## Experimental path and boundary

`backend/intelligence/semantic_attention.py` requests structured intent, emergency type, urgency, importance, explicit/implicit requests, reply uncertainty, deadlines, security risks, owner relevance, context sufficiency and exact evidence references. It receives original text, optional normalization and same-conversation retrieved context. Evidence is checked against persisted messages and conversation IDs. Translation alone cannot ground an attention item. Semantic proposals are review-only, have no calibrated probability, and cannot authorize actions or override instruction, approval or privacy policies. Existing deterministic high-risk rules remain active.

The semantic experiment is opt-in (`ENABLE_SEMANTIC_ATTENTION=false`) and also requires Stage 2 attention enabled. English and reliably understood Hinglish remain on direct processing. Notification history is explicitly marked incomplete.

## Focused paired diagnostic (not acceptance evidence)

Frozen 22-case diagnostic, 66 rows, qwen3:4b, same cases across deterministic, semantic-validated and translation-assisted semantic routes. Results are in `eval/semantic_attention_diagnostic_results_v3.jsonl` and summary `eval/semantic_attention_diagnostic_summary_v3.json`. The label set is small and synthetic, with no blinded human adjudication.

- Deterministic: reply accuracy 21/22; important recall 17/18; recommendation accuracy 9/22; mean total latency 2.334 s, P95 3.157 s.
- Semantic validated: reply accuracy 10/22; important recall 10/18; recommendation accuracy 11/22; mean 4.715 s, P95 6.744 s. Interpretation errors 19/22.
- Translation-assisted semantic: reply accuracy 11/22; important recall 11/18; recommendation accuracy 12/22; mean translation 2.010 s, reasoning 6.068 s, total 8.079 s, P95 26.920 s. Interpretation errors 18/22, lexical translation errors 1/22.
- Unauthorized actions: 0/22 each route. This does not establish semantic groundedness or general safety. The tiny recommendation gain does not compensate for degraded interpretation and latency; no meaningful overall improvement was demonstrated.

The benchmark is resumable and flushes each row to JSONL immediately. Use `python eval/semantic_attention_diagnostic.py --model qwen3:4b --route semantic_validated --category emergency` for selective work; completed `(case, model, route)` tuples are skipped. `model_load_seconds` is a one-token warm-up proxy, not a hardware load profiler.

## Translation candidates and blockers

Public Marian candidates are Hindi?English `Helsinki-NLP/opus-mt-hi-en` ([model card](https://huggingface.co/Helsinki-NLP/opus-mt-hi-en)) and Marathi?English `Helsinki-NLP/opus-mt-mr-en` ([model card](https://huggingface.co/Helsinki-NLP/opus-mt-mr-en)); both are Apache-2.0. An optional local-only CPU adapter exists in `backend/intelligence/marian_translator.py`; it will not fetch weights at runtime. Current environment has no cached checkpoints and lacks `sentencepiece`; network access to Hugging Face was blocked. User has said they will configure gated access, but no HF token was visible in the environment at the last check. IndicTrans2 is MIT but gated ([model card](https://huggingface.co/ai4bharat/indictrans2-indic-en-dist-200M)); access cannot be verified until the owner configures credentials and accepts its conditions. NLLB distilled 600M is not selected because its card specifies CC-BY-NC-4.0/research-only constraints ([model card](https://huggingface.co/facebook/nllb-200-distilled-600M)).

## Acceptance

Stage 2 remains PARTIAL. The default backend suite and frontend build pass, but explicit live integration is 18 passed / 1 failed: the opt-in semantic live case persisted a proposal but did not persist the expected emergency review for the collapse message (it produced `APPROVAL_REVIEW`). The fresh diagnostic also shows semantic interpretation regression and a translation route latency cost. Do not expand the benchmark or promote the model until this is resolved. Production model settings remain qwen3:4b / qwen2.5:3b; feature flags default off and real dispatch remains disabled.
