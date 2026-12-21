import { motion, useReducedMotion, animate } from "framer-motion";
import { useEffect, useRef } from "react";
export function Card({ children, i, className = "" }) {
  const reduce = useReducedMotion();
  return (
    <motion.section
      className={"card " + className}
      initial={{ opacity: 0, y: reduce ? 0 : 16, scale: reduce ? 1 : 0.98 }}
      animate={{
        opacity: 1,
        y: 0,
        scale: 1,
        transition: { delay: reduce ? 0 : i * 0.06 },
      }}
      whileHover={
        reduce
          ? {}
          : {
              y: -3,
              "--shine": ["-120%", "120%"],
              transition: { "--shine": { duration: 0.6, ease: "easeOut" } },
            }
      }
    >
      {children}
    </motion.section>
  );
}
export function Button({ magnet, children, ...props }) {
  const reduce = useReducedMotion();
  return (
    <motion.button
      type="button"
      {...props}
      whileTap={reduce ? {} : { scale: 0.97 }}
      whileHover={reduce ? {} : { y: magnet ? -3 : -1 }}
      onPointerMove={(e) => {
        if (!magnet || reduce) return;
        const el = e.currentTarget,
          r = el.getBoundingClientRect();
        el.style.translate =
          ((e.clientX - r.left) / r.width - 0.5) * 8 +
          "px " +
          ((e.clientY - r.top) / r.height - 0.5) * 8 +
          "px";
      }}
      onPointerLeave={(e) => (e.currentTarget.style.translate = "")}
    >
      {children}
    </motion.button>
  );
}
export function Count({ n }) {
  const ref = useRef(null),
    reduce = useReducedMotion();
  useEffect(() => {
    const el = ref.current;
    if (reduce) {
      el.textContent = String(n);
      return;
    }
    const c = animate(Number(el.textContent), n, {
      duration: 0.65,
      onUpdate: (v) => (el.textContent = String(Math.round(v))),
    });
    return () => c.stop();
  }, [n, reduce]);
  return <span ref={ref} />;
}
