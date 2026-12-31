import { useEffect, useRef, useState } from "react";
import { api } from "./api.js";

const FADES = [[0, "Cut"], [0.5, "Short cross-fade (0.5 s)"], [1, "Long cross-fade (1 s)"]];
const address = (id) => `/api/messages/${id}/file`;
let counter = 0;
const row = (clip) => ({ start: "", end: "", ...clip, key: ++counter }); // the same video can be used twice

export default function Join({ current, first, attempt, close }) {
  const box = useRef(null);
  const [videos, setVideos] = useState(null);
  const [everywhere, setEverywhere] = useState(false);
  const [clips, setClips] = useState(() => first.clips.map(row));
  const [fade, setFade] = useState(first.fade ?? 0);
  const [lengths, setLengths] = useState({});
  useEffect(() => {
    box.current.showModal();
    attempt(async () => {
      const all = await api("GET", "/videos");
      setVideos(all);
      setClips((now) => now.filter((c) => all.some((v) => v.id === c.id)));
      if (!all.some((v) => v.conversation_id === current)) setEverywhere(true);
    });
  }, []);
  const change = (key, values) => setClips(clips.map((c) => (c.key === key ? { ...c, ...values } : c)));
  const move = (i, by) => {
    const next = [...clips];
    [next[i], next[i + by]] = [next[i + by], next[i]];
    setClips(next);
  };
  const number = (text) => (text === "" || text == null ? null : +String(text).replace(",", "."));
  const part = (c) => {
    const end = Math.min(number(c.end) ?? Infinity, lengths[c.id] ?? Infinity);
    return end - (number(c.start) ?? 0);
  };
  const wrong = clips.some((c) => !(part(c) >= 0.2));
  const total = clips.reduce((sum, c) => sum + part(c), 0) - fade * Math.max(0, clips.length - 1);
  const known = Number.isFinite(total) && !wrong;
  const shown = (videos ?? []).filter((v) => everywhere || v.conversation_id === current);
  const join = () => attempt(async () => {
    await api("POST", `/conversations/${current}/join`, {
      fade, clips: clips.map((c) => ({ id: c.id, start: number(c.start) ?? 0, end: number(c.end) })),
    });
    box.current.close();
  });
  return (
    <dialog ref={box} className="models join" onClose={close} aria-label="Join videos">
      <header><h2>Join videos</h2>
        <button onClick={() => box.current.close()}>Close</button></header>
      <div className="desk">
        <section aria-label="Your videos">
          <div className="row"><h3>Your videos</h3>
            <label><input type="checkbox" checked={everywhere} onChange={(e) => setEverywhere(e.target.checked)} /> From all chats</label></div>
          {videos && !shown.length && <p>No finished videos yet.</p>}
          <ul className="clips">
            {shown.map((v) => (
              <li key={v.id}>
                <video src={address(v.id)} muted preload="metadata" aria-label={v.content}
                  onLoadedMetadata={(e) => { const d = e.target.duration; setLengths((all) => ({ ...all, [v.id]: d })); }}
                  onMouseEnter={(e) => e.target.play().catch(() => {})} onMouseLeave={(e) => e.target.pause()} />
                <small title={v.content}>{everywhere && v.conversation_id !== current ? `${v.title}: ` : ""}{v.content}</small>
                <button onClick={() => setClips([...clips, row({ id: v.id })])}>Add</button>
              </li>
            ))}
          </ul>
        </section>
        <section aria-label="Order">
          <h3>Order</h3>
          {!clips.length && <p>Add videos in the order in which they should play.</p>}
          <ol>
            {clips.map((c, i) => (
              <li key={c.key}>
                <video src={address(c.id)} muted preload="metadata"
                  onLoadedMetadata={(e) => { const d = e.target.duration; setLengths((all) => ({ ...all, [c.id]: d })); }} />
                <div>
                  <span>{i + 1}. {videos?.find((v) => v.id === c.id)?.content}</span>
                  <label>From <input inputMode="decimal" placeholder="0" aria-label={`Start of clip ${i + 1}`} value={c.start || ""}
                    onChange={(e) => /^\d*[.,]?\d*$/.test(e.target.value) && change(c.key, { start: e.target.value })} /></label>
                  <label>to <input inputMode="decimal" placeholder={lengths[c.id]?.toFixed(1) ?? "end"} aria-label={`End of clip ${i + 1}`} value={c.end ?? ""}
                    onChange={(e) => /^\d*[.,]?\d*$/.test(e.target.value) && change(c.key, { end: e.target.value })} /> s</label>
                </div>
                <button disabled={i === 0} onClick={() => move(i, -1)} aria-label={`Move clip ${i + 1} up`}>Up</button>
                <button disabled={i === clips.length - 1} onClick={() => move(i, 1)} aria-label={`Move clip ${i + 1} down`}>Down</button>
                <button onClick={() => setClips(clips.filter((x) => x.key !== c.key))} aria-label={`Remove clip ${i + 1}`}>Remove</button>
              </li>
            ))}
          </ol>
        </section>
      </div>
      <footer>
        <label>Between the clips <select value={fade} onChange={(e) => setFade(+e.target.value)}>
          {FADES.map(([n, label]) => <option key={n} value={n}>{label}</option>)}</select></label>
        <span>{wrong ? "Check the start and end of the clips." : clips.length > 1 && known ? `Together about ${total.toFixed(1)} s. The first clip decides the shape.` : ""}</span>
        <button className="main" disabled={clips.length < 1 || wrong} onClick={join}>Join</button>
      </footer>
    </dialog>
  );
}
