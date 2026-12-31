import { useEffect, useState } from "react";
import { api } from "./api.js";

function state(f) {
  if (f.status === "reading") return f.pages ? `Reading page ${Math.min(f.pages_done + 1, f.pages)} of ${f.pages}` : "Opening";
  if (f.status === "error") return f.note || "Could not be read";
  if (f.status !== "ready") return `Reading was cut off, ${f.pages_done} of ${f.pages} pages done`;
  if (!f.approved) return "Check the text, then approve it";
  const range = f.page_range ? ` (pages ${f.page_range})` : "";
  return (f.active ? "In use" : "Switched off") + range;
}

export default function Files({ files, review, attempt, place = "conversation" }) {
  if (!files.length) return null;
  const change = (f, body) => attempt(() => api("PATCH", `/files/${f.id}`, body));
  return (
    <ul className="files" aria-label="Files">
      {files.map((f) => (
        <li key={f.id} className={f.approved && f.active ? "on" : f.status === "ready" && !f.approved ? "ask" : ""}>
          {f.approved ? (
            <input type="checkbox" checked={!!f.active} aria-label={`Use ${f.name}`}
              onChange={(e) => change(f, { active: e.target.checked })} />
          ) : null}
          <span><b>{f.name}</b><small>{state(f)}</small></span>
          {f.pages_done > 0 || f.kind === "image" ? (
            <button className={f.status === "ready" && !f.approved ? "main" : ""}
              onClick={() => review(f.id)}>{f.approved ? "View" : "Check text"}</button>
          ) : null}
          {f.kind === "pdf" && f.status === "reading" && (
            <button onClick={() => attempt(() => api("POST", `/files/${f.id}/stop`))}>Stop</button>
          )}
          {f.kind === "pdf" && ["stopped", "interrupted", "error"].includes(f.status) && (
            <button onClick={() => attempt(() => api("POST", `/files/${f.id}/read`))}>Continue reading</button>
          )}
          <button onClick={() => confirm(`Remove ${f.name} from this ${place}?`)
            && attempt(() => api("DELETE", `/files/${f.id}`))}>Remove</button>
        </li>
      ))}
    </ul>
  );
}

const SOURCE = {
  text: "Layout & tables (Docling)",
  fast: "Plain text (pypdfium2)",
  ocr: "CPU OCR (Docling RapidOCR)",
  scan: "Read from the picture by a vision model",
};
const READERS = [
  ["auto", "Automatic (layout + scans)"],
  ["fast", "Fast plain text (pypdfium2)"],
  ["layout", "Layout & tables (Docling)"],
  ["ocr", "CPU OCR (Docling RapidOCR)"],
  ["vision", "Vision on every page"],
];

// Same rules as parse_page_range in prompts.py. Returns null if the text is not a valid choice.
export function choosePages(spec, total) {
  const wanted = new Set();
  for (const part of spec.split(",").map((s) => s.trim()).filter(Boolean)) {
    const [, from, to] = part.match(/^(\d+)(?:\s*-\s*(\d+))?$/) ?? [];
    const last = +(to ?? from);
    if (!from || +from < 1 || last < +from || +from > total) return null;
    for (let n = +from; n <= Math.min(last, total); n++) wanted.add(n);
  }
  return wanted;
}

