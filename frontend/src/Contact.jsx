import { Fragment, useState } from "react";
import { Link } from "react-router-dom";
import { Load, Picker, Rows, Sources } from "./shared";
import { useLoad, useDesk } from "./deskState";
import profiles from "./api/profiles";
import memories from "./api/memories";

const statusLabel = {
  VERIFIED: "Verified",
  UNVERIFIED: "Unverified",
  NEEDS_RESOLUTION: "Needs identity resolution",
};
const replyModes = {
  DISABLED: "Disabled",
  HUMAN_APPROVAL: "Human Approval",
  AUTOMATIC_REPLY: "Automatic Reply",
};

function GroupParticipants({ groupId, participants, unresolved, refresh, before, nextCursor, setBefore }) {
  const { act } = useDesk();
  const base = "/" + groupId + "/participants/";
  async function resolve(messageId, identity) {
    if (await act(() => profiles.post({ message_id: messageId, ...identity }, base + "resolve"),
      "Participant linked", "Link this message to the contact you identified?")) refresh();
  }
  return (
    <section>
      <h3>Group participants</h3>
      {participants.length === 0 && <p>No participants with a confirmed identity link yet.</p>}
      <Rows items={participants}>
        {(member) => (
          <>
            <Link to={"/settings?id=" + member.contact_id}>{member.display_name}</Link>
            <span>{statusLabel[member.identity_status]}</span>
            <button onClick={async () => {
              const verify = member.identity_status !== "VERIFIED";
              if (await act(() => profiles.patch({ user_verified: verify }, base + member.contact_id),
                "Verification updated", verify ? "Verify this contact across conversations?" :
                  "Revoke this contact’s verification across conversations?")) refresh();
            }}>
              {member.identity_status === "VERIFIED" ? "Revoke verification" : "Verify contact"}
            </button>
          </>
        )}
      </Rows>
      {unresolved.length > 0 && (
        <>
          <h4>Recent messages needing identity resolution</h4>
          <p>Link each message using an independently confirmed identity. The displayed sender name is a clue.</p>
          <Rows items={unresolved}>
            {(message) => (
              <>
                <span>{message.sender_name || "Unknown sender"}</span>
                <Sources ids={[message._id]} />
                <details>
                  <summary>Resolve sender</summary>
                  <Picker contactsOnly onPick={(contact) => resolve(message._id, { contact_id: contact._id })} />
                  <form onSubmit={(event) => {
                    event.preventDefault();
                    const reference = new FormData(event.currentTarget).get("reference").trim();
                    if (reference) resolve(message._id, { sender_reference: reference });
                  }}>
                    <label>Confirmed device reference <input name="reference" required /></label>
                    <button>Link reference</button>
                  </form>
                </details>
              </>
            )}
          </Rows>
        </>
      )}
      {before && <button onClick={() => setBefore(null)}>Newest unresolved messages</button>}
      {nextCursor && <button onClick={() => setBefore(nextCursor)}>Older unresolved messages</button>}
    </section>
  );
}

