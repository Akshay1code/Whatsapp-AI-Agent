import { useState } from "react";
import {
  ResponsiveContainer,
  BarChart,
  Bar,
  XAxis,
  YAxis,
  Tooltip,
} from "recharts";
import { Load, Picker } from "./shared";
import { useLoad } from "./deskState";
import api from "./api/analytics";
const date = (d) => d.toLocaleDateString("sv-SE", { timeZone: "Asia/Kolkata" });
function bounds(name) {
  const today = date(new Date());
  return {
    Today: today,
    "Last 7 days": date(new Date(Date.now() - 6 * 86400000)),
    "This month": today.slice(0, 8) + "01",
    "This year": today.slice(0, 5) + "01",
  }[name];
}
function Graph({ title, rows }) {
  return (
    <section className="card">
      <h3>{title}</h3>
      {!rows.length ? (
        <small>No observations</small>
      ) : (
        <ResponsiveContainer width="100%" height={210}>
          <BarChart
            data={rows.map((r) => ({
              ...r,
              label:
                r.label ||
                String(r._id ?? "Unclassified").replace(/^Y(?=\d{4})/, ""),
            }))}
          >
            <XAxis dataKey="label" fontSize={10} />
            <YAxis width={36} allowDecimals={false} />
            <Tooltip />
            <Bar dataKey="count" fill="#13815e" radius={[5, 5, 0, 0]} />
          </BarChart>
        </ResponsiveContainer>
      )}
    </section>
  );
}
export default function Analytics() {
  const [period, set] = useState("Last 7 days"),
    [unit, u] = useState("day"),
    [contact, pick] = useState(),
    [custom, change] = useState({}),
    [k, limit] = useState(10);
  const params = {
    unit,
    cid: contact?._id,
    ...(period === "Custom"
      ? custom
      : {
          start: bounds(period),
          end: period === "All time" ? undefined : date(new Date()),
        }),
  };
  const state = useLoad(
    (s) => api.get("", params, s),
    [JSON.stringify(params)],
  );
  return (
    <>
      <section className="card panel">
        <h2>Analytics · IST</h2>
        <div className="actions">
          <select value={period} onChange={(e) => set(e.target.value)}>
            {[
              "Today",
              "Last 7 days",
              "This month",
              "This year",
              "Custom",
              "All time",
            ].map((x) => (
              <option key={x}>{x}</option>
            ))}
          </select>
          {period === "Custom" &&
            ["start", "end"].map((key) => (
              <input
                key={key}
                type="date"
                aria-label={key}
                value={custom[key] || ""}
                onChange={(e) => change({ ...custom, [key]: e.target.value })}
              />
            ))}
          <select value={unit} onChange={(e) => u(e.target.value)}>
            {["day", "week", "month", "year"].map((x) => (
              <option key={x}>{x}</option>
            ))}
          </select>
          <label>
            Top
            <input
              type="number"
              min="1"
              max="30"
              value={k}
              onChange={(e) => limit(+e.target.value)}
            />
          </label>
        </div>
        <details>
          <summary>
            {contact?.display_name ||
              contact?.conversation_name ||
              "All conversations"}
          </summary>
          <button onClick={() => pick(null)}>All conversations</button>
          <Picker onPick={pick} />
        </details>
        <small>
          Outgoing coverage is incomplete. Manual replies may be missing.
          Response time measures adjacent incoming and outgoing records only.
          Topics reflect classified batches only.
        </small>
      </section>
      <Load state={state}>
        {(d) => {
          const count = (rows, key) =>
              rows.find((r) => r._id === key)?.count || 0,
            a = count(d.decisions, "APPROVED"),
            r = count(d.decisions, "REJECTED");
          return (
            <>
              <div className="metrics">
                {Object.entries({
                  Messages: d.direction.reduce((n, x) => n + x.count, 0),
                  Incoming: count(d.direction, "incoming"),
                  Outgoing: count(d.direction, "outgoing"),
                  "AI drafts": d.decisions.reduce((n, x) => n + x.count, 0),
                  Approved: a + r ? Math.round((100 * a) / (a + r)) + "%" : "—",
                  Rejected: a + r ? Math.round((100 * r) / (a + r)) + "%" : "—",
                }).map(([key, n]) => (
                  <div key={key}>
                    <small>{key}</small>
                    <h2>{n}</h2>
                  </div>
                ))}
              </div>
              <section className="card panel">
                <h3>Processing & response times</h3>Average recorded response ·{" "}
                {d.response.length
                  ? Math.round(d.response[0].seconds) +
                    "s across " +
                    d.response[0].count +
                    " pairs"
                  : "No pairs"}
                {d.performance.map((row) => (
                  <article className="inset" key={row._id}>
                    <b>
                      {row._id} · {row.count} batches
                    </b>
                    {["inference", "wait", "processing"].map((k) => (
                      <span key={k}>
                        Mean {k} ·{" "}
                        {row[k] == null
                          ? "Unavailable"
                          : row[k].toFixed(2) + "s"}
                      </span>
                    ))}
                  </article>
                ))}
              </section>
              <a
                className="page-link justify-self-start"
                download="message-volume.csv"
                href={
                  "data:text/csv;charset=utf-8," +
                  encodeURIComponent(
                    [
                      "Period,Messages",
                      ...d.trend.map((r) => r._id + "," + r.count),
                    ].join("\n"),
                  )
                }
              >
                Export CSV
              </a>
              <Graph title={"Messages by " + unit} rows={d.trend} />
              <section className="card">
                <h3>Activity by hour · midnight to 11 pm</h3>
                {["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"].map(
                  (name, i) => (
                    <div className="flex gap-1 items-center" key={name}>
                      <small className="w-10">{name}</small>
                      {Array.from({ length: 24 }, (_, h) => {
                        const n =
                          d.heat.find(
                            (x) => x._id.day === i + 1 && x._id.hour === h,
                          )?.count || 0;
                        return (
                          <span
                            key={h}
                            title={name + " " + h + ":00 · " + n}
                            className="flex-1 h-4 rounded-sm bg-emerald-700"
                            style={{
                              opacity:
                                0.07 +
                                (0.93 * n) /
                                  Math.max(1, ...d.heat.map((x) => x.count)),
                            }}
                          />
                        );
                      })}
                    </div>
                  ),
                )}
              </section>
              <div className="columns">
                {Object.entries({
                  contacts: "Top conversations",
                  topics: "Topics",
                  hour: "Hour",
                  weekday: "Weekday · 1 is Sunday",
                  kinds: "Conversation type",
                  types: "Message type",
                  formality: "Formality",
                  priority: "Priority",
                  decisions: "Draft decisions",
                  dispatch: "Dispatch outcomes",
                }).map(([key, title]) => (
                  <Graph
                    key={key}
                    title={title}
                    rows={key === "contacts" ? d.contacts.slice(0, k) : d[key]}
                  />
                ))}
              </div>
            </>
          );
        }}
      </Load>
    </>
  );
}
