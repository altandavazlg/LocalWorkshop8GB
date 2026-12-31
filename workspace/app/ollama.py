"""Talking to the local Ollama server. Closing a stream makes Ollama stop at once."""
import json
import re

import httpx

from stage0.clients import plain_text, require_local_model


class ModelError(Exception):
    """A problem the user should read, in plain words."""


class TooLong(ModelError):
    def __init__(self, text, tokens=None):
        super().__init__(text)
        self.tokens = tokens


FORCE = "\nOkay, I have thought enough. I will give the final answer now.\n</think>\n\n"


class Ollama:
    def __init__(self, base, transport=None):
        # trust_env=False: prompts must never leave through a system proxy
        self.http = httpx.AsyncClient(base_url=base, transport=transport, trust_env=False,
                                      timeout=httpx.Timeout(900, connect=4))

    async def close(self):
        await self.http.aclose()

    async def _json(self, method, path, body=None, timeout=20):
        try:
            r = await self.http.request(method, path, json=body, timeout=timeout)
        except httpx.HTTPError as e:
            raise self._down(e) from e
        if r.status_code != 200:
            raise self._refused(r.status_code, r.text)
        return r.json()

    @staticmethod
    def _down(e):
        if isinstance(e, httpx.ConnectError | httpx.ConnectTimeout):
            return ModelError("Ollama is not running. Close this program and start it again.")
        return ModelError(f"The connection to Ollama broke off ({type(e).__name__}).")

    @staticmethod
    def _refused(code, text):
        try:
            text = json.loads(text)["error"]
        except (ValueError, KeyError, TypeError):
            pass
        if "context size" in text or "context length" in text:
            tokens = re.search(r"\((\d+) tokens\)", text)
            return TooLong(text, int(tokens.group(1)) if tokens else None)
        if code == 404:
            return ModelError(f"Ollama does not have this model: {text}")
        return ModelError(f"Ollama reported an error: {text[:500]}")

    async def version(self):
        return (await self._json("GET", "/api/version", timeout=3))["version"]

    async def models(self):
        return (await self._json("GET", "/api/tags")).get("models", [])

    async def modelfile(self, model):
        return (await self._json("POST", "/api/show", {"model": model})).get("modelfile", "")

    async def can_think(self, model):
        shown = await self._json("POST", "/api/show", {"model": model})
        return "thinking" in shown.get("capabilities", ["thinking"])

    async def loaded(self):
        return (await self._json("GET", "/api/ps", timeout=5)).get("models", [])

    async def unload(self, keep=None):
        """Free the GPU, except for the model that is about to be used."""
        for m in await self.loaded():
            if m["name"] != keep:
                await self._json("POST", "/api/generate", {"model": m["name"], "keep_alive": 0}, 60)

    async def load(self, tag, ctx):
        """Load a model without asking it anything, so that the next answer starts sooner."""
        require_local_model(tag)
        await self._json("POST", "/api/generate", {
            "model": tag, "options": {"num_ctx": ctx}, "keep_alive": "5m",
            "stream": False}, 120)

    async def _stream(self, path, body):
        require_local_model(body["model"])
        body = {**body, "stream": True, "keep_alive": "5m"}
        done = False
        try:
            async with self.http.stream("POST", path, json=body) as r:
                if r.status_code != 200:
                    raise self._refused(r.status_code, (await r.aread()).decode("utf-8", "replace"))
                async for line in r.aiter_lines():
                    if not line.strip():
                        continue
                    part = json.loads(line)
                    if part.get("error"):  # can arrive inside a stream that began normally
                        raise self._refused(500, line)
                    done = done or bool(part.get("done"))
                    yield part
        except httpx.HTTPError as e:
            raise self._down(e) from e
        if not done:
            raise ModelError("Ollama stopped in the middle of the answer.")

    async def chat(self, tag, messages, *, options, think=None):
        """Yield ("thinking", text), ("content", text) and finally ("done", figures)."""
        # truncate/shift off: Ollama must refuse text that does not fit, never silently cut it
        body = {"model": tag, "messages": messages, "options": options, "truncate": False,
                "shift": False}
        if think is not None:
            body["think"] = think
        async for part in self._stream("/api/chat", body):
            message = part.get("message") or {}
            if message.get("thinking"):
                yield "thinking", message["thinking"]
            if message.get("content"):
                yield "content", message["content"]
            if part.get("done"):
                yield "done", part

    async def forced_answer(self, tag, chat_format, messages, thinking, *, options):
        """Make a model that will not stop reasoning give its answer (decision C12).

        Ends its reasoning for it. A raw prompt bypasses the model's own template, so the format
        must be right. It is set per model in the manifest.
        """
        reasoning = f"<think>\n{plain_text(thinking).strip()}{FORCE}"
        if chat_format == "chatml":
            prompt = "".join(f"<|im_start|>{m['role']}\n{plain_text(m['content'])}<|im_end|>\n"
                             for m in messages) + "<|im_start|>assistant\n" + reasoning
            stops = ["<|im_end|>", "<|im_start|>"]
        else:
            raise ModelError(f"No raw chat format is known for {tag}")
        body = {"model": tag, "prompt": prompt, "raw": True, "truncate": False, "shift": False,
                "options": {**options, "stop": stops}}
        async for part in self._stream("/api/generate", body):
            if part.get("response"):
                yield "content", part["response"]
            if part.get("done"):
                yield "done", part
