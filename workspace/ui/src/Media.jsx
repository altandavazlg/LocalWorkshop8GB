import { useState } from "react";
import { api } from "./api.js";

export const WORD = { image: "picture", video: "video" };
const SIZES = { landscape: "Landscape", portrait: "Portrait", square: "Square", wide: "Wide" };
export const NO_CHOICE = { size: "", seconds: "", steps: "", seed: "", source: "", model: "" };

// Only what was really chosen is sent. The program fills in the rest.
export function chosenSettings(s) {
  const out = {};
  for (const key of ["seconds", "steps", "seed"]) if (s[key] !== "" && s[key] != null) out[key] = +s[key];
  for (const key of ["size", "source", "model"]) if (s[key]) out[key] = s[key];
  return out;
}

function estimate(model, s) {
  if (!model.speed) return "";
  const [w, h] = model.sizes[s.size] ?? Object.values(model.sizes)[0];
  const frames = model.seconds ? (+s.seconds || model.seconds.standard) * (model.fps || 16) + 1 : 1;
  const t = model.speed.start + model.speed.rate * (w * h * frames / 1e6) ** model.speed.power
    * (+s.steps || model.steps.standard) * (s.source ? 2 : 1);
  return t >= 90 ? `about ${Math.round(t / 60)} min` : `about ${Math.ceil(t / 5) * 5} s`;
}

export function MediaSettings({ model, models = [], value, change, files }) {
  const set = (key) => (e) => change({ ...value, [key]: e.target.value });
  const pictures = files.filter((f) => f.kind === "image");
  const source = pictures.some((f) => f.id === value.source) ? value.source : "";
  return (
    <>
      {models.length > 1 && (
        <label className="rounds">Model
          <select value={model.id} title={model.good_for} onChange={(e) => change({ ...value, model: e.target.value, size: "", seconds: "", steps: "" })}>
            {models.map((m) => <option key={m.id} value={m.id}>{m.name}</option>)}
          </select>
        </label>
      )}
      <label className="rounds">Shape
        <select value={value.size} onChange={set("size")} disabled={!!source}>
          {!value.size && <option value="">Automatic</option>}
          {Object.entries(model.sizes).map(([key, [w, h]]) => (
            <option key={key} value={key}>{SIZES[key] ?? key} ({w} × {h})</option>
          ))}
        </select>
      </label>
      {model.seconds && (
        <label className="rounds">Length
          <select value={value.seconds} onChange={set("seconds")}>
            {!value.seconds && <option value="">Automatic</option>}
            {model.seconds.choices.map((n) => <option key={n} value={n}>{n} seconds</option>)}
          </select>
        </label>
      )}
      <label className="rounds">Steps (more takes longer)
        <select value={value.steps || model.steps.standard} onChange={set("steps")}>
          {model.steps.choices.map((n) => (
            <option key={n} value={n}>{n}{n === model.steps.standard ? " (standard)" : ""}</option>
          ))}
        </select>
      </label>
      <label className="rounds" title="The same number with the same settings gives the same result">
        Seed
        <input inputMode="numeric" placeholder="Random" value={value.seed ?? ""}
          onChange={(e) => {
            const v = e.target.value;
            if (/^\d{0,10}$/.test(v) && (v === "" || +v <= 4294967295)) change({ ...value, seed: v });
          }} />
      </label>
      {model.can_edit && pictures.length > 0 && (
        <label className="rounds">Change a picture
          <select value={source} onChange={set("source")}>
            <option value="">No, make a new one</option>
            {pictures.map((f) => <option key={f.id} value={f.id}>{f.name}</option>)}
          </select>
        </label>
      )}
      <small>{estimate(model, { ...value, source })}</small>
    </>
  );
}

function facts(m, model) {
  const x = m.meta;
  if (x.joined) return `${x.seconds} s, joined from ${x.joined.length} videos`;
  return [model?.name ?? x.model, x.seconds && `${x.seconds} s`, `${x.steps} steps`,
    x.used_seed != null && `seed ${x.used_seed}`, x.time_s && `made in ${Math.round(x.time_s)} s`]
    .filter(Boolean).join(" · ");
}

const ENDED = { stopped: "Stopped by you.", interrupted: "Cut off because the program closed." };

export default function MediaCard({ m, phase, media, files, busy, attempt, join }) {
  const [draft, setDraft] = useState(null);
  const [open, setOpen] = useState(false);
  const word = WORD[m.meta.kind];
  const text = draft?.text ?? m.content;
  const settings = draft?.settings ?? { ...NO_CHOICE, ...m.meta, seed: m.meta.seed ?? "", source: m.meta.source ?? "" };
  const joined = m.meta.joined;
  const kinds = media.filter((x) => x.kind === m.meta.kind && x.installed);
  const model = media.find((x) => x.id === (settings.model || m.meta.model)) ?? kinds[0];
  const change = (next) => setDraft({ text, settings, ...next });
  const file = `/api/messages/${m.id}/file`;
  const running = m.status === "running";
  const done = m.status === "complete";
  const editing = !running && !joined && (!done || open);
  const make = () => attempt(async () => {
    await api("POST", `/messages/${m.id}/make`, { ...chosenSettings(settings), prompt: text.trim() });
    setDraft(null);
    setOpen(false);
  });
  const post = (action) => () => attempt(() => api("POST", `/messages/${m.id}/${action}`));
  const remove = () => (!done || confirm(`Delete this ${word}? This cannot be undone.`))
    && attempt(() => api("DELETE", `/messages/${m.id}`));
  return (
    <article id={`m${m.id}`} className={`media ${m.status}`} aria-label={word}>
      {done && m.meta.kind === "image" && <a href={file} target="_blank" rel="noreferrer"><img src={file} alt={m.content} /></a>}
      {done && m.meta.kind === "video" && <video src={file} controls loop preload="metadata" aria-label={m.content} />}
      {m.status === "proposed" && <h3>Make this {word}?</h3>}
      {editing ? (
        <>
          <textarea aria-label={`Description of the ${word}`} rows={5} value={text}
            onChange={(e) => change({ text: e.target.value })} />
          {model && <div className="settings"><MediaSettings model={model} models={kinds} value={settings} files={files}
            change={(s) => change({ settings: s })} /></div>}
        </>
      ) : joined ? null : <details className="prompt"><summary>Description</summary><p>{m.content}</p></details>}
      {running && <p className="phase" role="status">{phase || (joined ? "Joining" : "Waiting for the GPU")}</p>}
      {m.note && <p className="note">{m.note}</p>}
      {ENDED[m.status] && <p className="note">{ENDED[m.status]}</p>}
      {!running && (
        <footer>
          {editing && <button className="main" onClick={make} disabled={busy || !text.trim()}>Make {word}</button>}
          {done && !open && !joined && <button onClick={() => setOpen(true)}>Make another</button>}
          {joined && <button disabled={busy} onClick={() => join({ clips: joined, fade: m.meta.fade })}>Change and join again</button>}
          {done && m.meta.kind === "video" && <button disabled={busy} onClick={() => join({ clips: [{ id: m.id }] })}>Join with others</button>}
          {done && open && <button onClick={() => { setOpen(false); setDraft(null); }}>Cancel</button>}
          {done && <a className="button" href={`${file}?download=1`}>Save</a>}
          {done && m.meta.kind === "image" && <button onClick={post("use")}
            title="Models can then see it, and it can be changed">Use in this chat</button>}
          <button onClick={remove}>{done ? "Delete" : "Discard"}</button>
          {done && <span>{facts(m, media.find((x) => x.id === m.meta.model))}</span>}
        </footer>
      )}
    </article>
  );
}
