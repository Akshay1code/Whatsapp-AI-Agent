import { useParams, Link } from "react-router-dom";
import { Load, Sources } from "./shared";
import { useLoad, stamp } from "./deskState";
import api from "./api/client";

export default function Source({ mid }) {
  const params = useParams(),
    id = mid || params.id;
  const state = useLoad(
    (signal) => api.get("messages/" + id, { signal }),
    [id],
  );
  return (
    <Load state={state}>
      {({ message: m, analysis: a, context_sources = [], batch_metrics: timing, attention_item: item }) => (
        <article className="inset">
          <Link to={"/conversations?id=" + m.conversation_id}>
            {m.sender_name} · {stamp(m.received_at)}
          </Link>
          <small>
            {m.source === "whatsapp_export" ? "Imported" : "Notification"} · {
              m.record_kind === "notification_message" && m.direction !== "outgoing" && !m.device_direction
                ? "Direction unverified" : m.direction || "Direction unavailable"
            } · {m.message_type}
          </small>
          <h3>Original message</h3>
          <p>{m.content}</p>
          {a && (
            <>
              <section className="inset">
                <b>Message interpretation</b>
                <p>Intent: {a.analysis?.intent || "Unavailable"} · Category: {a.analysis?.category || "Unavailable"}</p>
                <p>Priority / urgency: {a.analysis?.priority || item?.severity || "Unavailable"} · Requires reply: {a.analysis?.requires_reply == null ? "Unavailable" : a.analysis.requires_reply ? "Yes" : "No"}</p>
                <p>Policy/workflow decision: {a.decision || "Unavailable"} · Approval: {a.approval_status || "Not recorded"}</p>
                <p>{a.decision_reason || "No decision reason recorded."}</p>
                {a.review_reason && <p>Review reason: {a.review_reason}</p>}
                {a.approval_status === "MANUAL_REVIEW" && m.routing?.validation_rejection_reason && (
                  <p><code>{m.routing.validation_rejection_reason}</code></p>
                )}
                {a.model_name && <small>Model: {a.model_name}</small>}
              </section>
              <details className="inset">
                <summary>Retrieved conversation context ({context_sources.length} source messages)</summary>
                {context_sources.length ? context_sources.map((source) => (
                  <div key={source._id}>
                    <small>{source.sender_name} · {stamp(source.received_at)} · {source.direction || "incoming"}</small>
                    <p>{source.content}</p>
                  </div>
                )) : <p>No retrieved source messages were recorded for this analysis.</p>}
                <Sources ids={a.source_message_ids} />
              </details>
              <details className="inset">
                <summary>Processing latency</summary>
                {timing ? (
                  <>
                    <p>Queue wait: {timing.queue_wait_seconds == null ? "Unavailable" : `${timing.queue_wait_seconds.toFixed(2)} s`}</p>
                    <p>Model inference: {timing.llm_inference_seconds == null ? "Unavailable" : `${timing.llm_inference_seconds.toFixed(2)} s`}</p>
                    <p>Total processing: {timing.total_processing_seconds == null ? "Unavailable" : `${timing.total_processing_seconds.toFixed(2)} s`}</p>
                  </>
                ) : <p>Batch timing was not recorded.</p>}
              </details>
              <p>Action outcome: {a.approval_status === "PENDING_APPROVAL" ? "Draft awaits owner approval" : a.approval_status === "MANUAL_REVIEW" ? "No draft generated. Owner review required." : a.decision === "IGNORE" || a.decision === "NOTIFY_USER" ? "Blocked or redirected by policy" : a.decision === "NO_REPLY_REQUIRED" ? "No reply action required" : "No policy block recorded"}</p>
              {item && (
                <details className="inset">
                  <summary>Attention recommendation · {item.severity} · {item.kind?.replaceAll("_", " ")}</summary>
                  <p>{item.recommendation}</p>
                  <p>Policy validation: {item.policy_status}</p>
                  <p>Deterministic signals: {(item.deterministic_signals || []).join(", ") || "None recorded"}</p>
                  <p>Uncertainty: {(item.uncertainty_indicators || []).join(", ") || item.uncertainty || "None recorded"}</p>
                  {item.semantic_interpretation && <pre>{JSON.stringify({ interpretation: item.semantic_interpretation, validation: item.semantic_validation }, null, 2)}</pre>}
                </details>
              )}
            </>
          )}
        </article>
      )}
    </Load>
  );
}
