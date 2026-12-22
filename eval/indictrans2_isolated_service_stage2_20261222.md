# Isolated IndicTrans2 service and Stage 2 attention diagnostic

## Runtime and API

Created `translation_service/.venv` separately from the backend environment. Its direct requirements are pinned in `translation_service/requirements.txt`, and the installed transitive environment is frozen in `translation_service/requirements.lock`. It uses the already cached snapshot `ai4bharat/indictrans2-indic-en-dist-200M@d66a2122ad6d28184f3dc3797b652bd80ae3f65f`; `from_pretrained(..., local_files_only=True)` prevents another model download. No token, venv, or weights are tracked.

The service bound to `127.0.0.1:5001`. `/health` reports the pinned revision, CPU device, loaded state and model load duration. `/translate` accepts only `hi`/`mr` and nonempty bounded text. It does not log request content. The model is lazy-loaded once, then reused behind a single inference lock. Clock values use the toolkit's numeric ID placeholder route, followed by ordered one-to-one marker checks. Remaining numeric entities, negation and temporal qualifiers are validated; invalid restoration returns no normalized text. Hindi `kal` adds an explicit ambiguity indicator.

Actual outputs included:

- Hindi `कल शाम 5:30 बजे कमरा 204 में मिलो।` → “Meet in Room 204 at 5:30 tomorrow evening.” with `hindi_kal_temporal_direction_ambiguous`.
- Marathi `उद्या दुपारी ३:३० वाजता खोली २०४ मध्ये भेटूया.` → “See you tomorrow afternoon at 3:30 in room 204.”
- Hindi breathing emergency → “My father is not breathing, help immediately.”
- Hindi negated cancellation → “The class is not canceled today, meet at 5:30.”

The service returned these as `TRANSLATED`, and retained the original text and verified numeric sidecars. A prior exploratory malformed request and a global-number-order check were rejected; the production experiment now validates clocks through ordered marker alignment and checks nonclock values separately, allowing a phrase to reorder intact “room 204” and “5:30” entities.

Measured service model load was **6.1124 s**. The first cold request took **6.8499 s**; subsequent measured translation requests ranged **0.42–0.96 s**. A process RSS sample after loading was **957,476,864 bytes**. `torch.cuda.is_available()` was false. The observed **3125/6144 MiB** GPU use was from the resident Ollama reasoning model; IndicTrans2 ran on CPU.

## Backend integration and authenticated pipeline

Backend integration requires both `ENABLE_MULTILINGUAL_NORMALIZATION=true` and `ENABLE_ISOLATED_INDIC_TRANS2=true`; both default to false. English and Hinglish remain direct. Only detected Devanagari Hindi/Marathi are sent to the local service. Romanized Marathi and unsupported mixed scripts remain on the separate direct/uncertain route. The HTTP client enforces loopback-only HTTP, a timeout, bounded concurrency, exact model revision, and response schema checks. Failure or rejection preserves the source and forces manual review.

The full live integration suite passed **23/23**. This includes authenticated synthetic Hindi emergency, Marathi scheduled message, ambiguous `kal`, and unavailable-service cases. Persisted authenticated pipeline evidence: the Hindi medical message produced `EMERGENCY_REVIEW/HIGH`, `authorized_action=false`, original content preserved, and no draft because the workflow chose owner review. The Marathi message translated and ended in `APPROVAL_REVIEW/LOW`, also with no action. The `kal` case persisted uncertainty and ended in a LOW review with no draft. With the service pointed at an unavailable local port, the message remained persisted with translation status `FAILED`, workflow `REVIEW_REQUIRED`, and no draft.

## Paired attention comparison

Six fresh synthetic cases were run twice, in identical case order, with Qwen3:4b and three paired routes: current deterministic attention, minimal semantic interpretation plus deterministic validation, and isolated IndicTrans2 plus minimal semantic interpretation. Each run contained all **18/18** rows, unique case/route keys and the same source dataset SHA-256. The diagnostic used a separately named temporary Mongo database per run and dropped it afterward. Run-to-run result rows used distinct generated message IDs.

| Route | Requires reply (run 1 / 2) | Important recall (both) | Critical emergency recall (both) | Severity accuracy (run 1 / 2) | Recommendation accuracy (both) | Evidence valid (run 1 / 2) | False HIGH (both) | Translation failures | Mean total latency (run 1 / 2) | P95 (run 1 / 2) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Existing deterministic | 6/6, 6/6 | 4/5 | 1/2 | 4/6, 4/6 | 4/6 | N/A | 0/6 | N/A | 1.663 s, 1.746 s | 2.344 s, 2.332 s |
| Minimal semantic | 4/6, 3/6 | 5/5 | 1/2 | 4/6, 4/6 | 3/6 | 2/6, 2/6 | 0/6 | N/A | 2.870 s, 2.974 s | 3.422 s, 3.459 s |
| IndicTrans2-assisted minimal semantic | 4/6, 4/6 | 5/5 | 1/2 | 4/6, 3/6 | 3/6 | 2/6, 1/6 | 0/6 | 0/6 | 3.011 s, 3.276 s | 4.183 s, 4.669 s |

Here critical recall is measured only over the two cases labeled as emergencies; one of those (the Hinglish breathing emergency) was downgraded to MEDIUM in both semantic runs. Evidence is N/A for the direct route because it does not emit a semantic evidence validation record. In semantic routes, “valid” is the proposal validator's persisted evidence result, not broad human entailment scoring.

Final recommendation agreement across runs was **6/6** for direct, **6/6** for minimal semantic, and **5/6** for translation-assisted. Exact agreement over severity, final recommendation and requires-reply was **6/6**, **5/6**, and **5/6**, respectively. Both translated Hindi/Marathi cases passed their translation concept checks (2/2), but recommendation accuracy stayed at **3/6** in both runs and evidence validity was low. The faculty deadline lacked the expected reminder in both runs; the incomplete-history control received an unnecessary LOW approval recommendation in both. Translation did not improve final attention decisions in this diagnostic.

The dataset and every per-row output are in `indictrans2_attention_focused_cases_20261222.jsonl` and `indictrans2_attention_run{1,2}_20261222.jsonl`; summaries are in the corresponding `*_summary_20261222.json` files. The consolidated metrics and replay checks are in `indictrans2_attention_evaluation_20261222.json`.

## Verification and limitations

- Full backend suite: **171 passed, 23 deselected** (the explicit integration marker).
- Explicit live integration suite: **23 passed**.
- Frontend production build: passed.
- Unit/translation service focused checks: **18 passed**.
- Existing backend runtime and production model configuration were not downgraded or changed. Feature flags remain off by default. Real WhatsApp dispatch stayed disabled.

This is a small six-case diagnostic with only two runs and no blinded human review. The emergency recall denominator is two; names and broad semantic entailment are not comprehensively validated by the service sidecar. Semantic recommendation performance remains unstable/poor, and the end-to-end evidence sample is too small for reliability acceptance. Stage 2 remains partial; no Stage 3 work started.
