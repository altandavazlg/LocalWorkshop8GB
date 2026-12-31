import { memo, useEffect, useRef, useState } from "react";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import MediaCard from "./Media.jsx";

// While a model writes such a block, it is not shown as code. It becomes a card at the end.
const BLOCK = /```[ \t]*(image|picture|video)[ \t]*\n[\s\S]*?(```|$)/gi;

const PARTS = {
  // Pictures in answers are not loaded: their address could carry text out to a website.
  img: ({ alt }) => <em>[picture: {alt || "no description"}]</em>,
  a: ({ href, children }) => (
    <a href={href} title={href} target="_blank" rel="noopener noreferrer">{children}</a>
  ),
  table: ({ children }) => <div className="table"><table>{children}</table></div>,
};
const KINDS = { describe: "Description from the conclusion", opening: "First position", reply: "Reply", conclusion: "Conclusion",
  brief: "Brief of your files, for models that should not read them directly" };
const ENDED = { stopped: "Stopped by you.", interrupted: "Cut off because the program closed." };

function details(m) {
  const x = m.meta;
  return [
    m.tag,
    x.tokens_per_s && `${x.tokens_per_s} tokens/s`,
    x.seconds && `${x.seconds} s`,
    x.prompt_tokens && `${x.prompt_tokens.toLocaleString("en")} tokens read`,
    x.ctx && `${x.ctx / 1024}K context`,
    x.reasoning_cut && "reasoning was cut short",
  ].filter(Boolean).join(" · ");
}

const Message = memo(function Message({ m, model, phase }) {
  const [copied, setCopied] = useState(false);
  if (m.role === "user") {
    return (
      <article id={`m${m.id}`} className="user"><div>{m.content}</div>
        {phase && <p className="phase">{phase}</p>}
        {m.meta.improved && (
          <details className="improved"><summary>Improved for the models</summary><p>{m.meta.improved}</p></details>
        )}
      </article>
    );
  }
  const copy = async () => {
    await navigator.clipboard.writeText(m.content);
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  };
  const shown = m.content.replace(BLOCK, "");
  const describing = m.status === "running" && shown !== m.content;
  const waiting = m.status === "running" && !m.content;
  return (
    <article id={`m${m.id}`} className={`answer ${model?.family ?? "other"} ${m.kind}`}>
      <h2><i />{model?.name ?? m.model}{KINDS[m.kind] && <small>{KINDS[m.kind]}</small>}</h2>
      {m.thinking && (
        <details className="thinking">
          <summary>{waiting ? "Thinking" : "Reasoning"}</summary>
          <div>{m.thinking}</div>
        </details>
      )}
      {m.meta.summary && (
        <details className="summary"><summary>How they got there</summary>
          <div className="text"><Markdown remarkPlugins={[remarkGfm]} components={PARTS}>{m.meta.summary}</Markdown></div>
        </details>
      )}
      {m.status === "complete" && phase && <p className="phase">{phase}</p>}
      {waiting && <p className="phase">{phase || (m.thinking ? "Thinking" : "Waiting for the GPU")}</p>}
      <div className="text">
        <Markdown remarkPlugins={[remarkGfm]} components={PARTS}>{shown}</Markdown>
      </div>
      {describing && <p className="phase">Writing the description</p>}
      {m.note && <p className="note">{m.note}</p>}
      {ENDED[m.status] && <p className="note">{ENDED[m.status]}</p>}
      {m.status !== "running" && (
        <footer>{shown.trim() && <button onClick={copy}>{copied ? "Copied" : "Copy"}</button>}<span>{details(m)}</span></footer>
      )}
    </article>
  );
});

export default function Thread({ conversation, models, media, phases, empty, retry, resume, attempt, join, jump, jumped }) {
  const box = useRef(null);
  const follow = useRef(true);
  const messages = conversation?.messages ?? [];
  const last = messages.at(-1);
  const down = () => {
    if (follow.current && box.current) box.current.scrollTop = box.current.scrollHeight;
  };
  const asked = messages.findLast((m) => m.role === "user")?.id;
  useEffect(() => { follow.current = true; }, [asked]);  // whoever asks wants to see the answer
  useEffect(() => {  // a place found by the search
    const found = jump && document.getElementById("m" + jump);
    if (!found) return;
    follow.current = false;
    found.scrollIntoView({ block: "center" });
    found.classList.add("found");
    setTimeout(() => found.classList.remove("found"), 2500);
    jumped();
  }, [messages, jump]);
  useEffect(down, [messages, asked]);
  const scrolled = () => {
    const b = box.current;
    follow.current = b.scrollHeight - b.scrollTop - b.clientHeight < 80;
  };
  if (empty) {
    return (
      <div className="thread start">
        <h2>Everything here stays on this computer.</h2>
        <p>Ask one model, or let several discuss a question and write a joint conclusion. You can add
          PDFs, including scans, as well as pictures and text files.</p>
        {media.some((m) => m.installed) && <p>Ask any model for a picture or a short video, or choose
          Picture or Video below. Nothing is made before you have seen the description.</p>}
      </div>
    );
  }
  const { run, busy } = conversation ?? {};
  // Offers that were not used belong to the answer before them.
  const answer = messages.findLast((m) => !(m.kind === "media" && m.status === "proposed"));
  const unfinished = !busy && run && !["complete", "running"].includes(run.status)
    && !messages.some((m) => m.role === "user" && m.id > run.topic_id);
  const canRetry = !busy && answer?.kind === "chat";
  return (
    <div className="thread" ref={box} onScroll={scrolled} onLoadCapture={down}
      onLoadedMetadataCapture={down}>
      {messages.map((m) => m.kind === "media" ? (
        <MediaCard key={m.id} m={m} phase={phases[m.id]} busy={busy} attempt={attempt}
          files={[...conversation.project_files, ...conversation.files]} media={media} join={join} />
      ) : (
        <Message key={m.id} m={m} phase={phases[m.id]} model={models.find((x) => x.id === m.model)} />
      ))}
      {busy && last?.role === "user" && <p className="phase">Waiting for the GPU</p>}
      {unfinished && (
        <p className="next">This discussion is not finished. Completed parts are saved.
          <button onClick={resume}>Continue discussion</button></p>
      )}
      {canRetry && (
        <p className="next"><button onClick={() => retry(null)}>
          {answer.status === "complete" ? "Answer again" : "Try again"}</button></p>
      )}
    </div>
  );
}
