"""Pictures and videos, made by ComfyUI in its own process.

Which models there are, and where the settings go in their workflows, stands in manifest.json. So a
newer model needs a new entry and workflow file, but no change here. ComfyUI is started when it is
first needed. The caller holds the GPU lock.
"""
import asyncio
import contextlib
import copy
import json
import os
import random
import re
import subprocess
import uuid
from pathlib import Path

import httpx

from stage0.profiles import MANIFEST

from . import config, processes
from .ollama import ModelError

_DATA = json.loads(MANIFEST.read_text(encoding="utf-8"))
MODELS = {m["id"]: m for m in _DATA["media_models"]}
ROLES = {kind: _DATA["roles"][kind] for kind in ("image", "video")}
WORKFLOWS = Path(__file__).resolve().parent.parent / "workflows"
WORDS = {"image": "picture", "video": "video"}
MAX_PROMPT = 6000
MAX_SEED = 2**32 - 1
# all kinds of files a newer model may need, so that it only needs a manifest entry and a workflow
FOLDERS = ("diffusion_models", "text_encoders", "vae", "checkpoints", "loras", "clip_vision",
           "audio_encoders", "latent_upscale_models", "upscale_models", "model_patches", "controlnet")
RESULTS = {".png": "image/png", ".mp4": "video/mp4"}


def installed(model):
    return config.COMFY_PYTHON.is_file() and all(
        (config.MEDIA_MODELS / f["path"]).is_file() for f in model["files"])


def listing():
    """What the interface shows. The times were measured on an NVIDIA card and say nothing about AMD."""
    keys = ("id", "kind", "name", "license", "sizes", "fps", "steps", "seconds", "speed",
            "can_edit", "good_for")
    return [{**{k: m.get(k) for k in keys}, **({"speed": None} if config.COMFY_AMD else {}),
             "standard": standard(m["kind"])["id"] == m["id"],
             "installed": installed(m)} for m in MODELS.values()]


def standard(kind):
    """The model of a kind that is used unless the user chooses another one: the one from the
    manifest, or if that is not installed (perhaps new since an update), one that is."""
    first = MODELS[ROLES[kind]]
    return first if installed(first) else next(
        (m for m in MODELS.values() if m["kind"] == kind and installed(m)), first)


def available():
    """The kinds that can be made on this computer."""
    return [kind for kind in ROLES if installed(standard(kind))]


def settle(kind, wanted):
    """Complete settings from partial ones. What does not fit is replaced by the standard value."""
    model = MODELS.get(wanted.get("model"))
    if not model or model["kind"] != kind or not installed(model):
        model = standard(kind)

    def pick(name, options):
        value = wanted.get(name)
        return value if value in options["choices"] else options["standard"]
    spec = {"kind": kind, "model": model["id"], "prompt": str(wanted.get("prompt") or "").strip()
            [:MAX_PROMPT], "steps": pick("steps", model["steps"]),
            "size": wanted.get("size") if wanted.get("size") in model["sizes"] else
            next(iter(model["sizes"]))}
    if kind == "video":
        spec["seconds"] = pick("seconds", model["seconds"])
    seed = wanted.get("seed")
    spec["seed"] = (seed if isinstance(seed, int) and not isinstance(seed, bool)
                    and 0 <= seed <= MAX_SEED else None)
    spec["source"] = wanted.get("source") if model.get("can_edit") else None
    return spec


def workflow(spec, seed, source=None):
    """The ComfyUI job for these settings."""
    model = MODELS[spec["model"]]
    chosen = model["edit"] if source else model
    graph = json.loads((WORKFLOWS / chosen["workflow"]).read_text(encoding="utf-8"))
    width, height = model["sizes"][spec["size"]]
    values = {"prompt": spec["prompt"], "negative": model.get("negative"), "width": width,
              "height": height, "steps": spec["steps"], "seed": seed, "source": source}
    if spec["kind"] == "video":
        values["frames"] = spec["seconds"] * model["fps"] + 1
    for name, places in chosen["inputs"].items():
        for node, field in places:
            graph[node]["inputs"][field] = copy.copy(values[name])
    return graph


