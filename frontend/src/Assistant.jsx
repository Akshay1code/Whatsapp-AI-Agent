import { useEffect, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import api from "./api/assistant";
import { Load, Rows, Sources } from "./shared";
import { useDesk, useLoad, stamp } from "./deskState";
export default function Assistant() {
  const location = useLocation();
  const navigate = useNavigate();
  const [id, set] = useState(""),
    [answer, show] = useState(),
    [text, write] = useState("");
  const { busy, act } = useDesk(),
    sessions = useLoad((s) => api.get("/sessions", {}, s), [answer, id]),
    history = useLoad(
      (s) =>
        id
          ? api.get("/sessions/" + id, {}, s)
          : Promise.resolve({ session: { messages: [] } }),
      [id, answer],
    );
  useEffect(() => {
    const initialMessage = location.state?.initialMessage;
    if (!initialMessage) return;
    navigate(".", { replace: true, state: null });
    write(initialMessage);
    void send(initialMessage);
  }, [location.state]);
  function open(value) {
    set(value);
    show(null);
  }
  async function send(message) {
    const r = await act(
      () => api.post({ message, session_id: id || undefined }, "/chat", { timeout: 180000 }),
      "Answer ready",
    );
    if (r) {
      set(r.session_id);
      show(r);
      write("");
    }
  }
  return (
    <div className="columns">
      <section className="panel card">
        <h2>Today’s WhatsApp updates</h2>
        <p>Ask follow-up questions about your messages, conversations, and pending replies.</p>
        <button onClick={() => open("")}>New chat</button>
        <Load state={sessions}>
          {(d) => (
            <Rows items={d.sessions}>
              {(m) => (
                <button onClick={() => open(m.session_id)}>
                  {stamp(m.updated_at)} · {m.session_id.slice(-5)}
                </button>
              )}
            </Rows>
          )}
        </Load>
      </section>
      <section className="panel card">
        <Load state={history}>
          {(d) => (
            <Rows items={d.session.messages}>
              {(m) => (
                <>
                  <b>{m.role}</b>
                  {m.content}
                </>
              )}
            </Rows>
          )}
        </Load>
        {answer && (
          <>
            <small>Tools · {answer.tools_used?.join(", ") || "None"}</small>
            <Sources ids={answer.source_message_ids} />
          </>
        )}
        <textarea
          placeholder="Ask about messages or commitments"
          value={text}
          onChange={(e) => write(e.target.value)}
        />
        <button
          className="dark"
          disabled={busy || !text.trim()}
          onClick={async () => {
            await send(text);
          }}
        >
          {busy ? "Thinking…" : "Ask"}
        </button>
        {id && (
          <button
            onClick={async () => {
              if (
                await act(
                  () => api.remove("/sessions/" + id),
                  "Deleted",
                  "Delete chat?",
                )
              )
                open("");
            }}
          >
            Delete chat
          </button>
        )}
      </section>
    </div>
  );
}
