"""The web server. It answers this computer only, and only the program's own page."""
import asyncio
import contextlib
import json
import re
import shutil
import time
from urllib.parse import quote
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from stage0 import system

from . import catalog, config, graphics, media, prompts, report, search, updater
from .db import DB, new_id
from .engine import PDF_READERS, Busy, Engine
from .ollama import ModelError, Ollama

CSP = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' blob: data:; media-src 'self'; connect-src 'self'; font-src 'self'; base-uri 'none'; "
       "form-action 'none'; frame-ancestors 'none'")


class ModelOptions(BaseModel):
    think: Literal["auto", "on", "off"] = "auto"
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    ctx: Literal[8192, 16384, 32768, 65536] | None = None


class NewMessage(BaseModel):
    text: str = Field(min_length=1, max_length=config.MAX_MESSAGE_CHARS)
    model: str = Field(max_length=200)
    options: ModelOptions | None = None


class NewDiscussion(BaseModel):
    text: str = Field(min_length=1, max_length=config.MAX_MESSAGE_CHARS)
    models: list[str] = Field(min_length=2, max_length=8)
    rounds: int = Field(default=1, ge=0, le=5)
    critic: str | None = Field(default=None, max_length=200)
    closer: str | None = Field(default=None, max_length=200)
    make: Literal["image", "video"] | None = None
    options: ModelOptions | None = None


class Retry(BaseModel):
    model: str | None = Field(default=None, max_length=200)
    options: ModelOptions | None = None


class MediaSettings(BaseModel):
    model: str | None = Field(default=None, max_length=100)
    size: str | None = Field(default=None, max_length=40)
    seconds: int | None = None
    steps: int | None = None
    seed: int | None = Field(default=None, ge=0, le=media.MAX_SEED)
    source: str | None = Field(default=None, max_length=40)


class NewMedia(MediaSettings):
    kind: Literal["image", "video"]
    text: str = Field(min_length=1, max_length=media.MAX_PROMPT)
    writer: str | None = Field(default=None, max_length=200)
    options: ModelOptions | None = None


class MakeMedia(MediaSettings):
    prompt: str = Field(min_length=1, max_length=media.MAX_PROMPT)


class Clip(BaseModel):
    id: int
    start: float = Field(default=0, ge=0, le=3600)
    end: float | None = Field(default=None, ge=0, le=3600)


class Join(BaseModel):
    clips: list[Clip] = Field(min_length=1, max_length=60)
    fade: float = Field(default=0, ge=0, le=2)


class NewConversation(BaseModel):
    project_id: str | None = Field(default=None, max_length=40)


class NewProject(BaseModel):
    title: str = Field(min_length=1, max_length=120)


class ConversationChange(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=120)
    pinned: bool | None = None
    project_id: str | None = Field(default=None, max_length=40)  # "" takes it out of its project


class Export(BaseModel):
    format: Literal["docx", "pdf"]


class Settings(BaseModel):
    name_chats: bool | None = None
    keep_summary: bool | None = None
    improve_prompts: bool | None = None
    look_for_updates: bool | None = None
    notify: bool | None = None


class Prompt(BaseModel):
    text: str = Field(min_length=1, max_length=6000)


class FileChange(BaseModel):
    approved: bool | None = None
    active: bool | None = None
    page_range: str | None = Field(default=None, max_length=200)


class PageText(BaseModel):
    text: str = Field(max_length=200_000)


