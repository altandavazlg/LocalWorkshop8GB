import { useRef } from "react";
import { upload } from "./api.js";
import Files from "./Files.jsx";

export default function Project({ project, chats, review, attempt, open, start }) {
  const picker = useRef(null);
  const add = (list) => list.length && attempt(() => upload(project.id, list));
  return (
    <div className="thread project" onDragOver={(e) => e.preventDefault()}
      onDrop={(e) => { e.preventDefault(); add([...e.dataTransfer.files]); }}>
      <p>Every chat in this project can use these files. A file that is switched off here is not used by any of them.</p>
      <section>
        <div className="row"><h2>Files</h2><button onClick={() => picker.current.click()}>Add files</button></div>
        {project.files.length ? <Files files={project.files} review={review} attempt={attempt} place="project" />
          : <p className="phase">No files yet. PDFs, pictures and text files are possible.</p>}
      </section>
      <section>
        <div className="row"><h2>Chats</h2><button className="main" onClick={start}>New chat in this project</button></div>
        <ul className="chats">{chats.map((c) => <li key={c.id}><button className="plain" onClick={() => open(c.id)}>{c.title}</button></li>)}</ul>
        {!chats.length && <p className="phase">No chats yet. Existing ones can be moved here with the list at the top of a chat.</p>}
      </section>
      <input ref={picker} type="file" multiple hidden accept=".pdf,.png,.jpg,.jpeg,.webp,.txt,.md,.csv,.json"
        onChange={(e) => { add([...e.target.files]); e.target.value = ""; }} />
    </div>
  );
}
