# Local API contract

Base URL `http://127.0.0.1:5000`. All responses are JSON. U means `Authorization: Bearer <USER_API_TOKEN>`. D means `X-Webhook-Token: <DEVICE_TOKEN>`. Use different random credentials. WEBHOOK_TOKEN is a legacy device fallback. With equal credentials authentication fails closed. Only the health endpoint is public. Browser sessions also authorize owner operations as described below.

Except for multipart imports, POST and PATCH require a JSON object and Content-Type application/json. GET and DELETE take no body. Successful responses include `"success":true` plus the fields shown. HTTP 200 unless specified. Errors return `{"success":false,"error":"..."}`. Common errors apply to every route. These are 400 for invalid JSON, field type, value or ID, 401 for missing or wrong credentials, 404 for unknown resources, 405 for wrong method, 409 for conflicts or blocked transitions, 413 for requests over 4 MiB or excessive context, 429 for intake backpressure, 500 for unexpected failures, and 503 for unavailable services. The API does not return raw exception messages.

IDs in paths are MongoDB ObjectId strings except session and dispatch IDs. Dates are ISO 8601 with Asia/Kolkata offset. Send explicit offsets. Stored times are UTC. Output masks recognized credentials and codes. Never put secrets into URLs. Lists marked **page** accept `?limit=30&before=<ObjectId>`, 1–100 entries, newest insert first. They return `items` and `next_cursor` (null at end). Use that cursor as before. An empty filtered list is valid.

## Messages and contacts

| Method and endpoint | Auth | JSON body | Success fields and specific errors |
|---|---|---|---|
| GET /health | public | none | database, simulation. MongoDB unavailable 503. Does not load a model |
| POST /api/notification | D | MacroDroid sends four strings: sender, message, android_notification_id, notification_timestamp | conversation_id, message_id, capture_id. Duplicate legacy event with different content 409, busy 429. See the [MacroDroid payload](docs/macrodroid_delivery.md) |
| GET /api/dashboard | U | none | conversations, messages, alerts, pending_tasks, pending_drafts counts |
| GET /api/conversations | U | none | page of _id, display_name when available, conversation_type, conversation_name, last_message_at |
| GET /api/conversations/{id}/messages | U | none | page of _id, conversation_id, sender_name, message_type, content, received_at, optional direction |
| GET /api/messages/{id}/analysis | U | none | analysis record containing decision, decision_reason, optional review_reason, source_message_ids, analysis_timestamp and nested analysis with intent, category, formality, priority, requires_reply. Pending or missing 404 |
| GET /api/conversations/{id}/profile | U | none | profile or empty object. Unknown conversation 404 |
| PATCH /api/conversations/{id}/profile | U | subset of profile fields below | updated profile. Invalid relationship 400 |
| GET /api/conversations/{id}/memories | U | none | memories, up to 20. Includes content, memory_type, verification_status, source_message_ids |
| PATCH /api/memories/{id} | U | content and/or verification_status (VERIFIED or INFERRED) | success, missing 404 |
| DELETE /api/memories/{id} | U | none | success, missing 404 |
| POST /api/import | U | text, owner, optional date_format (day_first or month_first), confirmed boolean, name, source, type | total, outgoing. With confirmed true include name and stable source filename, optional type PERSONAL or GROUP. Returns inserted, duplicates. No owner match on commit 400, backlog 429 |
| GET /api/agent/activity | U | none | page of analysis records |
| GET /api/agent/queue-status | U | none | active_buffers, flushing_buffers, pending_batches, processing_batches, completed_batches, failed_batches, manual_review_batches, average_processing_time_seconds, oldest_pending_batch_age_seconds |

Use an opaque stable recipient reference for the account and contact. If the device omits it, the backend can derive one from the account namespace, WhatsApp package and notification tag. The backend issues `capture_id`; a genuinely stable source `event_id` can deduplicate delivery of the same logical message. A numeric Android notification ID or notification key identifies a slot. Group syntax is `Group: Sender`, with an optional `sender_reference` separate from the group's recipient reference. Unbound notifications and historical imports remain separate from reference-bound identities.

