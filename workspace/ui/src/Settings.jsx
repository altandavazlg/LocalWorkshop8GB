import { useEffect, useRef, useState } from "react";
import { api } from "./api.js";

// The desktop window (desktop/App.cs) listens for these. In a browser there is nobody to ask.
const desktop = window.chrome?.webview;
export const tellWindow = (what) => desktop?.postMessage(what);
export const inWindow = Boolean(desktop);

const SWITCHES = [
  ["name_chats", "Name new conversations", "A short title is written after the first answer.", true],
  ["keep_summary", "Keep a summary of discussions", "The parts of a finished discussion are deleted when you "
    + "write again. Its summary stays with the conclusion.", true],
  ["improve_prompts", "Improve every prompt before it is sent", "The models get your own words as well, and those count. "
    + "Works best in English. You can also improve a single prompt with the button in the text box.", true],
  ["notify", "Tell me when a video is ready", "Windows shows a message while you use another program."],
  ["look_for_updates", "Look for updates when the program starts", "Asks GitHub for the newest version. Nothing about "
    + "you is sent, and nothing is installed without your click.", false],
];

export function Update({ update, setUpdate, busy }) {
  const [step, setStep] = useState(null);
  const check = async () => {
    setStep("check");
    setUpdate(await api("POST", "/updates").catch((e) => ({ problem: e.message })));
    setStep(null);
  };
  const install = async () => {
    setStep("load");
    const r = await api("POST", "/updates/download").catch((e) => ({ problem: e.message }));
    setStep(null);
    setUpdate({ ...update, ...r });
    if (r.ready) tellWindow("update");
  };
  const lists = [["New models", update?.added], ["Changed models", update?.changed],
    ["No longer included", update?.removed]];
  return (
    <section>
      <h3>Updates</h3>
      <div role="status">
        {update?.problem && <p>{update.problem}</p>}
        {update && !update.problem && !update.newer && <p>You have the newest version ({update.version}).</p>}
        {update?.newer && (
          <>
            <p><b>Version {update.newest} is available.</b> You have {update.version}.
              {lists.map(([label, names]) => names?.length > 0 && ` ${label}: ${names.join(", ")}.`)}</p>
            {update.ready && !inWindow && <p>Downloaded. Close the program and open {update.file}.</p>}
          </>
        )}
      </div>
      <p className="row">
        {update?.newer && update.setup && (
          <button className="main" onClick={install} disabled={busy || step}>
            {step === "load" ? "Downloading" : "Update now"}</button>
        )}
        <button onClick={check} disabled={Boolean(step)}>{step === "check" ? "Asking GitHub" : "Check for updates"}</button>
        {update?.address && <a href={update.address} target="_blank" rel="noreferrer">Open on GitHub</a>}
      </p>
      {update?.newer && <small>The program closes, is replaced and starts again. Conversations and models stay.</small>}
    </section>
  );
}

function Report() {
  const [problem, setProblem] = useState(null);
  const save = async () => {
    setProblem(null);
    try {
      const { address } = await api("POST", "/report");
      const link = document.createElement("a");
      link.href = address;
      link.download = "";
      link.click();
    } catch (e) {
      setProblem(e.message);
    }
  };
  return (
    <section>
      <h3>Problem report</h3>
      <p className="row"><button onClick={save}>Save a problem report</button></p>
      {problem && <p role="alert">{problem}</p>}
      <small>One ZIP file in your downloads, for the developer: graphics card, speeds, error messages and logs. It contains no
        chats and no descriptions of pictures. Nothing is sent by itself.</small>
    </section>
  );
}

export default function Settings({ settings, change, update, setUpdate, busy, close }) {
  const box = useRef(null);
  useEffect(() => box.current.showModal(), []);
  return (
    <dialog ref={box} className="models preferences" onClose={close} aria-label="Settings">
      <header><h2>Settings</h2><button onClick={() => box.current.close()}>Close</button></header>
      {!settings.helper_ready && (
        <p className="hint">{settings.helper} is not installed. The first three settings need it.
          {inWindow && <button onClick={() => tellWindow("setup")}>Add models</button>}</p>
      )}
      <section>
        {SWITCHES.map(([key, label, text, small]) => (
          <label className="toggle" key={key}>
            <input type="checkbox" checked={settings[key]} disabled={small && !settings.helper_ready}
              onChange={(e) => change({ [key]: e.target.checked })} />
            <span>{label}<small>{text}</small></span>
          </label>
        ))}
        <small>The small jobs are done by {settings.helper}, on this computer.</small>
      </section>
      <Update update={update} setUpdate={setUpdate} busy={busy} />
      <Report />
    </dialog>
  );
}
