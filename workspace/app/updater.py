"""Looks on GitHub for a newer version and downloads its setup program.

An update is the newer setup program: it contains the whole program and is started with --update by
the desktop window. Nothing is ever installed without the user's click.
"""
import hashlib
import json
import os
import re

import httpx

from stage0.profiles import MANIFEST

from . import config

API = os.environ.get("WORKSHOP_GITHUB_API", "https://api.github.com")  # tests use another one
RAW = os.environ.get("WORKSHOP_GITHUB_RAW", "https://raw.githubusercontent.com")
REPO = re.compile(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+")
SCHEMA = 1   # the manifest layout this version understands
MAX_BYTES = 1_000_000


def numbers(version):
    return tuple(int(n) for n in re.findall(r"\d+", str(version))[:3])


def _media_sig(model):
    return (model.get("revision"), tuple(sorted((f.get("path"), f.get("sha256"))
                                                for f in model.get("files", ()) if isinstance(f, dict))))


def compare(local, remote):
    """What a newer manifest changes. An older or equal one changes nothing."""
    mine, theirs = local["app"]["version"], remote["app"]["version"]
    here = {m["id"]: m for m in local["models"]}
    there = {m["id"]: m for m in remote["models"]}
    here_media = {m["id"]: m for m in local.get("media_models", ())}
    there_media = {m["id"]: m for m in remote.get("media_models", ())}
    newer = numbers(theirs) > numbers(mine)
    keys = ("weights", "mmproj_weights")
    return {
        "version": mine, "newest": theirs, "newer": newer,
        "added": ([str(m["name"]) for i, m in there.items() if i not in here]
                  + [str(m["name"]) for i, m in there_media.items() if i not in here_media]) if newer else [],
        "changed": ([str(m["name"]) for i, m in there.items() if i in here and any(
            m.get(k) != here[i].get(k) for k in keys)]
            + [str(m["name"]) for i, m in there_media.items() if i in here_media
               and _media_sig(m) != _media_sig(here_media[i])]) if newer else [],
        "removed": ([str(m["name"]) for i, m in here.items() if i not in there]
                    + [str(m["name"]) for i, m in here_media.items() if i not in there_media]) if newer else []}


def setup_file():
    return config.HOME / "update" / json.loads(MANIFEST.read_text(encoding="utf-8"))["app"]["setup_file"]


def _client(transport):
    return httpx.AsyncClient(transport=transport, timeout=30, follow_redirects=True,
                             headers={"User-Agent": "LocalAIWorkshop"})


async def _json(client, url):
    r = await client.get(url)
    if r.status_code != 200:
        raise LookupError(f"GitHub answered with error {r.status_code}.")
    if len(r.content) > MAX_BYTES:
        raise ValueError("the file is too large")
    return r.json()


async def check(local=None, transport=None):
    """Compare this version with the newest release."""
    local = local or json.loads(MANIFEST.read_text(encoding="utf-8"))
    app = local["app"]
    repo, version = app.get("github_repo"), app["version"]
    if not repo:
        return {"version": version, "problem": "No GitHub address has been set for this program yet."}
    if not REPO.fullmatch(repo):
        return {"version": version, "problem": f"This is not a GitHub address: {repo}"}
    try:
        async with _client(transport) as client:
            release = await _json(client, f"{API}/repos/{repo}/releases/latest")
            tag = release["tag_name"]
            result = {"version": version, "newest": tag.lstrip("v"), "added": [], "changed": [],
                      "removed": [], "newer": numbers(tag) > numbers(version),
                      "address": f"https://github.com/{repo}/releases/latest", "setup": None}
            if not result["newer"]:
                return result
            if not re.fullmatch(r"v?[0-9.]{1,20}", tag):
                raise ValueError("unknown version name")
            remote = await _json(client, f"{RAW}/{repo}/{tag}/{app['manifest_path']}")
            if remote["schema_version"] <= SCHEMA:
                found = compare(local, remote)
                result.update({k: found[k] for k in ("added", "changed", "removed")})
        for a in release.get("assets", ()):
            digest = re.fullmatch(r"sha256:([0-9a-f]{64})", str(a.get("digest")))
            if a["name"] == app["setup_file"] and digest:
                result["setup"] = {"url": a["browser_download_url"], "sha256": digest.group(1),
                                   "bytes": int(a["size"])}
        return result
    except LookupError as e:
        return {"version": version, "problem": str(e)}
    except httpx.HTTPError:
        return {"version": version, "problem": "GitHub could not be reached."}
    except (ValueError, KeyError, TypeError, AttributeError):
        return {"version": version, "problem": "The version information on GitHub cannot be read."}


async def download(local=None, transport=None):
    """Fetch the newest setup program. Only a file with the checksum GitHub states is kept."""
    found = await check(local, transport)
    if found.get("problem"):
        return found
    if not found["newer"] or not found["setup"]:
        return {**found, "problem": "This version has no setup program to download."}
    path, wanted = setup_file(), found["setup"]
    path.parent.mkdir(parents=True, exist_ok=True)
    part, digest, size = path.with_suffix(".part"), hashlib.sha256(), 0
    try:
        async with _client(transport) as client, client.stream("GET", wanted["url"]) as r:
            if r.status_code != 200:
                return {**found, "problem": f"GitHub answered with error {r.status_code}."}
            with part.open("wb") as f:
                async for chunk in r.aiter_bytes():
                    size += len(chunk)
                    if size > wanted["bytes"]:
                        break
                    digest.update(chunk)
                    f.write(chunk)
        if size != wanted["bytes"] or digest.hexdigest() != wanted["sha256"]:
            return {**found, "problem": "The download was damaged and has been deleted. Try again."}
        part.replace(path)
    except httpx.HTTPError:
        return {**found, "problem": "GitHub could not be reached."}
    finally:
        part.unlink(missing_ok=True)
    return {**found, "ready": True, "file": str(path)}