Personal contact PATCH accepts `reply_mode` as `DISABLED`, `HUMAN_APPROVAL`, or `AUTOMATIC_REPLY`. Existing clients may send `reply_allowed` and `auto_reply_allowed` instead. Verification remains separate. Profiles also support relationship_type, preferred_language, communication_style, commonly_discussed_topics, auto_reply_cooldown_seconds and auto_reply_hourly_limit. Group simulations require the separate group settings and verified canonical participants.

## Owner operations

| Method and endpoint | Auth | JSON body | Success fields and specific errors |
|---|---|---|---|
| POST /api/assistant/chat | U | message, optional session_id | answer, session_id, tools_used, source_message_ids. Too large 413, inference failure 503 |
| GET /api/assistant/sessions | U | none | sessions, up to 50 metadata records |
| GET /api/assistant/sessions/{sid} | U | none | session with last 12 messages as role and content, missing 404 |
| DELETE /api/assistant/sessions/{sid} | U | none | success, missing 404 |
| GET /api/tasks | U | none | page of task objects |
| POST /api/tasks | U | task fields below | 201 task |
| PATCH /api/tasks/{id} | U | subset of task fields except conversation_id | task, missing 404 |
| GET /api/reminders | U | none | page of tasks with remind_at |
| POST /api/reminders | U | task with title and remind_at | 201 task |
| PATCH /api/reminders/{id} | U | same as task patch | task |
| GET /api/alerts | U | none | page of _id, title, conversation_id, source_message_ids, read, created_at |
| PATCH /api/alerts/{id} | U | read boolean | success |
| GET /api/settings | U | none | settings object |
| PATCH /api/settings | U | subset of settings below | settings. Attempt to enable transport 400 |

Task creation requires title. Optional conversation_id, due_date, remind_at, confirmed, status (PENDING, COMPLETED, CANCELLED). Example `{"title":"Review paper","remind_at":"2027-03-01T09:00:00+05:30"}`. Owner-created tasks default confirmed. Inferred tasks retain source_message_ids and kind. To schedule, PATCH with confirmed true and an explicit remind_at. A due date alone does not schedule a reminder. No push delivery.

Settings default to HUMAN_APPROVAL and simulation. SELECTIVE_AUTO_REPLY can queue eligible drafts for explicitly opted-in contacts. ANALYSIS_ONLY and the kill switch block delivery. Quiet hours are integer local hours [start,end) and wrap overnight. Equal values disable the quiet window. The global rolling claim limit is 1–100. Live delivery additionally requires the deployment interlocks described in the [MacroDroid guide](docs/macrodroid_delivery.md).

## Drafts and delivery

| Method and endpoint | Auth | JSON body | Success fields and specific errors |
|---|---|---|---|
| GET /api/reply-drafts | U | none | drafts, latest 100 pending. Includes _id, version, generated_reply, conversation_id, message_id, source_message_ids, decision_reason, created_at |
| PATCH /api/reply-drafts/{id} | U | approval_status REJECTED or EXPIRED, or APPROVED plus version and approved_reply | approval_status for rejection/expiry. For approval returns dispatch_id and delivery_status. Stale, blocked or changed 409 |
| GET /api/dispatches | U | none | page of approved drafts with dispatch_id, draft_id, approved_version, approved_reply, recipient_reference, notification_id, attempts, delivery_status, queued_at, expires_at |
| POST /api/dispatches/{key}/cancel | U | {} | delivery_status CANCELLED or 409 if terminal |
| GET /api/reply-drafts/{id}/delivery-review | U | none | exact capture and recipient details, draft version, confirmation_required and single_source |
| GET /api/device/pending | D | none | page of queued metadata including dispatch_id, capture_id, recipient_reference, notification_title, notification_text, package_name, expires_at, simulation, requires_observed_recipient_reference and requires_notification_target_binding |
| POST /api/device/{key}/claim | D | match, capture_id, recipient_reference, notification_title, notification_text, package_name, match_count. Live EXACT also requires observed_recipient_reference, Boolean is_group_summary=false and Boolean notification_target_bound=true | simulation, delivery_status and only on CLAIMED, claim_id, approved_reply and lease_until. Already claimed or rate-limited 409 |
| POST /api/device/{key}/report | D | same exact matching fields plus claim_id and result. Observed recipient evidence is optional on reports | simulation and delivery_status. Invalid claim 409 |

