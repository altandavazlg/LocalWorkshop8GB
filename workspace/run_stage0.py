"""Command line for Stage 0, for example: python workspace/run_stage0.py preflight"""
import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from stage0 import quality, reading, steps, tasks_b
from stage0.clients import ComfyUI, Ollama, Stage0Error
from stage0.profiles import profile
from stage0.runlog import RunLog

ROOT = Path(__file__).resolve().parent.parent
HOME = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "LocalAIWorkshop"
COMFY_PYTHON = HOME / "comfyui" / "ComfyUI_windows_portable" / "python_embeded" / "python.exe"


def handoff_step(model, cycles, tag=None):
    """Trials and full runs are recorded separately, so a trial cannot replace the real result."""
    return f"handoff:{model}" + (f":{tag}" if tag else "") + ("" if cycles >= steps.GOAL_CYCLES else ":trial")


def inspect(path):
    script = Path(__file__).resolve().parent / "stage0" / "inspect_media.py"
    try:
        out = subprocess.run([str(COMFY_PYTHON), str(script), str(path)], capture_output=True,
                             text=True, timeout=300, check=True).stdout
        return json.loads(out)
    except (OSError, subprocess.SubprocessError, ValueError) as e:
        raise Stage0Error(f"Could not inspect {path}: {e}") from e


def load_workflow(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def main(argv=None):
    p = argparse.ArgumentParser(description="Stage 0 measurements")
    p.add_argument("--out", default=str(ROOT / "logs" / "stage0"), help="folder for results")
    sub = p.add_subparsers(dest="step", required=True)
    sub.add_parser("preflight", help="check GPU, RAM, disk, Ollama and ComfyUI (read-only)")
    sub.add_parser("status", help="show the latest result of every step")
    sub.add_parser("reconcile", help="mark stale 'running' entries in state.json as aborted")
    s = sub.add_parser("speed", help="text speed at a given context length (default 8K)")
    s.add_argument("--model", required=True)
    s.add_argument("--ctx", type=int, default=steps.NUM_CTX)
    s.add_argument("--tag", help="optional suffix for state.json key (e.g. kvq8)")
    q = sub.add_parser("quality", help="ten fixed tasks from this project")
    q.add_argument("--model", required=True)
    q.add_argument("--think", choices=("default", "on", "off"), default="default")
    q.add_argument("--ctx", type=int, default=steps.NUM_CTX)
    q.add_argument("--temp", type=float, default=0.0)
    q.add_argument("--top-p", type=float, default=None)
    q.add_argument("--break-spiral", action="store_true")
    q.add_argument("--max-think", type=int, default=None,
                   help="stop runaway thinking after this many streamed chunks")
    q.add_argument("--recover-spiral", action="store_true")
    q.add_argument("--tag", help="optional suffix for state.json key and sample filename")
    q.add_argument("--set", choices=("a", "b"), default="a", help="b was never used for tuning")
    q.add_argument("--profile", action="store_true",
                   help="use the model's settings from stage0/profiles.py")
    c = sub.add_parser("recall", help="find facts in a long text")
    c.add_argument("--model", required=True)
    c.add_argument("--ctx", type=int, default=steps.NUM_CTX)
    c.add_argument("--rounds", type=int, default=3)
    i = sub.add_parser("injection", help="resist orders hidden in a document")
    i.add_argument("--model", required=True)
    h = sub.add_parser("handoff", help="Ollama/ComfyUI memory handoff cycles")
    h.add_argument("--model", required=True)
    h.add_argument("--workflow", required=True, help="ComfyUI workflow in API format")
    h.add_argument("--cycles", type=int, default=steps.GOAL_CYCLES)
    h.add_argument("--ctx", type=int, default=steps.NUM_CTX)
    h.add_argument("--tag", help="optional suffix for state.json key")
    for kind in ("image", "video"):
        m = sub.add_parser(kind, help=f"time and check a {kind} workflow")
        m.add_argument("--workflow", required=True, help="ComfyUI workflow in API format")
        m.add_argument("--runs", type=int, default=2)
    a = p.parse_args(argv)
    log = RunLog(a.out)
    samples = Path(a.out) / "samples"

    if a.step == "status":
        print(json.dumps(log.state(), indent=2))
        return 0
    if a.step == "reconcile":
        fixed = log.reconcile()
        print(json.dumps({"reconciled": fixed}, indent=2))
        return 0
    try:
        if a.step == "preflight":
            result = log.run("preflight", lambda: steps.preflight(Ollama(), ComfyUI(), ROOT))
        elif a.step == "speed":
            key = f"speed:{a.model}" + (f":{a.ctx}" if a.ctx != steps.NUM_CTX else "")
            if a.tag:
                key += f":{a.tag}"
            result = log.run(key, lambda: steps.text_speed(Ollama(), a.model, log, num_ctx=a.ctx))
        elif a.step == "quality":
            if a.profile:
                chosen = profile(a.model)
                a.think = {None: "default", True: "on", False: "off"}[chosen["think"]]
                a.max_think, a.recover_spiral = chosen["max_think"], bool(chosen["max_think"])
            if a.set == "b" or a.profile:
                a.tag = "-".join([a.tag] * bool(a.tag) + ["set-" + a.set]
                                 + ["profile"] * a.profile)
            think = {"default": None, "on": True, "off": False}[a.think]
            key = f"quality:{a.model}:{a.think}" + (f":{a.tag}" if a.tag else "")
            result = log.run(key, lambda: quality.run(
                Ollama(), a.model, log, samples, think, num_ctx=a.ctx, temperature=a.temp,
                top_p=a.top_p, break_spiral=a.break_spiral, max_think_chunks=a.max_think,
                recover_spiral=a.recover_spiral, tag=a.tag,
                tasks=tasks_b.TASKS_B if a.set == "b" else quality.TASKS))
        elif a.step == "recall":
            key = f"recall:{a.model}:{a.ctx}" + (f":{a.rounds}-rounds" if a.rounds != 3 else "")
            result = log.run(key, lambda: reading.recall(
                Ollama(), a.model, log, a.ctx, profile(a.model), a.rounds))
        elif a.step == "injection":
            result = log.run(f"injection:{a.model}", lambda: reading.injection(
                Ollama(), a.model, log, profile(a.model)))
        elif a.step == "handoff":
            workflow = load_workflow(a.workflow)
            result = log.run(handoff_step(a.model, a.cycles, a.tag), lambda: steps.handoff(
                Ollama(), ComfyUI(), a.model, workflow, log, a.cycles, num_ctx=a.ctx))
        else:
            workflow, name = load_workflow(a.workflow), Path(a.workflow).stem
            result = log.run(f"{a.step}:{name}", lambda: steps.media(
                ComfyUI(), Ollama(), name, a.step, workflow, log, samples, inspect, a.runs))
    except (Stage0Error, OSError, ValueError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
