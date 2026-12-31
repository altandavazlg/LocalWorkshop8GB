import { useEffect, useRef, useState } from "react";
import { api, upload } from "./api.js";
import { MediaSettings, NO_CHOICE, WORD, chosenSettings } from "./Media.jsx";

const remember = (key, value) => localStorage.setItem(key, JSON.stringify(value));
const recall = (key, other) => {
  try { return JSON.parse(localStorage.getItem(key)) ?? other; } catch { return other; }
};
const DEFAULT_OPTS = { think: "auto", temperature: null, ctx: null };
const PDF_READERS = [
  ["auto", "Automatic (layout + scans)"],
  ["fast", "Fast plain text (pypdfium2)"],
  ["layout", "Layout & tables (Docling)"],
  ["ocr", "CPU OCR (Docling RapidOCR)"],
  ["vision", "Vision on every page"],
];

export default function Composer({ conversation, models, media, files, ensure, attempt, stop, settings, join }) {
  const [text, setText] = useState("");
  const [mode, setMode] = useState(() => recall("mode", "chat"));
  const [model, setModel] = useState(() => recall("model", null));
  const [people, setPeople] = useState(() => recall("people", null));
  const [rounds, setRounds] = useState(() => recall("rounds", 1));
  const [critic, setCritic] = useState(() => recall("critic", ""));
  const [closer, setCloser] = useState(() => recall("closer", ""));
  const [opts, setOpts] = useState(() => ({ ...DEFAULT_OPTS, ...recall("opts", DEFAULT_OPTS) }));
  const [pdfReader, setPdfReader] = useState(() => recall("pdfReader", "auto"));
  const [result, setResult] = useState("");  // what a discussion should lead to
  const [writer, setWriter] = useState(() => recall("writer", null)); // "" means the user's own words
  const [wishes, setWishes] = useState({ image: NO_CHOICE, video: NO_CHOICE });
  const [sending, setSending] = useState(false);
  const [improving, setImproving] = useState(false);
  const [before, setBefore] = useState(null);  // the user's words, while an improved version is shown
  const picker = useRef(null);
  const area = useRef(null);
  const usable = models.filter((m) => m.installed);
  const standard = usable.filter((m) => m.default_in_discussion ?? (m.label === "measured" && m.variant === "standard"));
  const chosen = (people ?? standard.map((m) => m.id)).filter((id) => usable.some((m) => m.id === id));
  const one = usable.find((m) => m.id === model) ?? usable.find((m) => m.main) ?? usable[0];
  const busy = conversation?.busy;
  const makers = media.filter((m) => m.installed && m.standard);
  const kinds = media.filter((m) => m.installed && m.kind === mode);  // the user may prefer another one
  const maker = kinds.find((m) => m.id === wishes[mode]?.model) ?? makers.find((m) => m.kind === mode);
  const activeMode = (mode === "image" || mode === "video") && !maker ? "chat" : mode;
  const making = activeMode === "image" || activeMode === "video";
  const author = writer === "" ? null : usable.find((m) => m.id === writer) ?? usable.find((m) => m.main) ?? usable[0];

  // A conversation continues with the model it was using.
  const used = conversation?.model;
  useEffect(() => { if (used) setModel(used); }, [used]);
  useEffect(() => {
    const a = area.current;
    a.style.height = "auto";
    a.style.height = Math.min(a.scrollHeight, 260) + "px";
  }, [text]);

  const active = files.filter((f) => f.approved && f.active);
  const documents = active.filter((f) => f.kind !== "image");
  const unread = files.filter((f) => f.kind === "pdf" && !f.approved);
  const pictures = active.some((f) => f.kind === "image");
  const blind = pictures ? (making ? [author] : activeMode === "chat" ? [one] : usable.filter((m) => chosen.includes(m.id)))
    .filter((m) => m && !m.images) : [];
  const enough = making ? maker : activeMode === "chat" ? one : chosen.length >= 2;
  const ready = text.trim() && enough && !busy && !sending && !improving && !blind.length;
  const customOpts = opts.think !== "auto" || opts.temperature !== null || opts.ctx !== null
    || pdfReader !== "auto";
  const modelOptsCustom = opts.think !== "auto" || opts.temperature !== null || opts.ctx !== null;

  const activeCritic = chosen.includes(critic) ? critic : "";
  const activeCloser = chosen.includes(closer) ? closer : "";

  const payloadOpts = () => modelOptsCustom ? opts : undefined;

  const send = () => ready && attempt(async () => {
    setSending(true);
    try {
      const id = await ensure();
      const options = payloadOpts();
      if (making) {
        const wish = chosenSettings(wishes[activeMode]);
        if (!files.some((f) => f.id === wish.source)) delete wish.source;
        await api("POST", `/conversations/${id}/media`, {
          kind: activeMode, text, ...wish, ...(author ? { writer: author.id } : {}),
          ...(options ? { options } : {}),
        });
      } else if (activeMode === "chat") {
        await api("POST", `/conversations/${id}/messages`,
          { text, model: one.id, ...(options ? { options } : {}) });
      } else {
        await api("POST", `/conversations/${id}/discussions`, {
          text, models: chosen, rounds,
          ...(activeCritic ? { critic: activeCritic } : {}),
          ...(activeCloser ? { closer: activeCloser } : {}),
          ...(result ? { make: result } : {}),
          ...(options ? { options } : {}),
        });
      }
      setText("");
      setBefore(null);
    } finally {
      setSending(false);
    }
  });
  const improve = () => attempt(async () => {
    setImproving(true);
    try {
      const { text: better } = await api("POST", "/improve", { text });
      setBefore({ text, better: better ?? null });
      if (better) setText(better);
    } finally {
      setImproving(false);
    }
  });
  const add = (list) => list.length && attempt(async () => {
    const id = await ensure();
    await upload(id, list, pdfReader);
  });
  const pick = (setter, key) => (value) => { setter(value); remember(key, value); };
  const toggle = (id) => pick(setPeople, "people")(
    chosen.includes(id) ? chosen.filter((x) => x !== id) : [...chosen, id]);
  const setOpt = (field, value) => {
    const next = { ...opts, [field]: value };
    setOpts(next);
    remember("opts", next);
  };
  const resetDiscussion = () => {
    pick(setPeople, "people")(null);
    pick(setRounds, "rounds")(1);
    pick(setCritic, "critic")("");
    pick(setCloser, "closer")("");
    setResult("");
  };

  const speaker = making ? author : activeMode === "chat" ? one : null;

  return (
    <form className="composer" onSubmit={(e) => { e.preventDefault(); send(); }}
      onDragOver={(e) => e.preventDefault()}
      onDrop={(e) => { e.preventDefault(); add([...e.dataTransfer.files]); }}>
      {documents.length > 0 && speaker && !speaker.reads_documents && (
        <p className="hint">{speaker.name} has not been tested against orders hidden in files. Be careful
          with files you do not trust.</p>
      )}
      {unread.length > 0 && (
        <p className="hint">{unread.map((f) => f.name).join(", ")} will not be used until you have
          checked the text and approved it.</p>
      )}
      {blind.length > 0 && (
        <p className="hint">{blind.map((m) => m.name).join(", ")} cannot see pictures. Choose another
          model or switch the picture off.</p>
      )}
      {before && (before.better ? (
        <p className="hint" role="status">This is the improved version. You can still change it.
          <button type="button" onClick={() => { setText(before.text); setBefore(null); }}>Back to my words</button></p>
      ) : <p className="hint" role="status">This prompt is already clear.</p>)}
      <textarea ref={area} rows={2} value={text} readOnly={improving}
        onChange={(e) => { setText(e.target.value); if (!before?.better || !e.target.value) setBefore(null); }}
        aria-label="Your message"
        placeholder={making ? `Describe the ${WORD[activeMode]}` : activeMode === "chat" ? "Ask something" : "What should they discuss?"}
        onPaste={(e) => {
          const pasted = [...e.clipboardData.files];
          if (pasted.length) { e.preventDefault(); add(pasted); }
        }}
        onKeyDown={(e) => {
          if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault();
            send();
          }
        }} />
      <div className="controls">
        <div className="switch" role="group" aria-label="Who answers">
          {[["chat", "One model"], ["discussion", "Discussion"],
            ...makers.map((m) => [m.kind, m.kind === "image" ? "Picture" : "Video"])].map(([key, label]) => (
            <button type="button" key={key} aria-pressed={activeMode === key}
              onClick={() => pick(setMode, "mode")(key)}>{label}</button>
          ))}
        </div>
        {making && maker && (
          <>
            <select aria-label="Who writes the description" value={author?.id ?? ""}
              onChange={(e) => pick(setWriter, "writer")(e.target.value)}
              title="A model can turn a short idea in any language into a detailed description. You check it before anything is made.">
              {usable.map((m) => <option key={m.id} value={m.id}>Described by {m.name}</option>)}
              <option value="">Use my words as they are</option>
            </select>
            <details className="people settings-menu">
              <summary>Settings</summary>
              <div>
                <MediaSettings model={maker} models={kinds} files={files} value={wishes[activeMode]}
                  change={(v) => setWishes({ ...wishes, [activeMode]: v })} />
              </div>
            </details>
          </>
        )}
        {making ? null : activeMode === "chat" ? (
          <select value={one?.id ?? ""} aria-label="Model" title={one?.good_for}
            onChange={(e) => pick(setModel, "model")(e.target.value)}>
            {!usable.length && <option value="">{models.length ? "No model installed" : "Loading models"}</option>}
            {usable.map((m) => (
              <option key={m.id} value={m.id}>
                {m.name}{m.label === "not measured" ? " (not measured)" : ""}</option>
            ))}
          </select>
        ) : (
          <details className="people">
            <summary>{chosen.length} models, {rounds} {rounds === 1 ? "round" : "rounds"} of replies</summary>
            <div>
              {usable.map((m) => (
                <label key={m.id}>
                  <input type="checkbox" checked={chosen.includes(m.id)} onChange={() => toggle(m.id)}
                    disabled={!chosen.includes(m.id) && chosen.length >= 8} />{m.name}
                </label>
              ))}
              <label className="rounds">Rounds of replies
                <select value={rounds} onChange={(e) => pick(setRounds, "rounds")(+e.target.value)}>
                  {[0, 1, 2, 3, 4, 5].map((n) => (
                    <option key={n} value={n}>{n === 0 ? "0 (no replies)" : n === 1 ? "1 (standard)" : n}</option>
                  ))}
                </select>
              </label>
              <label className="rounds">First critic
                <select value={activeCritic} onChange={(e) => pick(setCritic, "critic")(e.target.value)}>
                  <option value="">Automatic</option>
                  {usable.filter((m) => chosen.includes(m.id)).map((m) => (
                    <option key={m.id} value={m.id}>{m.name}</option>
                  ))}
                </select>
              </label>
              <label className="rounds">Conclusion by
                <select value={activeCloser} onChange={(e) => pick(setCloser, "closer")(e.target.value)}>
                  <option value="">Automatic</option>
                  {usable.filter((m) => chosen.includes(m.id)).map((m) => (
                    <option key={m.id} value={m.id}>{m.name}</option>
                  ))}
                </select>
              </label>
              {makers.length > 0 && (
                <label className="rounds">Result
                  <select value={result} onChange={(e) => setResult(e.target.value)}>
                    <option value="">Automatic</option>
                    {makers.map((m) => <option key={m.id} value={m.kind}>A {WORD[m.kind]} to make</option>)}
                  </select>
                </label>
              )}
              <button type="button" className="reset" onClick={resetDiscussion}>Back to standard</button>
            </div>
          </details>
        )}
        {!(making && !author) && <details className="people options">
          <summary>{customOpts ? "Options · custom" : "Options"}</summary>
          <div>
            <label className="rounds">Reasoning
              <select value={opts.think} onChange={(e) => setOpt("think", e.target.value)}>
                <option value="auto">Automatic (best in tests)</option>
                <option value="on">On</option>
                <option value="off">Off</option>
              </select>
            </label>
            <label className="rounds">Temperature
              <select value={opts.temperature ?? ""}
                onChange={(e) => setOpt("temperature", e.target.value === "" ? null : +e.target.value)}>
                <option value="">Standard (0.6)</option>
                {[0, 0.3, 0.9, 1.2].map((t) => <option key={t} value={t}>{t}</option>)}
              </select>
            </label>
            <label className="rounds">Context limit
              <select value={opts.ctx ?? ""}
                onChange={(e) => setOpt("ctx", e.target.value === "" ? null : +e.target.value)}>
                <option value="">Automatic (grows when needed)</option>
                {[8192, 16384, 32768, 65536].map((c) => <option key={c} value={c}>{c / 1024}K</option>)}
              </select>
            </label>
            <label className="rounds">PDF reader
              <select value={pdfReader} onChange={(e) => pick(setPdfReader, "pdfReader")(e.target.value)}>
                {PDF_READERS.map(([key, label]) => <option key={key} value={key}>{label}</option>)}
              </select>
            </label>
            {customOpts && (
              <button type="button" className="reset"
                onClick={() => {
                  setOpts(DEFAULT_OPTS); remember("opts", DEFAULT_OPTS);
                  pick(setPdfReader, "pdfReader")("auto");
                }}>
                Back to standard</button>
            )}
          </div>
        </details>}
        {activeMode === "video" && <button type="button" onClick={join}>Join videos</button>}
        <button type="button" onClick={() => picker.current.click()}>Add files</button>
        {settings?.helper_ready && !(making && author) && (
          <button type="button" onClick={improve} title={`${settings.helper} rewrites your prompt more clearly. You see it before it is sent.`}
            disabled={busy || improving || before?.better || text.trim().length < 8 || text.length > 6000}>
            {improving ? "Improving" : "Improve prompt"}</button>
        )}
        <input ref={picker} type="file" multiple hidden
          accept=".pdf,.png,.jpg,.jpeg,.webp,.txt,.md,.csv,.json"
          onChange={(e) => { add([...e.target.files]); e.target.value = ""; }} />
        {busy ? <button type="button" className="main" onClick={stop}>Stop</button>
          : <button className="main" disabled={!ready}>{making ? (author ? "Write description" : `Make ${WORD[activeMode]}`) : activeMode === "chat" ? "Send" : "Start discussion"}</button>}
      </div>
    </form>
  );
}
