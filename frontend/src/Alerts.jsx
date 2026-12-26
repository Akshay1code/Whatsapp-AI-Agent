import { useState } from "react";
import alerts from "./api/alerts";
import attention from "./api/attention";
import { Paged, Sources } from "./shared";
import { stamp, useDesk } from "./deskState";
export default function Alerts() {
  const { act } = useDesk(),
    [v, set] = useState(0);
  return (
    <>
    <section className="card panel">
      <h2>Attention items</h2>
      <Paged service={attention} version={v}>
        {(m) => (
          <>
            <b>{m.severity} · {m.kind.replaceAll("_", " ")}</b>
            <small>{stamp(m.created_at)} · {m.status} · {m.context_completeness}</small>
            <p>{m.recommendation}</p>
            <small>{m.uncertainty}</small>
            <Sources ids={m.source_message_ids} />
            <details className="inset">
              <summary>Rationale and policy evidence</summary>
              <p>Policy validation: {m.policy_status || "Not recorded"}</p>
              <p>Signals: {(m.deterministic_signals || []).join(", ") || "None recorded"}</p>
              <p>Uncertainty: {(m.uncertainty_indicators || []).join(", ") || "None recorded"}</p>
              {m.semantic_interpretation && (
                <pre>{JSON.stringify({ interpretation: m.semantic_interpretation, validation: m.semantic_validation }, null, 2)}</pre>
              )}
            </details>
            <div className="actions">
              {["ACKNOWLEDGED", "DISMISSED", "RESOLVED"].map((status) => (
                <button key={status} onClick={async () => {
                  if (await act(() => attention.patch({ status }, "/" + m._id))) set(v + 1);
                }}>{status}</button>
              ))}
            </div>
          </>
        )}
      </Paged>
    </section>
    <section className="card panel">
      <h2>Alerts & reminders</h2>
      <button onClick={async () => { if (await act(() => alerts.post({}, "/acknowledge-all"), "Historical alerts acknowledged", "Acknowledge all open alerts?")) set(v + 1); }}>Acknowledge all historical alerts</button>
      <Paged service={alerts} version={v}>
        {(m) => (
          <>
            <b>{m.title}</b>
            <small>
              {stamp(m.created_at)} ·{" "}
              {m.status || (m.read ? "Reviewed" : "Open")} ·{" "}
              {m.category || "Uncategorized"} Â· {m.severity || "Severity unspecified"} Â· {m.occurrences || 1} occurrence(s)
            </small>
            <Sources ids={m.source_message_ids} />
            <div className="actions">
              {["ACKNOWLEDGED", "DISMISSED", "REVIEWED"].map((status) => (
                <button
                  key={status}
                  onClick={async () => {
                    if (
                      await act(() =>
                        alerts.patch({ status, read: true }, "/" + m._id),
                      )
                    )
                      set(v + 1);
                  }}
                >
                  {status}
                </button>
              ))}
            </div>
          </>
        )}
      </Paged>
    </section>
    </>
  );
}
