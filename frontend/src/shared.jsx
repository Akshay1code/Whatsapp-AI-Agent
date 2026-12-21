import { useEffect, useState, createContext, useContext } from "react";
import { Link } from "react-router-dom";
export const Desk = createContext(null);
export const useDesk = () => useContext(Desk);
export const stamp = (t) =>
  t
    ? new Date(t).toLocaleString("en-IN", {
        timeZone: "Asia/Kolkata",
        dateStyle: "medium",
        timeStyle: "short",
      })
    : "—";
export function useLoad(load, deps = [], poll = 0) {
  const [result, set] = useState({}),
    [key, reload] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    let timer,
      busy = false;
    async function run() {
      if (busy || controller.signal.aborted) return;
      clearTimeout(timer);
      busy = true;
      try {
        const data = await load(controller.signal);
        if (!controller.signal.aborted) set({ data });
      } catch (error) {
        if (!controller.signal.aborted) set({ error: error.message });
      } finally {
        busy = false;
        if (poll && !controller.signal.aborted)
          timer = setTimeout(() => {
            if (!document.hidden) run();
          }, poll);
      }
    }
    function resume() {
      if (!document.hidden) run();
    }
    set({});
    run();
    if (poll) document.addEventListener("visibilitychange", resume);
    return () => {
      controller.abort();
      clearTimeout(timer);
      document.removeEventListener("visibilitychange", resume);
    };
  }, [...deps, key]);
  return { ...result, refresh: () => reload((n) => n + 1) };
}
export function Load({ state, children }) {
  return state.error ? (
    <div className="inset" role="alert">
      {state.error}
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
export function Picker({ onPick }) {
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
      <Paged service={conversations} params={{ q: search }}>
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
}) {
  const [stack, page] = useState([]);
  const key = JSON.stringify([params, path]);
  useEffect(() => page([]), [key]);
  const state = useLoad(
    (s) => service.get(path, { ...params, before: stack.at(-1), limit: 15 }, s),
    [stack, key, version],
  );
  return (
    <Load state={state}>
      {(d) => (
        <>
          <Rows items={d.items}>{children}</Rows>
          <div className="actions">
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
