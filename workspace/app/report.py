"""The problem report: one ZIP file the user can send to the developer. It contains logs and figures,
but no chats, no descriptions of pictures and no file names of the user."""
import json
import os
import platform
import re
import zipfile
from pathlib import Path

from stage0.profiles import MANIFEST

from . import config

LOGS = ("comfyui.log", "ollama.log", "program.log", "setup.log", "setup-window.log", "join_worker.log",
        "export_worker.log")
SETTINGS = ("kind", "size", "seconds", "steps", "model", "time_s")
LIMIT = 400_000


def clean(text):
    """Without the name of the Windows user, which is part of most paths."""
    for path in {str(Path.home()), os.environ.get("USERPROFILE", "")} - {""}:
        for form in (path, path.replace("\\", "/"), path.replace("\\", "\\\\")):
            text = re.sub(re.escape(form), "%USERPROFILE%", text, flags=re.IGNORECASE)
    return text


def answers(db):
    """How fast things were and what failed, newest last."""
    out = []
    for m in db.all("SELECT kind, model, status, note, meta, created FROM messages "
                    "WHERE role='assistant' ORDER BY id DESC LIMIT 200")[::-1]:
        meta = m["meta"] if isinstance(m["meta"], dict) else json.loads(m["meta"] or "{}")
        keep = SETTINGS if m["kind"] == "media" else ("ctx", "prompt_tokens", "answer_tokens",
                                                      "tokens_per_s", "seconds")
        out.append({"kind": m["kind"], "model": m["model"], "status": m["status"], "note": m["note"],
                    **{k: meta[k] for k in keep if meta.get(k) is not None}})
    return out


def write(path, db, facts):
    app = json.loads(MANIFEST.read_text(encoding="utf-8"))["app"]
    facts = {"program": app["version"], "windows": platform.platform(), "processor": platform.processor(),
             "comfyui_for_amd": config.COMFY_AMD,
             **{k: v for k, v in facts.items() if k != "finished"}, "answers": answers(db)}
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("report.json", clean(json.dumps(facts, indent=1, ensure_ascii=False)))
        for name in LOGS:
            log = config.HOME / "logs" / name
            if log.is_file():
                with open(log, "rb") as f:
                    f.seek(max(0, log.stat().st_size - LIMIT))
                    z.writestr(f"logs/{name}", clean(f.read().decode("utf-8", "replace")))
