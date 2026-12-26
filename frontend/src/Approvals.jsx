import { useState } from "react";
import { Link } from "react-router-dom";
import drafts from "./api/drafts";
import { Paged, Sources } from "./shared";
import { useDesk, stamp } from "./deskState";
import Source from "./Source";
function Draft({ m, refresh }) {
  const { act, busy } = useDesk(),
    [text, set] = useState(m.generated_reply);
  const expires = new Date(m.created_at).getTime() + 86400000;
  async function change(data, edit = false) {
    const approved = data.approval_status === "APPROVED";
    if (
      await act(
        () => drafts.patch(data, "/" + m._id + (edit ? "/text" : "")),
        approved ? "Queued for WhatsApp. Track progress in Dispatches." : "Updated",
        approved
          ? "Send this exact reply to WhatsApp through MacroDroid?"
          : null,
      )
    )
      refresh();
  }
  return (
    <>
      <Source mid={m.message_id} />
      <Link className="underline" to={"/settings?id=" + m.conversation_id}>Contact settings</Link>
      <Sources ids={m.source_message_ids} />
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
              <button
                className="dark"
                disabled={
                  busy || expires <= Date.now() || text.includes("[REDACTED]")
                }
                onClick={() =>
                  change({
                    approval_status: "APPROVED",
                    approved_reply: text,
                    version: m.version,
                    delivery_mode: "WHATSAPP",
                  })
                }
              >
                Approve & send to WhatsApp
              </button>
            )}
            <button
              disabled={busy}
              onClick={() => change({ approval_status: "REJECTED" })}
            >
              Reject
            </button>
          </div>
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
      <p>Approve a reply to queue it for WhatsApp. Your connected MacroDroid sender completes delivery.</p>
      <Link className="underline" to="/dispatches">Track WhatsApp delivery</Link>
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