export function Review({ file, attempt, close }) {
  const [pages, setPages] = useState([]);
  const [number, setNumber] = useState(1);
  const [drafts, setDrafts] = useState({});
  const [pageRange, setPageRange] = useState(file.page_range || "");
  const [reader, setReader] = useState(file.reader || "auto");
  const done = `${file.status}-${file.pages_done}-${file.reader}`;
  useEffect(() => {
    api("GET", `/files/${file.id}`).then((f) => setPages(f.pages)).catch(() => {});
  }, [file.id, done]);
  useEffect(() => { setPageRange(file.page_range || ""); }, [file.page_range]);
  useEffect(() => { setReader(file.reader || "auto"); }, [file.reader]);
  const page = pages.find((p) => p.number === number);
  const reading = file.status === "reading";
  const picture = file.kind !== "text";
  const wanted = choosePages(pageRange, pages.length);
  const used = pages.filter((p) => !wanted?.size || wanted.has(p.number));
  const approxTokens = Math.round(used.reduce((sum, p) => sum + (drafts[p.number] ?? p.text ?? "").length, 0) / 3);
  const rangeDirty = pageRange.trim() !== (file.page_range || "");
  const save = async () => {
    for (const [n, text] of Object.entries(drafts)) {
      await api("PUT", `/files/${file.id}/pages/${n}`, { text });
    }
    if (rangeDirty) {
      await api("PATCH", `/files/${file.id}`, { page_range: pageRange.trim() });
    }
    setDrafts({});
    setPages((await api("GET", `/files/${file.id}`)).pages);
  };
  const approve = () => attempt(async () => {
    await save();
    await api("PATCH", `/files/${file.id}`, { approved: true });
    close();
  });
  const again = () => {
    if (page.edited || number in drafts) {
      if (!confirm("Your changes to this page will be replaced. Read it again?")) return;
    }
    attempt(async () => {
      const { [number]: dropped, ...rest } = drafts;
      setDrafts(rest);
      await api("POST", `/files/${file.id}/read?page=${number}`);
    });
  };
  const reread = () => {
    if ((pages.some((p) => p.edited) || Object.keys(drafts).length)
      && !confirm("Your changes to this PDF will be replaced. Read it again with this reader?")) return;
    attempt(async () => {
      setDrafts({});
      setNumber(1);
      await api("POST", `/files/${file.id}/read?reader=${encodeURIComponent(reader)}`);
    });
  };
  const leave = () => {
    if (!(Object.keys(drafts).length || rangeDirty) || confirm("Close without saving your changes?")) close();
  };
  useEffect(() => {
    const key = (e) => e.key === "Escape" && leave();
    addEventListener("keydown", key);
    return () => removeEventListener("keydown", key);
  });
  return (
    <aside className="review" role="dialog" aria-modal="true" aria-label={file.name}>
      <header>
        <h2>{file.name}</h2>
        {pages.length > 1 && (
          <span className="pager">
            <button disabled={number <= 1} onClick={() => setNumber(number - 1)}>Previous</button>
            Page {number} of {pages.length}
            <button disabled={number >= pages.length} onClick={() => setNumber(number + 1)}>Next</button>
          </span>
        )}
        <button onClick={leave}>Close</button>
      </header>
      {file.kind === "image" ? (
        <div className="pair one"><div className="paper"><img src={`/api/files/${file.id}/pages/1/picture`} alt={file.name} /></div></div>
      ) : (
        <>
          <p>{picture ? "Compare the text with the page. The models only get the text, so correct what is wrong and delete anything that should not be there."
            : "The models get this text."}</p>
          <div className={picture ? "pair" : "pair one"}>
            {picture && <div className="paper"><img src={`/api/files/${file.id}/pages/${number}/picture`} alt={`Page ${number}`} /></div>}
            <div className="words">
              <textarea aria-label={`Text of page ${number}`} disabled={!page || reading} spellCheck={false}
                value={drafts[number] ?? page?.text ?? ""}
                onChange={(e) => setDrafts({ ...drafts, [number]: e.target.value })} />
              {page && file.kind === "pdf" && (
                <small>{page.status === "done" ? SOURCE[page.source]
                  : page.status === "error" ? "This page could not be read. You can type the text yourself."
                  : "Not read yet"}{page.edited ? ", changed by you" : ""}
                  {(drafts[number] ?? page.text ?? "").includes("[Picture, not included")
                    && ". The models do not see the pictures or charts on this page"}
                  <button onClick={again} disabled={reading}>Read again from the picture</button></small>
              )}
            </div>
          </div>
          <footer>
            {file.kind === "pdf" && (
              <span className="reader">
                <label>Reader
                  <select aria-label="PDF reader" value={reader} disabled={reading}
                    onChange={(e) => setReader(e.target.value)}>
                    {READERS.map(([key, label]) => <option key={key} value={key}>{label}</option>)}
                  </select>
                </label>
                <button type="button" disabled={reading} onClick={reread}>Re-read PDF</button>
              </span>
            )}
            {file.kind === "pdf" && pages.length > 1 && (
              <label className="range">Pages to use
                <small>{wanted ? `about ${approxTokens.toLocaleString("en")} tokens` : "not a valid choice"}</small>
                <input value={pageRange} placeholder="All pages (e.g. 1-20, 45-50)"
                  onChange={(e) => setPageRange(e.target.value)} />
              </label>
            )}
            {(Object.keys(drafts).length > 0 || rangeDirty) && (
              <button onClick={() => attempt(save)}>Save changes</button>
            )}
            {!file.approved && (
              <button className="main" disabled={file.status !== "ready"} onClick={approve}>
                Approve this text</button>
            )}
          </footer>
        </>
      )}
    </aside>
  );
}
