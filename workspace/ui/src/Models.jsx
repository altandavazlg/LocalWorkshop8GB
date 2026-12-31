import { useEffect, useRef } from "react";
import { inWindow, tellWindow } from "./Settings.jsx";

export default function Models({ models, media, close }) {
  const box = useRef(null);
  useEffect(() => box.current.showModal(), []);

  return (
    <dialog ref={box} className="models" onClose={close} aria-label="Models on this computer">
      <header>
        <h2>Models on this computer</h2>
        {inWindow && <button onClick={() => tellWindow("setup")}>Add or remove models</button>}
        <button onClick={() => box.current.close()}>Close</button>
      </header>
      <p>Speeds and scores were measured on this computer. Tasks are small project tasks, checked by
        code. The program always runs exactly the model you choose, loading the image part only when
        a picture is in context.</p>
      <div className="table"><table>
        <thead><tr><th>Model</th><th>Made by</th><th>License</th><th>Speed at 32K</th><th>Tasks</th>
          <th>Longest context</th><th>Pictures</th><th>Size</th></tr></thead>
        <tbody>
          {models.map((m) => (
            <tr key={m.id} className={m.installed ? "" : "missing"}>
              <td><b className={m.family}><i />{m.name}</b><small>{m.good_for}. {m.label[0].toUpperCase() + m.label.slice(1)}.</small>
                <code>{m.id}</code>
                {!m.installed && <small className="warn">Not installed</small>}
                {m.verified === false && <small className="warn">This file differs from the one that was tested</small>}
              </td>
              <td>{m.maker}<small>from {m.base}</small></td>
              <td>{m.license}</td>
              <td>{m.speed_32k ? `${Math.round(m.speed_32k)} tokens/s` : "–"}</td>
              <td>{m.tasks ?? "–"}</td>
              <td>{m.max_context / 1024}K</td>
              <td>{m.images ? "Yes" : "No"}</td>
              <td>{m.size_gb ? `${m.size_gb} GB` : "–"}</td>
            </tr>
          ))}
        </tbody>
      </table></div>
      <h3>Pictures and videos</h3>
      <ul className="makers">
        {media.map((m) => (
          <li key={m.id}><b>{m.name}</b> {m.good_for}. {m.license}.
            {!m.installed && <small className="warn"> Not installed</small>}</li>
        ))}
      </ul>
    </dialog>
  );
}
