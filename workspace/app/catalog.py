"""The model catalogue: what each model is, who made it, and what was measured on this PC.

Loaded from workspace/manifest.json so swapping models for newer releases only requires updating
the manifest. The files are identified by the hash of their weights, so a changed or replaced
file under a known name is noticed.
"""
import json
import re

from stage0.profiles import MANIFEST, PROFILES, profile

_MANIFEST = json.loads(MANIFEST.read_text(encoding="utf-8"))
ORDER = tuple(m["id"] for m in _MANIFEST["models"])
ROLES = _MANIFEST["roles"]           # which model does what, so models can be swapped there
MAIN, SCAN_READER, HELPER = ROLES["main"], ROLES["scan_reader"], ROLES["helper"]
CHAT_FORMATS = {tag: m.get("chat_format") for m in _MANIFEST["models"]
                for tag in (m["text_model"], m.get("vision_model")) if tag}

# reads_documents: tested against orders hidden in files, with this program's own wording
# (check_stage1.py attacks). The others get a brief instead of the file in discussions.
INFO = {
    m["id"]: {k: m[k] for k in ("name", "family", "variant", "weights", "maker", "license",
                                "base", "label", "good_for", "reads_documents", "speed_32k",
                                "speed_64k", "tasks", "optional", "default_in_discussion")
              if k in m}
    for m in _MANIFEST["models"]
}


def info(model):
    """Catalogue facts about a model. Unknown ones are allowed, but labelled as such."""
    known = INFO.get(model)
    if known:
        return {"id": model, **known}
    return {"id": model, "name": model, "family": "other", "variant": "unknown", "weights": None,
            "maker": "unknown", "license": "unknown", "base": "unknown", "label": "not measured",
            "good_for": "Never tested on this computer", "reads_documents": False}


def name(model):
    return info(model)["name"]


def vision_tag(model):
    return (PROFILES.get(model) or {}).get("vision_model")


def tag_for(model, has_images):
    """The exact Ollama name to run. The image part is only loaded when needed (M13).

    Returns None if images are in use and this model cannot see them. Nothing is substituted.
    """
    if has_images:
        return vision_tag(model)
    return (PROFILES.get(model) or {}).get("text_model") or model


def settings(tag):
    return profile(tag)


def chat_format(tag):
    """The raw chat format, or None if unknown. Needed to end endless reasoning (C12)."""
    return CHAT_FORMATS.get(tag)


def weights_from(modelfile):
    found = re.search(r"^FROM .*sha256-(\w{12})", modelfile or "", re.M)
    return found.group(1) if found else None


async def listing(ollama):
    """All models that can be chosen: the known ones first, then anything else installed."""
    installed = {m["name"]: m for m in await ollama.models()}
    helpers = {p["vision_model"] for p in PROFILES.values()} - set(ORDER)
    rows = []
    for model in [*ORDER, *sorted(set(installed) - set(ORDER) - helpers)]:
        if model.lower().endswith("cloud"):
            continue  # would run on a remote server
        row = info(model)
        row["installed"] = model in installed
        row["main"] = model == MAIN
        row["images"] = (vision_tag(model) or "") in installed
        row["max_context"] = settings(tag_for(model, False))["max_ctx"]
        row["size_gb"] = round(installed[model].get("size", 0) / 1e9, 1) if row["installed"] else None
        row["verified"] = None
        if row["installed"] and row["weights"]:
            row["verified"] = weights_from(await ollama.modelfile(model)) == row["weights"]
        rows.append(row)
    return rows
