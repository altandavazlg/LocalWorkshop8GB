"""The Stage 0 measurements. Each returns a dict containing 'passed'."""
import platform
import statistics
import time
import uuid
from pathlib import Path

from . import system
from .clients import Stage0Error, require_local_model

MIN_TOKENS_PER_S = 15
NUM_CTX = 8192
NUM_PREDICT = 256
TARGET_PROMPT = 7400     # leaves room for the answer inside NUM_CTX
MIN_PROMPT = 6500        # below this it was not really an 8K test
MIN_ANSWER = 64          # shorter answers give unreliable speeds
TOLERANCE_MB = 256       # one cycle may sit this far above cycle 1
DRIFT_MB = 128           # slow upward creep allowed over the whole run
SETTLE_TIMEOUT_S = 30    # max seconds to wait for VRAM to return after unload
SETTLE_MIN_S = 10        # always wait this long, since releasing can start late
STABLE_READINGS = 5      # this many readings in a row, one per second...
STABLE_MB = 32           # ...must agree this closely to count as settled
GOAL_CYCLES = 20
MEDIA_LIMIT_S = {"image": 60, "video": 900}
CONTEXT_MB = 1500        # what idle servers may still hold after unloading


def preflight(ollama, comfy, root, read_gpu=system.read_gpu):
    result = {"os": platform.platform(), "python": platform.python_version(),
              "ram": system.ram_mb(), "disk_free_gb": system.disk_free_gb(root)}
    problems, notes = [], []
    try:
        result["gpu"] = read_gpu()
        if result["gpu"]["total_mb"] < 7500:
            problems.append("GPU has less than 8 GB of memory")
        if result["gpu"]["used_mb"] > CONTEXT_MB:
            notes.append(f"{result['gpu']['used_mb']} MB of VRAM is already in use; "
                         "free it before measuring")
    except Stage0Error as e:
        problems.append(str(e))
    try:
        result["ollama"] = ollama.version()
        result["models"] = ollama.models()
        if not any("qwen" in m["name"].lower() and "4b" in m["name"].lower()
                   for m in result["models"]):
            notes.append("No Qwen 4B found by name; check the model list")
    except Stage0Error as e:
        problems.append(f"Ollama: {e}")
    try:
        comfy.stats()
        result["comfyui"] = True
    except Stage0Error:
        result["comfyui"] = False
        notes.append("ComfyUI is not running; it is needed for handoff, image and video")
    if result["disk_free_gb"] < 100:
        notes.append("Less than the agreed 100 GB development budget is free")
    return {**result, "problems": problems, "notes": notes, "passed": not problems}


def filler(lines):
    # The unique first line stops Ollama from reusing its cache of an earlier prompt.
    text = [f"Run {uuid.uuid4().hex}"]
    text += [f"Record {i:04d}: the river carries cold water past the old stone mill."
             for i in range(lines)]
    return "\n".join(text) + "\nWrite a detailed 500-word story based on these records."


def text_speed(ollama, model, log, runs=3, num_ctx=NUM_CTX, read_used=system.used_mb,
               read_ram=system.ram_used_mb):
    require_local_model(model)
    target_prompt = TARGET_PROMPT if num_ctx == NUM_CTX else max(1000, num_ctx - 800)
    min_prompt = MIN_PROMPT if num_ctx == NUM_CTX else int(num_ctx * 0.79)
    step = f"speed:{model}" if num_ctx == NUM_CTX else f"speed:{model}:{num_ctx}"
    ollama.unload_all()
    before = read_used()
    rows = []
    try:
        with system.PeakSampler(read_used) as vram, system.PeakSampler(read_ram) as ram:
            # Tokens per line differ between models, so measure before filling the context.
            probe = ollama.generate(model, filler(100), num_ctx, 1)
            probe_tokens = probe.get("prompt_eval_count", 0)
            if probe_tokens <= 0:
                raise Stage0Error("Ollama did not report prompt_eval_count during context probe")
            lines = max(1, int(target_prompt / (probe_tokens / 100)))
            loaded = [{k: m.get(k) for k in ("name", "size", "size_vram")}
                      for m in ollama.loaded()]
            for n in range(1, runs + 1):
                t0 = time.monotonic()
                r = ollama.generate(model, filler(lines), num_ctx, NUM_PREDICT)
                wall_s = round(time.monotonic() - t0, 3)
                prompt_tokens = r.get("prompt_eval_count", 0)
                prompt_ns = r.get("prompt_eval_duration", 0)
                answer_tokens = r.get("eval_count", 0)
                eval_ns = r.get("eval_duration", 0)
                total_ns = r.get("total_duration", 0)
                row = {"run": n, "prompt_tokens": prompt_tokens,
                       "prompt_eval_s": round(prompt_ns / 1e9, 3) if prompt_ns > 0 else None,
                       "prompt_tokens_per_s": (round(prompt_tokens * 1e9 / prompt_ns, 2)
                                               if prompt_ns > 0 else None),
                       "answer_tokens": answer_tokens,
                       "tokens_per_s": round(answer_tokens * 1e9 / max(eval_ns, 1), 2),
                       "total_s": round(total_ns / 1e9, 3) if total_ns > 0 else wall_s}
                rows.append(row)
                log.event(step, "run", **row)
    finally:
        ollama.unload_all()
    valid = all(r["prompt_tokens"] >= min_prompt and r["answer_tokens"] >= MIN_ANSWER
                for r in rows)
    slowest = min(r["tokens_per_s"] for r in rows)
    offload_bytes = sum(max(0, (m.get("size") or 0) - (m.get("size_vram") or 0)) for m in loaded)
    ram_offload = offload_bytes > 0
    return {"model": model, "num_ctx": num_ctx, "runs": rows, "slowest_tokens_per_s": slowest,
            "valid_8k_test": valid, "loaded": loaded, "ram_offload_detected": ram_offload,
            "ram_offload_mb": round(offload_bytes / 2**20, 1),
            "vram_before_mb": before, "vram_peak_mb": vram.peak, "ram_peak_mb": ram.peak,
            "disk_free_gb": system.disk_free_gb("."),
            "passed": valid and slowest >= MIN_TOKENS_PER_S and vram.peak is not None}


