import { useEffect, useState } from "react";
import { api } from "./api.js";

const gb = (mb) => (mb / 1024).toFixed(1);

function Computer({ status, unload }) {
  if (!status) return null;
  const { gpu, ram, loaded = [], working } = status;
  const Meter = ({ label, used, total }) => (
    <div className="meter">
      <span>{label}</span><span>{gb(used)} of {gb(total)} GB</span>
      <progress value={used} max={total} aria-label={label} />
    </div>
  );
  return (
    <section className="computer" aria-label="This computer">
      {gpu && <Meter label="Graphics memory" used={gpu.used_mb} total={gpu.total_mb} />}
      {ram && <Meter label="Memory" used={ram.total_mb - ram.free_mb} total={ram.total_mb} />}
      {loaded.map((m) => (
        <div className="loaded" key={m.tag}>
          <span title={m.tag}>{m.tag.split("/").pop()}</span>
          <small>
            {m.ctx ? `${Math.round(m.ctx / 1024)}K context` : "Loaded"}
            {m.ram_mb > 100 ? `, ${gb(m.ram_mb)} GB in slower memory` : ""}
          </small>
          <button onClick={unload} disabled={working}>Unload</button>
        </div>
      ))}
      {status.studio && (
        <div className="loaded">
          <span>Pictures and videos</span>
          <button onClick={unload} disabled={working}>Unload</button>
        </div>
      )}
      {!loaded.length && !status.studio && <small>{status.ollama ? "No model loaded" : "Ollama is not running"}</small>}
    </section>
  );
}

function Chat({ c, current, open, remove, rename, pin }) {
  return (
    <li className={c.id === current ? "current" : ""}>
      <button className="title" onClick={() => open(c.id)}
        aria-current={c.id === current ? "page" : undefined}>
        {c.busy && <i className="working" title="Working" />}{c.title}
      </button>
      <span className="actions">
        {c.kind === "chat" && <button onClick={() => pin(c)} aria-label={`${c.pinned ? "Unpin" : "Pin"} ${c.title}`}>{c.pinned ? "Unpin" : "Pin"}</button>}
        <button onClick={() => rename(c)} aria-label={`Rename ${c.title}`}>Rename</button>
        <button onClick={() => remove(c)} aria-label={`Delete ${c.title}`}>Delete</button>
      </span>
    </li>
  );
}

function Results({ query, open }) {
  const [found, setFound] = useState(null);
  useEffect(() => {
    let old = false;
    const timer = setTimeout(() => api("GET", `/search?q=${encodeURIComponent(query)}`)
      .then((r) => !old && setFound(r)).catch(() => {}), 200);
    return () => { old = true; clearTimeout(timer); };
  }, [query]);
  if (!found) return <div className="lists" />;
  return (
    <div className="lists" role="status">
      {!found.length && <p className="none">Nothing found.</p>}
      <ul className="results">
        {found.map((r) => (
          <li key={r.id}><button className="plain" onClick={() => open(r.id, r.message)}>
            <b>{r.title}</b>{r.text && <small>{r.text}</small>}
            {r.count > 1 && <small>{r.count} messages</small>}
          </button></li>
        ))}
      </ul>
    </div>
  );
}

export default function Sidebar({ list, current, status, open, newProject, showModels, showSettings, newest, unload, ...actions }) {
  const [query, setQuery] = useState("");
  const row = (c) => <Chat key={c.id} c={c} current={current} open={open} {...actions} />;
  const chats = list.filter((c) => c.kind === "chat");
  const pinned = chats.filter((c) => c.pinned);
  const projects = list.filter((c) => c.kind === "project").sort((a, b) => a.title.localeCompare(b.title));
  const here = list.find((c) => c.id === current);
  const rest = chats.filter((c) => !c.pinned && !c.project_id);
  return (
    <nav className="sidebar" aria-label="Conversations">
      <button className="new" onClick={() => open(null)}>New conversation</button>
      <input type="search" placeholder="Search all chats" aria-label="Search all chats" value={query}
        onChange={(e) => setQuery(e.target.value)} onKeyDown={(e) => e.key === "Escape" && setQuery("")} />
      {query.trim() ? <Results query={query.trim()} open={open} /> : (
        <div className="lists">
          {pinned.length > 0 && <><h2>Pinned</h2><ul>{pinned.map(row)}</ul></>}
          <h2>Projects <button onClick={newProject}>New</button></h2>
          <ul>
            {projects.map((p) => (
              <li key={p.id} className="group"><ul>{row(p)}</ul>
                {(p.id === current || p.id === here?.project_id) && (
                  <ul className="inside">{chats.filter((c) => c.project_id === p.id && !c.pinned).map(row)}</ul>
                )}
              </li>
            ))}
          </ul>
          <h2>Chats</h2>
          <ul>{rest.map(row)}</ul>
        </div>
      )}
      <div className="places">
        <button className="plain" onClick={showModels}>Models on this computer</button>
        <button className="plain" onClick={showSettings}>Settings</button>
        {newest && <button className="newest" onClick={showSettings}>Version {newest} is available</button>}
      </div>
      <Computer status={status} unload={unload} />
    </nav>
  );
}
