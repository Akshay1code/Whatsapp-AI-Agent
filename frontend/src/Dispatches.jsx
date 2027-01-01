import { useState } from "react";
import service from "./api/dispatches";
import { dispatchStatusLabel, Paged, Sources } from "./shared";
import { stamp, useDesk } from "./deskState";
export default function Dispatches() {
  const { act } = useDesk(),
    [version, set] = useState(0);
  return (
    <section className="card panel">
      <h2>Dispatch history</h2>
      <button onClick={() => set(version + 1)}>Refresh</button>
      <Paged service={service} version={version} poll={5000}>
        {(m) => (
          <>
            <b>
              {dispatchStatusLabel(m.delivery_status)} · v{m.approved_version}
            </b>
            <small>{m.simulation === false ? "Live WhatsApp" : "Simulation"}</small>
            <small>{m.approval_source === "AUTOMATIC" ? "Automatically queued" : "Manually approved"}</small>
            {m.approved_reply}
            <Sources ids={[m.message_id]} />
            {["queued_at", "claimed_at", "updated_at", "expires_at"].map(
              (k) =>
                m[k] && (
                  <small key={k}>
                    {k} · {stamp(m[k])}
                  </small>
                ),
            )}
            {m.failure_reason === "NOTIFICATION_NOT_EXACT"
              ? "The phone could not verify one exact current notification for this recipient."
              : m.failure_reason}
            {["ATTEMPTED", "UNKNOWN_DELIVERY"].includes(m.delivery_status) &&
              <small>Check the conversation in WhatsApp before taking any further action.</small>}
            {m.delivery_status === "CLAIMED" && m.simulation === false &&
              <small>The phone has the approved reply and may already have acted.</small>}
            {(m.delivery_status === "QUEUED" || (m.delivery_status === "CLAIMED" && m.simulation !== false)) && (
              <button
                onClick={async () => {
                  if (
                    await act(
                      () => service.post({}, "/" + m.dispatch_id + "/cancel"),
                      "Cancelled",
                      "Cancel dispatch?",
                    )
                  )
                    set(version + 1);
                }}
              >
                Cancel
              </button>
            )}
          </>
        )}
      </Paged>
    </section>
  );
}
