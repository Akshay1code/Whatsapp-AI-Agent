import { useSearchParams, Link } from "react-router-dom";
import { Picker, Paged, stamp } from "./shared";
import conversations from "./api/conversations";
export default function Conversations() {
  const [params, change] = useSearchParams(),
    id = params.get("id");
  return (
    <>
      <h2>Conversations</h2>
      <div className="columns">
        <section className="card panel">
          <Picker onPick={(m) => change({ id: m._id })} />
        </section>
        <section className="card panel">
          {id ? (
            <>
              <Link className="underline" to={"/settings?id=" + id}>
                Contact profile and memories
              </Link>
              <Paged
                key={id}
                params={{ order: "timeline" }}
                service={conversations}
                path={"/" + id + "/messages"}
              >
                {(m) => (
                  <>
                    <small>
                      {m.sender_name} · {stamp(m.received_at)} ·{" "}
                      {m.source === "whatsapp_export" ? "Imported" : "Live"} ·{" "}
                      {m.direction || "incoming"} · {m.message_type}
                    </small>
                    <p>{m.content}</p>
                    <Link to={"/messages/" + m._id}>Analysis and sources</Link>
                  </>
                )}
              </Paged>
            </>
          ) : (
            "Select a conversation"
          )}
        </section>
      </div>
    </>
  );
}
