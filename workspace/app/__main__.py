"""Start the program: python -m app [--open] [--window]

--open shows it in the browser. --window is used by the desktop window (desktop/App.cs): the program
ends when the window closes its end of the standard input, also if the window crashes.
"""
import json
import os
import sys
import threading
import webbrowser

import uvicorn

from stage0.profiles import MANIFEST

from . import config, local_ollama
from .server import create_app


def main():
    if not config.UI.is_dir():
        sys.exit("The interface has not been built. In workspace\\ui run: npm ci, then "
                 "npm run build")
    settings = json.loads(MANIFEST.read_text(encoding="utf-8"))["runtime"]["ollama_env"]
    try:
        ollama = local_ollama.ensure(settings, config.HOME / "logs" / "ollama.log")
    except RuntimeError as e:
        sys.exit(str(e))
    if not ollama:
        print("Ollama was already running. If this program did not start it, models may be slower.")
    address = f"http://127.0.0.1:{config.PORT}"
    if "--open" in sys.argv:
        threading.Timer(1.5, webbrowser.open, [address]).start()
    print(f"Local AI Workshop: {address}\nClose this window to stop it.")
    server = uvicorn.Server(uvicorn.Config(create_app(), host="127.0.0.1", port=config.PORT,
                                           log_level="warning", timeout_graceful_shutdown=2))
    if "--window" in sys.argv:
        def wait():
            while os.read(0, 1024):  # not sys.stdin: its lock can block the end of the program
                pass
            server.should_exit = True
        threading.Thread(target=wait, daemon=True).start()
    try:
        server.run()
    finally:
        if ollama:
            ollama.terminate()


if __name__ == "__main__":
    main()