export default function Contact({ id }) {
  const { act } = useDesk();
  const [before, setBefore] = useState(null);
  const state = useLoad(
    async (s) => {
      const base = "/" + id;
      const [summary, profile, list] = await Promise.all([
        profiles.get(base + "/summary", {}, s),
        profiles.get(base + "/profile", {}, s),
        profiles.get(base + "/memories", {}, s),
      ]);
      const group = profile.conversation_type === "GROUP";
      return { ...summary, ...profile, ...list, group,
        ...(group ? await profiles.get(base + "/participants", before ? { unresolved_before: before } : {}, s) : {}) };
    },
    [id, before],
  );
  return (
    <Load state={state}>
      {({ profile: p, memories: list, summary, group, identity_status, contact_name,
          associated_groups, participants, unresolved, next_unresolved_cursor, reply_mode, facts = [], feedback = [] }) => (
        <>
          <h3>Contact · {id}</h3>
          <p>{contact_name} · {statusLabel[identity_status]}</p>
          {associated_groups.length > 0 && (
            <p>Associated groups {associated_groups.map((item) => (
              <Fragment key={item._id}> · <Link to={"/settings?id=" + item._id}>
                {item.display_name || item.conversation_name}
              </Link></Fragment>
            ))}</p>
          )}
          {group && <GroupParticipants groupId={id} participants={participants}
            unresolved={unresolved} refresh={state.refresh}
            before={before} nextCursor={next_unresolved_cursor} setBefore={setBefore} />}
          <p>{!p.user_verified ? "Replies require verification" :
            group ? (p.group_allowed && p.reply_allowed ? "Group simulation permitted locally" : "Group replies disabled locally")
              : replyModes[reply_mode]}</p>
          <form
            className="panel !rounded-xl !p-4 !m-0"
            onSubmit={async (e) => {
              e.preventDefault();
              const form = new FormData(e.currentTarget);
              const values = Object.fromEntries(form);
              if (!group) values.shared_fact_ids = form.getAll("shared_fact_ids");
              (group ? ["user_verified", "reply_allowed", "group_allowed"] : ["user_verified"])
                .forEach((k) => (values[k] = !!values[k]));
              if (!values.commonly_discussed_topics) delete values.commonly_discussed_topics;
              for (const k of ["auto_reply_cooldown_seconds", "auto_reply_hourly_limit"])
                if (k in values) values[k] = Number(values[k]);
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
            {!group && <fieldset className="voice-fields">
              <legend>How I talk to this person</legend>
              <label>Contact tag
                <select name="contact_tag" defaultValue={p.contact_tag || "Other"}>
                  {["Close", "Family", "Official", "Other"].map(tag => <option key={tag}>{tag}</option>)}
                </select>
              </label>
              <label>What I call them<input name="address_as" maxLength={40} defaultValue={p.address_as} /></label>
              <small>Official replies always use a formal tone. Check only the facts this person may receive.</small>
              {facts.map(f => <label key={f.id}><input type="checkbox" name="shared_fact_ids" value={f.id}
                defaultChecked={p.shared_fact_ids?.includes(f.id)} />{f.value}</label>)}
              {!facts.length && <small>Add confirmed facts in About me.</small>}
            </fieldset>}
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
                aria-label={k.replaceAll("_", " ")}
                placeholder={k === "communication_style" ? "Tone (e.g. warm, concise)" : k.replaceAll("_", " ")}
                defaultValue={p[k]}
              />
            ))}
            {(group ? ["user_verified", "reply_allowed", "group_allowed"] : ["user_verified"]).map((k) => (
              <label key={k}>
                <input name={k} type="checkbox" defaultChecked={p[k]} />
                {k === "user_verified" ? (group ? "Verify group conversation" : "Verify contact") :
                  k === "group_allowed" ? "Allow group replies" : "Enable replies"}
              </label>
            ))}
            {group && <small>Group approval requires simulation and Allow permitted groups in Automation settings.</small>}
            {!group && <><label>
              Reply mode
              <select name="reply_mode" defaultValue={reply_mode}>
                {Object.entries(replyModes).map(([value, label]) =>
                  <option key={value} value={value}>{label}</option>)}
              </select>
            </label><label>
              Auto Reply cooldown (seconds)
              <input type="number" name="auto_reply_cooldown_seconds" min="1" max="3600"
                defaultValue={p.auto_reply_cooldown_seconds ?? 60} required />
            </label>
            <label>
              Auto Replies per hour
              <input type="number" name="auto_reply_hourly_limit" min="1" max="30"
                defaultValue={p.auto_reply_hourly_limit ?? 3} required />
            </label>
            <small>Auto Reply requires a verified personal contact and Selective Auto Reply in Automation settings.</small></>}
            <button>Save profile and permissions</button>
          </form>
          <details className="voice-fields">
            <summary>Learned from my edits ({feedback.length})</summary>
            <small>The latest three corrections guide wording only. Deleting removes the example from future suggestions.</small>
            {feedback.map(item => <article key={item.id}>
              <p>Avoid · {item.before}</p>
              <p>{item.after ? "Prefer · " + item.after : "Rejected without replacement"}</p>
              <button onClick={async () => {
                if (await act(() => profiles.remove("/" + id + "/feedback/" + item.id), "Example deleted")) state.refresh();
              }}>Forget example</button>
            </article>)}
          </details>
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
