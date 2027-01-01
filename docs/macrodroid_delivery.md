# WhatsApp phone setup

Use one incoming macro and one poller. Keep simulation on, live and automatic dispatch off, and all three compatibility switches off during setup. Disable overlapping runs, interrupted-run resumption, request logging, redirects and automatic retries. Preserve the existing persistent attempt guard.

Shared globals are strings `BaseURL` (trusted HTTPS origin without trailing slash) and `DeviceToken`, plus persistent dictionary `AttemptedDispatches` keyed by dispatch ID. All requests use HTTP POST, wait for completion, send JSON with `Content-Type: application/json` and `X-Webhook-Token: DeviceToken`, and stop on errors. Use the picker and JSON Output to preserve types and escaping. Clear local outputs each run. See [wire examples](device_rollout.md#wire-examples).

## Incoming macro

Trigger **Notification Received** for WhatsApp. Locals are dictionary `In`, string `InBody` and boolean `InOK`.

1. Set `In.trigger.title`, `.text`, `.notification_id`, `.timestamp` and `.package_name` from the original title, text, Android ID, posting time in milliseconds and package. Include optional `.text_lines` verbatim when available. Supply direction or event ID only when observed.
2. Set `In.snapshot_at_ms` to integer epoch milliseconds immediately before **Get Notifications**. Store the full WhatsApp array in `In.active_notifications`, including summaries. Preserve title, text, id, postTime, packageName, key, tag, isGroupSummary and actions.
3. **JSON Output** In to InBody. **HTTP Request** to `BaseURL/api/notification` with InBody, saving success to InOK. Stop. The dashboard records ignored captures including unresolved snapshots.

## Poll and acknowledge macro

Trigger **Regular Interval** every minute on trusted connectivity. Locals are dictionaries `Out`, `Plan`, `Check`, `Ack`, strings `Body`, `Response`, `Result`, and booleans `OK`, `SameTray`.

1. Set `Out.live` to boolean false for simulation. Set `Out.snapshot_at_ms` to epoch milliseconds immediately before **Get Notifications** into `Out.active_notifications` using the same complete array. Send immediately. The backend accepts up to 3000 ms of age.
2. **JSON Output** Out to Body. **HTTP Request** to `BaseURL/api/device/dispatch` with Body. Save success in OK and response in Response. On success **JSON Parse** Response into Plan. Require boolean success and execute fields, success true and both dispatch_id and claim_id. Otherwise stop.
3. If execute is false, only a simulation request with simulation true and reason SIMULATED goes to step 7 with Result SIMULATED. Otherwise stop.
4. For execute true require a live request, simulation false, target_package com.whatsapp, nonempty target_key, target_title, target_text and reply, and a future authorization_until_ms. Stop if AttemptedDispatches already contains Plan.dispatch_id. Persist true for that ID and verify the write before proceeding.
5. **Get Notifications** again into Check.active_notifications. Keep the existing JavaScript full-array equality check against Out.active_notifications, including order, types and actions, saving the boolean to SameTray. On change use NOTIFICATION_UNAVAILABLE and go to step 7. If the clock is before the scan or at or beyond authorization_until_ms, use FAILED and go to step 7.
6. **Notification Reply → Define manually** for WhatsApp once. Bind full title and text filters directly to Plan.target_title and Plan.target_text. Use both regex switches only when the server sends regex expressions. Otherwise use exact case-sensitive literals. Reply with Plan.reply unchanged. Set Result to ATTEMPTED after invocation, FAILED for definite failure before invocation or UNKNOWN_DELIVERY for uncertainty.
7. Set Ack.dispatch_id and Ack.claim_id from Plan and Ack.result from Result. **JSON Output** Ack to Body. **HTTP Request** to `BaseURL/api/device/ack` with Body. Stop. Never repeat the native action or clear the attempt guard on a failed acknowledgement.

Keep the device in simulation when durable writes, comparison, native filters or clock checks cannot be verified. Restore simulation and disable live dispatch and all three compatibility switches after any separately authorized controlled test.
