"""Paths and limits. WORKSHOP_HOME, WORKSHOP_DATA and WORKSHOP_PORT can override the defaults (tests do)."""
import os
from pathlib import Path

from . import local_ollama

HOME = Path(os.environ.get("WORKSHOP_HOME") or
            Path(os.environ.get("LOCALAPPDATA", Path.home())) / "LocalAIWorkshop")
DATA = Path(os.environ.get("WORKSHOP_DATA", HOME / "data"))
PORT = int(os.environ.get("WORKSHOP_PORT", "8765"))
OLLAMA = local_ollama.URL
PDF_PYTHON = HOME / "pdf" / "env" / "Scripts" / "python.exe"
COMFY_AMD = (HOME / "comfyui" / "amd" / "ready.txt").is_file()  # written by setup for AMD cards
COMFY = HOME / "comfyui" / ("amd" if COMFY_AMD else "ComfyUI_windows_portable")
COMFY_PYTHON = COMFY / ("env/Scripts" if COMFY_AMD else "python_embeded") / "python.exe"
COMFY_PORT = int(os.environ.get("WORKSHOP_COMFY_PORT", "8189"))  # not 8188, which a user's own has
MEDIA_MODELS = HOME / "models"
UI = Path(__file__).resolve().parent.parent / "ui" / "dist"

MAX_FILE_MB = 60
MAX_PAGES = 300
MAX_MESSAGE_CHARS = 200_000
