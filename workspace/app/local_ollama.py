"""Finding and starting Ollama on this computer. Standard library only, so setup can use it."""
import json
import os
import shutil
import subprocess
import time
import urllib.request
from pathlib import Path

from . import processes

# Not Ollama's usual 11434: an Ollama that already runs there was not started with the settings this
# program was measured with, and long contexts would then not fit into 8 GB (decision A14).
URL = "http://127.0.0.1:11435"
HOME = Path(os.environ.get("WORKSHOP_HOME") or
            Path(os.environ.get("LOCALAPPDATA", Path.home())) / "LocalAIWorkshop")
OWN = HOME / "ollama" / "ollama.exe"  # a copy that setup adds only if there is no usable Ollama


def find():
    if OWN.is_file():
        return OWN
    places = [Path(os.environ.get(name, "")) / rest / "Ollama" / "ollama.exe"
              for name, rest in (("LOCALAPPDATA", "Programs"), ("ProgramFiles", ""))]
    return next((p for p in places if p.is_file()), None) or (
        Path(shutil.which("ollama")) if shutil.which("ollama") else None)


def call(path, body=None, timeout=5):
    """Ask the local server. Returns None if it does not answer."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    request = urllib.request.Request(
        URL + path, json.dumps(body).encode() if body is not None else None,
        {"Content-Type": "application/json"})
    try:
        with opener.open(request, timeout=timeout) as r:
            return json.loads(r.read() or b"{}")
    except (OSError, ValueError):
        return None


def version():
    return (call("/api/version", timeout=3) or {}).get("version")


def ensure(settings, log):
    """Start Ollama with the measured settings (M11) unless it already runs.

    Returns the process if it was started here, else None. It shares this console window, so
    closing the window ends both.
    """
    if version():
        return None
    exe = find()
    if not exe:
        raise RuntimeError("Ollama is not installed. Run the setup program.")
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "ab") as out:
        process = subprocess.Popen([str(exe), "serve"], env={**os.environ, **settings},
                                   stdin=subprocess.DEVNULL, stdout=out, stderr=out)
    processes.tie(process)
    for _ in range(60):
        if version():
            return process
        if process.poll() is not None:
            break
        time.sleep(0.5)
    process.kill()
    raise RuntimeError(f"Ollama did not start. Details are in {log}")
