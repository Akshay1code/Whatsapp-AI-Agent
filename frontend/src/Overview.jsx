import { Activity, CheckCircle2, Clock3, HeartPulse, History, MessageCircle, ShieldCheck, UserRound, Zap } from "lucide-react";
import { useState, useEffect, useRef } from "react";
import { Link } from "react-router-dom";
import { Mascot } from "./mascot/Mascot";
import { Card } from "./components/Surface";
import { Load, Rows, Picker, Sources } from "./shared";
import { useDesk, stamp } from "./deskState";
import settings from "./api/settings";
import assistant from "./api/assistant";
import api from "./api/client";
import drafts from "./api/drafts";
import { ApprovalReview, WhyReply } from "./Approvals";

function MessageBatches({ batches }) {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  if (!batches?.length) return null;
  return (
    <section className="card">
      <h3>Message batches</h3>
      <Rows items={batches}>
        {(batch) => (
          <>
            <b>{batch.name} · {batch.messages.length} {batch.messages.length === 1 ? "message" : "messages"}</b>
            <small> · {batch.status === "ACTIVE"
              ? `Collecting · ${Math.max(0, Math.ceil((Date.parse(batch.deadline) - now) / 1000))}s left`
              : batch.status.replaceAll("_", " ").toLowerCase()}</small>
            <p style={{ whiteSpace: "pre-wrap" }}>{batch.messages.join("\n")}</p>
            {batch.reply && <p><b>{batch.draft_approval_status === "PENDING_APPROVAL"
              ? "Draft awaiting human approval" : "Reply draft"}</b> {batch.reply}</p>}
            {batch.review_reason && (
              <p>
                <b>{["PUBLIC_UNSAFE_PATTERN", "PUBLIC_REDACTION_REQUIRED", "PUBLIC_SAFETY_FILTER",
                  "PUBLIC_CONTROL_CHARACTER", "PUBLIC_PERSONAL_CLAIM"].includes(batch.review_code)
                  ? "Candidate rejected for safety"
                  : batch.status === "FAILED" ? "Generation failed" : "No draft generated"}</b>
                {" · "}{batch.review_reason}
                {batch.review_code && <> · <code>{batch.review_code}</code></>}
                {batch.review_source_id && <> · <Link to={"/messages/" + batch.review_source_id}>View source</Link></>}
              </p>
            )}
          </>
        )}
      </Rows>
    </section>
  );
}

function QuickApproval({ draft }) {
  const { act, busy, state } = useDesk();
  const [action, setAction] = useState(null);
  const [text, setText] = useState(draft.generated_reply || "");
  const reviewOpen = action === "review";
  const editing = action === "edit";
  const expired = new Date(draft.created_at).getTime() + 86400000 <= Date.now();
  const close = () => {
    setAction(null);
    setText(draft.generated_reply || "");
  };
  const save = async (event) => {
    event.preventDefault();
    if (busy || expired || !text.trim() || text.trim() === draft.generated_reply || text.length > 3000) return;
    const result = await act(
      () => drafts.patch({ text, version: draft.version }, "/" + draft._id + "/text"),
      "Draft updated.",
    );
    if (result) close();
  };
  const approve = async (delivery) => {
    const result = await act(
      () => drafts.patch({ approval_status: "APPROVED", approved_reply: draft.generated_reply,
        version: draft.version, ...delivery }, "/" + draft._id),
      "Reply queued. Check Dispatches for its status.",
      delivery.delivery_mode === "WHATSAPP"
        ? "Approve this exact reply for WhatsApp dispatch?"
        : "Approve this reply for simulation?",
    );
    if (result) close();
  };
  return (
    <div className="quick-approval">
      <div className="quick-approval-actions">
        <button className={reviewOpen ? "" : "dark"} aria-expanded={reviewOpen} disabled={busy || editing}
          onClick={() => setAction(reviewOpen ? null : "review")}>
          {reviewOpen ? "Close review" : "Review & approve"}
        </button>
        <button aria-expanded={editing} disabled={busy || editing || expired} onClick={() => setAction("edit")}>
          Edit draft
        </button>
        <button disabled={busy} onClick={() => act(
          () => drafts.patch({ approval_status: "REJECTED" }, "/" + draft._id),
          "Draft rejected.",
          "Reject this draft?",
        )}>
          Reject
        </button>
      </div>
      {editing && (
        <form className="quick-approval-editor" onSubmit={save}>
          <textarea aria-label="Draft reply" value={text} maxLength={3000}
            disabled={busy} onChange={(event) => setText(event.target.value)} />
          <div className="quick-approval-actions">
            <button type="submit" className="dark"
              disabled={busy || expired || !text.trim() || text.trim() === draft.generated_reply || text.length > 3000}>
              Save revision
            </button>
            <button type="button" disabled={busy} onClick={close}>Cancel</button>
          </div>
        </form>
      )}
      {reviewOpen && <ApprovalReview draft={draft} mode={state.data?.cfg?.dispatch_mode}
        disabled={busy || !draft.generated_reply || draft.generated_reply.includes("[REDACTED]") ||
          expired} approve={approve} />}
    </div>
  );
}