class Studio:
    def __init__(self, home=None, transport=None):
        self.home = home or config.HOME / "comfyui" / "work"
        self.base = f"http://127.0.0.1:{config.COMFY_PORT}"
        self.http = httpx.AsyncClient(base_url=self.base, transport=transport, trust_env=False,
                                      timeout=30)
        self.process = None
        self.loaded = False   # it may be holding graphics memory

    # the ComfyUI process

    async def _answers(self):
        try:
            return (await self.http.get("/api/system_stats", timeout=3)).status_code == 200
        except httpx.HTTPError:
            return False

    async def start(self):
        if self.process and self.process.poll() is None and await self._answers():
            return
        await self._kill()
        if await self._answers():
            raise ModelError(f"Another program is using port {config.COMFY_PORT}, which is needed for "
                             "pictures. Close it and try again.")
        for name in ("input", "output", "temp", "user"):
            (self.home / name).mkdir(parents=True, exist_ok=True)
        paths = self.home / "models.yaml"
        paths.write_text(f"workshop:\n  base_path: {json.dumps(config.MEDIA_MODELS.as_posix())}\n"
                         + "".join(f"  {name}: {name}\n" for name in FOLDERS), encoding="utf-8")
        command = [
            str(config.COMFY_PYTHON), "-s", str(config.COMFY / "ComfyUI" / "main.py"),
            "--listen", "127.0.0.1", "--port", str(config.COMFY_PORT), "--disable-auto-launch",
            "--disable-api-nodes", "--disable-all-custom-nodes", "--disable-metadata",
            "--extra-model-paths-config", str(paths)]
        for name in ("input", "output", "temp", "user"):
            command += [f"--{name}-directory", str(self.home / name)]
        log = config.HOME / "logs" / "comfyui.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        with open(log, "wb") as out:
            self.process = subprocess.Popen(
                command, cwd=config.COMFY, stdin=subprocess.DEVNULL, stdout=out, stderr=out,
                env={**os.environ, "HF_HUB_OFFLINE": "1", "PYTHONIOENCODING": "utf-8"})
        processes.tie(self.process)
        for _ in range(600):  # the first start can take minutes, above all on AMD
            if await self._answers():
                return
            if self.process.poll() is not None:
                break
            await asyncio.sleep(0.5)
        await self._kill()
        raise ModelError(f"The program for pictures and videos did not start. Details are in {log}")

    async def _kill(self):
        process, self.process, self.loaded = self.process, None, False
        if process and process.poll() is None:
            process.kill()
            await asyncio.to_thread(process.wait)

    async def close(self):
        await self._kill()
        await self.http.aclose()

    async def free(self):
        """Give the graphics memory back. If that does not work, end the process."""
        if not self.loaded:
            return
        if not self.process or self.process.poll() is not None:
            self.process, self.loaded = None, False
            return
        try:
            before, _ = await self._memory()
            r = await self.http.post("/api/free", json={"unload_models": True, "free_memory": True})
            r.raise_for_status()
            for _ in range(32):  # it is done at the next pause of its worker, not at once
                # Its own figures for loaded models stay at 0, so the free memory of the card counts.
                unused, total = await self._memory()
                if unused > before + 2**30 or unused > total - 2 * 2**30:
                    self.loaded = False
                    return
                await asyncio.sleep(0.25)
        except (httpx.HTTPError, KeyError, IndexError, ValueError):
            pass
        await self._kill()

    async def _memory(self):
        card = (await self.http.get("/api/system_stats")).json()["devices"][0]
        return card["vram_free"], card["vram_total"]

    # one picture or video

    async def render(self, spec, seed, source, report):
        """Returns (file bytes, ending). source: bytes of a picture to change, or None.

        report(text) gets the progress in words."""
        if not self.process or self.process.poll() is not None:
            report("Starting the program for pictures and videos")
        await self.start()
        name = None
        if source:
            name = f"{uuid.uuid4().hex}.png"
            (self.home / "input" / name).write_bytes(source)
        client = uuid.uuid4().hex
        watcher = asyncio.create_task(self._watch(client, report))
        job = None
        try:
            report("Loading the model")
            self.loaded = True
            r = await self.http.post("/api/prompt", json={
                "prompt": workflow(spec, seed, name), "client_id": client})
            if r.status_code != 200:
                raise ModelError(f"ComfyUI did not accept the job: {r.text[:500]}")
            job = r.json()["prompt_id"]
            entry = await self._finished(job)
            job = None
            return await self._result(entry)
        except httpx.HTTPError as e:
            raise ModelError(f"The connection to ComfyUI broke off ({type(e).__name__}).") from e
        finally:
            watcher.cancel()
            if job:
                await self._cancel(job)
            if name:
                (self.home / "input" / name).unlink(missing_ok=True)

    async def _finished(self, job):
        while True:
            entry = (await self.http.get(f"/api/history/{job}")).json().get(job)
            if entry:
                break
            if self.process and self.process.poll() is not None:
                await self._kill()
                raise ModelError("ComfyUI stopped unexpectedly. Details are in "
                                 f"{config.HOME / 'logs' / 'comfyui.log'}")
            await asyncio.sleep(0.5)
        status = entry.get("status", {})
        if status.get("status_str") == "error":
            detail = next((m[1].get("exception_message", "") for m in status.get("messages", [])
                           if m[0] == "execution_error"), "")
            if "memory" in detail.lower():
                raise ModelError("There was not enough graphics memory. Choose a smaller or shorter "
                                 "version, or close other programs.")
            raise ModelError(f"ComfyUI reported an error: {detail[:500] or 'no details'}")
        return entry

    async def _result(self, entry):
        for node in entry.get("outputs", {}).values():
            for files in node.values():
                for f in files if isinstance(files, list) else ():
                    if not (isinstance(f, dict) and f.get("type") == "output"):
                        continue
                    ending = Path(f["filename"]).suffix.lower()
                    if ending in RESULTS:
                        r = await self.http.get("/api/view", timeout=120, params={
                            k: f.get(k, "") for k in ("filename", "subfolder", "type")})
                        r.raise_for_status()
                        # the program keeps its own copy
                        path = (self.home / "output" / f.get("subfolder", "") / f["filename"])
                        if path.resolve().is_relative_to((self.home / "output").resolve()):
                            path.unlink(missing_ok=True)
                        return r.content, ending
        raise ModelError("ComfyUI finished without a result.")

    async def _cancel(self, job):
        with contextlib.suppress(httpx.HTTPError, ValueError):
            await self.http.post("/api/queue", json={"delete": [job]})
            await self.http.post("/api/interrupt", json={"prompt_id": job})
            for _ in range(40):
                q = (await self.http.get("/api/queue")).json()
                if job not in json.dumps([q.get("queue_running"), q.get("queue_pending")]):
                    return
                await asyncio.sleep(0.25)
        await self._kill()  # it does not listen while it loads a model

    async def _watch(self, client, report):
        """Progress only. If this connection fails, the job still goes on."""
        import websockets
        with contextlib.suppress(OSError, websockets.WebSocketException):
            async with websockets.connect(f"ws://127.0.0.1:{config.COMFY_PORT}/api/ws?clientId={client}",
                                          max_size=2**24, proxy=None) as ws:
                loop, first = asyncio.get_running_loop(), None
                async for raw in ws:
                    if isinstance(raw, bytes):
                        continue
                    event = json.loads(raw)
                    if event.get("type") != "progress":
                        continue
                    value, total = event["data"]["value"], event["data"]["max"]
                    if value <= 1 or first is None:
                        first = (loop.time(), value)
                    text = f"Step {value} of {total}"
                    if value > first[1] and value < total:
                        left = (loop.time() - first[0]) / (value - first[1]) * (total - value)
                        text += f", {duration(left)} left" if left > 5 else ""
                    report("Finishing" if value >= total else text)


