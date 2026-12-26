import { memo, useState, useEffect } from "react";
import { motion, useReducedMotion } from "framer-motion";
import { useLife } from "../hooks/useLife";
import { poses } from "./emotions";
import { Particles } from "./particles";
const spring = { type: "spring", stiffness: 250, damping: 18 };
const loop = (duration) => ({
  duration,
  repeat: Infinity,
  ease: "easeInOut",
});
const bean =
  "M75 106 C80 71 102 61 134 46 C166 31 193 7 227 26 C252 39 265 69 266 111 C269 155 235 179 173 178 C117 178 66 165 75 106Z";
export const Mascot = memo(function Mascot2({ emotion, typing }) {
  const reduced = !!useReducedMotion();
  const { x, y, turn, lag, blink, fidget } = useLife(reduced);
  const [eye, brow, mouth, angle, scale, lift, effect] = poses[emotion];
  const is = (...m) => m.includes(emotion);
  const asleep = is("paused", "sleepy", "offline"),
    joy = is("happy", "celebrate"),
    idle = is("idle"),
    alert = is("alert"),
    listen = is("listening");
  const animated = !reduced;
  const roam = animated && (is("focused", "sassy") || (idle && fidget === 4));
  const wide = idle && fidget === 2;
  const [landed, land] = useState(reduced);
  useEffect(() => {
    const t = setTimeout(() => land(true), 1150);
    return () => clearTimeout(t);
  }, []);
  return (
    <div className="stage" aria-hidden="true">
      <svg viewBox="0 0 340 222">
        <defs>
          <radialGradient id="skin" cx=".59" cy=".66" r=".69">
            <stop stopColor="#060607" />
            <stop offset=".53" stopColor="#0d0d0e" />
            <stop offset=".8" stopColor="#222223" />
            <stop offset="1" stopColor="#515153" />
          </radialGradient>
          <linearGradient id="sheen" x2=".55" y2="1">
            <stop stopColor="white" stopOpacity=".48" />
            <stop offset=".48" stopColor="white" stopOpacity="0" />
            <stop offset=".87" stopColor="#000" stopOpacity="0" />
            <stop offset="1" stopColor="#fff" stopOpacity=".09" />
          </linearGradient>
          <linearGradient id="cup" x2=".3" y2="1">
            <stop stopColor="#58585a" />
            <stop offset=".38" stopColor="#282829" />
            <stop offset=".84" stopColor="#101011" />
            <stop offset="1" stopColor="#070708" />
          </linearGradient>
          <radialGradient id="floor">
            <stop stopColor="#11131b" stopOpacity=".32" />
            <stop offset="1" stopColor="#22252c" stopOpacity="0" />
          </radialGradient>
          <linearGradient id="band" x2="0" y2="1">
            <stop stopColor="#484849" />
            <stop offset=".18" stopColor="#151516" />
            <stop offset="1" stopColor="#080809" />
          </linearGradient>
        </defs>
        <ellipse
          cx="170"
          cy="204"
          rx="150"
          ry="17"
          fill="white"
          opacity=".85"
        />
        <motion.ellipse
          cx="170"
          cy="204"
          rx="102"
          ry="13"
          fill="url(#floor)"
          animate={
            animated
              ? {
                  scale: [1, 0.78, 1],
                  opacity: [1, 0.6, 1],
                  filter: ["blur(2px)", "blur(4px)", "blur(2px)"],
                }
              : {}
          }
          transition={loop(4)}
        />
        <motion.g
          initial={reduced ? false : { y: -105, opacity: 0 }}
          animate={
            reduced
              ? {}
              : {
                  opacity: 1,
                  y: [-105, 10, -5, 0],
                  scaleY: [1.1, 0.86, 1.04, 1],
                  scaleX: [0.94, 1.09, 0.98, 1],
                }
          }
          transition={{ delay: 0.45, duration: 0.65 }}
        >
          <motion.g
            animate={animated ? { y: [8, -8, 8] } : {}}
            transition={loop(4)}
          >
            <motion.g style={animated && !asleep ? { rotate: turn, x, y } : {}}>
              <motion.g
                animate={{
                  scale,
                  opacity: is("paused") ? 0.68 : 1,
                  rotate: angle,
                  y: lift,
                }}
                transition={spring}
              >
                <motion.g
                  initial={false}
                  animate={
                    !animated || !landed
                      ? { rotate: 0, x: 0, y: 0, scale: 1, scaleY: 1 }
                      : is("celebrate")
                        ? { rotate: [0, -12, 360], y: [0, -12, 0] }
                        : joy || is("surprised", "wake")
                          ? {
                              rotate: 0,
                              y: [0, 5, -15, 0],
                              scaleY: [1, 0.93, 1.07, 1],
                            }
                          : alert
                            ? { rotate: 0, x: [0, -4, 4, -3, 3, 0] }
                            : is("thinking", "dizzy")
                              ? { rotate: [-4, 4, -4], y: 0 }
                              : is("cool")
                                ? { y: [0, 7, 0], rotate: 0 }
                                : { rotate: 0, y: 0, scale: [1, 0.98, 1] }
                  }
                  transition={
                    is("thinking", "dizzy")
                      ? loop(is("dizzy") ? 0.5 : 2)
                      : { duration: 0.58 }
                  }
                >
                  <motion.g
                    animate={animated ? { scale: [1, 1.015, 1] } : {}}
                    transition={{ ...loop(asleep ? 6 : 3.4), delay: 0.6 }}
                  >
                    <motion.g style={animated ? { x: lag } : {}}>
                      <path
                        d="M77 91 C106 -6 242 -18 263 86"
                        fill="none"
                        stroke="url(#band)"
                        strokeWidth="10"
                      />
                      <ellipse
                        cx="78"
                        cy="103"
                        rx="19"
                        ry="31"
                        transform="rotate(12 78 103)"
                        fill="url(#cup)"
                      />
                    </motion.g>
                    <path
                      d={bean}
                      fill="url(#skin)"
                      stroke={alert ? "#f45a5a" : "#171719"}
                      strokeWidth={alert ? 2 : 0.5}
                    />
                    <path d={bean} fill="url(#sheen)" />
                    <motion.g style={animated && !asleep ? { x, y } : {}}>
                      <motion.g
                        animate={{
                          x: roam
                            ? [-6, 7, -6]
                            : is("thinking")
                              ? 6
                              : listen
                                ? (typing % 12) - 5
                                : 0,
                          y: is("thinking", "sassy") ? -6 : 0,
                        }}
                        transition={roam ? loop(1.3) : spring}
                      >
                        {[141, 201].map((cx, i) => (
                          <motion.g
                            key={cx}
                            animate={{
                              scaleY: blink && !asleep ? 0.03 : 1,
                              scale: is("editing") && i ? 1.35 : 1,
                            }}
                            style={{ transformOrigin: "50% 0%" }}
                            transition={{ duration: 0.12 }}
                          >
                            {is("dizzy") ? (
                              <motion.path
                                d={`M${cx} 103 q6 -3 4 3 q-7 8 -11 -2 q-1 -11 14 -8`}
                                stroke="white"
                                fill="none"
                                strokeWidth="2"
                                animate={{ rotate: reduced ? 0 : 360 }}
                                transition={loop(0.8)}
                              />
                            ) : (
                              <>
                                <motion.path
                                  fill="white"
                                  stroke="white"
                                  strokeWidth={joy || asleep ? 3 : 1.6}
                                  strokeLinecap="round"
                                  initial={false}
                                  animate={{
                                    d: `M${cx - 7} 97 Q${cx} ${97 - Math.max(0, eye - 16)} ${cx + 7} 97 Q${cx + 6} ${97 + eye} ${cx} ${97 + eye} Q${cx - 6} ${97 + eye} ${cx - 7} 97Z`,
                                    opacity: joy || asleep ? 0 : 1,
                                  }}
                                  transition={spring}
                                />
                                <motion.path
                                  fill="none"
                                  stroke="white"
                                  strokeWidth="2.6"
                                  strokeLinecap="round"
                                  initial={false}
                                  animate={{
                                    d: `M${cx - 10} 97 Q${cx} ${joy ? 79 : asleep ? 105 : 97} ${cx + 10} 97`,
                                    opacity: eye > 16 ? 0 : 1,
                                  }}
                                  transition={spring}
                                />
                              </>
                            )}
                          </motion.g>
                        ))}
                        {[141, 201].map((cx, i) => (
                          <motion.path
                            key={cx}
                            d={`M${cx - 10} 83 Q${cx} 78 ${cx + 10} 83`}
                            stroke="white"
                            strokeWidth="3.2"
                            strokeLinecap="round"
                            fill="none"
                            animate={{
                              opacity: asleep ? 0 : i || !idle ? 1 : 0,
                              rotate: (i ? 1 : -1) * brow,
                              y:
                                animated &&
                                ((idle && fidget === 1) || is("editing"))
                                  ? [0, -5, 0]
                                  : alert
                                    ? 7
                                    : 0,
                            }}
                            transition={spring}
                          />
                        ))}
                      </motion.g>
                      <motion.path
                        fill="none"
                        stroke="white"
                        strokeLinecap="round"
                        strokeWidth="3.2"
                        initial={false}
                        animate={{
                          d: `M${wide ? 161 : 166} 122 Q178 ${122 + mouth} ${wide ? 194 : 188} ${idle || is("cool") ? 114 : 122}`,
                          opacity:
                            is("surprised") || (idle && fidget === 5) ? 0 : 1,
                        }}
                        transition={spring}
                      />
                      {(is("surprised") || (idle && fidget === 5)) && (
                        <ellipse cx="177" cy="122" rx="5" ry="7" fill="white" />
                      )}
                      {joy &&
                        [127, 216].map((cx) => (
                          <ellipse
                            key={cx}
                            cx={cx}
                            cy="110"
                            rx="8"
                            ry="4"
                            fill="#fc8c96"
                            opacity=".65"
                          />
                        ))}
                    </motion.g>
                    <motion.g
                      style={animated ? { x: lag } : {}}
                      animate={
                        animated && is("celebrate")
                          ? { y: [0, -8, 0] }
                          : { y: 0 }
                      }
                    >
                      <rect
                        x="253"
                        y="72"
                        width="29"
                        height="62"
                        rx="15"
                        fill="url(#cup)"
                      />
                      <motion.g
                        style={{ transformOrigin: "100% 0%" }}
                        animate={{
                          rotate: idle && fidget === 3 ? -12 : listen ? 6 : 0,
                        }}
                        transition={spring}
                      >
                        <path
                          d="M258 121 Q249 141 220 143"
                          stroke="url(#cup)"
                          fill="none"
                          strokeWidth="5"
                        />
                        <rect
                          x="201"
                          y="136"
                          width="26"
                          height="14"
                          rx="7"
                          fill="url(#cup)"
                        />
                        {(listen || is("paused")) && (
                          <circle
                            cx="207"
                            cy="143"
                            r="2.5"
                            fill={listen ? "#47eda1" : "#ff5353"}
                          />
                        )}
                      </motion.g>
                    </motion.g>
                  </motion.g>
                </motion.g>
              </motion.g>
            </motion.g>
          </motion.g>
        </motion.g>
        {animated && <Particles effect={effect} />}
      </svg>
      {is("paused") && (
        <span className="pill red absolute bottom-1 left-1/2 -translate-x-1/2">
          Paused
        </span>
      )}
    </div>
  );
});
