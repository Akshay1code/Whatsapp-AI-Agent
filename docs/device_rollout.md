# Device API rollout

Use the [two-macro phone guide](macrodroid_delivery.md) for actions and variables. Keep simulation on, both dispatch flags false and all three compatibility switches false. The backend owns recipient resolution, matching, approval, claim and authorization.

## Wire examples

All operations use POST, Content-Type application/json and X-Webhook-Token from DeviceToken over a trusted authenticated TLS connection. Keep the user bearer token off the phone. The existing device credential configuration applies. Disable request/response logging, caching, redirects and automatic execution retries. Maximum app request size is 4 MiB. Examples use synthetic values. Replace times with actual integer Unix milliseconds and IDs with returned values.

### /api/notification

```json
{
  "snapshot_at_ms":1798311947300,
  "trigger": {"title":"Rahul","text":"Hello 🌻\nLine two","notification_id":"1","timestamp":1798311947236,"package_name":"com.whatsapp"},
  "active_notifications":[{"title":"Rahul","text":"Hello 🌻\nLine two","id":1,"postTime":1798311947236,"packageName":"com.whatsapp","tag":"chat-A","key":"0|com.whatsapp|1|chat-A|10001","isGroupSummary":false,"actions":[{"semanticAction":1,"remoteInputs":[{"allowFreeFormInput":true}]}]}]
}
```

```json
{"success":true,"message_id":"678123456789012345678901","conversation_id":"678123456789012345678902","capture_id":"19c44df1-6018-4002-be1e-aa6a052e18c7"}
```

Trigger timestamp must correspond to postTime, not the current clock. Android ID and time compare by decimal representation. Use consistent original types in each snapshot. Supply at most 250 complete rows. No truncation or filtering by recipient. Missing tag/key, unknown summary state or nonunique trigger matches yield an ignored observation, for example {"success":true,"ignored":true,"reason":"unresolved_snapshot"}. System messages retain existing ignore reasons. Optional trigger.text_lines is a verbatim string up to 64000 characters. It can add snapshot_status and captures to the legacy response. Never split it on newlines. Optional direction, sender_reference and event_id require genuine source evidence. Do not derive them from a slot. Distinct genuine event IDs can distinguish otherwise identical raw captures. Without them the existing refresh window can hide genuine repeats. Existing title conventions such as Team: Sam are heuristic. Verify identity manually.

### /api/device/dispatch

```json
{
  "snapshot_at_ms":1798311950000,"live":true,
  "active_notifications":[{"title":"Rahul","text":"Hello 🌻\nLine two","id":1,"postTime":1798311947236,"packageName":"com.whatsapp","tag":"chat-A","key":"0|com.whatsapp|1|chat-A|10001","isGroupSummary":false,"actions":[{"semanticAction":1,"remoteInputs":[{"allowFreeFormInput":true}]}]}]
}
```

```json
{"success":true,"execute":true,"simulation":false,"dispatch_id":"340d36ca66b54e03a618ef4d814635e7","claim_id":"bb3df529701f4beab69ad0726c2bdf55","target_package":"com.whatsapp","target_title":"Rahul","target_text":"Hello 🌻\nLine two","target_key":"0|com.whatsapp|1|chat-A|10001","reply":"Sunday","authorization_until_ms":1798311955000}
```

Simulation request and possible responses

```json
{"snapshot_at_ms":1798311950000,"live":false,"active_notifications":[{"title":"Rahul","text":"Hello 🌻\nLine two","id":1,"postTime":1798311947236,"packageName":"com.whatsapp","tag":"chat-A","key":"0|com.whatsapp|1|chat-A|10001","isGroupSummary":false}]}
```

```json
{"success":true,"execute":false,"simulation":true,"reason":"SIMULATED","dispatch_id":"44cc309ba267442eb037872725871553","claim_id":"b019bbd32e544daaa26b43928279e2b0"}
```

```json
{"success":true,"execute":false,"simulation":true,"reason":"NO_PENDING_DISPATCH","dispatch_id":"","claim_id":""}
```