def duration(seconds):
    return f"about {round(seconds / 60)} min" if seconds >= 90 else f"about {round(seconds)} s"


def new_seed():
    return random.randint(0, MAX_SEED)


# what a model writes when it wants to offer a picture or video

BLOCK = re.compile(r"```[ \t]*(image|picture|video)[ \t]*\r?\n(.*?)(?:```|\Z)", re.S | re.I)


def offers(text):
    """Split an answer into (text without the blocks, [wanted settings])."""
    found = []
    for kind, body in BLOCK.findall(text):
        head, *rest = re.split(r"^\s*prompt:", body, maxsplit=1, flags=re.M | re.I)
        prompt = rest[0] if rest else ""
        if not prompt.strip():
            continue
        wanted = {"kind": "video" if kind.lower() == "video" else "image",
                  "prompt": prompt.strip()}
        if size := re.search(r"^\s*size:\s*(\w+)", head, re.M | re.I):
            wanted["size"] = size.group(1).lower()
        if seconds := re.search(r"^\s*seconds:\s*(\d+)", head, re.M | re.I):
            wanted["seconds"] = int(seconds.group(1))
        if re.search(r"^\s*change:\s*yes", head, re.M | re.I):
            wanted["change"] = True
        found.append(wanted)
    return (BLOCK.sub("", text).strip() if found else text), found


def block(meta, prompt):
    """The same block again, so that a model sees in the history what it or the user asked for."""
    lines = [f"size: {meta.get('size')}"]
    if meta.get("seconds"):
        lines.append(f"seconds: {meta['seconds']}")
    if meta.get("source"):
        lines.append("change: yes")
    return "\n".join([f"```{meta['kind']}", *lines, f"prompt: {prompt}", "```"])
