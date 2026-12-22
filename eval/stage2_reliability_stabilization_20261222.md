# Stage 2 reliability stabilization — 2026-12-22

## Scope and runtime

This change keeps the existing attention and semantic components. It does not modify the isolated translation service or production model configuration. Runtime inspection reported `PRODUCTION_MODEL=qwen3:4b`; `ENABLE_STAGE2_ATTENTION`, `ENABLE_SEMANTIC_ATTENTION`, `ENABLE_ISOLATED_INDIC_TRANS2`, and `ENABLE_MULTILINGUAL_NORMALIZATION` were all false. The translation endpoint `http://127.0.0.1:5001/health` was not listening. No translation-assisted route was run in this session.

## Failure trace

| Reported failure | Intermediate evidence and exact stage | Finding / change |
| --- | --- | --- |
| Hinglish emergency downgraded | In saved IF04 rows, `Papa gir gaye, saans nahi aa rahi abhi.` was interpreted as semantic `emergency_type=NONE`, `urgency=LOW`, `context_sufficiency=INSUFFICIENT`, with no evidence. The deterministic emergency matcher missed the Romanized Hindi breathing phrase; its separate `abhi` urgency match yielded MEDIUM `URGENT_REVIEW`. | Deterministic risk assessment failed after LLM interpretation also missed the emergency. Added a high-specificity breathing-distress phrase to the existing emergency matcher. It results in HIGH `EMERGENCY_REVIEW`; policy still validates the persisted message and conversation. |
| Faculty deadline lost / translation route inconsistent | Saved IF02 proposal contained a deadline quote, but proposal validation reported `semantic_support.deadline=false`; final recommendation validation returned `SEMANTIC_EVIDENCE_MISSING`. The translation output itself was “The professor said, submit the report by 3:30 tomorrow afternoon.” The deadline matcher had no corresponding Marathi form. | Evidence validation and recommendation validation rejected the claim at the Marathi deadline check. Added Marathi Devanagari and Romanized deadline forms to the existing `DEADLINE` matcher. A correct translation is no longer required for the independently recognizable Marathi source pattern. |
| Incomplete-history control got approval | IF06 raw analysis said `requires_reply=true`; semantic proposal also said true but `requires_reply_uncertain=true`, `context_sufficiency=INSUFFICIENT`, and had no evidence. Semantic validation returned `valid=false` / `NO_VERIFIED_CURRENT_EVIDENCE`. The interpreter then fell through to the legacy raw reply flag and emitted LOW `APPROVAL_REVIEW`. | Recommendation selection improperly reused a weaker model output after semantic abstention. When a semantic bundle is present, the legacy reply-only fallback is now disabled. The incomplete-history control gets no attention item; the original incoming message remains persisted by the workflow. |
| Low semantic evidence validity | The compact model omitted all `evidence_quotes` on 27/30 final semantic rows. The validator returned `valid=false`, `NO_VERIFIED_CURRENT_EVIDENCE`; the model often also marked context insufficient. | This originates in model interpretation/evidence production, not the source validator. No evidence rule was weakened. Direct deterministic signals still use the persisted original message and final policy check. Semantic evidence validity was only 3/30. |
| Historical fire drill false HIGH | The existing emergency pattern matched “fire” in “Last year there was a small fire drill; nobody was hurt.” Existing historical/negation checks did not classify “fire drill” as an exercise. | Added drill/exercise/simulation/training phrasing to the existing historical incident exclusion. Post-fix diagnostic runs had 0/30 false HIGH alerts while retaining 4/4 critical-emergency recall. |

The historical six-case fixture file `indictrans2_attention_focused_cases_20261222.jsonl` contains mojibake for its Hindi and Marathi messages (for example, UTF-8 Devanagari bytes displayed as `à¤…`). Those rows cannot establish language behavior for correctly encoded source text. They remain unchanged. New diagnostic rows in `stage2_reliability_diagnostic_20261222.jsonl` were written as valid UTF-8.

## Responsibility boundaries