def settle(read_used, target=None, timeout=SETTLE_TIMEOUT_S, sleep=time.sleep):
    """Wait until VRAM is steady (and at or below target, if given), or until the timeout.

    Every cycle uses this same rule. Stopping at the first reading below target would catch
    VRAM while it is still falling, and look like upward drift.
    """
    values = [read_used()]
    for second in range(1, timeout + 1):
        sleep(1)
        values.append(read_used())
        recent = values[-STABLE_READINGS:]
        if (second >= SETTLE_MIN_S and max(recent) - min(recent) <= STABLE_MB
                and (target is None or values[-1] <= target)):
            break
    return values[-1]


def drift_mb(values):
    """Median of the last quarter minus median of the first quarter."""
    n = max(1, len(values) // 4)
    return statistics.median(values[-n:]) - statistics.median(values[:n])


def handoff(ollama, comfy, model, workflow, log, cycles=20, num_ctx=NUM_CTX,
            read_used=system.used_mb, read_ram=system.ram_used_mb, sleep=time.sleep):
    """Ollama -> ComfyUI -> Ollama, checking unloaded and reloaded VRAM each cycle."""
    if cycles < 1:
        raise Stage0Error("cycles must be at least 1")
    require_local_model(model)
    ollama.unload_all()
    comfy.free()
    idle = settle(read_used, timeout=SETTLE_TIMEOUT_S, sleep=sleep)
    base, base_loaded, ends, loaded_ends, reason = None, None, [], [], None
    first_share, base_share, shares, offload = None, None, [], False

    def talk():
        if not ollama.generate(model, "Count from 1 to 20.", num_ctx, 64).get("eval_count"):
            raise Stage0Error("The model gave no answer")
        loaded_vram = read_used()
        # Ollama's own numbers show a model that was moved partly into system RAM. Total VRAM
        # cannot: it goes down in that case, which would look like an improvement.
        models = ollama.loaded()
        if not models:
            raise Stage0Error("Ollama does not list the model it just used")
        size = sum(m.get("size") or 0 for m in models) // 2**20
        share = sum(m.get("size_vram") or 0 for m in models) // 2**20
        ollama.unload_all()
        return loaded_vram, share, share < size

    try:
        with system.PeakSampler(read_used) as vram, system.PeakSampler(read_ram) as ram:
            for n in range(1, cycles + 1):
                limit = None if base is None else base + TOLERANCE_MB
                loaded_limit = None if base_loaded is None else base_loaded + TOLERANCE_MB
                _, share, partly = talk()
                offload = offload or partly
                if first_share is None:
                    first_share = share
                comfy.render(workflow, seed=n)
                comfy.free()
                after_comfy = settle(read_used, limit, timeout=SETTLE_TIMEOUT_S, sleep=sleep)
                loaded_vram, share, partly = talk()
                offload = offload or partly
                shares.append(share)
                end = settle(read_used, limit, timeout=SETTLE_TIMEOUT_S, sleep=sleep)
                ends.append(end)
                loaded_ends.append(loaded_vram)
                log.event("handoff", "cycle", cycle=n, after_comfy_mb=after_comfy,
                          loaded_mb=loaded_vram, model_vram_mb=share, end_mb=end)
                if base is None:
                    base, base_loaded, base_share = end, loaded_vram, share
                    if max(base, after_comfy) - idle > CONTEXT_MB:
                        reason = "VRAM was not released in cycle 1"
                    elif first_share - share > CONTEXT_MB:
                        reason = (f"after ComfyUI, {first_share - share} MB less of the model "
                                  "fits on the GPU")
                elif max(end, after_comfy) > limit:
                    reason = f"cycle {n} unloaded VRAM is more than {TOLERANCE_MB} MB above cycle 1"
                elif loaded_vram > loaded_limit:
                    reason = f"cycle {n} reloaded VRAM is more than {TOLERANCE_MB} MB above cycle 1"
                elif base_share - share > TOLERANCE_MB:
                    reason = (f"cycle {n}: {base_share - share} MB of the model moved from the "
                              "GPU to system RAM")
                if reason:
                    break
    finally:
        # Try both, so that one failing server does not leave the other one loaded.
        for clean in (ollama.unload_all, comfy.free):
            try:
                clean()
            except Stage0Error as e:
                log.event("handoff", "cleanup_error", error=str(e))
    drift = drift_mb(ends)
    loaded_drift = drift_mb(loaded_ends)
    worst_drift = max(drift, loaded_drift)
    if reason is None and worst_drift > DRIFT_MB:
        reason = f"VRAM crept up by {worst_drift} MB"
    if reason is None and vram.peak is None:
        reason = "peak VRAM was not recorded"
    return {"model": model, "num_ctx": num_ctx, "cycles_done": len(ends), "cycles_wanted": cycles,
            "idle_mb": idle, "cycle1_mb": base, "cycle1_loaded_mb": base_loaded,
            "end_mb": ends, "loaded_mb": loaded_ends, "drift_mb": drift,
            "loaded_drift_mb": loaded_drift, "vram_peak_mb": vram.peak,
            "model_vram_before_comfy_mb": first_share, "model_vram_mb": shares,
            "ram_offload_detected": offload,
            "ram_peak_mb": ram.peak, "disk_free_gb": system.disk_free_gb("."),
            "reason": reason,
            # A shorter run is useful as a trial but does not meet the 20-cycle goal.
            "meets_goal": reason is None and len(ends) >= GOAL_CYCLES, "passed": reason is None}


def media(comfy, ollama, name, kind, workflow, log, folder, inspect, runs=2, limit_s=None,
          read_used=system.used_mb, read_ram=system.ram_used_mb, sleep=time.sleep):
    """Time an image or video workflow. Run 1 is cold: the models are loaded from disk."""
    limit_s = limit_s or MEDIA_LIMIT_S[kind]
    ollama.unload_all()
    comfy.free()
    before = settle(read_used, sleep=sleep)
    folder.mkdir(parents=True, exist_ok=True)
    rows = []
    try:
        with system.PeakSampler(read_used) as vram, system.PeakSampler(read_ram) as ram:
            for n in range(1, runs + 1):
                t0 = time.monotonic()
                outputs = comfy.render(workflow, seed=100 + n, timeout=limit_s * 3)
                row = {"run": n, "seconds": round(time.monotonic() - t0, 1), "files": []}
                for filename, data in comfy.download(outputs):
                    path = folder / f"{name}-run{n}{Path(filename).suffix}"
                    path.write_bytes(data)
                    row["files"].append({"file": path.name, **inspect(path)})
                row["problems"] = media_problems(kind, row["files"])
                rows.append(row)
                log.event(f"{kind}:{name}", "run", **row)
    finally:
        comfy.free()
    slowest = max(r["seconds"] for r in rows)
    problems = [p for r in rows for p in r["problems"]]
    return {"name": name, "runs": rows, "slowest_s": slowest, "limit_s": limit_s,
            "vram_before_mb": before, "vram_peak_mb": vram.peak, "ram_peak_mb": ram.peak,
            "disk_free_gb": system.disk_free_gb("."), "problems": problems,
            "passed": not problems and slowest < limit_s and vram.peak is not None}


def media_problems(kind, files):
    """Check measured facts against the goal. Whether it looks good is for the user."""
    if len(files) != 1:
        return [f"expected one file, got {len(files)}"]
    f = files[0]
    if f.get("error"):
        return [f"cannot be decoded: {f['error']}"]
    problems = []
    if f["contrast"] < 5:
        problems.append("the picture is blank")
    if kind == "image" and (f["width"], f["height"]) != (1024, 1024):
        problems.append(f"size is {f['width']}x{f['height']}, not 1024x1024")
    if kind == "video":
        if min(f["width"], f["height"]) < 480:
            problems.append(f"size is {f['width']}x{f['height']}, below 480p")
        if not 3 <= f["seconds"] <= 5.1:  # 5 s clips have one extra frame
            problems.append(f"length is {f['seconds']} s, not 3-5 s")
        if f["motion"] < 0.5:
            problems.append("nothing moves")
    return problems
