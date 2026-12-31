import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api.js";
import { useConversation } from "./useConversation.js";
import Sidebar from "./Sidebar.jsx";
import Thread from "./Thread.jsx";
import Composer from "./Composer.jsx";
import Files, { Review } from "./Files.jsx";
import Models from "./Models.jsx";
import Settings, { inWindow } from "./Settings.jsx";
import Join from "./Join.jsx";
import Project from "./Project.jsx";

export default function App() {
  const [list, setList] = useState([]);
  const [models, setModels] = useState([]);
  const [media, setMedia] = useState([]);
  const [status, setStatus] = useState(null);
  const [current, setCurrent] = useState(() => location.hash.slice(1) || null);
  const [problem, setProblem] = useState(null);
  const [review, setReview] = useState(null);
  const [showModels, setShowModels] = useState(false);
  const [showSettings, setShowSettings] = useState(false);
  const [settings, setSettings] = useState(null);
  const [update, setUpdate] = useState(null);
  const [startIn, setStartIn] = useState(null);  // the project a new chat will belong to
  const [jump, setJump] = useState(null);        // the message to show after a search
  const [joining, setJoining] = useState(null);
  const [exporting, setExporting] = useState(false);
  const [notice, setNotice] = useState(null);

  const attempt = useCallback(async (work) => {
    try {
      setProblem(null);
      return await work();
    } catch (e) {
      setProblem(e.message);
    }
  }, []);
  const refresh = useCallback(() => {
    api("GET", "/conversations").then(setList).catch(() => {});
  }, []);
  const { conversation, phases, connected } = useConversation(current, refresh);

  useEffect(refresh, [refresh, status?.renamed]);
  useEffect(() => {
    let stopped = false;
    let timer;
    const look = async () => {
      const s = await api("GET", "/status").catch((e) => ({ problem: e.message, loaded: [] }));
      if (stopped) return;
      setStatus(s);
      timer = setTimeout(look, document.hidden ? 15000 : 3000);
    };
    look();
    return () => { stopped = true; clearTimeout(timer); };
  }, []);
  useEffect(() => { api("GET", "/media").then(setMedia).catch(() => {}); }, []);
  const running = Boolean(status?.ollama);
  useEffect(() => {
    if (running) api("GET", "/models").then(setModels).catch((e) => setProblem(e.message));
    api("GET", "/settings").then(setSettings).catch(() => {});
  }, [running]);
  const asked = useRef(false);
  useEffect(() => {
    if (!settings?.look_for_updates || asked.current) return;
    asked.current = true;  // once per start; problems are only shown when the user asks
    api("POST", "/updates").then((u) => u.newer && setUpdate(u)).catch(() => {});
  }, [settings]);
  const changeSettings = (changes) => attempt(async () => {
    const before = settings;
    setSettings({ ...before, ...changes }); // at once, or the switch jumps back until the answer comes
    try {
      setSettings(await api("PATCH", "/settings", changes));
    } catch (e) {
      setSettings(before);
      throw e;
    }
  });

  const seen = useRef(null);
  useEffect(() => {
    if (!status?.finished) return;
    const newest = status.finished.at(-1);
    if (seen.current !== null && newest && newest.number > seen.current && newest.id !== current) setNotice(newest);
    seen.current = newest?.number ?? 0;
  }, [status]);

  const open = (id, message = null) => {
    setStartIn(null);
    setJump(message);
    setNotice((n) => (n?.id === id ? null : n));
    history.replaceState(null, "", id ? "#" + id : location.pathname);
    setReview(null);
    setProblem(null);
    setCurrent(id);
  };
  // A conversation is only created once there is something to put into it.
  const ensure = async () => {
    if (current) return current;
    const c = await api("POST", "/conversations", startIn ? { project_id: startIn } : undefined);
    open(c.id);
    return c.id;
  };
  useEffect(() => {  // a click on a message from Windows
    if (!inWindow) return;
    const listen = (e) => typeof e.data === "string" && e.data.startsWith("open:") && open(e.data.slice(5));
    window.chrome.webview.addEventListener("message", listen);
    return () => window.chrome.webview.removeEventListener("message", listen);
  }, []);
  const remove = (c) => {
    if (!confirm(c.kind === "project" ? `Delete the project "${c.title}" with its files? Its chats stay. This cannot be undone.`
      : `Delete "${c.title}" with its files? This cannot be undone.`)) return;
    attempt(async () => {
      await api("DELETE", `/conversations/${c.id}`);
      if (c.id === current) open(null);
      refresh();
    });
  };
  const rename = (c) => {
    const title = prompt("New name", c.title);
    if (title?.trim()) {
      attempt(async () => {
        await api("PATCH", `/conversations/${c.id}`, { title: title.trim().slice(0, 120) });
        refresh();
      });
    }
  };
  const alter = (c, body) => attempt(async () => {
    await api("PATCH", `/conversations/${c.id}`, body);
    refresh();
  });
  const newProject = async () => {
    const name = prompt("Name of the project")?.trim();
    if (!name) return null;
    const p = await attempt(() => api("POST", "/projects", { title: name.slice(0, 120) }));
    refresh();
    return p;
  };
  const place = async (value) => {
    const id = value === "new" ? (await newProject())?.id : value;
    if (id === undefined) return;
    if (current) alter({ id: current }, { project_id: id });
    else setStartIn(id || null);
  };
  const save = (format) => attempt(async () => {
    setExporting(true);
    try {
      const { address } = await api("POST", `/conversations/${current}/export`, { format });
      const link = document.createElement("a");
      link.href = address;
      link.download = "";
      link.click();
    } finally {
      setExporting(false);
    }
  });
  const act = (path, body) => attempt(() => api("POST", `/conversations/${current}${path}`, body));
  const title = list.find((c) => c.id === current)?.title ?? "New conversation";
  const own = conversation?.files ?? [];
  const shared = conversation?.project_files ?? [];
  const files = [...shared, ...own];
  const reviewed = files.find((f) => f.id === review);
  const projects = list.filter((c) => c.kind === "project");
  const inside = projects.find((p) => p.id === (current ? conversation?.project_id : startIn));
  const isProject = conversation?.kind === "project";

  return (
    <div className="app">
      <Sidebar list={list} current={current} status={status} open={open} remove={remove}
        rename={rename} pin={(c) => alter(c, { pinned: !c.pinned })}
        newProject={async () => { const p = await newProject(); if (p) open(p.id); }} showModels={() => setShowModels(true)} showSettings={() => setShowSettings(true)}
        newest={update?.newer && update.newest}
        unload={() => attempt(() => api("POST", "/unload"))} />
      <main>
        <header><h1>{title}</h1>
          {current && conversation && !connected && <span className="lost">Reconnecting</span>}
          {!isProject && (!current || conversation) && (
            <div className="tools">
              <select aria-label="Project" title="A project gives its files to all of its chats" value={inside?.id ?? ""} onChange={(e) => place(e.target.value)}>
                <option value="">No project</option>
                {projects.map((p) => <option key={p.id} value={p.id}>{p.title}</option>)}
                <option value="new">New project...</option>
              </select>
              {conversation?.messages.length > 0 && ["docx", "pdf"].map((f) => (
                <button key={f} disabled={exporting} onClick={() => save(f)}>{f === "pdf" ? "Save as PDF" : "Save as Word"}</button>
              ))}
            </div>
          )}
        </header>
        {isProject ? <Project project={conversation} chats={list.filter((c) => c.project_id === current)} review={setReview}
          attempt={attempt} open={open} start={() => { open(null); setStartIn(current); }} />
        : <Thread conversation={conversation} join={setJoining} jump={jump} jumped={() => setJump(null)} models={models} media={media} attempt={attempt} phases={phases} empty={!current}
          retry={(model) => act("/retry", { model })} resume={() => act("/resume")} />}
        {notice && (
          <p className="notice" role="status">{notice.text}: {notice.title}
            <span><button onClick={() => open(notice.id)}>Show</button><button onClick={() => setNotice(null)}>Dismiss</button></span></p>
        )}
        {(problem || status?.problem) && (
          <p className="problem" role="alert">{problem || status.problem}
            {problem && <button onClick={() => setProblem(null)}>Dismiss</button>}
          </p>
        )}
        {!isProject && shared.length > 0 && (
          <p className="shared"><button className="plain" onClick={() => open(conversation.project_id)}>Files of {inside?.title ?? "the project"}</button>
            <small>{shared.filter((f) => f.approved && f.active).map((f) => f.name).join(", ") || "none in use"}</small></p>
        )}
        {!isProject && <Files files={own} review={setReview} attempt={attempt} />}
        {!isProject && <Composer key={current ?? "new"} conversation={conversation} models={models} media={media}
          files={files} settings={settings} join={async () => { if (await attempt(ensure)) setJoining({ clips: [] }); }}
          ensure={ensure} attempt={attempt} stop={() => act("/stop")} />}
      </main>
      {reviewed && <Review key={reviewed.id} file={reviewed} attempt={attempt}
        close={() => setReview(null)} />}
      {joining && current && <Join current={current} first={joining} attempt={attempt} close={() => setJoining(null)} />}
      {showModels && <Models models={models} media={media} close={() => setShowModels(false)} />}
      {showSettings && settings && <Settings settings={settings} change={changeSettings} update={update}
        setUpdate={setUpdate} busy={Boolean(status?.working)} close={() => setShowSettings(false)} />}
    </div>
  );
}
