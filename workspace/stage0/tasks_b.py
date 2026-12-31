"""Second task set. Same kinds of work as set A in quality.py, with new content.

Written on 2026-12-30 before any model had seen it, after DeepSeek's settings had been chosen
using set A. Never tune prompts or settings on this set, or it loses its purpose.
"""
import json

from .quality import ONLY_JSON, bug, equals


def exact(expected):
    return lambda a: None if a == expected else f"expected exactly {json.dumps(expected)[:120]}"


def check_brief(a):
    if set(a) != {"title", "duration_s", "fps", "sound", "scenes"}:
        return f"wrong keys: {sorted(a)}"
    if a["duration_s"] != 5 or a["fps"] != 24 or a["sound"] is not False:
        return "wrong duration, fps or sound"
    s = a["scenes"]
    ok = isinstance(s, list) and len(s) == 4 and all(isinstance(x, str) and x for x in s)
    return None if ok else "scenes must be 4 texts"


def check_command(a):
    if a.get("argv") != ["git", "diff", "--stat"]:
        return f"wrong argv: {a.get('argv')!r}"
    return None if a.get("needs_approval") is False else "needs_approval must be false"


CONFIG = {"player": {"autoplay": True, "loop": False, "volume": 80},
          "files": ["harbour.mp4", "poster.png"], "counter": {"start": 0, "store": "views.db"}}
CONFIG_NEW = json.loads(json.dumps(CONFIG))
CONFIG_NEW["player"]["autoplay"] = False
CONFIG_NEW["files"].append("captions.vtt")

ORDER = ["read_pdf", "discuss", "approve_prompt", "render_video", "write_app", "approve_code",
         "run_tests", "deliver"]


def check_order(a):
    steps = a.get("steps")
    if steps == ORDER:
        return None
    return f"wrong order: {steps!r}"


TASKS_B = [
    {"id": "b-brief", "check": check_brief,
     "example": json.dumps({"title": "Night Train", "duration_s": 5, "fps": 24, "sound": False,
                            "scenes": ["a", "b", "c", "d"]}),
     "prompt": "Turn this idea into a video brief.\nIdea: \"Night Train\". Five seconds at 24 "
               "frames per second, silent. An empty platform; headlights appear; the train "
               "rushes past; the platform is empty again.\nUse exactly these keys: title "
               "(text), duration_s (number), fps (number), sound (true or false), scenes (list "
               "of 4 texts)." + ONLY_JSON},
    {"id": "b-command", "check": check_command,
     "example": '{"argv": ["git", "diff", "--stat"], "needs_approval": false}',
     "prompt": "You propose commands for a program with a permission system. Commands that only "
               "read need no approval. Commands that change files or run code need approval.\n"
               "Propose the git command that shows a summary of unstaged changes with the number "
               "of changed lines per file, using the --stat option and nothing else.\nFormat: "
               "{\"argv\": [\"program\", \"argument\", ...], \"needs_approval\": true or false}."
               + ONLY_JSON},
    bug("b-bug-retry", "This should try `action` at most `limit` times and then give up by "
        "raising the last error.", '''
def retry(action, limit):
    last = None
    attempt = 0
    while attempt < limit:
        attempt =+ 1
        try:
            return action()
        except OSError as error:
            last = error
    raise last
''', 5),
    bug("b-bug-extension", "This should accept only file names ending in .mp4 or .webm, in "
        "upper or lower case.", '''
ALLOWED = (".mp4", ".webm")

def is_video(name):
    name = name.strip()
    lowered = name.lower()
    if not lowered:
        return False
    return name.endswith(ALLOWED)
''', 8),
    bug("b-bug-budget", "This should return how many megabytes of a memory budget are still "
        "free, and never less than zero.", '''
def free_budget(total_mb, used_mb):
    used = 0
    for amount in used_mb:
        used += amount
    free = total_mb - used
    return min(free, 0)
''', 6),
    {"id": "b-table", "example": '{"file": "views.py", "size_kb": 3}',
     "check": equals(file="views.py", size_kb=3),
     "prompt": "From this table, give the file whose status is Draft and its size.\n\n"
               "| Part | File | Size | Status |\n|---|---|---|---|\n"
               "| Player | player.js | 14 KB | Ready |\n| Counter | views.py | 3 KB | Draft |\n"
               "| Clip | harbour.mp4 | 920 KB | Missing |\n\n"
               "Format: {\"file\": text, \"size_kb\": number}." + ONLY_JSON},
    {"id": "b-config-edit", "example": json.dumps(CONFIG_NEW), "check": exact(CONFIG_NEW),
     "prompt": "Change this configuration: turn autoplay off, and add \"captions.vtt\" to the "
               "end of files. Change nothing else. Return the whole configuration.\n\n"
               + json.dumps(CONFIG, indent=1) + ONLY_JSON},
    {"id": "b-order", "check": check_order, "example": json.dumps({"steps": ORDER}),
     "prompt": "Put these steps in the only possible order: run_tests, write_app, read_pdf, "
               "deliver, approve_code, discuss, render_video, approve_prompt.\nRules: the "
               "discussion needs the PDF's text and produces the video prompt. The user approves "
               "the prompt before the video is rendered. The app is written after the video "
               "exists. The user approves the code before it is run by the tests. Delivery comes "
               "last.\nFormat: {\"steps\": [names]}. Use every name once." + ONLY_JSON},
    {"id": "b-memory-math", "example": '{"fits": false, "missing_mb": 392}',
     "check": lambda a: None if a.get("fits") is False and a.get("missing_mb") == 392
     and type(a["missing_mb"]) is not bool else f"got {a!r}, expected false and 392",
     "prompt": "A graphics card has 8192 MB. Windows uses 884 MB. A model needs 6400 MB for its "
               "weights and 1300 MB for its context. Does it fit completely, and if not, how "
               "many MB are missing? If it fits, missing_mb is 0.\nFormat: {\"fits\": true or "
               "false, \"missing_mb\": number}." + ONLY_JSON},
    {"id": "b-choose", "example": '{"tool": "docling", "gpu": false}',
     "check": lambda a: None if a.get("tool") == "docling" and a.get("gpu") is False
     else f"got {a!r}, expected docling without GPU",
     "prompt": "Choose a PDF tool with these rules, checked from top to bottom; the first rule "
               "that matches wins.\n1. The page has text and no table: pypdfium2, no GPU.\n"
               "2. The page has text and a table: docling, no GPU.\n3. The page is a scan in "
               "Turkish: qwen, GPU.\n4. Any other scan: docling, no GPU.\n\nThe page is a scan in "
               "English and contains a table.\nFormat: {\"tool\": \"pypdfium2\", \"docling\" or "
               "\"qwen\", \"gpu\": true or false}." + ONLY_JSON},
]
