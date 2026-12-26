import { useState } from "react";
import service from "./api/dispatches";
import { Paged, Sources } from "./shared";
import { stamp, useDesk } from "./deskState";
export default function Dispatches() {
  const { act } = useDesk(),
    [version, set] = useState(0);
  return (
    <section className="card panel">
      <h2>Dispatch history</h2>
      <p>ATTEMPTED does not confirm delivery. Unavailable or uncertain drafts remain here for manual sending.</p>
      <button onClick={() => set(version + 1)}>Refresh</button>
      <Paged service={service} version={version} poll={5000}>
        {(m) => (
          <>
            <b>
              {m.delivery_status} · v{m.approved_version}
            </b>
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
            {m.failure_reason}
            {["QUEUED", "CLAIMED"].includes(m.delivery_status) && (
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
