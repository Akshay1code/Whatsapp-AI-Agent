import { useState } from "react";
import { Link } from "react-router-dom";
import drafts from "./api/drafts";
import { dispatchModeLabel, Load, Paged, Sources } from "./shared";
import { useDesk, useLoad, stamp } from "./deskState";
import Source from "./Source";

export function WhyReply({ draft }) {
  const why = draft.personalization;
  return <details className="voice-fields">
    <summary>Why this reply?</summary>
    {why ? <>
      <p>{why.tag} · {why.language} · {why.tone}</p>
      <small>{why.scope} style · {why.style.samples || 0} outgoing messages
        {why.style.samples > 0 && ` · median ${why.style.typical_message_length} characters · ${why.style.emoji_percent}% with emoji`}
        {why.fact_id && " · confirmed shared fact"}
        {why.feedback_ids.length > 0 && ` · ${why.feedback_ids.length} corrections`}</small>
      {why.notice && <p>{why.notice}</p>}
      {why.style.language_mix && <p>{Object.entries(why.style.language_mix).map(([lang, pct]) => lang + " " + pct + "%").join(" · ")}</p>}
      {why.source_ids.length > 0 && <><p>Style examples</p><Sources ids={why.source_ids} /></>}
    </> : <p>{draft.routing?.reply_strategy || "No personal style recorded"}</p>}
    <p>Incoming and supporting messages</p>
    <Sources ids={[...new Set([...(draft.incoming_ids || []), ...(draft.source_message_ids || [])])]} />
  </details>;
}

export function ApprovalReview({ draft, disabled, approve, mode }) {
  const review = useLoad((signal) => drafts.get("/" + draft._id + "/delivery-review", {}, signal),
    [draft._id, draft.version, mode]);
  const [confirmed, setConfirmed] = useState(false);
  return (
    <Load state={review}>
      {(item) => {
        const live = item.dispatch_mode === "WHATSAPP";
        const reviewUnavailable = !item.dispatch_mode || !mode;
        return (
          <section className="approval-review">
            <div className="approval-review-header">
              <div><small>Recipient</small><strong>{item.recipient_name || "Unknown recipient"}</strong></div>
              <span className="approval-mode">{dispatchModeLabel(item.dispatch_mode)}</span>
            </div>
            <div className="approval-notification">
              <small>Original notification</small>
              <strong>{item.notification_title}</strong>
              <p>{item.notification_text}</p>
            </div>
            {reviewUnavailable ? (
              <p className="approval-blocked" role="status">
                The running backend does not provide dispatch readiness information. Restart Flask with the current code, then reopen this review.
              </p>
            ) : item.block_reason ? <p className="approval-blocked" role="status">{item.block_reason} The reply stays as a draft.</p> : (
              <>
                {live && <small>The phone must match one current notification for this recipient before it can claim the reply.</small>}
                {item.confirmation_required && (
                  <label className="approval-confirmation">
                    <input type="checkbox" checked={confirmed} onChange={(event) => setConfirmed(event.target.checked)} />
                    I confirmed in WhatsApp that this exact message came from this recipient and that my reply is for them.
                  </label>
                )}
                <button className="dark" disabled={disabled || item.dispatch_mode !== mode || item.version !== draft.version ||
                  (!live && item.dispatch_mode !== "SIMULATION") ||
                  !item.capture_id || !item.recipient_reference ||
                  (item.confirmation_required && (!item.single_source || !confirmed))}
                onClick={() => approve({
                  delivery_mode: live ? "WHATSAPP" : "SIMULATION",
                  ...(item.confirmation_required && { owner_confirmation: {
                    incoming: true, capture_id: item.capture_id, recipient_reference: item.recipient_reference,
                  } }),
                })}>
                  {live ? "Approve and queue WhatsApp reply" : "Approve simulation"}
                </button>
              </>
            )}
          </section>
        );
      }}
    </Load>
  );
}

function Draft({ m, refresh }) {
  const { act, busy, state } = useDesk(),
    [text, set] = useState(m.generated_reply),
    [reviewOpen, setReviewOpen] = useState(false);
  const expires = new Date(m.created_at).getTime() + 86400000;
  const blocked = busy || expires <= Date.now() || text.includes("[REDACTED]");
  const approve = (delivery) => change({
    approval_status: "APPROVED", approved_reply: text, version: m.version, ...delivery,
  });
  async function change(data, edit = false) {
    const approved = data.approval_status === "APPROVED";
    if (
      await act(
        () => drafts.patch(data, "/" + m._id + (edit ? "/text" : "")),
        approved ? "Approval saved. See Dispatches for the current status." : "Updated",
        approved
          ? (data.delivery_mode === "WHATSAPP" ? "Approve this exact reply for live WhatsApp dispatch?" : "Approve this reply for simulation?")
          : null,
      )
    )
      refresh();
  }
  return (
    <>
      <Source mid={m.message_id} />
      <Link className="underline" to={"/settings?id=" + m.conversation_id}>Contact settings</Link>
      <WhyReply draft={m} />
      <b>
        {m.approval_status} · v{m.version} · {m.category || "Risk unavailable"}
      </b>
      {m.decision_reason}
      <small>Expires {stamp(expires)}</small>
      {m.approval_status === "PENDING_APPROVAL" ? (
        <>
          <textarea
            aria-label="Draft"
            value={text}
            onChange={(e) => set(e.target.value)}
          />
          <div className="actions">
            {text !== m.generated_reply ? (
              <button
                disabled={busy}
                onClick={() => change({ text, version: m.version }, true)}
              >
                Save revision
              </button>
            ) : (
              <button aria-expanded={reviewOpen} onClick={() => setReviewOpen(!reviewOpen)}>
                {reviewOpen ? "Close approval review" : "Review approval"}
              </button>
            )}
            <button
              disabled={busy}
              onClick={() => change({ approval_status: "REJECTED" })}
            >
              Reject
            </button>
          </div>
          {reviewOpen && text === m.generated_reply && (
            <ApprovalReview key={m._id + ":" + m.version} draft={m} disabled={blocked}
              mode={state.data?.cfg?.dispatch_mode} approve={approve} />
          )}
        </>
      ) : (
        m.generated_reply
      )}
    </>
  );
}
export default function Approvals() {
  const [status, set] = useState("PENDING_APPROVAL"),
    [version, v] = useState(0);
  const refresh = () => v((x) => x + 1);
  return (
    <section className="panel card">
      <h2>Reply approvals</h2>
      <Link className="underline" to="/dispatches">View dispatch status</Link>
      <select value={status} onChange={(e) => set(e.target.value)}>
        {["PENDING_APPROVAL", "APPROVED", "REJECTED", "EXPIRED"].map((k) => (
          <option key={k}>{k}</option>
        ))}
      </select>
      <button onClick={refresh}>Refresh drafts</button>
      <Paged
        service={drafts}
        path="/history"
        params={{ status }}
        version={version}
        poll={5000}
      >
        {(m) => <Draft m={m} refresh={refresh} />}
      </Paged>
    </section>
  );
}
