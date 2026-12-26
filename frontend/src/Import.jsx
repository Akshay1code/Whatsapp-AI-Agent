import { useState } from "react";
import imports from "./api/imports";
import { Picker } from "./shared";
import { useDesk } from "./deskState";
function Upload({ file }) {
  const [data, set] = useState({
      name: file.name.replace(/^WhatsApp Chat with |\.txt$/gi, ""),
      owner: "",
      type: "PERSONAL",
      date_format: "day_first",
    }),
    [preview, show] = useState(),
    [progress, track] = useState(0);
  const { act, busy } = useDesk();
  function change(p) {
    set({ ...data, ...p });
    show(null);
    track(0);
  }
  async function send(confirmed) {
    const body = new FormData();
    body.append("file", file);
    Object.entries({ ...data, confirmed }).forEach(([k, v]) =>
      body.append(k, v),
    );
    const result = await act(
      () =>
        imports.post(body, "", {
          timeout: 240000,
          onUploadProgress: (e) => track(Math.round(e.progress * 100)),
        }),
      confirmed ? "Import complete" : "Preview ready",
      confirmed ? "Import this file into " + data.name + "?" : null,
    );
    if (result) show(result);
  }
  return (
    <article className="card panel">
      <h3>{file.name}</h3>
      <input
        placeholder="Your exported sender name"
        value={data.owner}
        onChange={(e) => change({ owner: e.target.value })}
      />
      <input
        aria-label="Contact name"
        value={data.name}
        onChange={(e) =>
          change({ name: e.target.value, cid: "", verified: false })
        }
      />
      <select
        value={data.type}
        onChange={(e) =>
          change({ type: e.target.value, cid: "", verified: false })
        }
      >
        <option>PERSONAL</option>
        <option>GROUP</option>
      </select>
      <select onChange={(e) => change({ date_format: e.target.value })}>
        <option value="day_first">Day first</option>
        <option value="month_first">Month first</option>
      </select>
      <details>
        <summary>Match existing conversation</summary>
        <Picker
          onPick={(m) =>
            change({
              cid: m._id,
              name: m.display_name || m.conversation_name,
              type: m.conversation_type,
              verified: false,
            })
          }
        />
      </details>
      {data.cid && (
        <label>
          <input
            type="checkbox"
            checked={data.verified}
            onChange={(e) => change({ verified: e.target.checked })}
          />
          I verified this alias · {data.cid}
        </label>
      )}
      <button
        disabled={
          busy || !data.owner || !data.name || (!!data.cid && !data.verified)
        }
        onClick={() => send(false)}
      >
        Preview
      </button>
      <progress max="100" value={progress} />
      {preview && (
        <>
          <p>Senders · {preview.senders.join(", ")}</p>
          {Object.entries({
            ...preview.cleaning_report,
            ...preview.cleaning_report.removed_by_category,
            valid: preview.total,
            incoming: preview.incoming,
            outgoing: preview.outgoing,
            inserted: preview.inserted,
          }).map(
            ([k, n]) =>
              typeof n === "number" && (
                <div className="row" key={k}>
                  {k.replaceAll("_", " ")}
                  <b>{n}</b>
                </div>
              ),
          )}
          {preview.inserted === undefined && (
            <button
              className="dark"
              disabled={busy || !preview.outgoing}
              onClick={() => send(true)}
            >
              Confirm import
            </button>
          )}
        </>
      )}
    </article>
  );
}
export default function Import() {
  const [files, set] = useState([]);
  return (
    <>
      <section
        className="card panel"
        onDragOver={(e) => e.preventDefault()}
        onDrop={(e) => {
          e.preventDefault();
          set([...e.dataTransfer.files]);
        }}
      >
        <h2>Import chat history</h2>Drop WhatsApp text exports here · IST · 4
        MiB request limit
        <input
          type="file"
          multiple
          accept=".txt"
          onChange={(e) => set([...e.target.files])}
        />
      </section>
      {files.map((file, i) => (
        <Upload key={file.name + file.lastModified + i} file={file} />
      ))}
    </>
  );
}
