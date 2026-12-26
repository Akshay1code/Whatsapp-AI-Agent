import { useEffect, useState, createContext, useContext } from "react";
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
