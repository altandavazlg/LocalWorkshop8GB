"""How each text model should be run, as measured in Stage 0. Stage 1 imports this.

Loaded from workspace/manifest.json so updating or swapping models in future releases only
requires editing one file.

think: None = the model's default, False = answer directly.
max_think: stop after this many streamed pieces of reasoning and ask for the answer.
ctx: normal context. max_ctx: longest context that passed the speed and recall tests
(abliterated versions: speed only).
role: what the model is for.
text_model / vision_model: User decision (M13, 2026-12-30) — automatically avoid loading the
image projector whenever no picture is in context, and load the vision tag on demand when an
image is uploaded to context.
"""
import json
import os
from pathlib import Path

DIRECT = {"think": False, "max_think": None}
GUARDED = {"think": None, "max_think": 1500}
MANIFEST = Path(os.environ.get("WORKSHOP_MANIFEST",
                               Path(__file__).resolve().parent.parent / "manifest.json"))


def _load_profiles():
    data = json.loads(MANIFEST.read_text(encoding="utf-8"))
    profiles = {}
    for m in data["models"]:
        p = m["profile"]
        text_tag = m.get("text_model") or m["id"]
        vision_tag = m.get("vision_model")
        profiles[m["id"]] = {
            "think": p["think"], "max_think": p["max_think"],
            "ctx": p["ctx"], "max_ctx": p["max_ctx"], "role": m["role"],
            "text_model": text_tag, "vision_model": vision_tag,
        }
        if vision_tag and vision_tag != m["id"]:
            profiles[vision_tag] = {
                "think": p["think"], "max_think": p["max_think"],
                "ctx": p.get("vision_ctx", 8192),
                "max_ctx": p.get("vision_max_ctx", 32768),
                "role": m.get("vision_role", m["role"]),
                "text_model": text_tag, "vision_model": vision_tag,
            }
    return profiles


PROFILES = _load_profiles()
DEFAULT = {**GUARDED, "ctx": 8192, "max_ctx": 8192, "role": "unknown"}


def profile(model):
    return dict(PROFILES.get(model, DEFAULT))


def resolve_model(model, *, has_images=False):
    """Return the text-only tag when no images are in context, or the vision tag when needed.

    Automatically avoids loading the vision projector for text-only turns while keeping vision
    available on demand (User decision M13).
    """
    entry = PROFILES.get(model)
    if not entry:
        return model
    key = "vision_model" if has_images else "text_model"
    return entry.get(key) or model