live selects an already approved queue and leaves server settings unchanged. Only human jobs are offered. The server accepts a signed snapshot age of -1000 through +3000 ms by default, inclusive, at each server freshness check through release. Synchronize clocks. Use postTime to identify the captured notification version and snapshot_at_ms to measure tray freshness. Other stops include NO_SAFE_TARGET, STALE_SNAPSHOT, BLOCKED and RECHECK_FAILED.

| Scope | Validation |
| --- | --- |
| Both modes | Device authentication, valid JSON and a bounded tray, Boolean mode and integer timestamp, a queued human-approved draft in the requested mode, unexpired queue and fresh snapshot |
| Both modes | Nonblank stored title and body, exact original strings, package, key, tag and decimal ID with an equal or newer postTime, a non-summary notification and a matching canonical tag-derived recipient. By default, the full tray must contain exactly one WhatsApp title/body match, counting summaries and wrong recipients. Case and whitespace folding detect collisions conservatively. Exact equality establishes the match. |
| Both modes | Contact and source verification, approval version and reply consistency, supersession, pause and quiet-hour settings, category and content safety, source age, hourly claim limit and atomic MongoDB claim |
| Both modes | Acknowledgement with the matching claim ID and valid result, lease and queue checks for new results, idempotent repeats and no automatic redispatch after timeout |
| Simulation | A verified simulation target can contain literal question marks, asterisks, brackets, backslashes, emoji or line breaks. The server issues a claim for the simulation acknowledgement and returns execute false. There is no native execution plan, reply text or authorization deadline. Group simulations still require group and participant permissions. |
| Live | Explicit server permission and Human Approval mode for TITLE_TEXT, verified reference-bound personal conversation, incoming-source checks and owner confirmation when required, exact native full-title and full-text filters, verified free-form evidence by default and unchanged output under redaction |
| Live | A policy and approval recheck after claim, one-time authorization within the claim lease and queue deadline, fresh snapshot at release and a final check on the device. The native action has no exact key binding in this mode. |

Every HTTP 200 response with execute false includes the same six fields. Simulation reflects the requested mode. Both IDs are empty strings except when a simulation claim was issued. Acknowledge only a SIMULATED response with both IDs present. HTTP errors retain the existing error contract.

Set DEVICE_SNAPSHOT_FUTURE_TOLERANCE_MS on the backend to adjust the future allowance. It defaults to 1000 ms, and 0 restores strict rejection of future timestamps. Reload Flask to apply changes. The maximum measured stale age remains 3000 ms. A device clock that runs 1000 ms ahead can make a snapshot up to 1000 ms older than its measured age, so a nominal 3000 ms snapshot can be about 4000 ms old. Clock skew is not measured or corrected per request. The allowance does not extend claims or authorization deadlines. The backend logs the signed snapshot age in milliseconds when freshness fails. A negative age means that the device timestamp was ahead of server time at the check. An age over 3000 ms can reflect a slow scan or request, an earlier timestamp, clock skew, or a combination. The backend logs counts by rejection reason for NO_SAFE_TARGET. The diagnostic records omit notification contents and identifiers.

### Optional summary-collision compatibility

Set `ENABLE_MACRODROID_SUMMARY_COLLISION=true` in the backend environment to opt in for human-approved live TITLE_TEXT dispatches. The default is false. For a title/body collision, exactly one candidate must be an individual notification with exact approved text, matching recipient and Android metadata, and accepted Reply evidence. Every other matching row must explicitly report `isGroupSummary: true` and `actions: []`. Missing action data or any listed summary action leaves that row in the collision count. If the individual supplies only a literal `Reply` label, `ENABLE_MACRODROID_TITLE_TEXT_REPLY_LABEL=true` is still required. Simulation and legacy device routes keep their existing matching rules.

A controlled standalone test delivered a WhatsApp reply on the tested device with both an actionless Android summary and the matching individual notification present in the captured tray. This is empirical evidence for that device and configuration. MacroDroid's native title/text selection may differ on other versions or devices. Keep sending the complete tray and keep the full-tray comparison immediately before the native action.

### Live literal filters

