import { useState } from "react";
import tasks from "./api/tasks";
import { Paged, Sources } from "./shared";
import { useDesk, stamp } from "./deskState";
function Editor({ item = {}, done }) {
  const { act, busy } = useDesk();
  return (
    <form
      className="panel !rounded-xl !p-4 !m-0 w-full"
      onSubmit={async (e) => {
        e.preventDefault();
        const data = Object.fromEntries(new FormData(e.currentTarget));
        for (const k of ["due_date", "remind_at"])
          if (data[k]) data[k] += ":00+05:30";
          else delete data[k];
        data.confirmed = true;
        if (
          await act(
            () =>
              item._id ? tasks.patch(data, "/" + item._id) : tasks.post(data),
            "Task saved",
          )
        )
          done();
      }}
    >
      <input
        name="title"
        required
        placeholder="Task title"
        defaultValue={item.title}
      />
      {["due_date", "remind_at"].map((k) => (
        <label key={k}>
          {k === "due_date" ? "Due" : "Remind"} · IST
          <input
            type="datetime-local"
            name={k}
            defaultValue={item[k]?.slice(0, 16)}
          />
        </label>
      ))}
      <select name="status" defaultValue={item.status}>
        {["PENDING", "COMPLETED", "CANCELLED"].map((s) => (
          <option key={s}>{s}</option>
        ))}
      </select>
      <button disabled={busy} className="dark">
        Confirm task
      </button>
    </form>
  );
}
export default function Tasks() {
  const [version, v] = useState(0),
    [id, set] = useState("");
  const done = () => {
    set("");
    v(version + 1);
  };
  return (
    <section className="card panel">
      <h2>Tasks & reminders</h2>
      <Editor key={version} done={done} />
      <Paged service={tasks} version={version}>
        {(m) => (
          <>
            <b>{m.title}</b>
            {m.status} · {m.confirmed ? "Confirmed" : "Inferred"} · {m.kind}
            <small>
              Due {stamp(m.due_date)} · Reminder {stamp(m.remind_at)}
            </small>
            <Sources ids={m.source_message_ids} />
            <button onClick={() => set(id === m._id ? "" : m._id)}>Edit</button>
            {id === m._id && <Editor item={m} done={done} />}
          </>
        )}
      </Paged>
    </section>
  );
}
