import { useParams, Link } from "react-router-dom";
import { useLoad, Load, stamp, Sources } from "./shared";
import api from "./api/client";
export default function Source({ mid }) {
  const params = useParams(),
    id = mid || params.id;
  const state = useLoad(
    (signal) => api.get("messages/" + id, { signal }),
    [id],
  );
  return (
    <Load state={state}>
      {({ message: m, analysis: a }) => (
        <article className="inset">
          <Link to={"/conversations?id=" + m.conversation_id}>
            {m.sender_name} · {stamp(m.received_at)}
          </Link>
          <small>
            {m.source === "whatsapp_export" ? "Imported" : "Live"} ·{" "}
            {m.direction || "incoming"} · {m.message_type}
          </small>
          <p>{m.content}</p>
          {a && (
            <>
              <b>
                {a.analysis?.category} · {a.analysis?.priority} · {a.decision}
              </b>
              {a.decision_reason}
              <Sources ids={a.source_message_ids} />
            </>
          )}
        </article>
      )}
    </Load>
  );
}