The backend validates the native action's title and text expressions separately from the approved source notification. In the default plain-text mode, `SAFE_LITERAL` passes them through verbatim, including emoji and line breaks, and `UNSUPPORTED_WILDCARD` blocks ASCII `?`, `*`, square brackets and backslashes. `INVALID_FILTER` means a value is missing, blank, or contains a NUL.

To use exact regex filters, set `ENABLE_MACRODROID_TITLE_TEXT_REGEX=true` after verifying that the installed MacroDroid version supports regular expressions for **both** fields of the existing **Notification Reply → Define manually** action. Select WhatsApp only and enable regex for both title and message. Keep the existing `Plan.target_title` and `Plan.target_text` mappings and pass their decoded strings directly to the action, without extra quoting, unescaping, or variable expansion. Keep the existing full-tray comparison and expiry check. No new actions or variables are required.

With regex enabled, `ESCAPED_LITERAL` quotes both fields and anchors them with `\A` and `\z`. For example, the decoded message filter for `Hello what do u mean by KYC?` is `(?-ix:\A\QHello what do u mean by KYC?\E\z)`. The patterns are case-sensitive and match the entire original string even if the host uses regex search. Device-side availability of both regex switches and handling of dynamic filters remain unverified. Leave the flag off for versions where those behaviors cannot be confirmed.

Rejected filters log `UNSAFE_LITERAL_FILTER` with the validation outcome and omit the source text. The phone still receives the standard stop response. Simulation retains exact notification matching and accepts these characters without invoking the native reply action.

### Dispatch diagnostics

The authenticated dashboard shows the latest ignored capture and stale dispatch with reason, stage, time and signed age in milliseconds. For capture, supply snapshot_at_ms just before scanning. Older clients show age unavailable. The trigger timestamp describes the notification posting time. A refresh can move that time forward while leaving content and identity intact.

Run `./backend/start.ps1` in a visible terminal during development to see Flask warnings. When Flask runs in the background, tail the stderr file specified by its launcher with `Get-Content -LiteralPath <stderr-log> -Tail 40 -Wait`. The relay console reports HTTP status. Look in Flask stderr for the validation reason.

The dispatch diagnostics record static reason codes, mode, stage, counts, HTTP status and signed snapshot age as applicable. They cover malformed requests, queue eligibility, target selection, claim and authorization conflicts, release checks, expiry sweeps and acknowledgement failures. Normal idle polls are debug-level. Diagnostic records omit drafts, notifications, tokens and claim identifiers. Counts describe a poll and cannot identify a particular historical dispatch when several candidates overlap. The API still returns safe aggregate responses. After expiry, an empty queue is an expected result.

One HTTP call performs two existing atomic draft updates, not a multi-document transaction. It checks policy again before releasing text once. The separate phone round trip is replaced by a bounded initial scan and mandatory fresh local comparison after authorization. QUEUED expires to EXPIRED or moves to CLAIMED with a 60-second lease. Invalid policy at claim can cancel it. Live authorization ends at the earliest of five seconds, lease and dispatch expiry. A crash between updates can strand the claim safely. A lost response, timeout or restart never returns it to QUEUED. Sweep moves overdue claims to UNKNOWN_DELIVERY. Another poll can select a different job. Never retry dispatch to recover an acknowledgement.

### /api/device/ack

```json
{"dispatch_id":"340d36ca66b54e03a618ef4d814635e7","claim_id":"bb3df529701f4beab69ad0726c2bdf55","result":"ATTEMPTED"}
```

```json
{"success":true,"delivery_status":"ATTEMPTED"}
```

Use SIMULATED for simulations, ATTEMPTED only after invoking the native action, FAILED for definite failure, NOTIFICATION_UNAVAILABLE for a failed tray check and UNKNOWN_DELIVERY for uncertainty. An attempt proves no delivery. Matching terminal repeats are idempotent. A delayed report can describe a timely attempt during the lease. After timeout conflicting reports cannot overwrite uncertainty. Stop on any malformed or non-200 response. 400 invalid input, 401 authentication, 403 origin, 409 stale or conflicting state, 413 size, 429 queue full, 503 unavailable. Retry only the identical acknowledgement on transport failure while the lease remains valid. Missing acknowledgement requires review. Never log message content or tokens.
