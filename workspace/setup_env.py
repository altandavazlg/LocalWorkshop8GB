"""Checks a computer for Local AI Workshop and installs what is missing.

setup_workshop.cmd                      check only, changes nothing
setup_workshop.cmd --install            Everything needed, and the optional models selected by default
setup_workshop.cmd --install --core-only  Python environments and required core models only
setup_workshop.cmd --install --all      also every optional model
setup_workshop.cmd --install --no-media without pictures and videos (saves 26 GB)
setup_workshop.cmd --model ID           one model from the manifest
setup_workshop.cmd --choose ID,ID       the program and exactly these models
setup_workshop.cmd --remove ID,ID       deletes these models
setup_workshop.cmd --json               the check, for other programs

--progress adds lines starting with @@ for the setup window (desktop/Setup.cs).

What to install is read from workspace/manifest.json. Steps that are already done are skipped, so
it can simply be run again after an update or an interruption. Standard library only.
"""
import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parent
sys.path.insert(0, str(WORKSPACE))
from app import graphics, local_ollama  # noqa: E402

MANIFEST = Path(os.environ.get("WORKSHOP_MANIFEST", WORKSPACE / "manifest.json"))
HOME = local_ollama.HOME
ENVS = {"app": ("requirements.txt", "import fastapi, uvicorn, httpx, websockets"),
        "pdf": ("requirements-pdf.txt", "import docling, pypdfium2")}


COMFY = "ComfyUI_windows_portable"


PROGRESS = False


class SetupError(Exception):
    pass


def report_line(**event):
    if PROGRESS:
        print("@@" + json.dumps(event), flush=True)


def bar(name, done, total):
    """Progress of one download."""
    if PROGRESS:
        report_line(name=name, done=done, total=total)
    else:
        print(f"\r  {name}: {done / 1e9:.2f} of {total / 1e9:.2f} GB", end="", flush=True)


def run(command, **more):
    """Run a helper program. Its messages go to a log, because a window cannot show them."""
    if not PROGRESS:
        return subprocess.run(command, **more).returncode
    log = HOME / "logs" / "setup.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "ab") as out:
        return subprocess.run(command, stdin=subprocess.DEVNULL, stdout=out, stderr=out,
                              **more).returncode


def env_python(name):
    return HOME / name / "env" / "Scripts" / "python.exe"