- **Message understanding:** the compact schema and prompt in `backend/intelligence/semantic_attention.py` interpret intent, reply need, emergency/security/deadline signals, relevance, context sufficiency, and exact quotes. Model confidence is not treated as calibrated.
- **Context and owner relevance:** workflow context is built before analysis; `build_context_evidence` resolves context message IDs only within the active conversation. Capture completeness is passed explicitly. External text remains untrusted and cannot authorize owner instructions.
- **Risk and urgency:** `attention_service.interpret` applies deterministic emergency, security, urgency, deadline, and task safeguards to original text; validated semantic proposals can add review-only recommendations.
- **Recommendation selection:** the existing interpreter maps accepted signals to review, reminder, task, or approval recommendation kinds. Ambiguous/incomplete semantic context now abstains rather than inheriting an unrelated raw reply flag.
- **Authorization and policy:** backend message/conversation IDs and persistence remain authoritative. `validate_proposal` checks source IDs, same-conversation context, and exact spans; `validate_recommendation` rechecks persisted source content. Recommendations remain review guidance, never authorized actions.

Relevant code: `semantic_attention.py` `propose_attention_compact` (line 116), `normalize_compact_proposal` (161), `build_context_evidence` (191), `validate_proposal` (231); `attention_service.py` `credible_emergency` (63), `interpret` (70), and `validate_recommendation` (188); `workflow.py` semantic analysis integration (107–119) and persistence/attention recording (208–214).

## Diagnostic results

The same 30 synthetic cases were run with `qwen3:4b`, using the existing deterministic and minimal semantic routes. Direct and semantic routes were each repeated after the final safeguards. The translator service was unavailable, so translation-assisted end-to-end attention metrics are absent.

| Route / run | Reply accuracy | Important recall | Critical emergencies | Severity accuracy | False HIGH | Recommendation accuracy | Evidence valid | Mean latency | P95 latency |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Deterministic, run 3 | 18/30 | 19/21 | 4/4 | 20/30 | 0/30 | 14/30 | N/A | 1.571 s | 2.164 s |
| Deterministic, run 4 | 19/30 | 19/21 | 4/4 | 21/30 | 0/30 | 14/30 | N/A | 1.917 s | 2.356 s |
| Minimal semantic, run 5 | 15/30 | 12/21 | 4/4 | 20/30 | 0/30 | 10/30 | 3/30 | 3.317 s | 4.116 s |
| Minimal semantic, run 6 | 14/30 | 12/21 | 4/4 | 20/30 | 0/30 | 10/30 | 3/30 | 3.347 s | 4.698 s |

Both post-fix deterministic runs agreed on 29/30 severity/recommendation decisions. Both post-fix semantic runs agreed on 30/30, but its repeated correctness remained poor. Semantic interpretation exact-match accuracy was 10/30 and 9/30 respectively. Model warm-up (one-token Ollama warm-up, not full cold-load telemetry) was 0.227/0.261 seconds for deterministic runs and 0.235/0.297 seconds for semantic runs.

The diagnostic covers English, Hinglish, Devanagari Hindi and Marathi, faculty, groups, deadlines, emergencies and controls, security, tasks, slang, ambiguity, and incomplete history. Direct classification recognized the two Marathi/Hindi deadline cases and produced reminders; the semantic model often omitted their deadline and evidence fields. The semantic route correctly abstained on both incomplete-history controls while the deterministic route produced an unnecessary approval on one of them. The deterministic route therefore remains more accurate overall; the hybrid route is not ready for broader evaluation.

These are small synthetic measurements with hand-authored labels, not blinded human evaluation or production evidence. The existing evaluator does not measure semantic-support precision separately from source integrity, and no CPU/GPU/RAM utilization telemetry was collected. The route metrics report persisted-source evidence validation; they do not prove that every model interpretation was semantically correct.

## Verification

- Targeted attention tests: 28 passed.
- Full default backend suite: 175 passed, 23 integration tests deselected by the configured default marker.
- Explicit live integration suite: 20 passed, 3 skipped. All three skips were because the isolated IndicTrans2 service was not running on loopback port 5001. Translation-assisted live pipeline behavior is not verified here.
- Isolated translation service local tests: 5 passed; translation implementation was not changed.
- Frontend build was not run because no frontend files or interfaces changed.
- Production model settings were unchanged. Experimental flags remained false. The live suite exercised simulated outbox behavior only; real WhatsApp dispatch was not enabled.

## Acceptance

Stage 2 remains **partial**. The narrow deterministic emergency/deadline fixes and semantic abstention behavior are covered and regression-tested. The minimal semantic route still has low evidence validity and lower recommendation accuracy than the deterministic route. Translation-assisted attention was blocked by the stopped local translation service, and the diagnostic is synthetic and small. Do not start Stage 3 or treat this result as production readiness.
