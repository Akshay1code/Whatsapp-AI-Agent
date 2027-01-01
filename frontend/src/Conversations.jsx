import { useEffect, useRef, useState } from "react";
import { Check, Copy, Plus, RefreshCw, Send, Sparkles, ShieldCheck } from "lucide-react";
import assistant from "./api/assistant";
import { Picker } from "./shared";
import { Mascot } from "./mascot/Mascot";

function Markdown({ value }) {
  return String(value || "").split(/(```[\s\S]*?```)/g).map((part, index) => part.startsWith("```") ?
    <pre className="agent-code" key={index}><code>{part.replace(/^```\w*\n?/, "").replace(/```$/, "")}</code></pre> :
    <span className="agent-markdown" key={index}>{part.split(/(\*\*[^*]+\*\*)/g).map((line, i) => line.startsWith("**") ? <strong key={i}>{line.slice(2, -2)}</strong> : line.split("\n").map((row, j, rows) => <span key={j}>{row}{j < rows.length - 1 && <br />}</span>))}</span>
  );
}

export default function Conversations() {
  const [sessionId, setSessionId] = useState(""), [messages, setMessages] = useState([]), [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false), [phase, setPhase] = useState("idle"), [error, setError] = useState(""), [lastPrompt, setLastPrompt] = useState("");
  const end = useRef(null);
  const picker = useRef(null);
  const [contact, setContact] = useState(null);
  function chooseContact(value) {
    newChat();
    setContact(value);
    picker.current.close();
  }
  useEffect(() => { end.current?.scrollIntoView({ behavior: "smooth" }); }, [messages, busy]);
  function newChat() { setSessionId(""); setMessages([]); setError(""); setDraft(""); }
  function updateDraft(event) {
    setDraft(event.target.value);
    event.target.style.height = "auto";
    event.target.style.height = `${Math.min(event.target.scrollHeight, 150)}px`;
  }
  async function send(value = draft) {
    const text = value.trim(); if (!text || busy) return;
    setDraft(""); setError(""); setLastPrompt(text); setBusy(true); setPhase("thinking");
    setMessages((current) => [...current, { role: "user", content: text }]);
    try {
      const response = await assistant.post({ message: text, conversation_id: contact?._id, session_id: sessionId || undefined }, "/chat", { timeout: 180000 });
      setSessionId(response.session_id); setPhase(response.tools_used?.length ? "retrieving" : "responding");
      const history = await assistant.get("/sessions/" + response.session_id);
      setMessages(history.session?.messages || []);
    } catch (e) { setError(e.message || "The agent could not answer."); setPhase("error"); }
    finally { setBusy(false); setPhase((current) => current === "error" ? current : "idle"); }
  }
  const emotion = phase === "error" ? "offline" : phase === "thinking" || phase === "retrieving" ? "thinking" : "idle";
  const suggestions = ["What needs my attention?", "Summarize recent chats", "Show pending replies"];
  return <section className="agent-chat" aria-label="AI Agent chat">
    <header className="agent-chat-head">
      <div className="agent-chat-title"><div className="agent-title-mark"><Sparkles size={18} /></div><div><h2>AI Agent</h2><p className="sub">Your private command center</p></div></div>
      <div className="agent-chat-actions"><span className="agent-secure"><ShieldCheck size={14} /> Private workspace</span>
        <button className="agent-new contact-scope" disabled={busy} onClick={() => picker.current.showModal()}>
          {contact ? contact.display_name || contact.conversation_name : "Choose contact"}
        </button>
        <button className="agent-new" disabled={busy} onClick={newChat}><Plus size={16} /> New chat</button></div>
    </header>
    <dialog className="voice-picker" ref={picker}>
      <button onClick={() => picker.current.close()}>Close</button>
      <h3>WhatsApp context</h3>
      <p>Switching contacts starts a new chat. Choose a verified contact to preview a reply.</p>
      <button onClick={() => chooseContact(null)}>Use my private workspace</button>
      <Picker personalOnly onPick={chooseContact} />
    </dialog>
    <div className="agent-thread" aria-live="polite">
      {!messages.length && !busy && <div className="agent-empty"><div className="agent-empty-mascot"><Mascot emotion="idle" typing={draft.length} /></div><span className="agent-kicker">READY WHEN YOU ARE</span><h3>What can I help you with?</h3><p className="sub">Ask about your tasks, commitments, or authorized WhatsApp history.</p><div className="agent-suggestions">{suggestions.map((suggestion) => <button key={suggestion} onClick={() => send(suggestion)}>{suggestion}</button>)}</div></div>}
      {messages.map((message, index) => <div className={`agent-message ${message.role === "user" ? "is-user" : "is-assistant"}`} key={index}>
        {message.role !== "user" && <div className="agent-avatar"><Mascot emotion={emotion === "thinking" ? "thinking" : "idle"} typing={0} /></div>}
        <div className="agent-bubble"><Markdown value={message.content} />{message.role !== "user" && <button className="agent-copy" aria-label="Copy response" onClick={() => navigator.clipboard?.writeText(message.content)}><Copy size={14} /></button>}{message.role !== "user" && <small className="agent-delivered"><Check size={12} /> Verified response</small>}</div>
      </div>)}
      {busy && <div className="agent-message is-assistant"><div className="agent-avatar"><Mascot emotion="thinking" typing={0} /></div><div className="agent-bubble agent-thinking"><i /><i /><i /><span>{phase === "retrieving" ? "Retrieving information" : "Thinking"}</span></div></div>}
      {error && <div className="agent-error" role="alert"><span>{error}</span><button onClick={() => send(lastPrompt)} disabled={busy}><RefreshCw size={14} /> Retry</button></div>}
      <div ref={end} />
    </div>
    <div className="agent-composer">
      <form className="agent-composer-row" onSubmit={(event) => { event.preventDefault(); send(); }}>
        <textarea aria-label="Message the AI Agent" placeholder="Ask anything about your workspace..." rows="1" value={draft} onChange={updateDraft} onKeyDown={(event) => { if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); send(); } }} />
        <button className="dark agent-send" aria-label="Send message" disabled={busy || !draft.trim()}><Send size={17} /></button>
      </form>
      <small className="agent-composer-help">{contact && 'Type “Draft a reply: ” followed by their message · '}Enter to send · Shift + Enter for a new line</small>
    </div>
  </section>;
}
