"""Crash-proof records: an append-only event log plus the latest result of each step."""
import json
import os
from datetime import datetime, timezone
from pathlib import Path


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class RunLog:
    def __init__(self, folder, echo=print):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.events = self.folder / "events.jsonl"
        self.state_file = self.folder / "state.json"
        self.echo = echo

    def event(self, step, kind, **data):
        line = json.dumps({"time": now(), "step": step, "event": kind, **data}, ensure_ascii=False)
        with self.events.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
            f.flush()
            os.fsync(f.fileno())  # must survive a hard crash of the harness
        self.echo(line)

    def state(self):
        if not self.state_file.exists():
            return {}
        return json.loads(self.state_file.read_text(encoding="utf-8"))

    def set_state(self, step, status, data=None):
        state = self.state()
        state[step] = {"status": status, "time": now(), "data": data or {}}
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.state_file)

    def run(self, step, func):
        """Run func() -> dict with a boolean 'passed'; record start, result and any error."""
        self.set_state(step, "running")
        self.event(step, "start")
        try:
            result = func()
        except BaseException as e:  # includes Ctrl+C: the record must not stay "running"
            detail = {"error": f"{type(e).__name__}: {e}"}
            self.event(step, "error", **detail)
            self.set_state(step, "error", detail)
            raise
        status = "passed" if result["passed"] else "failed"
        self.event(step, status, result=result)
        self.set_state(step, status, result)
        return result

    def reconcile(self, reason="stopped before completion"):
        """Mark stale 'running' entries as 'aborted' after an unclean termination."""
        state = self.state()
        fixed = []
        for step, info in state.items():
            if info.get("status") == "running":
                detail = {"reason": reason, "started_at": info.get("time")}
                self.event(step, "aborted", **detail)
                self.set_state(step, "aborted", detail)
                fixed.append(step)
        return fixed
