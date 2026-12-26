import { Load, Rows, Sources } from "./shared";
import { useLoad, useDesk } from "./deskState";
import profiles from "./api/profiles";
import memories from "./api/memories";
export default function Contact({ id }) {
  const { act } = useDesk();
  const state = useLoad(
    async (s) => ({
      ...(await profiles.get("/" + id + "/summary", {}, s)),
      ...(await profiles.get("/" + id + "/profile", {}, s)),
      ...(await profiles.get("/" + id + "/memories", {}, s)),
    }),
    [id],
  );
  const flags = [
    "user_verified",
    "reply_allowed",
    "auto_reply_allowed",
    "group_allowed",
  ];
  return (
    <Load state={state}>
      {({ profile: p, memories: list, summary }) => (
        <>
          <h3>Contact · {id}</h3>
          <form
            className="panel !rounded-xl !p-4 !m-0"
            onSubmit={async (e) => {
              e.preventDefault();
              const values = Object.fromEntries(new FormData(e.currentTarget));
              flags.forEach((k) => (values[k] = !!values[k]));
              for (const k in values) if (values[k] === "") delete values[k];
              if (
                await act(
                  () => profiles.patch(values, "/" + id + "/profile"),
                  "Profile updated",
                  "Apply these permissions to this contact?",
                )
              )
                state.refresh();
            }}
          >
            <select
              name="relationship_type"
              defaultValue={p.relationship_type || "UNKNOWN"}
            >
              {["UNKNOWN", "FRIEND", "FAMILY", "PROFESSIONAL", "ACADEMIC"].map(
                (x) => (
                  <option key={x}>{x}</option>
                ),
              )}
            </select>
            {[
              "preferred_language",
              "communication_style",
              "commonly_discussed_topics",
            ].map((k) => (
              <input
                key={k}
                name={k}
                placeholder={k.replaceAll("_", " ")}
                defaultValue={p[k]}
              />
            ))}
            {flags.map((k) => (
              <label key={k}>
                <input name={k} type="checkbox" defaultChecked={p[k]} />
                {k.replaceAll("_", " ")}
              </label>
            ))}
            <button>Save permissions</button>
          </form>
          <p>{summary}</p>
          <h3>Memories</h3>
          <Rows items={list}>
            {(m) => (
              <>
                <b>
                  {m.memory_type} · {m.verification_status}
                </b>
                {m.content}
                <small>Confidence {m.confidence ?? "unavailable"}</small>
                <Sources ids={m.source_message_ids} />
                <button
                  onClick={async () => {
                    const content = prompt(
                      "Verify corrected memory",
                      m.content,
                    );
                    if (
                      content &&
                      (await act(() =>
                        memories.patch(
                          { content, verification_status: "VERIFIED" },
                          "/" + m._id,
                        ),
                      ))
                    )
                      state.refresh();
                  }}
                >
                  Correct and verify
                </button>
                <button
                  onClick={async () => {
                    if (
                      await act(
                        () => memories.remove("/" + m._id),
                        "Deleted",
                        "Delete this memory?",
                      )
                    )
                      state.refresh();
                  }}
                >
                  Delete
                </button>
              </>
            )}
          </Rows>
        </>
      )}
    </Load>
  );
}
