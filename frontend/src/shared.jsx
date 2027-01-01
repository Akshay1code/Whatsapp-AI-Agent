import { useEffect, useState } from "react";
import { useLoad } from "./deskState";
import { Link } from "react-router-dom";
const dispatchModes = {
  WHATSAPP: "Live WhatsApp dispatch",
  SIMULATION: "Simulation",
  PAUSED: "Dispatch paused",
  DISABLED: "Live dispatch disabled on backend",
};
const dispatchStatuses = {
  QUEUED: "Awaiting phone claim",
  CLAIMED: "Claimed by phone",
  SIMULATED: "Simulation completed",
  ATTEMPTED: "Phone attempted reply · delivery unconfirmed",
  NOTIFICATION_UNAVAILABLE: "Notification unavailable",
  UNKNOWN_DELIVERY: "Reply outcome unknown",
  FAILED: "Phone reported failure",
  CANCELLED: "Dispatch cancelled",
  EXPIRED: "Dispatch expired",
};
export const dispatchModeLabel = (mode) => dispatchModes[mode] || "Dispatch mode unavailable";
export const dispatchStatusLabel = (status) => dispatchStatuses[status] || "Dispatch status unavailable";

export function Load({ state, children }) {
  return state.error ? (
    <div className="load-error" role="alert">
      <span>{state.error}</span>
      <button onClick={state.refresh}>Retry</button>
    </div>
  ) : state.data ? (
    children(state.data)
  ) : (
    <div className="inset h-24 motion-safe:animate-pulse" role="status">
      Loading…
    </div>
  );
}
export function Rows({ items, children }) {
  return items?.length ? (
    items.map((m, i) => (
      <article className="inset" key={m._id || m.session_id || i}>
        {children(m)}
      </article>
    ))
  ) : (
    <p className="sub">Nothing here yet.</p>
  );
}
export function Sources({ ids }) {
  return ids?.map((id) => (
    <Link className="underline mr-3" key={id} to={"/messages/" + id}>
      Source · {id.slice(-6)}
    </Link>
  ));
}
export function Picker({ onPick, poll = 0, includeContacts = false, contactsOnly = false, personalOnly = false }) {
  const [q, set] = useState(""),
    [search, find] = useState("");
  useEffect(() => {
    const id = setTimeout(() => find(q), 300);
    return () => clearTimeout(id);
  }, [q]);
  return (
    <>
      <input
        placeholder="Search conversations"
        value={q}
        onChange={(e) => set(e.target.value)}
      />
      <Paged service={conversations} params={{
        q: search, ...(includeContacts && { include_contacts: 1 }),
        ...(contactsOnly && { contacts_only: 1 }),
          ...(personalOnly && { personal_only: 1 }),
      }} poll={poll}>
        {(m) => (
          <button onClick={() => onPick(m)}>
            {m.display_name || m.conversation_name} · {m.conversation_type} ·{" "}
            {m._id.slice(-5)}
          </button>
        )}
      </Paged>
    </>
  );
}
import conversations from "./api/conversations";
export function Paged({
  service,
  path = "",
  params = {},
  children,
  version = 0,
  poll = 0,
}) {
  const [stack, page] = useState([]);
  const key = JSON.stringify([params, path]);
  useEffect(() => page([]), [key]);
  const state = useLoad(
    (s) => service.get(path, { ...params, before: stack.at(-1), limit: 15 }, s),
    [stack, key, version, poll],
    stack.length ? 0 : poll,
  );
  return (
    <Load state={state}>
      {(d) => (
        <>
          <Rows items={d.items}>{children}</Rows>
          <div className="actions">
            {poll > 0 && stack.length > 1 && (
              <button onClick={() => page([])}>Latest</button>
            )}
            {!!stack.length && (
              <button onClick={() => page(stack.slice(0, -1))}>Previous</button>
            )}
            {d.next_cursor && (
              <button onClick={() => page([...stack, d.next_cursor])}>
                Next
              </button>
            )}
          </div>
        </>
      )}
    </Load>
  );
}