def find_uv():
    places = [shutil.which("uv"), HOME / "tools" / "uv" / "uv.exe",
              Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft/WinGet/Links/uv.exe"]
    return next((Path(p) for p in places if p and Path(p).is_file()), None)


def numbers(version):
    return tuple(int(n) for n in re.findall(r"\d+", version or "")[:3])


# models

def tags(model):
    """The Ollama names a model needs: for text, and with the image part."""
    return [t for t in dict.fromkeys((model["text_model"], model.get("vision_model"))) if t]


def installed_weights(tag):
    """Start of the weights' hash, "" if it cannot be told, None if the model is missing."""
    shown = local_ollama.call("/api/show", {"model": tag}, 20)
    if shown is None:
        return None
    found = re.search(r"^FROM .*sha256-(\w{12})", shown.get("modelfile", ""), re.M)
    return found.group(1) if found else ""


def model_state(model):
    found = {t: installed_weights(t) for t in tags(model)}
    missing = [t for t, w in found.items() if w is None]
    if missing:
        return "missing: " + ", ".join(missing)
    return "installed" if set(found.values()) == {model["weights"]} else "differs from the tested file"


def ollama(*args):
    host = local_ollama.URL.removeprefix("http://")
    if run([str(local_ollama.find()), *args], env={**os.environ, "OLLAMA_HOST": host}):
        raise SetupError(f"Ollama failed: ollama {' '.join(args)}")


def create(tag, modelfile):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "Modelfile"
        path.write_text(modelfile, encoding="utf-8")
        ollama("create", tag, "-f", str(path))


def pull(tag):
    """Fetch a model from Ollama's library. Ollama itself continues a partial download."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    request = urllib.request.Request(local_ollama.URL + "/api/pull",
                                     json.dumps({"model": tag}).encode())
    problem = "the connection was lost"
    for _ in range(8):
        try:
            with opener.open(request, timeout=600) as r:
                sizes, shown = {}, 0
                for line in r:
                    row = json.loads(line)
                    if "error" in row:
                        problem = row["error"]
                        break
                    if row.get("status") == "success":
                        print()
                        return
                    if row.get("total"):
                        sizes[row.get("digest")] = (row.get("completed", 0), row["total"])
                        done = sum(d for d, _ in sizes.values())
                        if abs(done - shown) > 20e6:
                            shown = done
                            bar(tag, done, sum(t for _, t in sizes.values()))
        except (OSError, ValueError) as e:
            problem = str(e)
    raise SetupError(f"{tag} could not be downloaded: {problem}")


def text_only(modelfile):
    """The same model without its image part, which is the second FROM line (M13)."""
    lines, seen = [], 0
    for line in modelfile.splitlines():
        seen += line.startswith("FROM ")
        if not line.startswith("#") and not (line.startswith("FROM ") and seen > 1):
            lines.append(line)
    if seen != 2:
        raise SetupError(f"Expected a model with one image part, found {seen} FROM lines")
    return "\n".join(lines) + "\n"


def sha256(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def download(url, path, expected):
    """Fetch a large file. Continues a partial one, and accepts only the expected content."""
    part = path.with_name(path.name + ".part")
    for attempt in range(8):
        have = part.stat().st_size if part.exists() else 0
        request = urllib.request.Request(url, headers={
            "User-Agent": "LocalAIWorkshop", **({"Range": f"bytes={have}-"} if have else {})})
        try:
            with urllib.request.urlopen(request, timeout=60) as r:
                more = have and r.status == 206
                have = have if more else 0
                total = have + int(r.headers.get("Content-Length") or 0)
                with open(part, "ab" if more else "wb") as f:
                    while chunk := r.read(1 << 22):
                        f.write(chunk)
                        have += len(chunk)
                        bar(path.name, have, total)
            if have >= total:
                break
        except urllib.error.HTTPError as e:
            if e.code == 416:  # nothing is left to fetch
                break
            if e.code < 500:
                raise SetupError(f"{url}: HTTP {e.code}") from e
        except OSError as e:
            print(f"\n  Connection lost ({e}), trying again")
    else:
        raise SetupError(f"{path.name} could not be downloaded. Run this again to continue.")
    print("\n  Checking the file")
    if sha256(part) != expected:
        part.unlink()
        raise SetupError(f"{path.name} is not the file that was tested, so it was deleted")
    part.replace(path)


def selected_models(manifest, *, install=False, all_models=False, core_only=False, only=()):
    """Which models from the manifest should be installed for the given flags."""
    only = set(only)
    chosen = []
    for m in manifest["models"]:
        want = m["id"] in only
        if install:
            if all_models:
                want = True
            elif core_only:
                want = want or not m["optional"]
            else:
                want = want or not m["optional"] or bool(m.get("default_install"))
        if want:
            chosen.append(m)
    return chosen


def install_model(model, folder=None):
    source, state = model["source"], model_state(model)
    if state == "installed":
        print(f"{model['name']}: already installed")
        return
    print(f"{model['name']}: installing (was {state})")
    if model.get("optional"):
        print(f"  Note: optional model (license: {model.get('license', 'unknown')}). "
              "Skip optional models with --core-only.")
    text, vision = model["text_model"], model.get("vision_model")
    if source["type"] in ("ollama", "ollama_split_text"):
        pull(source["ollama_pull"])
        if source["type"] == "ollama_split_text":
            shown = local_ollama.call("/api/show", {"model": source["ollama_pull"]}, 20) or {}
            create(text, text_only(shown.get("modelfile", "")))
    elif source["type"] == "huggingface_gguf":
        folder = folder or HOME / "downloads"
        folder.mkdir(parents=True, exist_ok=True)
        files = []
        for kind in ("weights", "mmproj"):
            if source.get(kind + "_file"):
                path = folder / source[kind + "_file"]
                if not path.exists() or sha256(path) != source[kind + "_sha256"]:
                    base = source.get("base_url", "https://huggingface.co")
                    download(f"{base}/{source['repo']}/resolve/{source['revision']}/{path.name}",
                             path, source[kind + "_sha256"])
                files.append(path)
        create(text, f"FROM {files[0]}\n")
        if vision and len(files) > 1:
            create(vision, "".join(f"FROM {f}\n" for f in files))
        for f in files:
            f.unlink()  # Ollama has its own copy now
    else:
        raise SetupError(f"Unknown source type: {source['type']}")
    if (state := model_state(model)) != "installed":
        print(f"  Warning: {model['name']}: {state}. The measured figures may not apply.")


def remove_models(manifest, ids):
    """Delete models the user no longer wants. Files that another installed model uses are kept."""
    keep = [m for m in manifest["models"] if m["id"] not in ids and model_state(m) == "installed"]
    kept = {t for m in keep for t in tags(m)}
    for m in manifest["models"]:
        for tag in tags(m) if m["id"] in ids else ():
            if tag not in kept and installed_weights(tag) is not None:
                ollama("rm", tag)
                print(f"{tag}: deleted")
    kept = {f["path"] for m in manifest["media_models"] if m["id"] not in ids
            and all((HOME / "models" / x["path"]).is_file() for x in m["files"]) for f in m["files"]}
    sums, changed = media_sums(), False
    for m in manifest["media_models"]:
        for f in m["files"] if m["id"] in ids else ():
            if f["path"] not in kept:
                (HOME / "models" / f["path"]).unlink(missing_ok=True)
                if f["path"] in sums:
                    sums.pop(f["path"], None)
                    changed = True
        if m["id"] in ids:
            print(f"{m['name']}: deleted")
    if changed and (HOME / "models" / "files.json").is_file():
        (HOME / "models" / "files.json").write_text(json.dumps(sums, indent=1), encoding="utf-8")


# Ollama

def ollama_problem(manifest, version):
    """Why the Ollama on this computer cannot be used, or None."""
    wanted = manifest["runtime"]["ollama_min_version"]
    if not local_ollama.find():
        return "Ollama is missing"
    if version and numbers(version) < numbers(wanted):
        return f"Ollama {version} is older than the tested version {wanted}"
    return None


def install_ollama(wanted):
    """An own copy without installer, tray icon or administrator rights."""
    archive, new = HOME / "downloads" / "ollama.zip", HOME / "ollama-new"
    archive.parent.mkdir(parents=True, exist_ok=True)
    if not archive.exists() or sha256(archive) != wanted["sha256"]:
        download(wanted["url"], archive, wanted["sha256"])
    print("  Unpacking")
    shutil.rmtree(new, ignore_errors=True)
    with zipfile.ZipFile(archive) as z:
        z.extractall(new)
    if not (new / "ollama.exe").is_file():
        raise SetupError("The Ollama archive has an unknown layout")
    shutil.rmtree(local_ollama.OWN.parent, ignore_errors=True)
    new.replace(local_ollama.OWN.parent)
    archive.unlink()


# pictures and videos

def comfy_version():
    try:
        text = (HOME / "comfyui" / COMFY / "ComfyUI" / "comfyui_version.py").read_text("utf-8")
        return re.search(r'__version__ = "([^"]+)"', text).group(1)
    except (OSError, AttributeError):
        return None


# ComfyUI on AMD cards. Its ready-made package for AMD lacks the RX 6000 cards, so this follows its
# instructions for a manual installation: the source, and AMD's packages with the part for this chip.

def amd_packages(chip):
    """The locked list without the packages of other chips."""
    shared = {"gfx1100": "gfx110x", "gfx1101": "gfx110x", "gfx1102": "gfx110x",
              "gfx1200": "gfx12-0", "gfx1201": "gfx12-0"}.get(chip)
    lines, keep = [], True
    for line in (WORKSPACE / "app" / "requirements-amd.txt").read_text("utf-8").splitlines():
        if name := re.match(r"([a-z0-9][a-z0-9.-]*)==", line):
            other = re.search(r"-device-(gfx.+)$", name.group(1))
            keep = not other or other.group(1) in (chip, shared)
        if keep:
            lines.append(line)
    return "\n".join(lines) + "\n"


def split_packages(text, name):
    """Two lists: everything but one package, and that package."""
    rest, one, here = [], [], False
    for line in text.splitlines():
        if re.match(r"[a-z0-9]", line):
            here = line.startswith(name + "==")
        (one if here else rest).append(line)
    return "\n".join(rest) + "\n", "\n".join(one) + "\n"


def remove_long_paths(folder, limit=240):
    """Copies of licenses deep inside PyTorch. Windows' usual functions could not delete them later, so
    uninstalling would fail."""
    for place, _, files in os.walk("\\\\?\\" + str(folder.resolve())):
        for name in files:
            path = os.path.join(place, name)
            if len(path) - 4 > limit and "dist-info" in path:
                os.unlink(path)
                here = place
                while len(here) - 4 > limit - 60 and not os.listdir(here):
                    os.rmdir(here)
                    here = os.path.dirname(here)


def amd_stamp(wanted, chip):
    return f"{wanted['version']} {chip} {hashlib.sha256(amd_packages(chip).encode()).hexdigest()}"


def comfy_ready(runtime, gpu):
    """Is the right ComfyUI for this graphics card installed?"""
    ready = HOME / "comfyui" / "amd" / "ready.txt"
    if gpu and gpu["maker"] == "amd":
        return bool(gpu["chip"]) and ready.is_file() and (
            ready.read_text("utf-8") == amd_stamp(runtime["comfyui_amd"], gpu["chip"]))
    return not ready.is_file() and comfy_version() == runtime["comfyui"]["version"]


def install_comfyui_amd(wanted, chip, python_version):
    home, uv = HOME / "comfyui" / "amd", find_uv()
    if not uv:
        raise SetupError("uv is missing. Install it with: winget install --id astral-sh.uv -e")
    print(f"ComfyUI {wanted['version']} for AMD ({chip}): installing")
    ready = home / "ready.txt"
    ready.unlink(missing_ok=True)
    archive = HOME / "downloads" / f"comfyui-{wanted['version']}.zip"
    archive.parent.mkdir(parents=True, exist_ok=True)
    if not archive.exists() or sha256(archive) != wanted["sha256"]:
        download(wanted["url"], archive, wanted["sha256"])
    new = home / "new"
    shutil.rmtree(new, ignore_errors=True)
    with zipfile.ZipFile(archive) as z:
        z.extractall(new)
    source = next(new.iterdir())
    if not (source / "main.py").is_file():
        raise SetupError("The ComfyUI archive has an unknown layout")
    shutil.rmtree(home / "ComfyUI", ignore_errors=True)
    source.replace(home / "ComfyUI")
    shutil.rmtree(new, ignore_errors=True)
    env, folder = uv_env(), home / "env"
    python = folder / "Scripts" / "python.exe"
    print("  Packages from AMD and others, about 2 GB. This takes a while")
    if run([str(uv), "venv", "--clear", "--seed", "--python", python_version, str(folder)], env=env):
        raise SetupError("Python could not be installed. Is the internet connection working?")
    # uv can handle paths of more than 260 characters, which PyTorch has with a long user name. But uv 0.14
    # refuses one package of AMD ("amdclang++" as the name of a tool), so pip installs that one.
    most, one = split_packages(amd_packages(chip), "rocm-sdk-core")
    # Only finished packages with the listed checksum. "rocm" is AMD's small connecting package, which
    # exists only as source.
    for name, text, tool in (
            ("packages.txt", most, [str(uv), "pip", "install", "--python", str(python), "--no-cache",
                                    "--no-binary", "rocm", "--index", wanted["packages"],
                                    "--default-index", "https://pypi.org/simple"]),
            ("package-pip.txt", one, [str(python), "-I", "-m", "pip", "install", "--no-input",
                                      "--disable-pip-version-check", "--no-cache-dir",
                                      "--progress-bar", "off", "--index-url", wanted["packages"]])):
        listed = home / name
        listed.write_text(text, encoding="utf-8")
        failed = run([*tool, "--require-hashes", "--no-deps", "--only-binary", ":all:", "-r", str(listed)], env=env)
        remove_long_paths(folder)
        if failed:
            raise SetupError("The packages for AMD cards could not be installed. Details are in "
                             f"{HOME / 'logs' / 'setup.log'}")
    ready.write_text(amd_stamp(wanted, chip), encoding="utf-8")
    archive.unlink()


def install_comfyui(wanted):
    have, home = comfy_version(), HOME / "comfyui"
    (home / "amd" / "ready.txt").unlink(missing_ok=True)  # the card was changed
    if have == wanted["version"]:
        return
    print(f"ComfyUI {wanted['version']}: installing")
    archive, new = HOME / "downloads" / wanted["url"].rsplit("/", 1)[1], home / "new"
    archive.parent.mkdir(parents=True, exist_ok=True)
    if not archive.exists() or sha256(archive) != wanted["sha256"]:
        download(wanted["url"], archive, wanted["sha256"])
    shutil.rmtree(new, ignore_errors=True)
    new.mkdir(parents=True)
    print("  Unpacking, this takes a few minutes")
    # Windows' own tar can read this kind of archive, so no other program is needed
    tar = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "tar.exe"
    if run([str(tar), "-xf", str(archive), "-C", str(new)]):
        raise SetupError("The ComfyUI archive could not be unpacked")
    if not (new / COMFY / "python_embeded" / "python.exe").is_file():
        raise SetupError("The ComfyUI archive has an unknown layout")
    if have:
        shutil.rmtree(home / COMFY)  # a program folder only: models and results are elsewhere
    (new / COMFY).replace(home / COMFY)
    shutil.rmtree(new, ignore_errors=True)
    archive.unlink()


def media_sums():
    """What was downloaded, so that a changed file of the same size is noticed after an update."""
    try:
        return json.loads((HOME / "models" / "files.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_media_sums(more):
    (HOME / "models" / "files.json").write_text(
        json.dumps({**media_sums(), **more}, indent=1), encoding="utf-8")


def note_media(manifest):
    """Files from before there was a list. Every setup checks this before the program is replaced, so
    a later version can tell that its file is another one, even if the size is the same."""
    known = media_sums()
    found = {f["path"]: f["sha256"] for m in manifest["media_models"] for f in m["files"]
             if f["path"] not in known and media_ready(f)}
    if found:
        save_media_sums(found)


def media_ready(f):
    """By size: checksums of 20 GB would take minutes. They are checked after a download."""
    path = HOME / "models" / f["path"]
    return (path.is_file() and path.stat().st_size == f["bytes"]
            and media_sums().get(f["path"], f["sha256"]) == f["sha256"])


def media_state(model):
    missing = [f["path"] for f in model["files"] if not media_ready(f)]
    return "missing: " + ", ".join(Path(p).name for p in missing) if missing else "installed"


def install_media(model):
    if media_state(model) == "installed":
        print(f"{model['name']}: already installed")
        return
    print(f"{model['name']}: installing")
    for f in model["files"]:
        path = HOME / "models" / f["path"]
        if media_ready(f):
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        source = {**model, **f}  # a file can come from another place than the rest
        base, folder = source.get("base_url", "https://huggingface.co"), source.get("repo_folder")
        download(f"{base}/{source['repo']}/resolve/{source['revision']}/{folder + '/' if folder else ''}"
                 f"{source.get('repo_path', f['path'])}", path, f["sha256"])
        save_media_sums({f["path"]: f["sha256"]})


# Python environments

def requirements(name):
    return (WORKSPACE / "app" / ENVS[name][0]).read_bytes()


def env_ready(name):
    """Ready also means: made from today's list of packages. An update may have changed it."""
    python, stamp = env_python(name), HOME / name / "requirements.txt"
    if stamp.is_file() and stamp.read_bytes() != requirements(name):
        return False
    return python.is_file() and subprocess.run(
        [str(python), "-I", "-c", ENVS[name][1]], capture_output=True).returncode == 0


def uv_env():
    return {**os.environ, "UV_PYTHON_INSTALL_DIR": str(HOME / "tools" / "python"),
            "UV_CACHE_DIR": str(HOME / "tools" / "uv-cache")}


def install_env(name, python_version):
    uv, folder = find_uv(), HOME / name / "env"
    if not uv:
        raise SetupError("uv is missing. Install it with: winget install --id astral-sh.uv -e")
    env = uv_env()
    print(f"Python environment for the {name} part: installing")
    python = env_python(name)
    if not python.is_file():
        folder.parent.mkdir(parents=True, exist_ok=True)
        if run([str(uv), "venv", "--clear", "--python", python_version, str(folder)], env=env):
            raise SetupError("Python could not be installed. Is the internet connection working?")
    if run([str(uv), "pip", "install", "--python", str(python), "-r",
            str(WORKSPACE / "app" / ENVS[name][0])], env=env):
        raise SetupError(f"The packages for the {name} part could not be installed")
    (HOME / name / "requirements.txt").write_bytes(requirements(name))


def prepare_pdf():
    """The layout tool fetches its own models once. After that it is kept offline."""
    print("Models of the PDF layout tool")
    if run([str(env_python("pdf")), "-I", str(WORKSPACE / "app" / "pdf_worker.py"), "--prepare"]):
        raise SetupError("The PDF tool could not be prepared")


# check

def check(manifest, media=True):
    app, gpu, note = manifest["app"], graphics.read(), None
    exe, version = local_ollama.find(), local_ollama.version()
    free = round(shutil.disk_usage(HOME if HOME.exists() else Path.home()).free / 1e9, 1)
    envs = {name: env_ready(name) for name in ENVS}
    models = [{"id": m["id"], "name": m["name"], "optional": m["optional"],
               "default_install": bool(m.get("default_install", not m["optional"])),
               "download_gb": m["download_gb"], "good_for": m["good_for"], "license": m["license"],
               "kind": "text", "state": model_state(m) if version else "unknown, Ollama is not running"}
              for m in manifest["models"]]
    problems = []
    if not gpu:
        problems.append("No NVIDIA or AMD graphics card was found. The program needs one.")
    elif gpu["total_mb"] < app["min_vram_gb"] * 1024 * 0.95:
        problems.append(f"The graphics card has {gpu['total_mb']} MB. The program was made for "
                        f"{app['min_vram_gb']} GB and may be slow or fail.")
    if gpu and gpu["maker"] == "amd":
        note = "AMD cards are new in this program and still being tested."
        if not gpu["chip"]:
            media = False
            note += " Pictures and videos need an RX 6000, 7000 or 9000 card, so only chat may work here."
    if trouble := ollama_problem(manifest, version):
        problems.append(f"{trouble}. Run: setup_workshop.cmd --install")
    problems += [f"The Python environment for the {n} part is missing. Run: setup_workshop.cmd "
                 "--install" for n, ok in envs.items() if not ok]
    if not (WORKSPACE / "ui" / "dist" / "index.html").is_file():
        problems.append("The interface (workspace/ui/dist) is missing. Download the program again.")
    comfy_key = "comfyui_amd" if gpu and gpu["maker"] == "amd" else "comfyui"
    wanted = manifest["runtime"][comfy_key]["version"]
    comfy = wanted if comfy_ready(manifest["runtime"], gpu) else None
    note_media(manifest)
    pictures = [{"id": m["id"], "name": m["name"], "optional": m.get("optional", False) or not media,
                 "default_install": media and bool(m.get("default_install", not m.get("optional"))),
                 "download_gb": m["download_gb"], "good_for": m["good_for"], "license": m["license"],
                 "kind": m["kind"], "state": media_state(m)} for m in manifest["media_models"]]
    if media and not comfy:
        other = comfy_version()
        problems.append(f"ComfyUI {wanted} for pictures and videos is missing"
                        + (f" (found {other})" if other and other != wanted else "")
                        + ". Run: setup_workshop.cmd --install")
    absent = [m for m in models + pictures if m["state"].startswith("missing") and not m["optional"]]
    if absent:
        need = sum(m["download_gb"] for m in absent)
        problems.append(f"{len(absent)} core models are missing ({need:.0f} GB). Run: "
                        "setup_workshop.cmd --install")
        if free < need * 2:  # a download and Ollama's copy exist at the same time
            problems.append(f"Only {free} GB of disk space is free.")
    return {"version": app["version"], "windows": platform.platform(), "gpu": gpu,
            "disk_free_gb": free, "ollama": version or ("installed" if exe else None),
            "environments": envs, "comfyui": comfy, "models": models,
            "media": pictures, "problems": problems, "note": note, "ready": not problems}


def show(report):
    gpu = report["gpu"]
    print(f"\nLocal AI Workshop {report['version']}")
    print(f"  Graphics card  {gpu['name']}, {gpu['total_mb']} MB" if gpu else "  Graphics card  none")
    print(f"  Free disk      {report['disk_free_gb']} GB")
    print(f"  Ollama         {report['ollama'] or 'missing'}")
    for name, ok in report["environments"].items():
        print(f"  Python, {name}    {'ready' if ok else 'missing'}")
    print(f"  ComfyUI        {report['comfyui'] or 'missing'}")
    print("  Models")
    for m in report["models"] + report["media"]:
        tag = (" (optional, selected by default)" if m["optional"] and m.get("default_install")
               else " (optional)" if m["optional"] else "")
        print(f"    {m['name']}{tag}: {m['state']}")
    if report["note"]:
        print(f"\n{report['note']}")
    if report["problems"]:
        print("\nTo do:")
        for p in report["problems"]:
            print(f"  - {p}")
    else:
        print("\nReady. Start the program with start_workshop.cmd")


def steps(manifest, models, pictures, basics):
    """(name, work) of everything that is still to do. Finished steps are left out."""
    todo, runtime = [], manifest["runtime"]
    if basics:
        for name in ENVS:
            if not env_ready(name):
                def make(name=name):
                    install_env(name, runtime["python_version"])
                    if name == "pdf":
                        prepare_pdf()
                todo.append((f"Python packages, {'program' if name == 'app' else 'PDF reader'}", make))
    todo += [(m["name"], lambda m=m: install_model(m)) for m in models if model_state(m) != "installed"]
    gpu = graphics.read() if pictures else None
    if pictures and not comfy_ready(runtime, gpu):
        if not gpu or gpu["maker"] != "amd":
            todo.append(("ComfyUI", lambda: install_comfyui(runtime["comfyui"])))
        elif gpu["chip"]:
            todo.append(("ComfyUI for AMD", lambda: install_comfyui_amd(
                runtime["comfyui_amd"], gpu["chip"], runtime["python_version"])))
        else:
            raise SetupError(f"Pictures and videos do not work with this card ({gpu['name']}). "
                             "Go back and untick them. Chat may work.")
    todo += [(m["name"], lambda m=m: install_media(m)) for m in pictures
             if media_state(m) != "installed"]
    return todo


def main(argv=None):
    global PROGRESS
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--install", action="store_true")
    p.add_argument("--all", action="store_true")
    p.add_argument("--core-only", action="store_true")
    p.add_argument("--no-media", action="store_true")
    p.add_argument("--model", action="append", default=[])
    p.add_argument("--choose", default=None)
    p.add_argument("--remove", default="")
    p.add_argument("--json", action="store_true")
    p.add_argument("--progress", action="store_true")
    a = p.parse_args(argv)
    if a.all and a.core_only:
        p.error("--all and --core-only cannot be used together")
    PROGRESS = a.progress
    manifest, started = json.loads(MANIFEST.read_text(encoding="utf-8")), None
    settings, log = manifest["runtime"]["ollama_env"], HOME / "logs" / "ollama.log"
    remove = [i for i in a.remove.split(",") if i]
    only = a.model + [i for i in (a.choose or "").split(",") if i]
    unknown = {*only, *remove} - {m["id"] for m in manifest["models"] + manifest["media_models"]}
    if unknown:
        p.error(f"not in the manifest: {', '.join(unknown)}")
    basics = a.install or a.choose is not None
    try:
        if local_ollama.find():
            started = local_ollama.ensure(settings, log)
        if (basics or only) and (trouble := ollama_problem(manifest, local_ollama.version())):
            print(f"{trouble}: adding a copy for this program")
            report_line(step="Ollama", number=1, of=2)
            if started:
                started.terminate()
                started.wait()
            install_ollama(manifest["runtime"]["ollama"])
            started = local_ollama.ensure(settings, log)
        if remove:
            remove_models(manifest, remove)
        if basics or only:
            models = selected_models(manifest, install=a.install, all_models=a.all,
                                     core_only=a.core_only, only=only)
            pictures = [m for m in manifest["media_models"]
                        if m["id"] in only or a.install and not a.no_media and (
                            a.all or not m.get("optional") or m.get("default_install") and not a.core_only)]
            todo = steps(manifest, models, pictures, basics)
            for number, (name, work) in enumerate(todo, 1):
                report_line(step=name, number=number, of=len(todo))
                work()
        report = check(manifest, not a.no_media)
        if a.progress:
            report_line(report=report)
        elif a.json:
            print(json.dumps(report, indent=2))
        else:
            show(report)
        return 0 if report["ready"] or a.progress else 1
    except (SetupError, RuntimeError, OSError, subprocess.CalledProcessError) as e:
        report_line(problem=str(e))
        print(f"\nSetup stopped: {e}\nRun it again to continue where it stopped.", file=sys.stderr)
        return 2
    finally:
        if started:
            started.terminate()


if __name__ == "__main__":
    sys.exit(main())
