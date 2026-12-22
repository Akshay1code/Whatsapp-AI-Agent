# Stage 2 IndicTrans2 preprocessing follow-up

## Preprocessing finding

The defect is in `IndicTransToolkit==1.1.1` using `indic-nlp-library-itt==0.1.1`'s Devanagari normalizer. This change does not modify either installed package. The application-level experiment masks clock spans as distinct seven-digit numeric IDs before toolkit preprocessing. The toolkit's own numeric ID path preserves those values. After model postprocessing, the experiment restores a clock only when every marker appears exactly once and markers remain in source order. Missing, repeated, or reordered markers reject the normalized result.

Observed toolkit traces for ASCII `5:30` and Devanagari `३:३०` became an intact numeric ID rather than the prior malformed `\\1ः30` token sequence. Unicode digit normalization converted `३:३०` to `3:30` before masking. `दुःख` retained its visarga, and date text and room identifier `204` were left outside the clock masking operation. See `indictrans2_preprocessing_fix_trace_20261222.json` for exact escaped intermediate values.

The route retains the original source. The sidecar still validates entity counts and order after translation. Existing entity-masked results are the nearest model comparison because they used the same toolkit numeric-placeholder mechanism: 28/28 entity validation, 41/41 numeric entities exact, semantic review 24/28 confirmed, 2 uncertain, 2 failed. Existing sidecar results were also 41/41 exact and 24/28 confirmed, 2 uncertain, 2 failed. The masking experiment sometimes changes wording; entity-sidecar output remains preferable when model entity placement can be aligned safely.

## Compatibility and integration decision

The backend environment currently contains `torch==2.15.0+cpu` and `transformers==5.27.1`; it does not contain `IndicTransToolkit`. The previous IndicTrans2 experiment used a separate environment with `torch==2.15.0`, `transformers==4.57.6`, and the toolkit pins above. The current application environment therefore fails the dependency compatibility precondition. No IndicTrans2 adapter was wired into the application and no model download or startup load was added. The version pins for a future isolated experiment are recorded in `indictrans2_experimental_requirements.txt`.

## Existing attention comparison (historical, not a new replay)

The existing 22-case/66-row `semantic_attention_diagnostic_results_v3.jsonl` was complete for its prior run. Its recorded Qwen3 results were:

| Historical route | Requires-reply | Severity exact | Recommendation exact | Important recall* | Critical recall* | False HIGH* | Mean / P95 total latency |
|---|---:|---:|---:|---:|---:|---:|---:|
| Existing deterministic | 21/22 | 9/22 | 9/22 | 8/17 | 7/15 | 0 | 2.334 s / 3.157 s |
| Validated semantic | 10/22 | 11/22 | 11/22 | 8/17 | 7/15 | 0 | 4.715 s / 6.743 s |
| Translation-assisted semantic | 11/22 | 12/22 | 12/22 | 8/17 | 7/15 | 0 | 8.079 s / 26.920 s |

`*` These counts are derived from the recorded expected severity labels and observed final severity (`MEDIUM`/`HIGH` for important, `HIGH` for critical). The cases are synthetic and the result file does not provide a separate calibrated critical-emergency label. Semantic-route evidence validators were present on all 22 rows, but the recorded validator decisions were not independently rerun here. Translation was marked rejected on 1/22 translated-semantic rows. These results do not demonstrate an attention improvement from translation.

This follow-up did not rerun attention inference with the corrected preprocessing path. Replay integrity across routes and repeated-run stability were not established in this task. RAM/VRAM and fresh end-to-end latency for the corrected path were not measured. Those metrics must not be inferred from the historical translation-only benchmark.

## Verification

- New preprocessing and prior entity-sidecar unit tests: 10 passed.
- Full backend suite: 164 passed, 19 integration tests deselected.
- Explicit live integration suite: 19 passed.
- Frontend build not run because no frontend or application runtime integration changed.
- Runtime feature flags and model settings unchanged; real WhatsApp dispatch remains disabled.

Stage 2 remains partial. A corrected attention replay and repeated-run/replay-integrity evaluation require an isolated runtime whose dependency set is compatible with the pinned IndicTrans2 stack. No production translation route is enabled.
