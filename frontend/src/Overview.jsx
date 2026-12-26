import { Zap } from "lucide-react";
import { useState, useEffect, useRef } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Mascot } from "./mascot/Mascot";
import { Card } from "./components/Surface";
import { Load, Rows, Picker, Sources } from "./shared";
import { useDesk, stamp } from "./deskState";
import settings from "./api/settings";
import assistant from "./api/assistant";
import api from "./api/client";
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
  const navigate = useNavigate();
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
    [answer, result] = useState(),
    [ids, choose] = useState(null);
  const rule = c?.instruction?.status === "ACTIVE" ? c.instruction : null;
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
      navigate("/assistant", { state: { initialMessage: text.trim() } });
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
            <div className="columns dashboard-columns">
              {d.attention_enabled && (
                <section className="card">
                  <h3>Attention to review</h3>
                  <Rows items={d.attention}>
                    {(item) => (
                      <>
                        <b>{item.severity} · {item.kind.replaceAll("_", " ")}</b>
                        <p>{item.recommendation}</p>
                        <small>Context: {item.context_completeness}</small>
                        <small>{item.uncertainty}</small>
                        <Sources ids={item.source_message_ids} />
                        <div className="actions">
                          {["ACKNOWLEDGED", "DISMISSED", "RESOLVED"].map((status) => (
                            <button key={status} disabled={busy} onClick={() =>
                              act(() => api.patch("attention/" + item._id, { status }), status.toLowerCase())
                            }>{status}</button>
                          ))}
                        </div>
                      </>
                    )}
                  </Rows>
                </section>
              )}
              <section className="card">
                <h3>Recent unanswered</h3>
                <Link className="underline" to="/conversations">View all incoming messages</Link>
                <Rows items={d.unanswered}>
                  {(m) => (
                    <>
                      <b>{m.sender_name}</b>
                      <p>{m.content}</p>
                      <button
                        onClick={() =>
                          act(
                            () =>
                              api.post("messages/" + m._id + "/dismiss", {}),
                            "Dismissed",
                            "Dismiss as resolved?",
                          )
                        }
                      >
                        Dismiss
                      </button>
                    </>
                  )}
                </Rows>
              </section>
              {[
                ["Approvals", d.approvals],
                ["Dispatches", d.recent],
                ["Agent activity", d.activity],
              ].map(([name, items]) => (
                <section className="card" key={name}>
                  <h3>
                    <Link
                      to={
                        name === "Agent activity"
                          ? "/conversations"
                          : "/" + name.toLowerCase()
                      }
                    >
                      {name}
                    </Link>
                  </h3>
                  <Rows items={items}>
                    {(m) => (
                      <>
                        <b>
                          {m.delivery_status || m.decision || m.approval_status}
                        </b>
                        <p>{m.generated_reply || m.decision_reason}</p>
                        <small>{stamp(m.updated_at || m.created_at)}</small>
                        {name === "Approvals" && m.approval_status === "PENDING_APPROVAL" && (
                          <div className="actions">
                            <button
                              className="dark"
                              disabled={busy || !Number.isInteger(m.version) || !m.generated_reply || m.generated_reply.includes("[REDACTED]") || new Date(m.created_at).getTime() + 86400000 <= Date.now()}
                              onClick={() => act(
                                () => api.patch("reply-drafts/" + m._id, {
                                  approval_status: "APPROVED",
                                  approved_reply: m.generated_reply,
                                  version: m.version,
                                  delivery_mode: "WHATSAPP",
                                }),
                                "Queued for WhatsApp. Track progress in Dispatches.",
                                "Send this exact reply to WhatsApp through MacroDroid?",
                              )}
                            >
                              Approve &amp; send to WhatsApp
                            </button>
                            <button
                              disabled={busy}
                              onClick={() => act(
                                () => api.patch("reply-drafts/" + m._id, { approval_status: "REJECTED" }),
                                "Draft rejected",
                              )}
                            >
                              Reject
                            </button>
                            <Link className="underline" to="/approvals">Review / edit drafts</Link>
                          </div>
                        )}
                      </>
                    )}
                  </Rows>
                </section>
              ))}
            </div>
          </>
        )}
      </Load>
    </>
  );
}