function Window({ title, eyebrow, icon: Icon, children, className = "" }) {
  return (
    <section className={`overview-window ${className}`}>
      <div className="overview-window-heading">
        <div className="overview-window-icon"><Icon size={18} /></div>
        <div><small>{eyebrow}</small><h3>{title}</h3></div>
      </div>
      {children}
    </section>
  );
}
const aliases = {
  pause: "Pause the agent.",
  resume: "Resume the agent.",
  "pause replies today": "Do not reply to anyone today.",
  "manual approval only": "Ask for approval before every reply.",
  "selected friends only": "Reply only to selected friends.",
  "analysis only": "Analyze messages without sending.",
};
const commands = {
  "Do not reply to anyone today.": { action: "today" },
  "Reply only to selected friends.": { action: "selected" },
  "Ask for approval before every reply.": { mode: "HUMAN_APPROVAL" },
  "Analyze messages without sending.": { mode: "ANALYSIS_ONLY" },
  "Pause the agent.": { kill_switch: true },
  "Resume the agent.": { kill_switch: false },
  "Summarize my day.": null,
};
export default function Overview() {
  const quick = useRef();
  useEffect(() => {
    function key(e) {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        quick.current.showModal();
      }
    }
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, []);
  const { state, act, busy, reaction } = useDesk(),
    d = state.data,
    c = d?.cfg;
  const [q, set] = useState(""),
    [answer, setAnswer] = useState(),
    [ids, choose] = useState(null);
  const rule = c?.instruction?.status === "ACTIVE" ? c.instruction : null;
  const historyItems = (d?.message_batches || [])
    .filter((item) => item?.messages?.length)
    .slice(0, 6);
  const emotion = state.error
    ? "offline"
    : c?.kill_switch || rule?.type === "PAUSE_TODAY"
      ? "paused"
        : d?.attention_open
          ? d.attention?.some((item) => item.severity === "HIGH")
            ? "alert"
            : "worried"
      : d?.security_active
        ? "alert"
        : busy || d?.processing
          ? "thinking"
          : reaction || (d?.pending_drafts ? "worried" : "idle");
  async function submit(text) {
    text = aliases[text.trim().toLowerCase()] || text;
    const command = Object.entries(commands).find(
      ([k]) =>
        k.toLowerCase().replace(/\.$/, "") ===
        text.trim().toLowerCase().replace(/\.$/, ""),
    )?.[1];
    if (command?.action === "selected") {
      choose({});
      return;
    }
    if (command)
      return act(
        () =>
          command.action
            ? settings.post(command, "/instruction")
            : settings.patch(command),
        "Updated",
        text + " Confirm this change?",
      );
    if (text.trim()) {
      const response = await act(
        () => assistant.post(
          { message: text.trim(), session_id: answer?.session_id },
          "/chat",
          { timeout: 180000 },
        ),
        "Answer ready",
      );
      if (response) {
        setAnswer(response);
        set("");
      }
    }
  }
  return (
    <>
      <div className="quick">
        <button
          className="dark quick-icon"
          aria-label="Quick actions"
          onClick={() => quick.current.showModal()}
        >
          <Zap />
        </button>
      </div>
      <dialog ref={quick} aria-label="Quick actions">
        <div className="panel">
          {Object.keys(commands).map((k) => (
            <button
              key={k}
              onClick={() => {
                quick.current.close();
                submit(k);
              }}
            >
              {k}
            </button>
          ))}
          <button onClick={() => quick.current.close()}>Close</button>
        </div>
      </dialog>
      <Card i={0} className="hero">
        <span role="status" className="sr-only">
          Agent is {emotion}
        </span>
        <Mascot emotion={emotion} typing={q.length} />
        <h2>What should I take care of today?</h2>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            submit(q);
          }}
        >
          <input
            aria-label="Instruction"
            value={q}
            onChange={(e) => set(e.target.value)}
            placeholder="Ask about your messages…"
          />
          <button className="dark" disabled={busy}>
            Send
          </button>
        </form>
        <div className="suggestions">
          {Object.keys(commands)
            .filter((_, i) => [0, 1, 2, 6].includes(i))
            .map((k) => (
              <button key={k} disabled={busy} onClick={() => submit(k)}>
                {Object.keys(aliases)
                  .find((a) => aliases[a] === k)
                  ?.replace(/^./, (c) => c.toUpperCase()) || k}
              </button>
            ))}
        </div>
        {ids && (
          <section className="inset">
            <Picker
              onPick={(m) =>
                m.conversation_type === "PERSONAL" &&
                choose({
                  ...ids,
                  [m._id]: m.display_name || m.conversation_name,
                })
              }
            />
            {Object.values(ids).join(", ")}
            <button
              disabled={!Object.keys(ids).length}
              onClick={async () => {
                if (
                  await act(
                    () =>
                      settings.post(
                        { action: "selected", ids: Object.keys(ids) },
                        "/instruction",
                      ),
                    "Restricted",
                    "Restrict replies to these contacts?",
                  )
                )
                  choose(null);
              }}
            >
              Apply selection
            </button>
            <button onClick={() => choose(null)}>Cancel</button>
          </section>
        )}
        {answer && (
          <article className="inset">
            {answer.answer}
            <Sources ids={answer.source_message_ids} />
          </article>
        )}
      </Card>
      <Load state={state}>
        {(d) => (
          <>
            <div className="actions">
              <span className="pill">{c.mode}</span>
              {rule && (
                <button
                  onClick={() =>
                    act(
                      () => settings.post({ action: "clear" }, "/instruction"),
                      "Cleared",
                      "Remove restriction?",
                    )
                  }
                >
                  {rule.type}{" "}
                  {rule.expires_at
                    ? stamp(rule.expires_at)
                    : rule.selected?.length + " contacts"}{" "}
                  · Clear
                </button>
              )}
            </div>
            {Object.entries(d.device_diagnostics ?? {}).map(([operation, failure]) => (
              <p key={operation}>
                Last {operation} issue · {failure.reason} · {failure.stage} ·{" "}
                {failure.age_ms == null ? "Snapshot age unavailable" : String(failure.age_ms) + " ms"} · {stamp(failure.at)}
              </p>
            ))}
            <div className="overview-windows">
              <Window title="Agent history" eyebrow="Activity timeline" icon={History}>
                <div className="agent-history-feed">
                  {historyItems.map((item, index) => (
                    <article className="agent-history-exchange" key={item._id || item.batch_id || index}>
                      {item.messages.map((message, messageIndex) => (
                        <div className="agent-history-bubble incoming" key={index + "-in-" + messageIndex}>
                          {message}
                        </div>
                      ))}
                      <div className="agent-history-bubble reaction">
                        {item.reply || item.review_reason || item.decision_reason || "No reply generated"}
                      </div>
                      <small className="agent-history-time">{stamp(item.updated_at || item.created_at || item.deadline)}</small>
                    </article>
                  ))}
                  {!historyItems.length && <p className="empty-window">No received messages yet.</p>}
                </div>
                <Link className="window-link" to="/conversations">View complete history</Link>
              </Window>

              <Window title="Human approval" eyebrow="Owner control" icon={ShieldCheck} className="approval-window">
                <p className="window-description">Review a proposed reply before it can enter the delivery queue.</p>
                <Rows items={d.approvals}>
                  {(m) => <><b className="approval-status">Awaiting approval</b><p>{m.generated_reply}</p><small>{stamp(m.created_at)}</small><WhyReply draft={m} /><QuickApproval key={m._id + ":" + m.version} draft={m} /></>}
                </Rows>
                {!d.approvals?.length && <p className="empty-window"><CheckCircle2 size={18} /> Nothing is waiting for approval.</p>}
                <Link className="window-link" to="/approvals">Open approvals</Link>
              </Window>

              <Window title="Recent contacts" eyebrow="Conversation pulse" icon={UserRound}>
                <Rows items={d.recent_contacts}>
                  {(contact) => <div className="contact-row"><div className="contact-avatar">{(contact.name || "?").slice(0, 1).toUpperCase()}</div><div><b>{contact.name || "Unknown contact"}</b><p>{contact.last_message || "No message preview"}</p><small><MessageCircle size={13} /> {contact.message_count} messages · {stamp(contact.last_at)}</small></div></div>}
                </Rows>
                {!d.recent_contacts?.length && <p className="empty-window">No recent contacts yet.</p>}
                <Link className="window-link" to="/conversations">View all contacts</Link>
              </Window>

              <Window title="Agent health" eyebrow="Performance & mood" icon={HeartPulse}>
                <div className="health-mood"><Mascot emotion={emotion} typing={0} /><div><b>{emotion === "idle" ? "Focused and ready" : `Currently ${emotion}`}</b><p>The agent is monitoring your workspace.</p></div></div>
                <div className="health-stats"><span><strong>{d.messages || 0}</strong><small>Messages</small></span><span><strong>{d.processing || 0}</strong><small>Processing</small></span><span><strong>{d.alerts || 0}</strong><small>Alerts</small></span><span><strong>{d.pending_tasks || 0}</strong><small>Tasks</small></span></div>
                <p className="health-status"><Activity size={15} /> {state.error ? "Offline" : "Systems operational"} <Clock3 size={15} /> Live dashboard</p>
              </Window>
            </div>
          </>
        )}
      </Load>
    </>
  );
}
