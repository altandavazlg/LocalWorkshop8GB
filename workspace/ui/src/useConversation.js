import { useEffect, useReducer } from "react";

const EMPTY = { conversation: null, phases: {}, connected: false };

function reduce(state, e) {
  const c = state.conversation;
  if (e.type === "clear") return EMPTY;
  if (e.type === "lost") return { ...state, connected: false };
  if (e.type === "snapshot") return { conversation: e.conversation, phases: {}, connected: true };
  if (!c) return state;
  const set = (change) => ({ ...state, conversation: { ...c, ...change } });
  switch (e.type) {
    case "message": {
      const known = c.messages.some((m) => m.id === e.message.id);
      return set({
        messages: known
          ? c.messages.map((m) => (m.id === e.message.id ? e.message : m))
          : [...c.messages, e.message],
      });
    }
    case "delta":
      return {
        ...state,
        phases: { ...state.phases, [e.id]: null },
        conversation: {
          ...c,
          messages: c.messages.map((m) =>
            m.id === e.id ? { ...m, [e.field]: m[e.field] + e.text } : m),
        },
      };
    case "removed":
      return set({ messages: c.messages.filter((m) => m.id !== e.id) });
    case "phase":
      return { ...state, phases: { ...state.phases, [e.id]: e.text } };
    case "files":
      return set({ files: e.files });
    case "project_files":
      return set({ project_files: e.files, ...("project_id" in e ? { project_id: e.project_id } : {}) });
    case "run":
      return set({ run: e.run });
    case "busy":
    case "idle":
    case "file-idle":
      return set({ busy: e.busy });
    default:
      return state;
  }
}

export function useConversation(id, onChange) {
  const [state, dispatch] = useReducer(reduce, EMPTY);
  useEffect(() => {
    dispatch({ type: "clear" });
    if (!id) return;
    const source = new EventSource(`/api/conversations/${id}/events`);
    source.onmessage = (event) => {
      const e = JSON.parse(event.data);
      dispatch(e);
      if (["snapshot", "busy", "idle", "title", "project_files"].includes(e.type)) onChange();
    };
    source.onerror = () => dispatch({ type: "lost" }); // the browser reconnects by itself
    return () => source.close();
  }, [id, onChange]);
  return state;
}
