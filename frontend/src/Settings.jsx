import { useSearchParams } from "react-router-dom";
import { useEffect, useState } from "react";
import { dispatchModeLabel, Load, Picker } from "./shared";
import { useDesk, useLoad } from "./deskState";
import Contact from "./Contact";
import settings from "./api/settings";
import health from "./api/health";
import api from "./api/client";
export default function Settings() {
  const live = useLoad((s) => health.get("/health", {}, s), [], 60000);
  const [params, change] = useSearchParams(),
    id = params.get("id"),
    { act, state } = useDesk(),
    queue = useLoad((s) => health.get("/queue-status", {}, s), [], 30000);
  const [prefs, setPrefs] = useState([]), [prefText, setPrefText] = useState("");
  const [prefCategory, setPrefCategory] = useState("fact");
  const [instructions, setInstructions] = useState([]), [instructionText, setInstructionText] = useState("");
  const [instructionMessage, setInstructionMessage] = useState(""), [editingPref, setEditingPref] = useState(null);
  const [editingInstruction, setEditingInstruction] = useState(null);
  const loadPreferences = () => api.get("/owner-profile/preferences").then((r) => setPrefs(r.preferences || []));
  const loadInstructions = () => api.get("/owner-profile/instructions").then((r) => setInstructions(r.instructions || []));
  useEffect(() => { loadPreferences().catch(() => {}); loadInstructions().catch(() => {}); }, []);
  return (
    <div className="columns">
      <section className="panel card">
        <h2>Automation</h2>
        <label>
          <input
            type="checkbox"
            defaultChecked={localStorage.getItem("conceal") === "yes"}
            onChange={(e) => {
              localStorage.setItem("conceal", e.target.checked ? "yes" : "no");
              document.body.classList.toggle("conceal", e.target.checked);
            }}
          />
          Hide message previews
        </label>
        <Load state={state}>
          {({ cfg }) => (
            <form
              className="panel !rounded-xl !m-0 !p-4"
              onSubmit={(e) => {
                e.preventDefault();
                const data = Object.fromEntries(new FormData(e.currentTarget));
                data.simulation = data.simulation === "true";
                for (const key of ["quiet_start", "quiet_end", "hourly_limit"])
                  data[key] = Number(data[key]);
                data.allow_groups = !!data.allow_groups;
                data.blocked_categories = data.blocked_categories
                  .split(",")
                  .map((x) => x.trim())
                  .filter(Boolean);
                act(
                  () => settings.patch(data),
                  "Updated",
                  "Apply automation changes? Selective mode can queue eligible replies for opted-in contacts.",
                );
              }}
            >
              <select name="mode" defaultValue={cfg.mode}>
                {[
                  "HUMAN_APPROVAL",
                  "ANALYSIS_ONLY",
                  "SELECTIVE_AUTO_REPLY",
                ].map((x) => (
                  <option key={x}>{x}</option>
                ))}
              </select>
              <label>
                Dispatch mode
                <select name="simulation" defaultValue={String(cfg.simulation)}>
                  <option value="true">Simulation</option>
                  <option value="false">Live WhatsApp</option>
                </select>
              </label>
              <small>Current backend mode · {dispatchModeLabel(cfg.dispatch_mode)}</small>
              {cfg.dispatch_mode === "DISABLED" && <small>Live dispatch requires ENABLE_WHATSAPP_DISPATCH=true on the backend.</small>}
              <label>
                <input
                  type="checkbox"
                  name="allow_groups"
                  defaultChecked={cfg.allow_groups}
                />
                Allow permitted groups
              </label>
              {["quiet_start", "quiet_end", "hourly_limit"].map((k) => (
                <label key={k}>
                  {k.replaceAll("_", " ")}
                  <input
                    required
                    type="number"
                    name={k}
                    defaultValue={cfg[k]}
                  />
                </label>
              ))}
              <label>
                Blocked categories
                <input
                  name="blocked_categories"
                  defaultValue={cfg.blocked_categories.join(", ")}
                />
              </label>
              <button>Apply settings</button>
            </form>
          )}
        </Load>
        <Load state={live}>
          {(d) => (
            <article className="inset">
              {d.production_model} · {d.model ? "Installed" : "Unavailable"}
              <p>Assistant development candidate · {d.assistant_model} ({d.assistant_model_profile})</p>
              <p>Active workers · {d.workers.filter(Boolean).length} / 3</p>
              <small>
                Fixed batching window · {d.debounce}s
              </small>
            </article>
          )}
        </Load>
        <h3>Worker queues</h3>
        <Load state={queue}>
          {(data) =>
            Object.entries(data).map(
              ([k, n]) =>
                typeof n === "number" && (
                  <div className="row" key={k}>
                    {k.replaceAll("_", " ")}
                    <b>{n}</b>
                  </div>
                ),
            )
          }
        </Load>
      </section>
      <section className="panel card">
        <h2>About me</h2>
        <p>Save one confirmed fact per entry. Facts, schedules and busy status stay private until you share them in a contact profile. Communication and language preferences apply across chats.</p>
        <form className="row" onSubmit={async (e) => { e.preventDefault(); if (!prefText.trim()) return; await api.post("/owner-profile/preferences", { value: prefText.trim(), status: "CONFIRMED", category: prefCategory }); setPrefText(""); await loadPreferences(); }}>
          <input aria-label="New owner preference" value={prefText} onChange={(e) => setPrefText(e.target.value)} placeholder="My college hours are 9 am to 4 pm" />
          <select aria-label="Preference category" value={prefCategory} onChange={(e) => setPrefCategory(e.target.value)}>{["fact", "busy", "schedule", "communication", "language", "relationship", "interest", "goal", "notification", "priority", "general"].map((x) => <option key={x}>{x}</option>)}</select>
          <button>Confirm and save</button>
        </form>
        <small>Editing or disabling a fact removes its contact permissions. Share it again after reviewing the change.</small>
        {prefs.map((p) => <div className="row" key={p.id}>
          {editingPref?.id === p.id ? <input aria-label="Edit preference" value={editingPref.value} onChange={(e) => setEditingPref({ ...editingPref, value: e.target.value })} /> : <span>{p.value}<small> · {p.status}</small></span>}
          {editingPref?.id === p.id ? <button type="button" onClick={async () => { await api.patch(`/owner-profile/preferences/${p.id}`, { value: editingPref.value, status: p.status, category: p.category || "general" }); setEditingPref(null); await loadPreferences(); }}>Save</button> : <button type="button" onClick={() => setEditingPref({ id: p.id, value: p.value })}>Edit</button>}
          <button type="button" onClick={async () => { await api.patch(`/owner-profile/preferences/${p.id}`, { value: p.value, status: p.status === "DISABLED" ? "CONFIRMED" : "DISABLED" }); await loadPreferences(); }}>{p.status === "DISABLED" ? "Enable" : "Disable"}</button>
          {p.status === "INFERRED" && <button type="button" onClick={async () => { await api.patch(`/owner-profile/preferences/${p.id}`, { value: p.value, status: "CONFIRMED" }); await loadPreferences(); }}>Confirm</button>}
          <button type="button" onClick={async () => { await api.delete(`/owner-profile/preferences/${p.id}`); await loadPreferences(); }}>Delete</button>
        </div>)}
      </section>
      <section className="panel card">
        <h2>Temporary instructions</h2>
        <p>Instructions are resolved by contact, activity, date scope, confirmation, and system permissions. Ambiguous wording is held for clarification.</p>
        <form className="row" onSubmit={async (e) => { e.preventDefault(); const result = await api.post("/owner-profile/instructions/extract", { text: instructionText }); setInstructionMessage(result.question || (result.status === "READY" ? "Instruction saved." : result.status)); setInstructionText(""); await loadInstructions(); }}>
          <input aria-label="Natural language instruction" value={instructionText} onChange={(e) => setInstructionText(e.target.value)} placeholder="Iss hafte cricket ke liye mana kar dena" />
          <button>Add instruction</button>
        </form>
        {instructionMessage && <p role="status">{instructionMessage}</p>}
        {instructions.map((item) => <article className="inset" key={item.id}>
          {editingInstruction?.id === item.id ? <div className="row">
            <select aria-label="Instruction action" value={editingInstruction.action} onChange={(e) => setEditingInstruction({ ...editingInstruction, action: e.target.value })}><option>ACCEPT</option><option>DECLINE</option></select>
            <input aria-label="Instruction activity" value={editingInstruction.activity} onChange={(e) => setEditingInstruction({ ...editingInstruction, activity: e.target.value })} />
            <input aria-label="Instruction contact" value={editingInstruction.contact_name || ""} onChange={(e) => setEditingInstruction({ ...editingInstruction, contact_name: e.target.value || null })} placeholder="Any contact" />
            <input aria-label="Instruction start date" type="date" value={editingInstruction.start_date || ""} onChange={(e) => setEditingInstruction({ ...editingInstruction, start_date: e.target.value })} />
            <input aria-label="Instruction end date" type="date" value={editingInstruction.end_date || ""} onChange={(e) => setEditingInstruction({ ...editingInstruction, end_date: e.target.value || null })} />
            <button type="button" onClick={async () => { const { id, ...payload } = editingInstruction; await api.patch(`/owner-profile/instructions/${item.id}`, payload); setEditingInstruction(null); await loadInstructions(); }}>Save</button>
          </div> : <><b>{item.action} · {item.activity} · {item.contact_name || "all contacts"}</b><div>{item.original_text || `${item.start_date} to ${item.end_date || "until revoked"}`}</div><small>{item.status} · {item.timezone} · {item.start_date} – {item.end_date || "no expiry"}</small></>}
          {editingInstruction?.id !== item.id && <button type="button" onClick={() => setEditingInstruction({ id: item.id, action: item.action, activity: item.activity, contact_name: item.contact_name, start_date: item.start_date, end_date: item.end_date, original_text: item.original_text, is_exception: item.is_exception, owner_confirmed: true })}>Edit</button>}
          {item.status === "ACTIVE" && <button type="button" onClick={async () => { await api.delete(`/owner-profile/instructions/${item.id}`); await loadInstructions(); }}>Revoke</button>}
        </article>)}
      </section>
      <section className="panel card">
        <h2>Contacts & memory</h2>
        <details>
          <summary>Choose conversation</summary>
          <Picker includeContacts onPick={(m) => change({ id: m._id })} />
        </details>
        {id && <Contact key={id} id={id} />}
      </section>
    </div>
  );
}
