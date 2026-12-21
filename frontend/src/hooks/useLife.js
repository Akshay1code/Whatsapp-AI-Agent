import { useEffect, useState } from "react";
import { useSpring, useTransform } from "framer-motion";
export function useLife(reduced) {
  const x = useSpring(0),
    y = useSpring(0),
    turn = useTransform(x, [-4, 4], [-3, 3]),
    lag = useSpring(
      useTransform(x, (v) => -v * 0.6),
      { stiffness: 70, damping: 14 },
    );
  const [blink, set] = useState(false),
    [fidget, move] = useState(0);
  useEffect(() => {
    if (reduced) return;
    let frame = 0;
    const timers = /* @__PURE__ */ new Set();
    function later(fn, t) {
      const id = window.setTimeout(() => {
        timers.delete(id);
        fn();
      }, t);
      timers.add(id);
    }
    function close() {
      set(true);
      later(() => set(false), 120);
    }
    function next() {
      later(
        () => {
          close();
          if (Math.random() < 0.23) later(close, 310);
          next();
        },
        2500 + 3500 * Math.random(),
      );
    }
    function play() {
      later(
        () => {
          move(1 + Math.floor(Math.random() * 5));
          later(() => move(0), 1300);
          play();
        },
        8e3 + Math.random() * 7e3,
      );
    }
    function track(e) {
      if (frame) return;
      frame = requestAnimationFrame(() => {
        frame = 0;
        x.set((8 * e.clientX) / innerWidth - 4);
        y.set((6 * e.clientY) / innerHeight - 3);
      });
    }
    next();
    play();
    window.addEventListener("pointermove", track);
    return () => {
      timers.forEach((id) => clearTimeout(id));
      cancelAnimationFrame(frame);
      window.removeEventListener("pointermove", track);
      set(false);
      move(0);
    };
  }, [reduced, x, y]);
  return { x, y, turn, lag, blink, fidget };
}
