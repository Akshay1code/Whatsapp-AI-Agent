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

The current environment can reach Hugging Face and has local CPU-compatible Marian adapters and cached public weights for Hindi?English and Marathi?English. The evaluated candidates are [Helsinki-NLP/opus-mt-hi-en](https://huggingface.co/Helsinki-NLP/opus-mt-hi-en) and [Helsinki-NLP/opus-mt-mr-en](https://huggingface.co/Helsinki-NLP/opus-mt-mr-en), both Apache-2.0. IndicTrans2 is MIT-licensed but gated ([model card](https://huggingface.co/ai4bharat/indictrans2-indic-en-dist-200M)); this environment had no HF token, so gated weights were not accessed. NLLB distilled 600M was not selected because its model card lists CC-BY-NC-4.0.

On 12 synthetic cases, Gemma translation preserved the reviewed meaning in 11/12; it reversed the Romanized Marathi emergency in one case. Marian handled the 10 Devanagari inputs, but manual review found only 1/10 meaning-preserving outputs, including negation errors; Romanized Marathi and Hinglish were outside its supported routes. Gemma's clean uncontended row mean was 0.522 s (P95 0.660 s, excluding 11.495 s warm-up). Marian's CPU adapter used about 1.0 GB RSS after both language models were loaded; first Hindi load took about 11.4 s and first Marathi load about 1.7 s. These 12 cases are diagnostic only. Marian is not suitable for this route based on the observed quality, and Gemma remains an experimental fallback rather than a verified translator.

## Compact schema and paired pipeline diagnostic (2026-12-22)

The earlier 22-case, three-model schema comparison showed the full structured output was too large for reliable local inference. A compact schema paired comparison then used 14 clean Unicode cases, 3 models, 2 schemas (84 rows). The compact schema substantially improved Qwen3's field compliance (87.5% vs 78.57%), emergency recognition (5/5 vs 1/5), severity accuracy (13/14 vs 6/14), and valid evidence (7/8 vs 0/6). It did not improve Qwen2.5 consistently. These are model-output diagnostics, not deployed hybrid metrics.

A subsequent persisted-message pipeline comparison ran 126 rows: 14 same cases ? 3 models ? deterministic baseline/full hybrid/compact hybrid. For Qwen3, recommendation accuracy was 7/14 deterministic, 7/14 full hybrid, and 10/14 compact hybrid; important recall was 8/9, 8/9, and 9/9; critical-emergency recall was 4/5, 4/5, and 5/5. No false high alerts or unauthorized actions occurred in these 14 cases. Semantic validation accepted 0/14 full proposals, 3/14 Qwen3 compact proposals, 0/14 Qwen2.5 compact proposals, and 1/14 Gemma compact proposals. This low acceptance rate remains a bottleneck. Qwen3 compact mean/P95 end-to-end measured latency was 16.872/20.441 s, compared with 13.725/16.570 s deterministic. All three models had zero false high alerts in this small test; no statistical generalization follows.

Across models, compact hybrid recommendation accuracy was Qwen3 10/14, Qwen2.5 6/14, Gemma 6/14. Their semantic use counts were 3/14, 0/14, and 1/14. The compact path therefore shows a focused Qwen3 diagnostic improvement but remains too selective and model-dependent for acceptance. High emergency recall here is partly supplied by deterministic safeguards, not the LLM alone.

## Updated verification and remaining limitations

After the latest code changes, the complete default backend suite passed 151 tests (19 live integration tests deselected). The explicit live integration suite and final effective runtime flag state are recorded in the appended evaluation artifact. The frontend production build passed with Vite 6.4.6. No browser journey was rerun in this recovery pass. Production model settings were not changed; Stage 2 and semantic flags remain opt-in/off by default; real WhatsApp dispatch remains disabled.

Stage 2 remains PARTIAL. The semantic path is experimental, small synthetic diagnostics are not held-out human adjudication, translation quality is insufficiently established, semantic proposal acceptance is low, and notification history can be incomplete. No Stage 3 work or model promotion is included in this recovery.

## Acceptance

Stage 2 remains PARTIAL. The default backend suite and frontend build pass, but explicit live integration is 18 passed / 1 failed: the opt-in semantic live case persisted a proposal but did not persist the expected emergency review for the collapse message (it produced `APPROVAL_REVIEW`). The fresh diagnostic also shows semantic interpretation regression and a translation route latency cost. Do not expand the benchmark or promote the model until this is resolved. Production model settings remain qwen3:4b / qwen2.5:3b; feature flags default off and real dispatch remains disabled.
