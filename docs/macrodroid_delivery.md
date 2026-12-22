# Controlled MacroDroid sending

## Backend setup

Leave the incoming macro unchanged. Its sender and message fields must already contain the exact notification title and message text. The backend preserves those strings verbatim for NEW messages. Old records without the original capture cannot be used.

Real dispatch defaults to disabled. Set ENABLE_WHATSAPP_TEST_DISPATCH=true and WHATSAPP_TEST_CONTACT_TITLE to the one explicitly approved test contact's exact notification title in the backend environment, then restart Flask and the updated phone_listener.py. Do not configure a wildcard or multiple names. Keep HUMAN_APPROVAL mode. Verify the test contact and enable replies in Contact settings. No test contact has been selected by this implementation.

Use a uniquely named personal test contact with only one WhatsApp account during testing. Duplicate titles are ambiguous. The backend cannot inspect the phone tray. The original notification must still exist. This does not recover dismissed notification actions.

## Create a separate outgoing macro

Do not change the incoming macro. Create Approved WhatsApp test sender.

1. Add Regular Interval trigger, one minute, and a trusted Wi-Fi constraint. Disable simultaneous execution in macro options. Keep the macro disabled while configuring. Start with manual Test actions and watch the phone during initial trials.
2. Create global String variables BaseURL=http://192.168.1.3:5000, DeviceToken=the existing device token, TestTitle=the exact allowlisted title. Create a global Dictionary AttemptedDispatches and retain it across runs. Create local Strings PollBody, ClaimBody, AckBody, DispatchId, RecipientRef, NotificationId, OriginalTitle, OriginalText, ReplyText, ClaimId, Result; local Dictionaries Poll, Job, Claim, Ack; and local Boolean HttpOK.
3. Add HTTP Request GET to BaseURL + /api/device/pending?limit=1. Header X-Webhook-Token uses DeviceToken. Enable waiting for completion. Save response body to PollBody and request success to HttpOK. On failure stop. Never reuse an old response.
4. Add JSON Parse from PollBody into Poll. Stop unless success=true and items has an entry. Select items array index 0 as Job. Use the variable picker to extract the fields below. Do not type variable names as literal text.

| JSON path | Local variable |
| --- | --- |
| items[0].dispatch_id | DispatchId |
| items[0].recipient_reference | RecipientRef |
| items[0].notification_id | NotificationId |
| items[0].notification_title | OriginalTitle |
| items[0].notification_text | OriginalText |

5. Stop if OriginalTitle differs from TestTitle, either original field is empty, or AttemptedDispatches already contains DispatchId. Preserve spaces, line breaks, punctuation and emoji.
6. During initial testing, visually verify exactly one matching WhatsApp notification before claiming. Set match=EXACT only then. Use MISSING, EXPIRED or AMBIGUOUS otherwise. An unattended presence check requires an installed device action that can verify exact title and text uniquely. If unavailable, keep this check supervised.
7. Build a dictionary with match, recipient_reference=RecipientRef, notification_id=NotificationId, notification_title=OriginalTitle, notification_text=OriginalText. Serialize it with JSON Output into ClaimBody. This correctly escapes quotes and line breaks; do not concatenate raw notification text into JSON.
8. HTTP Request POST BaseURL + /api/device/ + DispatchId + /claim. Headers X-Webhook-Token and Content-Type application/json. Body ClaimBody. Wait, store response and JSON Parse into Claim. Proceed only on HTTP success, success=true and delivery_status=CLAIMED. A missing or mismatched notification cancels the dispatch while retaining the draft.
9. Extract Claim.claim_id to ClaimId and Claim.approved_reply to ReplyText. Check Claim.notification_title and Claim.notification_text equal the polled values. Claim.lease_until gives the deadline, 60 seconds after claim. Stop if expired. If Claim.simulation=true skip Notification Reply and set Result=SIMULATED.
10. For real sending, persist AttemptedDispatches[DispatchId]=true BEFORE the reply action. Never retry the reply action for that ID after a timeout, reboot or uncertain result. A second server claim also fails.
11. Add Notification Reply, choose Define manually. Set Notification title to OriginalTitle, Message text to OriginalText, Reply text to ReplyText, each using the variable picker. Select WhatsApp if an application selector is available. Use exact matching where offered. Do not use notification variables from the interval trigger or match on display name alone.
12. Set Result=ATTEMPTED if the action ran, NOTIFICATION_UNAVAILABLE if the notification was definitely absent, FAILED for another definite failure, or UNKNOWN_DELIVERY if uncertain. If your action exposes no reliable result, do not invent a success flag. Action completion does not prove sending or delivery. SENT and DELIVERED are rejected.
13. Build Ack with all five claim fields, plus claim_id=ClaimId and result=Result. After claiming, retain match=EXACT and use the result field to report subsequent disappearance. JSON Output into AckBody. HTTP POST BaseURL + /api/device/ + DispatchId + /report, same headers, body AckBody. Wait and parse the response. On network failure retain this body and retry only the acknowledgement, never the reply action. A lease expiry may leave UNKNOWN_DELIVERY and require manual review.

## Owner testing

Receive a fresh notification from the test contact, review the draft and click Approve & send to WhatsApp. Keep the notification visible during the first trial. The phone receives reply text only after claiming. Queue expiry is five minutes. Claim expiry is 60 seconds. Expired or abandoned jobs are not automatically retried.

Test dismissed notifications separately. Report MISSING before claim or NOTIFICATION_UNAVAILABLE after claim. The approved text stays in Dispatches for manual copy/paste. ATTEMPTED is an attempt report only; inspect the actual WhatsApp chat during tests. No endpoint certifies recipient delivery.

Test wrong contact, wrong title/text, duplicate polling, repeated acknowledgements and disabled allowlist. Never clear AttemptedDispatches to retry an uncertain send.

Use HTTP only on trusted private Wi-Fi. Do not expose this listener to the internet. Automatic replies remain disabled; every queued reply requires explicit approval. Existing queued jobs retain their mode but real claims recheck the test allowlist.

## Configuration references and device limits

The Define manually title, message and reply fields are based on the device testing supplied for this task. MacroDroid labels can vary by version. Official HTTP Request and JSON Parse walkthrough: https://www.youtube.com/watch?v=PikZoycOXMg . Select dictionary entries through the variable picker instead of guessing magic-text syntax.

No outgoing macro is installed by repository changes. Real phone execution and delivery remain unverified until this macro is configured. Android background restrictions can delay periodic execution.
