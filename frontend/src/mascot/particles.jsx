import { motion } from "framer-motion";
import { Pencil, ShieldCheck, Sparkles, Star, Droplet } from "lucide-react";
export function Particles({ effect: e }) {
  const repeat = { repeat: Infinity, duration: 1.6 };
  if (!e) return null;
  if (e === "scan")
    return (
      <motion.rect
        x="110"
        width="120"
        height="2"
        fill="#86efac"
        animate={{ y: [70, 135, 70], opacity: [0, 1, 0] }}
        transition={repeat}
      />
    );
  if (e === "burst")
    return (
      <>
        {Array.from({ length: 22 }, (_, i) => (
          <motion.g
            key={i}
            initial={{ x: 170, y: 90 }}
            animate={{
              x: 170 + 150 * Math.cos(i * 2),
              y: 90 + 90 * Math.sin(i * 2),
              opacity: [1, 1, 0],
              rotate: 260,
            }}
            transition={{ duration: 1.35, delay: i * 0.015 }}
            fill={["#fbc55c", "#40cb9b", "#92abfa"][i % 3]}
          >
            {i % 4 ? (
              <rect width="4" height="8" />
            ) : (
              <Sparkles color="#e4b244" />
            )}
          </motion.g>
        ))}
      </>
    );
  if (e === "waves")
    return (
      <>
        {[0, 0.55].map((delay) => (
          <motion.circle
            key={delay}
            cx="207"
            cy="142"
            r="6"
            stroke="#50df98"
            fill="none"
            animate={{ scale: [1, 3], opacity: [1, 0] }}
            transition={{ ...repeat, delay }}
          />
        ))}
      </>
    );
  if (e === "sleep")
    return (
      <>
        {[0, 0.6, 1.2].map((delay) => (
          <motion.text
            key={delay}
            x="255"
            y="70"
            animate={{ y: [0, -45], x: [0, 24], opacity: [0, 1, 0] }}
            transition={{ ...repeat, delay }}
          >
            z
          </motion.text>
        ))}
      </>
    );
  if (e === "dots" || e === "stars")
    return (
      <>
        {[0, 1, 2].map((i) => (
          <motion.g
            key={i}
            animate={{ x: [100, 170, 260, 170, 100], y: [44, 14, 24, 50, 44] }}
            transition={{ ...repeat, delay: i * 0.26 }}
          >
            {e === "dots" ? <circle r="4" /> : <Star color="#e7ab22" />}
          </motion.g>
        ))}
      </>
    );
  return (
    <motion.g
      initial={{ x: 276, y: 46 }}
      animate={{ scale: [0.9, 1.25, 0.9] }}
      transition={repeat}
    >
      {e === "alert" ? (
        <text fill="#c62828" fontSize="32" fontWeight="600">
          !
        </text>
      ) : e === "pencil" ? (
        <Pencil />
      ) : e === "shield" ? (
        <ShieldCheck color="#12805c" />
      ) : (
        <Droplet color="#558be2" fill="#99caff" />
      )}
    </motion.g>
  );
}