Approve the exact displayed version using e.g. `{"approval_status":"APPROVED","version":1,"approved_reply":"Yoga begins at sunrise."}`. Repeating approval returns the same job. Draft lifetime is 24 hours, queued lifetime five minutes, and the claim lease 60 seconds. A newer notification invalidates the old target. MISSING, EXPIRED, AMBIGUOUS and failed exact checks cancel without releasing reply text. Report SIMULATED, ATTEMPTED (live action attempted), NOTIFICATION_UNAVAILABLE, FAILED, or UNKNOWN_DELIVERY. An expired claim becomes UNKNOWN_DELIVERY. Retrying an acknowledgement is safe. Retrying the phone action after an uncertain result can duplicate it. ATTEMPTED provides no delivery confirmation.

For a live approval of a single capture with unknown direction, include `"delivery_mode":"WHATSAPP"` and `"owner_confirmation":{"incoming":true,"capture_id":"<original capture>","recipient_reference":"<reviewed reference>"}` in the owner approval request. The confirmation is valid only in Human Approval mode and is tied to the approved version. It supplies no device direction or source event identity. Simulation and device report bodies require no confirmation.

## Local browser integration

Run Vite on http://127.0.0.1:5176. Its /api proxy targets VITE_API_BASE_URL (default http://127.0.0.1:5000). Only the configured FRONTEND_ORIGIN is accepted for requests carrying an Origin. No cross-origin cookie access is required. Use the exact loopback hostname.

- POST /api/session with an empty JSON object and owner Bearer header creates an eight-hour HttpOnly SameSite Strict cookie scoped to /api. Send X-Agent-Desk equal to 1 on browser requests. GET checks the session and DELETE revokes it. Process restarts invalidate sessions. Device endpoints always require their own header.
- GET /api/dashboard adds today, important, security, replies (simulated), processing, pending_jobs, unanswered, recent, approvals and activity. POST /api/messages/{id}/dismiss with {} resolves an item. GET /api/messages/{id} returns message and analysis.
- GET /api/conversations accepts q. Use order=timeline on its messages route for pages of 30 sorted oldest first within each page, starting at the newest page. GET /api/conversations/{id}/summary returns the current summary.
- POST /api/settings/instruction accepts action today, selected (include ids of personal conversations) or clear. These are restrictions. They confer no new permissions. The time limit ends at midnight IST. GET /api/agent/health reports worker liveness, buffer limits and local model availability.
- GET /api/reply-drafts/history accepts status and page parameters. PATCH /api/reply-drafts/{id}/text with version and text saves a pending revision and increments version. Fetch again before approving. PATCH /api/alerts/{id} also accepts status OPEN, REVIEWED, DISMISSED or ACKNOWLEDGED alongside read.
- POST /api/import also accepts multipart file, name, owner, type, date_format, confirmed (literal true to commit), and optionally cid with verified=true. Use one UTF-8 file per request. Limits are 4 MiB per request, 3 million characters and 10,000 cleaned records. Multipart interprets local timestamps as IST, excludes sensitive records, and returns incoming, senders, cleaning_report and the usual counts. Duplicate fingerprints include the filename. JSON retains the original import behavior.
- GET /api/analytics accepts inclusive IST start and end dates (YYYY-MM-DD), cid and unit day/week/month/year. Returns grouped direction, trend, contacts, hour, weekday, heat, types, kinds, topics, formality, priority, decisions, dispatch, performance and response. Period identifiers start with Y. Maximum 2,500 periods and 30 ranked categories. Analysis and draft filters use their own event dates. MongoDB 5+ is needed for window functions.