def create_app(ollama=None, data=None, read_gpu=graphics.read, studio=None):
    data = data or config.DATA
    data.mkdir(parents=True, exist_ok=True)
    state = {}

    @contextlib.asynccontextmanager
    async def lifespan(app):
        db = DB(data / "workshop.db")
        db.recover()
        client = ollama or Ollama(config.OLLAMA)
        state.update(db=db, ollama=client, engine=Engine(db, client, data, studio), gpu=(0, None))
        yield
        await state["engine"].close()
        with contextlib.suppress(ModelError):
            await client.unload()
        await client.close()
        db.close()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.inner = state
    hosts = {f"127.0.0.1:{config.PORT}", f"localhost:{config.PORT}"}

    @app.middleware("http")
    async def own_page_only(request: Request, call_next):
        """Other websites open in the same browser must not be able to use this server.

        The Host check stops a foreign name that points at 127.0.0.1. The extra header cannot be
        sent by another website without permission, which is never given here.
        """
        if request.headers.get("host") not in hosts:
            return JSONResponse({"detail": "Unknown host"}, 403)
        origin = request.headers.get("origin")
        if origin and origin.removeprefix("http://") not in hosts:
            return JSONResponse({"detail": "Unknown origin"}, 403)
        if request.method != "GET" and request.headers.get("x-workshop") != "1":
            return JSONResponse({"detail": "Missing header"}, 403)
        response = await call_next(request)
        response.headers.update({
            "Content-Security-Policy": CSP, "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer", "Cross-Origin-Resource-Policy": "same-origin"})
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(Busy)
    async def busy(request, e):
        return JSONResponse({"detail": "This is still being worked on. Stop it first."}, 409)

    @app.exception_handler(ModelError)
    async def refused(request, e):
        return JSONResponse({"detail": str(e)}, 400)

    def db():
        return state["db"]

    def engine():
        return state["engine"]

    def conversation(cid):
        c = db().conversation(cid)
        if not c:
            raise HTTPException(404, "This conversation does not exist")
        return c

    def project(pid):
        p = db().conversation(pid)
        if not p or p["kind"] != "project":
            raise HTTPException(404, "This project does not exist")
        return p

    def chat(cid):
        c = conversation(cid)
        if c["kind"] != "chat":
            raise ModelError("Start a chat in this project to ask something.")
        return c

    def file(fid):
        f = db().file(fid)
        if not f:
            raise HTTPException(404, "This file does not exist")
        return f

    def snapshot(cid):
        run = db().last_run(cid)
        c = conversation(cid)
        inside = c["project_id"]
        return {**c, "project_files": db().files(inside) if inside else [], "messages": db().messages(cid), "files": db().files(cid),
                "busy": engine().busy(cid), "run": run}

    async def installed(models):
        names = {m["name"] for m in await state["ollama"].models()}
        for model in models:
            if model.lower().endswith("cloud") or model not in names:
                raise ModelError(f"{model} is not installed")

    # state of the computer

    @app.get("/api/status")
    async def status():
        when, gpu = state["gpu"]
        if time.monotonic() - when > 2:
            gpu = await asyncio.to_thread(read_gpu)
            state["gpu"] = (time.monotonic(), gpu)
        out = {"gpu": gpu, "ram": system.ram_mb(), "ollama": None, "loaded": [],
               "working": bool(engine().tasks), "studio": engine().studio.loaded,
               "renamed": engine().renamed, "finished": engine().finished}
        try:
            out["ollama"] = await state["ollama"].version()
            for m in await state["ollama"].loaded():
                size, on_gpu = m.get("size") or 0, m.get("size_vram") or 0
                out["loaded"].append({
                    "tag": m["name"], "ctx": m.get("context_length"),
                    "ram_mb": max(0, size - on_gpu) // 2**20})
        except ModelError as e:
            out["problem"] = str(e)
        return out

    @app.get("/api/models")
    async def models():
        return await catalog.listing(state["ollama"])

    @app.post("/api/updates")  # not GET: another website could trigger that
    async def updates():
        """This and the next are the only places where the program contacts the internet."""
        return await updater.check()

    @app.post("/api/updates/download")
    async def download_update():
        return await updater.download()

    @app.post("/api/unload")
    async def unload():
        if engine().gpu.locked():
            raise Busy()
        async with engine().gpu:
            await state["ollama"].unload()
            await engine().studio.free()
        return {}

    # settings and the small model

    async def settings_and_helper():
        try:
            ready = await engine().helper_ready()
        except ModelError:
            ready = False
        return {**db().settings(), "helper": catalog.name(catalog.HELPER), "helper_ready": ready}

    @app.get("/api/settings")
    async def get_settings():
        return await settings_and_helper()

    @app.patch("/api/settings")
    async def change_settings(body: Settings):
        db().set_settings(body.model_dump(exclude_none=True))
        return await settings_and_helper()

    @app.post("/api/improve")
    async def improve(body: Prompt):
        """A clearer version of a prompt that has not been sent yet. null if it needs no change."""
        if engine().gpu.locked() and not engine().only_naming():
            raise Busy()
        if not await engine().helper_ready():
            raise ModelError(f"{catalog.name(catalog.HELPER)} is needed for this. Install it with "
                             "the setup program.")
        async with engine().gpu:
            return {"text": await engine().improve(body.text)}

    # conversations

    @app.get("/api/conversations")
    async def conversations():
        return [{**c, "busy": engine().busy(c["id"])} for c in db().conversations()]

    @app.post("/api/conversations")
    async def new_conversation(body: NewConversation | None = None):
        inside = body.project_id if body else None
        return db().create_conversation(None, project(inside)["id"] if inside else None)

    @app.post("/api/projects")
    async def new_project(body: NewProject):
        return db().create_conversation(None, kind="project", title=body.title.strip() or "Project")

    @app.get("/api/search")
    async def find(q: str = ""):
        return search.search(db(), q[:200])

    @app.get("/api/conversations/{cid}")
    async def get_conversation(cid: str):
        return snapshot(cid)

    @app.patch("/api/conversations/{cid}")
    async def change_conversation(cid: str, body: ConversationChange):
        c = conversation(cid)
        if body.title is not None:
            db().run("UPDATE conversations SET title=? WHERE id=?", body.title.strip() or "Untitled",
                     cid)
        if body.pinned is not None:
            db().run("UPDATE conversations SET pinned=? WHERE id=?", int(body.pinned), cid)
        if body.project_id is not None:
            if c["kind"] != "chat":
                raise ModelError("A project cannot be inside another one.")
            inside = project(body.project_id)["id"] if body.project_id else None
            db().run("UPDATE conversations SET project_id=? WHERE id=?", inside, cid)
            engine().tell(cid, type="project_files", files=db().files(inside) if inside else [],
                          project_id=inside)
        return conversation(cid)

    @app.delete("/api/conversations/{cid}")
    async def delete_conversation(cid: str):
        conversation(cid)
        engine().unnamed.pop(cid, None)
        await engine().stop(cid)
        await engine().stop("name:" + cid)
        for f in db().files(cid):
            await remove_file(f["id"])
        for m in db().messages(cid):
            if m["kind"] == "media":
                engine().remove_media(m["id"])
        for c in db().all("SELECT id FROM conversations WHERE project_id=?", cid):
            engine().tell(c["id"], type="project_files", files=[], project_id=None)
        db().run("DELETE FROM conversations WHERE id=?", cid)  # chats of a project stay
        return {}

    @app.post("/api/conversations/{cid}/export")
    async def export(cid: str, body: Export):
        path = await engine().export(chat(cid)["id"], body.format)
        return {"address": f"/api/exports/{path.name}?name={quote(conversation(cid)['title'])}"}

    @app.post("/api/report")
    async def problem_report():
        """Technical details for the developer, without anything the user wrote."""
        folder = engine().exports_dir
        folder.mkdir(parents=True, exist_ok=True)
        try:
            text_models = await catalog.listing(state["ollama"])
        except ModelError:
            text_models = []
        facts = {**await status(), "models": [
            m["name"] for m in [*text_models, *media.listing()] if m["installed"]]}
        path = folder / f"{new_id()}{new_id()}.zip"
        await asyncio.to_thread(report.write, path, db(), facts)
        return {"address": f"/api/exports/{path.name}?name=Workshop%20report"}

    @app.get("/api/exports/{file_name}")
    async def exported(file_name: str, name: str = ""):
        path = engine().exports_dir / file_name
        if not re.fullmatch(r"[0-9a-f]{32}\.(docx|pdf|zip)", file_name) or not path.is_file():
            raise HTTPException(404, "This file does not exist any more. Export it again.")
        words = " ".join(re.sub(r'[\x00-\x1f<>:"/\\|?*]', " ", name).split())[:80].rstrip(". ")
        return FileResponse(path, media_type="application/octet-stream",
                            filename=f"{words or 'Conversation'}{path.suffix}")

    @app.post("/api/conversations/{cid}/messages")
    async def send(cid: str, body: NewMessage):
        chat(cid)
        await installed([body.model])
        opts = body.options.model_dump() if body.options else None
        engine().ask(cid, body.text, body.model, options=opts)
        return {}

    @app.post("/api/conversations/{cid}/discussions")
    async def discuss(cid: str, body: NewDiscussion):
        chat(cid)
        if len(set(body.models)) != len(body.models):
            raise ModelError("Each model can take part only once")
        if body.critic and body.critic not in body.models:
            raise ModelError("The chosen critic must be one of the participating models")
        if body.closer and body.closer not in body.models:
            raise ModelError("The chosen conclusion writer must be one of the participating models")
        await installed(body.models)
        opts = body.options.model_dump() if body.options else None
        engine().discuss(cid, body.text, body.models, body.rounds,
                         critic=body.critic, closer=body.closer, options=opts, make=body.make)
        return {}

    @app.post("/api/conversations/{cid}/retry")
    async def retry(cid: str, body: Retry):
        conversation(cid)
        if body.model:
            await installed([body.model])
        opts = body.options.model_dump() if body.options else None
        engine().retry(cid, body.model, options=opts)
        return {}

    @app.post("/api/conversations/{cid}/resume")
    async def resume(cid: str):
        conversation(cid)
        engine().resume(cid)
        return {}

    @app.post("/api/conversations/{cid}/stop")
    async def stop(cid: str):
        conversation(cid)
        await engine().stop(cid)
        return {}

    @app.get("/api/conversations/{cid}/events")
    async def events(cid: str):
        first = {"type": "snapshot", "conversation": snapshot(cid)}
        queue = engine().listen(cid)  # no await since the snapshot, so nothing can be missed

        async def stream():
            try:
                yield f"data: {json.dumps(first)}\n\n"
                while True:
                    try:
                        event = await asyncio.wait_for(queue.get(), 15)
                        yield f"data: {json.dumps(event)}\n\n"
                    except TimeoutError:
                        yield ": still here\n\n"
            finally:
                engine().unlisten(cid, queue)
        return StreamingResponse(stream(), media_type="text/event-stream")

    # pictures and videos

    def made(mid):
        m = db().message(mid)
        if not m or m["kind"] != "media":
            raise HTTPException(404, "This picture or video does not exist")
        return m

    @app.get("/api/media")
    async def media_models():
        return media.listing()

    @app.post("/api/conversations/{cid}/media")
    async def new_media(cid: str, body: NewMedia):
        chat(cid)
        if body.writer:
            await installed([body.writer])
        opts = body.options.model_dump() if body.options else None
        engine().create(cid, body.text, body.model_dump(exclude={"text", "writer", "options"}),
                        body.writer, opts)
        return {}

    @app.get("/api/videos")
    async def videos():
        """All finished videos, for joining them."""
        rows = db().all("SELECT m.*, c.title FROM messages m JOIN conversations c ON c.id=m.conversation_id"
                        " WHERE m.kind='media' AND m.status='complete' ORDER BY m.id")
        return [{"id": m["id"], "conversation_id": m["conversation_id"], "title": m["title"],
                 "content": m["content"], "seconds": m["meta"].get("seconds"),
                 "joined": bool(m["meta"].get("joined"))}
                for m in rows if m["meta"]["kind"] == "video" and engine().media_file(m)]

    @app.post("/api/conversations/{cid}/join")
    async def join(cid: str, body: Join):
        chat(cid)
        engine().join(cid, [c.model_dump() for c in body.clips], body.fade)
        return {}

    @app.post("/api/messages/{mid}/make")
    async def make(mid: int, body: MakeMedia):
        made(mid)
        engine().make(mid, body.model_dump())
        return {}

    @app.delete("/api/messages/{mid}")
    async def remove_media(mid: int):
        if made(mid)["status"] == "running":
            raise Busy()
        engine().remove_media(mid)
        return {}

    @app.get("/api/messages/{mid}/file")
    async def media_file(mid: int, download: bool = False):
        m = made(mid)
        path = engine().media_file(m)
        if not path:
            raise HTTPException(404, "This file does not exist")
        words = "-".join(re.findall(r"\w+", m["content"])[:6]) or m["meta"]["kind"]
        return FileResponse(path, media_type=media.RESULTS[path.suffix],
                            filename=f"{words}{path.suffix}" if download else None)

    @app.post("/api/messages/{mid}/use")
    async def use_picture(mid: int):
        """Add a finished picture to the conversation, so that models can see or change it."""
        m = made(mid)
        path = engine().media_file(m)
        if not path or m["meta"]["kind"] != "image":
            raise ModelError("Only a finished picture can be used in the chat")
        fid = new_id()
        engine().folder(fid).mkdir()
        shutil.copy(path, engine().folder(fid) / "original")
        db().create_file(fid, m["conversation_id"], f"Picture {mid}.png", "image", "ready", ready=1)
        engine().show_files(m["conversation_id"])
        return db().file(fid)

    # files

    @app.post("/api/conversations/{cid}/files")
    async def upload(cid: str, request: Request, name: str, reader: str = "auto"):
        conversation(cid)
        if reader not in PDF_READERS:
            raise ModelError(f"Unknown PDF reader: {reader}")
        data_in = bytearray()
        async for chunk in request.stream():
            data_in += chunk
            if len(data_in) > config.MAX_FILE_MB * 1_000_000:
                raise ModelError(f"The file is larger than {config.MAX_FILE_MB} MB")
        # Judged by content, not by name. The name is only ever shown, never used as a path.
        head = bytes(data_in[:1024])
        if b"%PDF-" in head:
            kind = "pdf"
        elif (head.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff"))
              or (len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP")):
            kind = "image"
        else:
            try:
                text = bytes(data_in).decode("utf-8-sig")
                if "\x00" in text or not text.strip():
                    raise ValueError
                kind = "text"
            except ValueError:
                raise ModelError("Only PDF, PNG, JPEG, WebP and text files can be used") from None
        fid = new_id()
        folder = engine().folder(fid)
        folder.mkdir()
        (folder / "original").write_bytes(data_in)
        shown = "".join(c for c in name if c.isprintable())[:150] or "file"
        if kind == "pdf":
            db().create_file(fid, cid, shown, kind, "reading", reader=reader)
            engine().read_file(fid)
        else:
            db().create_file(fid, cid, shown, kind, "ready", ready=1)
            if kind == "text":
                db().run("INSERT INTO pages VALUES (?,1,'text','done',?,0)", fid, text)
        engine().show_files(cid)
        return db().file(fid)

    @app.get("/api/files/{fid}")
    async def get_file(fid: str):
        return {**file(fid), "pages": db().pages(fid), "busy": engine().busy(fid)}

    @app.patch("/api/files/{fid}")
    async def change_file(fid: str, body: FileChange):
        f = file(fid)
        if body.approved:
            if f["status"] != "ready":
                raise ModelError("This file has not been read completely yet")
            db().update_file(fid, approved=1, active=1)
        if body.active is not None:
            db().update_file(fid, active=int(body.active))
        if body.page_range is not None:
            cleaned = body.page_range.strip()
            total = len(db().pages(fid))
            try:
                prompts.parse_page_range(cleaned, total or None)
            except ValueError as e:
                raise ModelError(str(e)) from None
            db().update_file(fid, page_range=cleaned)
        engine().show_files(f["conversation_id"])
        return file(fid)

    @app.put("/api/files/{fid}/pages/{number}")
    async def edit_page(fid: str, number: int, body: PageText):
        file(fid)
        if engine().busy(fid):
            raise Busy()
        db().update_page(fid, number, text=body.text, status="done", edited=1)
        return {}

    @app.post("/api/files/{fid}/read")
    async def read_again(fid: str, page: int | None = None, reader: str | None = None):
        f = file(fid)
        if f["kind"] != "pdf":
            raise ModelError("Only PDFs can be read again")
        if page is not None and page not in [p["number"] for p in db().pages(fid)]:
            raise HTTPException(404, "This page does not exist")
        engine().read_file(fid, page, reader)
        return {}

    @app.post("/api/files/{fid}/stop")
    async def stop_reading(fid: str):
        file(fid)
        await engine().stop(fid)
        return {}

    @app.get("/api/files/{fid}/pages/{number}/picture")
    async def page_picture(fid: str, number: int):
        f = file(fid)
        folder = engine().folder(fid)
        path = folder / ("original" if f["kind"] == "image" else f"page-{number:03d}.png")
        if f["kind"] == "text" or not path.is_file():
            raise HTTPException(404, "There is no picture of this page")
        with path.open("rb") as picture:
            sig = picture.read(12)
        if sig.startswith(b"\xff\xd8\xff"):
            media_type = "image/jpeg"
        elif len(sig) >= 12 and sig[:4] == b"RIFF" and sig[8:12] == b"WEBP":
            media_type = "image/webp"
        else:
            media_type = "image/png"
        return FileResponse(path, media_type=media_type)

    @app.delete("/api/files/{fid}")
    async def remove_file(fid: str):
        f = file(fid)
        await engine().stop(fid)
        db().run("DELETE FROM files WHERE id=?", fid)
        shutil.rmtree(engine().folder(fid), ignore_errors=True)
        engine().show_files(f["conversation_id"])
        return {}

    @app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def unknown(rest: str):
        raise HTTPException(404, "Unknown address")

    if config.UI.is_dir():
        app.mount("/", StaticFiles(directory=config.UI, html=True))
    return app
