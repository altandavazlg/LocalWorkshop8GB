"""Small clients for the local Ollama and ComfyUI servers. Standard library only."""
import copy
import json
import re
import time
import urllib.error
import urllib.request
from urllib.parse import urlencode, urlsplit


class Stage0Error(Exception):
    """Something needed for a measurement is missing or broken."""


def detect_spiral(text, *, line_min=40, line_repeats=4, block_min=60, block_repeats=3):
    """Detect repetition loops in reasoning or answer text.

    Returns a short description if the tail of `text` is repeating itself, else None.
    """
    if not text or len(text) < line_min * line_repeats:
        return None
    tail = text[-3000:]
    # 1. Exact/near-exact repeated sentences or lines in the recent tail.
    parts = [re.sub(r"\s+", " ", p).strip().lower()
             for p in re.split(r"[\n.!?]+", tail)]
    counts = {}
    for p in parts:
        if len(p) >= line_min:
            counts[p] = counts.get(p, 0) + 1
            if counts[p] >= line_repeats:
                return f"repeated sentence ({counts[p]}x): {p[:80]}"
    # 2. Repeated contiguous block at the very end (e.g. cyclic multi-line paragraphs).
    norm = re.sub(r"\s+", " ", tail).strip().lower()
    max_len = min(300, len(norm) // block_repeats)
    for size in range(block_min, max_len + 1, 10):
        chunk = norm[-size:]
        if norm.count(chunk) >= block_repeats:
            return f"repeated {size}-char block ({norm.count(chunk)}x)"
    return None


class LocalHTTP:
    def __init__(self, base):
        parts = urlsplit(base)
        if parts.scheme != "http" or parts.hostname not in ("127.0.0.1", "localhost", "::1"):
            raise Stage0Error(f"Only servers on this computer are allowed, not {base}")
        self.base = base.rstrip("/")
        # An empty ProxyHandler stops prompts from going out through a system proxy.
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def call(self, path, body=None, timeout=30):
        raw = self.fetch(path, body, timeout)
        try:
            return json.loads(raw) if raw.strip() else {}
        except ValueError as e:
            raise Stage0Error(f"{self.base}{path}: {e}") from e

    def fetch(self, path, body=None, timeout=30):
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(self.base + path, data=data,
                                     headers={"Content-Type": "application/json"})
        try:
            with self._opener.open(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            text = e.read().decode("utf-8", "replace")[:1000]
            raise Stage0Error(f"{self.base}{path}: HTTP {e.code} {text}") from e
        except OSError as e:
            raise Stage0Error(f"{self.base}{path}: {e}") from e

    def stream_ndjson(self, path, body=None, timeout=30):
        """Yield decoded JSON objects from an NDJSON stream; closing aborts server work."""
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(self.base + path, data=data,
                                     headers={"Content-Type": "application/json"})
        try:
            with self._opener.open(req, timeout=timeout) as r:
                for raw in r:
                    if raw.strip():
                        try:
                            yield json.loads(raw)
                        except ValueError as e:
                            raise Stage0Error(f"{self.base}{path}: {e}") from e
        except urllib.error.HTTPError as e:
            text = e.read().decode("utf-8", "replace")[:1000]
            raise Stage0Error(f"{self.base}{path}: HTTP {e.code} {text}") from e
        except OSError as e:
            raise Stage0Error(f"{self.base}{path}: {e}") from e


def plain_text(text):
    """Remove chat control markers, so that text (from a PDF, say) cannot fake a new turn."""
    return re.sub(r"<\s*/?\s*think\s*>|<\s*[|｜][^<>]{0,60}[|｜]\s*>", "", text)


def require_local_model(name):
    """Ollama can also forward '...cloud' tags to remote servers. This project never does."""
    if name.lower().endswith("cloud"):
        raise Stage0Error(f"{name} runs on a remote server, not on this computer")


class Ollama(LocalHTTP):
    def __init__(self, base="http://127.0.0.1:11434"):
        super().__init__(base)

    def version(self):
        return self.call("/api/version")["version"]

    def models(self):
        return [{"name": m["name"], "size_gb": round(m.get("size", 0) / 1e9, 2),
                 "quant": m.get("details", {}).get("quantization_level"),
                 "params": m.get("details", {}).get("parameter_size")}
                for m in self.call("/api/tags").get("models", [])]

    def loaded(self):
        return self.call("/api/ps").get("models", [])

    def generate(self, model, prompt, num_ctx=8192, num_predict=256, timeout=900):
        require_local_model(model)
        return self.call("/api/generate", {
            "model": model, "prompt": prompt, "stream": False, "keep_alive": "5m",
            "options": {"num_ctx": num_ctx, "num_predict": num_predict,
                        "temperature": 0, "seed": 1}}, timeout)

    def chat(self, model, prompt, num_ctx=8192, num_predict=4096, think=None, images=None,
             temperature=0, top_p=None, system=None, break_spiral=False,
             max_think_chunks=None, schema=None, timeout=1800):
        """One user turn (with optional system prompt). think=None leaves model default.

        When break_spiral or max_think_chunks is set, streams the reply and aborts early if
        repetition spiraling or excessive thinking is detected.
        """
        require_local_model(model)
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        message = {"role": "user", "content": prompt}
        if images:
            message["images"] = images
        messages.append(message)
        options = {"num_ctx": num_ctx, "num_predict": num_predict,
                   "temperature": temperature, "seed": 1}
        if top_p is not None:
            options["top_p"] = top_p
        use_stream = bool(break_spiral or max_think_chunks)
        body = {"model": model, "messages": messages, "stream": use_stream,
                "keep_alive": "5m", "options": options}
        if think is not None:
            body["think"] = think
        if schema is not None:
            body["format"] = schema  # Ollama then only allows answers of this shape
        if not use_stream:
            return self.call("/api/chat", body, timeout)

        content, thinking = [], []
        last, chunks, think_chunks, spiral_reason = {}, 0, 0, None
        stream = self.stream_ndjson("/api/chat", body, timeout)
        try:
            for part in stream:
                if part.get("error"):  # arrives inside a stream that began normally
                    raise Stage0Error(f"{model}: {part['error']}")
                last = part
                msg = part.get("message") or {}
                t = msg.get("thinking") or ""
                c = msg.get("content") or ""
                if t:
                    thinking.append(t)
                    think_chunks += 1
                if c:
                    content.append(c)
                chunks += 1
                if break_spiral and chunks % 25 == 0:
                    spiral_reason = (detect_spiral("".join(thinking))
                                     or detect_spiral("".join(content)))
                    if spiral_reason:
                        break
                if max_think_chunks and not content and think_chunks >= max_think_chunks:
                    spiral_reason = f"thinking exceeded {max_think_chunks} chunks"
                    break
        finally:
            stream.close()
        result = dict(last)
        result["message"] = {"role": "assistant", "content": "".join(content),
                             "thinking": "".join(thinking) or None}
        if not spiral_reason and not last.get("done"):
            raise Stage0Error(f"{model}: the answer was cut off by the server")
        if spiral_reason:
            result["spiral_detected"] = True
            result["spiral_reason"] = spiral_reason
            result["done_reason"] = "spiral"
            result.setdefault("eval_count", chunks)
        else:
            result["spiral_detected"] = False
        return result

    def complete_after_think(self, model, prompt, thinking, num_ctx=8192, num_predict=1024,
                             temperature=0, top_p=None, schema=None, timeout=300):
        """Force a reasoning model to answer, by closing its <think> tag via raw prefill.

        A raw prompt bypasses the model's own template, so the right markers are needed here.
        """
        require_local_model(model)
        name = model.lower()
        family = None
        if "deepseek-r1" in name:
            family = "deepseek-r1"
        elif "qwen" in name or "deepseek-v4.1-flash-distill" in name:  # the distill is a Qwen
            family = "qwen"
        if family is None:
            raise Stage0Error(f"No raw prompt format is known for {model}")
        prompt, thinking = plain_text(prompt), plain_text(thinking)
        start, middle, stops = {
            "deepseek-r1": ("<｜User｜>", "<｜Assistant｜>",
                            ["<｜end▁of▁sentence｜>", "<｜User｜>"]),
            "qwen": ("<|im_start|>user\n", "<|im_end|>\n<|im_start|>assistant\n",
                     ["<|im_end|>", "<|im_start|>"])}[family]
        raw_prompt = (f"{start}{prompt}{middle}<think>\n{thinking.strip()}\n"
                      "Okay, I have thought enough. I will give the final answer now.\n</think>\n")
        options = {"num_ctx": num_ctx, "num_predict": num_predict,
                   "temperature": temperature, "seed": 1,
                   "stop": stops}
        if top_p is not None:
            options["top_p"] = top_p
        body = {"model": model, "prompt": raw_prompt, "raw": True, "stream": False,
                "keep_alive": "5m", "options": options}
        if schema is not None:
            body["format"] = schema
        r = self.call("/api/generate", body, timeout)
        return {"message": {"role": "assistant", "content": r.get("response", ""),
                            "thinking": thinking},
                "eval_count": r.get("eval_count"), "done_reason": r.get("done_reason")}

    def unload_all(self, timeout=60, sleep=time.sleep):
        for m in self.loaded():
            self.call("/api/generate", {"model": m["name"], "keep_alive": 0}, timeout)
        for _ in range(timeout):
            if not self.loaded():
                return
            sleep(1)
        raise Stage0Error("Ollama did not unload its models")


class ComfyUI(LocalHTTP):
    def __init__(self, base="http://127.0.0.1:8188"):
        super().__init__(base)

    def stats(self):
        return self.call("/system_stats")

    @staticmethod
    def with_seed(workflow, seed):
        """ComfyUI skips work it has cached, so each run needs a different seed."""
        wf, changed = copy.deepcopy(workflow), False
        for node in wf.values():
            inputs = node.get("inputs", {}) if isinstance(node, dict) else {}
            for key in ("seed", "noise_seed"):
                if isinstance(inputs.get(key), int):
                    inputs[key], changed = seed, True
        if not changed:
            raise Stage0Error("No seed found. Export the workflow from ComfyUI in API format.")
        return wf

    def render(self, workflow, seed, timeout=1800, sleep=time.sleep, clock=time.monotonic):
        job = self.call("/prompt", {"prompt": self.with_seed(workflow, seed)}).get("prompt_id")
        if not job:
            raise Stage0Error("ComfyUI did not accept the workflow")
        end = clock() + timeout
        entry = None
        try:
            while clock() < end:
                entry = self.call(f"/history/{job}").get(job)
                if entry:
                    break
                sleep(1)
        finally:  # also on Ctrl+C: an abandoned job would keep using the GPU
            if not entry:
                self.cancel(job, sleep)
        if not entry:
            raise Stage0Error(f"ComfyUI did not finish within {timeout} s")
        status = entry.get("status", {})
        if status.get("status_str") == "error":
            raise Stage0Error(f"ComfyUI failed: {str(status.get('messages'))[-1000:]}")
        if not entry.get("outputs"):
            raise Stage0Error("ComfyUI finished without producing any output")
        return entry["outputs"]

    def cancel(self, job, sleep=time.sleep, wait=60):
        """Stop our own job, waiting or running, and wait until it has left the queue.

        Never raises, so that it cannot hide the error that led to it. Returns True if gone.
        """
        try:
            self.call("/queue", {"delete": [job]})
            self.call("/interrupt", {"prompt_id": job})
            for _ in range(wait):
                queue = self.call("/queue")
                jobs = queue.get("queue_running", []) + queue.get("queue_pending", [])
                if not any(job in entry for entry in jobs):
                    return True
                sleep(1)
        except Stage0Error:
            pass
        return False

    def download(self, outputs):
        """Fetch the files a finished job saved, as (filename, bytes) pairs."""
        found = [f for node in outputs.values() for files in node.values()
                 if isinstance(files, list) for f in files
                 if isinstance(f, dict) and f.get("filename")]
        return [(f["filename"], self.fetch("/view?" + urlencode(
            {k: f.get(k, "") for k in ("filename", "subfolder", "type")}), timeout=120))
            for f in found]

    def free(self):
        self.call("/free", {"unload_models": True, "free_memory": True})
