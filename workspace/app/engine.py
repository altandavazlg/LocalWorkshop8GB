"""Runs the work: answers, discussions and reading files.

Work continues when the browser is closed. Only one job at a time may use the GPU. Every finished
step is saved, so whatever was cut off can be continued.
"""
import asyncio
import contextlib
import base64
import json
import shutil
import time
import uuid
from pathlib import Path

from stage0.clients import detect_spiral

from . import catalog, config, layout, media, prompts
from .ollama import ModelError, TooLong

SAVE_EVERY = 1.0
FREE_AFTER = 300  # seconds without a picture until ComfyUI gives the graphics memory back
MAX_THINK = 1500  # for models without a measured limit
PDF_READERS = ("auto", "fast", "layout", "ocr", "vision")


class Busy(Exception):
    pass


class Engine:
    def __init__(self, db, ollama, data=config.DATA, studio=None):
        self.db, self.ollama = db, ollama
        self.studio = studio or media.Studio()
        self.media_dir = data / "media"
        self.media_dir.mkdir(parents=True, exist_ok=True)
        self.idle = None            # timer that frees ComfyUI's memory
        self.background = None      # idle free task, cancelled on shutdown
        self.exports_dir = data / "exports"  # only until the program is started again
        shutil.rmtree(self.exports_dir, ignore_errors=True)
        self.files_dir = data / "files"
        self.files_dir.mkdir(parents=True, exist_ok=True)
        self.gpu = asyncio.Lock()   # one owner at a time, first come first served (A1)
        self.readers = asyncio.Semaphore(2)  # each PDF reader needs over 1 GB of memory
        self.tasks = {}             # conversation id or file id -> running task
        self.listeners = {}
        self.closing = False
        self.unnamed = {}           # conversation id -> (first words as title, first message)
        self.finished = []          # the newest finished videos, for a message to the user
        self.renamed = 0            # counts, so that the page knows when to read the list again

    # live updates

    def listen(self, cid):
        queue = asyncio.Queue()
        self.listeners.setdefault(cid, set()).add(queue)
        return queue

    def unlisten(self, cid, queue):
        self.listeners.get(cid, set()).discard(queue)

    def tell(self, cid, **event):
        for queue in self.listeners.get(cid, ()):
            queue.put_nowait(event)

    def show(self, message):
        self.tell(message["conversation_id"], type="message", message=message)

    def show_files(self, cid):
        files = self.db.files(cid)
        self.tell(cid, type="files", files=files)
        for chat in self.db.all("SELECT id FROM conversations WHERE project_id=?", cid):
            self.tell(chat["id"], type="project_files", files=files)

    # jobs

    def busy(self, key):
        return key in self.tasks

    def only_naming(self):
        """Nothing runs but the naming of a chat, which nobody sees and which is soon over."""
        return bool(self.tasks) and all(key.startswith("name:") for key in self.tasks)

    def _start(self, key, work, cid):
        if key in self.tasks:
            raise Busy()

        async def run():
            try:
                await work
            finally:
                self.tasks.pop(key, None)
                self.tell(cid, type="idle" if key == cid else "file-idle", busy=self.busy(cid))
                if key == cid and cid in self.unnamed and not self.closing:
                    self._start("name:" + cid, self._find_name(cid, *self.unnamed.pop(cid)), cid)
        self.tasks[key] = asyncio.create_task(run())
        self.tell(cid, type="busy", busy=self.busy(cid))

    async def stop(self, key):
        task = self.tasks.get(key)
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def close(self):
        self.closing = True
        for key in list(self.tasks):
            await self.stop(key)
        if self.idle:
            self.idle.cancel()
        if self.background and not self.background.done():
            self.background.cancel()
            await asyncio.gather(self.background, return_exceptions=True)
        await self.studio.close()

    def _cut(self):
        return "interrupted" if self.closing else "stopped"

    # small jobs for the small model

    async def helper_ready(self):
        return catalog.HELPER in {m["name"] for m in await self.ollama.models()}

    async def _small_job(self, ask, room):
        """One short answer of the small model, or None. The caller holds the GPU.

        These jobs are extras: a problem here must never spoil the real work.
        """
        try:
            if not await self.helper_ready():
                return None
            await self.studio.free()
            await self.ollama.unload(keep=catalog.HELPER)
            pieces, ended = [], None
            async for kind, value in self.ollama.chat(
                    catalog.HELPER, [{"role": "user", "content": ask}], think=False,
                    options={"num_ctx": 32768, "num_predict": room, "temperature": 0.2, "seed": 1}):
                if kind == "content":
                    pieces.append(value)
                elif kind == "done":
                    ended = value.get("done_reason")
            return None if ended == "length" else "".join(pieces).strip() or None
        except ModelError:
            return None

    async def _find_name(self, cid, title, text):
        """Name a new conversation after its first answer, so that nobody has to wait for it."""
        if self.studio.loaded or not self.db.settings()["name_chats"]:
            return  # a picture may follow soon, and loading ComfyUI again takes longer
        async with self.gpu:
            if self.closing or not await self.helper_ready():
                return
            before = [(m["name"], m.get("context_length")) for m in await self.ollama.loaded()]
            answer = await self._small_job(prompts.TITLE.format(text=prompts.clean(text)[:3000]), 40)
            name = prompts.title_from(answer or "")
            c = self.db.conversation(cid)
            if name and c and c["title"] == title:  # the user may have renamed or deleted it
                self.db.run("UPDATE conversations SET title=? WHERE id=?", name, cid)
                self.renamed += 1
                self.tell(cid, type="title", title=name)
            if len(self.tasks) == 1:  # nobody is waiting: have the chat's model ready again
                for tag, ctx in before:
                    if tag != catalog.HELPER and ctx:
                        with contextlib.suppress(ModelError):
                            await self.ollama.unload()
                            await self.ollama.load(tag, ctx)

    async def improve(self, text):
        """A clearer version of a prompt, or None. The caller holds the GPU."""
        if not 8 <= len(text.strip()) <= 6000:
            return None
        answer = await self._small_job(prompts.IMPROVE.format(text=prompts.clean(text)), 2500)
        return prompts.improved_from(answer or "", text)

    async def _improve_message(self, mid):
        """If the user wants that, let the small model rewrite a prompt before it is answered."""
        m = self.db.message(mid)
        if not self.db.settings()["improve_prompts"] or "improved" in m["meta"]:
            return m
        self.tell(m["conversation_id"], type="phase", id=mid, text="Improving the prompt")
        try:
            new = await self.improve(m["content"])
        finally:
            self.tell(m["conversation_id"], type="phase", id=mid, text=None)
        m = self.db.update_message(mid, meta={**m["meta"], "improved": new})
        self.show(m)
        return m

    # what the models get to read

    def context(self, cid):
        """Approved, switched-on files: (documents, pictures). Respects optional page_range."""
        docs, images = [], []
        for f in self.db.all_files(cid):
            if not (f["approved"] and f["active"] and f["status"] == "ready"):
                continue
            if f["kind"] == "image":
                data = (self.files_dir / f["id"] / "original").read_bytes()
                images.append(base64.b64encode(data).decode())
            else:
                pages = self.db.pages(f["id"])
                wanted = None
                if f.get("page_range"):
                    try:
                        wanted = prompts.parse_page_range(f["page_range"], len(pages))
                    except ValueError:
                        wanted = None
                text = "\n\n".join(p["text"] for p in pages
                                   if p["text"].strip() and (wanted is None or p["number"] in wanted))
                label = f"{f['name']} (pages {f['page_range']})" if wanted else f["name"]
                if text:
                    docs.append((label, text))
        return docs, images

    # one answer

    async def generate(self, message, turns, docs, images, *, temperature=0.6, overrides=None,
                       can_offer=False):
        """Let one model write one saved message. The caller holds the GPU."""
        mid, cid, model = message["id"], message["conversation_id"], message["model"]
        tag = catalog.tag_for(model, bool(images))
        if tag is None:
            raise ModelError(f"{catalog.name(model)} cannot see pictures. Choose another model or "
                             "switch the picture off.")
        s = catalog.settings(tag)
        ov = overrides or {}
        notes = []
        if ov.get("think") in ("on", "off"):
            # The guard stays on in both cases: some models reason although told not to.
            s["max_think"] = s["max_think"] or MAX_THINK
            if ov["think"] == "off":
                s["think"] = False
            elif await self.ollama.can_think(tag):
                s["think"] = True
            else:
                notes.append("This model has no separate reasoning, so it answered directly.")
        if ov.get("temperature") is not None:
            temperature = ov["temperature"]
        if ov.get("ctx"):
            limits = [int(ov["ctx"])]
        else:
            limits = sorted({s["ctx"], s["max_ctx"]})
        abilities = prompts.offer(media.available(), bool(images)) if can_offer else prompts.TEXT_ONLY
        messages, ctx, left_out = prompts.fit(model, turns, docs, images, limits, abilities)
        self.show(self.db.update_message(mid, tag=tag))
        started = time.monotonic()
        self.tell(cid, type="phase", id=mid, text="Freeing the GPU")
        if self.idle:
            self.idle.cancel()
            self.idle = None
        await self.studio.free()
        await self.ollama.unload(keep=tag)
        while True:
            self.tell(cid, type="phase", id=mid, text="Loading the model and reading")
            options = {"num_ctx": ctx, "num_predict": prompts.answer_room(ctx),
                       "temperature": temperature}
            try:
                figures, forced, note = await self._write(mid, cid, tag, messages, options, s)
                break
            except TooLong as e:
                bigger = [c for c in limits if c > ctx
                          and (not e.tokens or e.tokens + prompts.answer_room(c) <= c)]
                if bigger:
                    ctx = bigger[0]
                    continue
                size = f"about {e.tokens:,} tokens" if e.tokens else "too much text"
                room = limits[-1] - prompts.answer_room(limits[-1])
                raise ModelError(f"This is {size}, but {catalog.name(model)} can read at most "
                                 f"{room:,} at once. Switch off a file or shorten the "
                                 "text.") from e
        if can_offer and await self._needless(message, turns, tag, ctx):
            # The question was not answered. Ask again, this time without mentioning pictures.
            self.show(self.db.update_message(mid, content="", thinking=""))
            return await self.generate(message, turns, docs, images, temperature=temperature,
                                       overrides=overrides)
        if note:
            notes.append(note)
        if left_out:
            notes.append(f"The {left_out} oldest messages did not fit and were left out.")
        ns = figures.get("eval_duration") or 0
        usual = catalog.info(tag).get("speed_32k")
        count = figures.get("eval_count") or 0
        if usual and ns and count >= 20 and ctx <= 32768 and count * 1e9 / ns < 0.4 * usual:
            # Seen twice in Stage 2: Windows had moved part of a model to slow memory. It stays there
            # until the model is loaded again.
            notes.append("This was much slower than usual, probably because other programs are using "
                         "graphics memory. Closing them helps. The model is loaded again next time.")
            with contextlib.suppress(ModelError):  # the answer itself is fine
                await self.ollama.unload()
        meta = {**message["meta"], "ctx": ctx, "prompt_tokens": figures.get("prompt_eval_count"),
                "answer_tokens": figures.get("eval_count"),
                "tokens_per_s": round(figures.get("eval_count", 0) * 1e9 / ns, 1) if ns else None,
                "seconds": round(time.monotonic() - started, 1), "reasoning_cut": forced,
                "documents": len(docs), "images": len(images), "options": chosen(ov)}
        done = self.db.update_message(mid, status="complete", note=" ".join(notes) or None,
                                      meta=meta)
        if can_offer:
            done = self._offers(done)
        self.show(done)
        return done

    async def _write(self, mid, cid, tag, messages, options, s):
        text = {"thinking": [], "content": []}
        saved, note, figures = time.monotonic(), None, {}

        def save():
            self.db.update_message(mid, **{k: "".join(v) for k, v in text.items()})

        def add(field, piece):
            nonlocal saved
            text[field].append(piece)
            self.tell(cid, type="delta", id=mid, field=field, text=piece)
            if time.monotonic() - saved > SAVE_EVERY:
                save()
                saved = time.monotonic()

        async def follow(stream, guard):
            """Returns True if endless reasoning was stopped."""
            nonlocal figures, note
            pieces = 0
            try:
                async for kind, value in stream:
                    if kind == "done":
                        figures = value
                        if value.get("done_reason") == "length":
                            if guard and not "".join(text["content"]).strip():
                                return True
                            note = "The answer reached the length limit and may be incomplete."
                        break
                    add(kind, value)
                    pieces += 1
                    if guard and kind == "thinking" and (
                            len(text["thinking"]) >= s["max_think"]
                            or pieces % 50 == 0 and detect_spiral("".join(text["thinking"]))):
                        return True
                    if kind == "content" and pieces % 100 == 0 and repeats(text["content"]):
                        note = "Stopped, because the model kept repeating itself."
                        break
            finally:
                await stream.aclose()
            return False

        try:
            forced = await follow(self.ollama.chat(tag, messages, options=options,
                                                   think=s["think"]), bool(s["max_think"]))
            if forced:
                self.tell(cid, type="phase", id=mid, text="Reasoning was too long, asking for the "
                                                          "answer")
                text["content"].clear()
                if messages[-1].get("images") or not catalog.chat_format(tag):
                    # the raw format cannot carry pictures, or is not known
                    again = self.ollama.chat(tag, messages, options=options, think=False)
                else:
                    again = self.ollama.forced_answer(
                        tag, catalog.chat_format(tag), messages, "".join(text["thinking"]),
                        options=options)
                await follow(again, False)
        finally:
            save()
        if not "".join(text["content"]).strip():
            raise ModelError("The model gave an empty answer.")
        return figures, forced, note

    async def _guarded(self, message, work):
        """Run work for a message and record how it ended. Returns True if it is complete."""
        try:
            await work()
            return True
        except asyncio.CancelledError:
            self.show(self.db.update_message(message["id"], status=self._cut()))
            raise
        except ModelError as e:
            self.show(self.db.update_message(message["id"], status="error", note=str(e)))
        except Exception as e:
            self.show(self.db.update_message(
                message["id"], status="error", note=f"Unexpected error: {type(e).__name__}: {e}"))
            raise
        return False

    # chat

    def _compact_discussions(self, cid):
        """Drop intermediate steps of completed discussions once the user moves on.

        If the user wants a summary kept and there is none, nothing is dropped.
        Keeps the user's topic and the final conclusion; leaves unfinished discussions intact
        so they can still be resumed.
        """
        if self.db.settings()["keep_summary"]:
            without = {m["run_id"] for m in self.db.messages(cid)
                       if m["kind"] == "conclusion" and not m["meta"].get("summary")}
        else:
            without = set()
        rows = self.db.all(
            "SELECT m.id, m.run_id FROM messages m JOIN runs r ON r.id = m.run_id "
            "WHERE m.conversation_id=? AND r.status='complete' "
            "AND m.kind IN ('brief', 'opening', 'reply', 'describe')", cid)
        for row in rows:
            if row["run_id"] in without:
                continue
            self.db.run("DELETE FROM messages WHERE id=?", row["id"])
            self.tell(cid, type="removed", id=row["id"])

    def ask(self, cid, text, model, options=None):
        if self.busy(cid):
            raise Busy()
        self._compact_discussions(cid)
        self._name(cid, text)
        self.show(self.db.add_message(cid, "user", "chat", text))
        self._answer(cid, model, options)

    def _name(self, cid, text):
        c = self.db.conversation(cid)
        if c["title"] == "New conversation":
            title = " ".join(text.split())
            title = title if len(title) <= 60 else title[:57].rsplit(" ", 1)[0] + "..."
            self.unnamed[cid] = (title, text)
            self.db.run("UPDATE conversations SET title=? WHERE id=?", title, cid)

    def _answer(self, cid, model, options=None, make=None):
        self.db.touch(cid, model)
        question = self.db.messages(cid)[-1]
        message = self.db.add_message(cid, "assistant", "chat", model=model, status="running")
        # kept even if the answer fails, so that trying again uses the same settings
        message = self.db.update_message(message["id"], meta={
            "options": chosen(options), **({"make": make} if make else {})})
        self.show(message)

        async def work():
            async with self.gpu:
                if not make:  # the model that describes a picture improves the words anyway
                    await self._improve_message(question["id"])
                turns = prompts.history([m for m in self.db.messages(cid) if m["id"] < message["id"]])
                if make:
                    turns[-1]["content"] += prompts.MAKE.format(kind=make["kind"])
                docs, images = self.context(cid)
                await self.generate(message, turns, docs, images, overrides=options, can_offer=True)
        self._start(cid, self._guarded(message, work), cid)

    def retry(self, cid, model=None, options=None):
        """Answer the last question again, replacing the last answer."""
        if self.busy(cid):
            raise Busy()
        messages, make = self.db.messages(cid), None
        offered = []
        while messages and messages[-1]["kind"] == "media" and messages[-1]["status"] == "proposed":
            offered.append(messages.pop()["id"])  # belongs to the answer that is replaced
        last = messages[-1:]
        if last and last[0]["role"] == "assistant" and last[0]["kind"] == "chat":
            for mid in offered:
                self.remove_media(mid)
            make = last[0]["meta"].get("make")
            model = model or last[0]["model"]
            options = options or last[0]["meta"].get("options")
            self.db.run("DELETE FROM messages WHERE id=?", last[0]["id"])
            self.tell(cid, type="removed", id=last[0]["id"])
            last = self.db.messages(cid)[-1:]
        if not last or last[0]["role"] != "user" or last[0]["kind"] != "chat":
            raise ModelError("There is no question to answer again.")
        self._answer(cid, model or self.db.conversation(cid)["model"] or catalog.MAIN, options, make)

    # discussions

    def discuss(self, cid, text, models, rounds, *, critic=None, closer=None, options=None,
                make=None):
        if self.busy(cid):
            raise Busy()
        self._compact_discussions(cid)
        self._name(cid, text)
        self.db.touch(cid)
        topic = self.db.add_message(cid, "user", "topic", text)
        self.show(topic)
        run = self.db.create_run(cid, topic["id"], {
            "models": models, "rounds": rounds, "critic": critic, "closer": closer,
            "options": options or {}, "make": make,
            "steps": prompts.plan(models, rounds, critic=critic, closer=closer)})
        self.tell(cid, type="run", run=run)
        self._start(cid, self._discussion(cid, run), cid)

    def resume(self, cid):
        """Continue the last discussion at the first step that is not finished."""
        if self.busy(cid):
            raise Busy()
        run = self.db.last_run(cid)
        if not run or run["status"] in ("complete", "running"):
            raise ModelError("There is no unfinished discussion here.")
        if any(m["role"] == "user" and m["id"] > run["topic_id"] for m in self.db.messages(cid)):
            raise ModelError("The conversation went on after this discussion. Start a new one.")
        self._start(cid, self._discussion(cid, run), cid)

    async def _discussion(self, cid, run):
        rid, plan = run["id"], run["plan"]
        self.db.run("UPDATE runs SET status='running' WHERE id=?", rid)
        status = "error"
        try:
            for m in self.db.all("SELECT id FROM messages WHERE run_id=? AND status!='complete'",
                                 rid):
                self.db.run("DELETE FROM messages WHERE id=?", m["id"])
                self.tell(cid, type="removed", id=m["id"])
            async with self.gpu:  # held throughout, so other chats cannot force model swaps
                await self._improve_message(run["topic_id"])
                if await self._steps(cid, rid, run["topic_id"], plan):
                    status = "complete"
        except asyncio.CancelledError:
            status = self._cut()
            raise
        finally:
            self.db.run("UPDATE runs SET status=? WHERE id=?", status, rid)
            self.tell(cid, type="run", run=self.db.last_run(cid))

    async def _steps(self, cid, rid, topic_id, plan):
        saved = self.db.messages(cid)
        topic = next(m for m in saved if m["id"] == topic_id)
        wording = prompts.wording(topic)
        before = prompts.history([m for m in saved if m["id"] < topic_id])
        if before and before[-1]["role"] == "user":
            before.pop()  # it never got an answer, so it must not be answered now
        docs, images = self.context(cid)
        done = {m["step"]: m for m in saved if m["run_id"] == rid}
        people = plan["models"]
        overrides = plan.get("options") or {}
        make = plan.get("make")  # the user said that a picture or video should come out

        async def step(number, kind, model, turns, documents, pictures):
            # Only the conclusion may offer a picture or video, or every participant would.
            message = self.db.add_message(cid, "assistant", kind, model=model, status="running",
                                          run_id=rid, step=number)
            if kind == "describe":
                message = self.db.update_message(message["id"], meta={"make": {"kind": make}})
            self.show(message)
            ok = await self._guarded(message, lambda: self.generate(
                message, turns, documents, pictures, overrides=overrides,
                can_offer=kind in ("conclusion", "describe")))
            return self.db.message(message["id"]) if ok else None

        # Models never tested against orders hidden in a file get a brief instead (S9).
        brief = None
        if docs and not all(catalog.info(m)["reads_documents"] for m in people):
            tested = [m for m in catalog.ORDER if catalog.info(m)["reads_documents"]]
            installed = {m["name"] for m in await self.ollama.models()}
            # Only a tested model may do this. The first person is the last resort.
            reader = next((m for m in [*people, catalog.ROLES["brief_reader"], *tested]
                           if m in tested and m in installed), people[0])
            if 0 not in done:
                ask = {"role": "user", "content": prompts.BRIEF.format(topic=wording)}
                done[0] = await step(0, "brief", reader, [ask], docs, [])
                if not done[0]:
                    return False
            brief = done[0]["content"]
        said = []
        for number, s in enumerate(plan["steps"], 1):
            if number not in done:
                safe = catalog.info(s["model"])["reads_documents"]
                text = prompts.discussion_turn(s, people, wording, said,
                                               None if safe else brief, media.available())
                done[number] = await step(number, s["kind"], s["model"],
                                          before + [{"role": "user", "content": text}],
                                          docs if safe else [], images)
                if not done[number]:
                    return False
            said.append((s["model"], s, done[number]["content"]))
        offered = [m["id"] for m in self.db.messages(cid) if m["kind"] == "media"
                   and m["status"] == "proposed" and m["id"] > done[number]["id"]]
        # An offer nobody asked for is taken back, as in a chat (_needless). After an earlier picture
        # "a bit darker" is hard to judge, so the model is trusted there.
        doubt = offered and done[number]["content"].strip() and not any(
            m["kind"] == "media" and m["id"] < topic_id for m in saved)
        if not make and (doubt or not offered) and media.available():
            # A model that reasons first is no use for a one-word answer.
            last = catalog.tag_for(said[-1][0], bool(images))
            judge = catalog.MAIN if catalog.settings(last)["max_think"] else last
            await self.ollama.unload(keep=judge)
            make = await self._wanted(topic["content"], judge, catalog.settings(judge)["ctx"])
            if offered and make == "text":
                for mid in offered:
                    self.db.run("DELETE FROM messages WHERE id=?", mid)
                    self.tell(cid, type="removed", id=mid)
            make = make if make in media.available() else None
        if make and not offered:
            # The conclusion often forgets the block, so it is asked for on its own.
            text = prompts.FROM_CONCLUSION.format(
                topic=prompts.plain_text(wording), conclusion=prompts.clean(said[-1][2]))
            if not await step(number + 1, "describe", said[-1][0], [
                    {"role": "user", "content": text + prompts.MAKE.format(kind=make)}], [], []):
                return False
        await self._sum_up(cid, done[number]["id"], wording, said[:-1])
        return True

    async def _sum_up(self, cid, conclusion, topic, said):
        """Keep the essence of the discussion with its conclusion; the rest is deleted later (U2)."""
        m = self.db.message(conclusion)
        if not self.db.settings()["keep_summary"] or m["meta"].get("summary"):
            return
        self.tell(cid, type="phase", id=conclusion, text="Summing up the discussion")
        try:
            text = prompts.discussion_text([
                (catalog.name(model), prompts.HEADINGS[s["kind"]], content) for model, s, content in said])
            summary = await self._small_job(
                prompts.SUMMARY.format(topic=prompts.plain_text(topic), said=text[-80_000:]), 900)
        finally:
            self.tell(cid, type="phase", id=conclusion, text=None)
        if summary:
            self.show(self.db.update_message(conclusion, meta={**m["meta"], "summary": summary}))

    # pictures and videos

    async def _wanted(self, text, tag, ctx):
        """Does the user want something made? "image", "video" or "text"; None if it cannot be told.

        This is only a safeguard: if it fails, the finished answer must not be lost.
        """
        said = ""
        ask = prompts.WANTED.format(text=prompts.clean(text)[:4000])
        try:
            async for kind, value in self.ollama.chat(
                    tag, [{"role": "user", "content": ask}], think=False,
                    options={"num_ctx": ctx, "num_predict": 5, "temperature": 0, "seed": 1}):
                said += value if kind == "content" else ""
        except ModelError:
            return None
        word = said.strip().lower()
        return next((k for k in ("image", "video", "text") if word.startswith(k)), None)

    async def _needless(self, message, turns, tag, ctx):
        """Did the model offer a picture or video in a chat where nobody asked for one?"""
        if message["kind"] != "chat" or message["meta"].get("make"):
            return False
        if not media.offers(self.db.message(message["id"])["content"])[1]:
            return False
        if catalog.settings(tag)["max_think"]:  # these do not make the mistake, and answer slowly
            return False
        if any(media.offers(t["content"])[1] for t in turns if t["role"] == "assistant"):
            return False  # "a bit darker" after a picture is hard to judge, so trust the model
        return await self._wanted(turns[-1]["content"], tag, ctx) == "text"

    def _source(self, cid, wanted=None):
        """The picture to change: the wanted one, or else the newest one in use."""
        files = [f for f in self.db.all_files(cid) if f["kind"] == "image"
                 and (f["id"] == wanted if wanted else f["active"])]
        return files[-1]["id"] if files else None

    def _offers(self, message):
        """Turn the blocks in a finished answer into offers the user can check, change and start."""
        text, found = media.offers(message["content"])
        make = message["meta"].get("make")
        if make and not found:  # the model wrote the description without the form
            text, found = "", [{"prompt": message["content"]}]
        for wanted in found[:4]:
            if make:  # what the user chose counts more than what the model wrote
                wanted = {**wanted, **{k: v for k, v in make.items() if v is not None}}
            elif wanted.pop("change", None):
                wanted["source"] = self._source(message["conversation_id"])
            if wanted["kind"] not in media.available():
                continue
            self._offer(message["conversation_id"], media.settle(wanted["kind"], wanted),
                        message["model"])
        return self.db.update_message(message["id"], content=text) if found else message

    def _offer(self, cid, spec, model=None):
        m = self.db.add_message(cid, "assistant", "media", spec.pop("prompt"), model=model,
                                status="proposed")
        m = self.db.update_message(m["id"], meta=spec)
        self.show(m)
        return m

    def create(self, cid, text, wanted, writer=None, options=None):
        """The user asks for a picture or video. writer: the model that writes the prompt, or None
        to use the user's own words at once."""
        if self.busy(cid):
            raise Busy()
        if wanted["kind"] not in media.available():
            raise ModelError("The program for this is not installed. Run the setup program.")
        if wanted.get("source") and not self._source(cid, wanted["source"]):
            raise ModelError("The picture to change is not in this conversation any more.")
        self._compact_discussions(cid)
        self._name(cid, text)
        self.show(self.db.add_message(cid, "user", "chat", text))
        if writer:
            self._answer(cid, writer, options, wanted)
        else:
            self.db.touch(cid)
            m = self._offer(cid, media.settle(wanted["kind"], {**wanted, "prompt": text}))
            self.make(m["id"])

    def make(self, mid, changes=None):
        """Make an offered picture or video. This is only called when the user said so (V6)."""
        m = self.db.message(mid)
        cid = m["conversation_id"]
        if self.busy(cid):
            raise Busy()
        if m["meta"].get("joined"):
            raise ModelError("This video was joined from others. Join them again to change it.")
        spec = media.settle(m["meta"]["kind"], {**m["meta"], "seed": None, "prompt": m["content"],
                                                **(changes or {})})
        if spec["kind"] not in media.available():
            raise ModelError("The program for this is not installed. Run the setup program.")
        if not spec["prompt"]:
            raise ModelError("Describe what should be made first.")
        if spec["source"] and not self._source(cid, spec["source"]):
            raise ModelError("The picture to change is not in this conversation any more.")
        if m["status"] == "complete":  # keep the finished one and make another
            m = self._offer(cid, dict(spec), m["model"])
        prompt = spec.pop("prompt")
        m = self.db.update_message(m["id"], content=prompt, meta=spec, status="running", note=None)
        self.show(m)
        self.db.touch(cid)
        self._start(cid, self._made(m, lambda: self._render(m, {**spec, "prompt": prompt})), cid)

    async def _made(self, m, work):
        """Like _guarded, and tells the user when a video is ready or has failed."""
        ok = await self._guarded(m, work)
        c = self.db.conversation(m["conversation_id"])
        if m["meta"]["kind"] != "video" or not c or not self.db.settings()["notify"]:
            return
        text = "The video is ready" if ok else "The video could not be made"
        number = self.finished[-1]["number"] + 1 if self.finished else 1
        self.finished = [*self.finished[-9:], {"number": number, "id": c["id"], "title": c["title"], "text": text}]
        # The desktop window reads this line and shows the message, also when it is minimized.
        print("@@done", c["id"], text, " ".join(c["title"].split()), sep="\t", flush=True)

    # joining videos

    def join(self, cid, clips, fade=0.0, size=None):
        """clips: [{"id": message, "start": s, "end": s}] in the wanted order."""
        if self.busy(cid):
            raise Busy()
        if not config.COMFY_PYTHON.is_file():
            raise ModelError("The program for videos is not installed. Run the setup program.")
        found = [self.db.message(c["id"]) for c in clips]
        if not all(m and m["kind"] == "media" and m["meta"]["kind"] == "video" and self.media_file(m)
                   for m in found):
            raise ModelError("One of these videos does not exist any more.")
        for c in clips:
            if c.get("end") is not None and c["end"] - (c.get("start") or 0) < 0.2:
                raise ModelError("A part of a video must be at least 0.2 seconds long.")
        width, height = size or self._video_size(found[0])
        m = self.db.add_message(cid, "assistant", "media", f"Joined from {len(clips)} videos", status="running")
        m = self.db.update_message(m["id"], meta={"kind": "video", "joined": clips, "fade": fade,
                                                  "width": width, "height": height})
        self.show(m)
        self.db.touch(cid)
        self._start(cid, self._made(m, lambda: self._join(m)), cid)

    @staticmethod
    def _video_size(m):
        meta = m["meta"]
        if meta.get("joined"):
            return meta["width"], meta["height"]
        sizes = media.MODELS.get(meta.get("model"), {}).get("sizes", {})
        return sizes.get(meta.get("size")) or (832, 480)

    async def _join(self, m):
        """Needs no graphics card, so it does not wait for one."""
        mid, cid, meta = m["id"], m["conversation_id"], m["meta"]
        started, path = time.monotonic(), self.media_dir / f"{mid}.mp4"
        part = self.media_dir / f"{mid}.part.mp4"
        job = {"clips": [{**c, "path": str(self.media_file(self.db.message(c["id"])))} for c in meta["joined"]],
               "fade": meta["fade"], "width": meta["width"], "height": meta["height"]}
        try:
            last = {}
            async for line in self._helper(config.COMFY_PYTHON, "join_worker.py", part, job):
                if line.startswith(b"{"):
                    last = json.loads(line)
                    self.tell(cid, type="phase", id=mid, text=f"Joining, {round(last['done'] * 100)}%")
            if "seconds" not in last:
                raise ModelError("The videos could not be joined.")
            part.replace(path)
        finally:
            part.unlink(missing_ok=True)
        self.show(self.db.update_message(mid, status="complete", meta={
            **meta, "seconds": last["seconds"], "file": path.name, "size_bytes": path.stat().st_size,
            "time_s": round(time.monotonic() - started, 1)}))

    async def _helper(self, python, script, target, job):
        """Run one of the small programs beside this file; yields the lines it prints."""
        log = config.HOME / "logs" / f"{Path(script).stem}.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        with open(log, "wb") as errors:
            p = await asyncio.create_subprocess_exec(
                str(python), "-I", str(Path(__file__).with_name(script)), str(target),
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=errors)
            try:
                with contextlib.suppress(ConnectionError):
                    p.stdin.write(json.dumps(job).encode())
                    await p.stdin.drain()
                p.stdin.close()
                async for line in p.stdout:
                    yield line
                if await p.wait():
                    raise ModelError(f"This did not work. Details are in {log}")
            finally:
                if p.returncode is None:
                    p.kill()
                    await p.wait()

    # Word and PDF

    async def export(self, cid, ending):
        """Writes the finished messages of a conversation to a file and returns its path."""
        c, rows = self.db.conversation(cid), []
        for m in self.db.messages(cid):
            if m["status"] not in ("complete", "stopped", "interrupted"):
                continue
            made = m["kind"] == "media"
            if made and not self.media_file(m) or not made and not m["content"].strip():
                continue
            row = {"who": "You" if m["role"] == "user" else catalog.name(m["model"]) if m["model"] else "Result",
                   "text": "" if made else m["content"], "pictures": [], "note": ""}
            if made:
                kind = m["meta"]["kind"]
                row["who"] = media.WORDS[kind].capitalize()
                row["note"] = m["content"] if kind == "image" else f"(Video, not included here) {m['content']}"
                if kind == "image":
                    row["pictures"] = [str(self.media_file(m))]
            elif label := prompts.HEADINGS.get(m["kind"]):
                row["who"] += f", {label.lower()}"
            if m["status"] != "complete":
                row["note"] = "This answer was not finished."
            rows.append(row)
        if not rows:
            raise ModelError("There is nothing to export yet.")
        if not config.PDF_PYTHON.is_file():
            raise ModelError("The export part is not installed. Run the setup program.")
        about = time.strftime("%Y-%m-%d %H:%M", time.localtime(c["created"]))
        if names := [f["name"] for f in self.db.all_files(cid) if f["approved"] and f["active"]]:
            about += ". Files: " + ", ".join(names)
        folder = self.exports_dir
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{uuid.uuid4().hex}.{ending}"
        async for _ in self._helper(config.PDF_PYTHON, "export_worker.py", path,
                                    {"title": c["title"], "about": about, "messages": rows}):
            pass
        return path

    async def _render(self, m, spec):
        mid, cid = m["id"], m["conversation_id"]
        seed = media.new_seed() if spec["seed"] is None else spec["seed"]
        async with self.gpu:
            started = time.monotonic()
            self.tell(cid, type="phase", id=mid, text="Freeing the GPU")
            await self.ollama.unload()
            source = None
            if spec["source"]:
                source = (self.folder(spec["source"]) / "original").read_bytes()
            try:
                data, ending = await self.studio.render(
                    spec, seed, source, lambda text: self.tell(cid, type="phase", id=mid, text=text))
            finally:
                self._free_later()
        # written completely before it counts, so a crash cannot leave half a file behind
        path = self.media_dir / f"{mid}{ending}"
        path.with_suffix(".part").write_bytes(data)
        path.with_suffix(".part").replace(path)
        self.show(self.db.update_message(mid, status="complete", meta={
            **m["meta"], "used_seed": seed, "file": path.name, "size_bytes": len(data),
            "time_s": round(time.monotonic() - started, 1)}))

    def _free_later(self):
        if self.idle:
            self.idle.cancel()

        def due():
            if not self.gpu.locked():
                self.background = asyncio.ensure_future(self._free_idle())
        self.idle = asyncio.get_running_loop().call_later(FREE_AFTER, due)

    async def _free_idle(self):
        async with self.gpu:
            await self.studio.free()

    def media_file(self, m):
        path = self.media_dir / (m["meta"].get("file") or "none")
        return path if m["kind"] == "media" and path.is_file() else None

    def remove_media(self, mid):
        m = self.db.message(mid)
        if path := self.media_file(m):
            path.unlink()
        self.db.run("DELETE FROM messages WHERE id=?", mid)
        self.tell(m["conversation_id"], type="removed", id=mid)

    # files

    def folder(self, fid):
        return self.files_dir / fid

    def read_file(self, fid, page=None, reader=None):
        """Read a PDF, or continue reading it.

        With page: read just that page as a scan.
        With reader: re-read the whole PDF from scratch using that reader mode.
        """
        f = self.db.file(fid)
        if self.busy(fid):
            raise Busy()
        if page and reader:
            raise ModelError("Choose either one page or a reader for the whole PDF.")
        if reader is not None:
            if reader not in PDF_READERS:
                raise ModelError(f"Unknown PDF reader: {reader}")
            self.db.run("DELETE FROM pages WHERE file_id=?", fid)
            (self.folder(fid) / "all-pages-listed").unlink(missing_ok=True)
            self.db.update_file(fid, reader=reader, approved=0, active=0, status="reading", note=None)
            f = self.db.file(fid)
        else:
            self.db.update_file(fid, status="reading", note=None)
            if page:
                self.db.update_page(fid, page, source="scan", status="waiting", edited=0)
                self.db.update_file(fid, approved=0, active=0)
        self.show_files(f["conversation_id"])
        self._start(fid, self._read(f, page), f["conversation_id"])

    async def _read(self, f, page):
        fid, cid = f["id"], f["conversation_id"]
        try:
            if not page:
                async with self.readers:
                    await self._read_text(fid, cid)
            await self._read_scans(fid, cid)
            bad = [str(p["number"]) for p in self.db.pages(fid) if p["status"] == "error"]
            note = f"Could not be read: page {', '.join(bad)}." if bad else None
            self.db.update_file(fid, status="ready", note=note)
        except asyncio.CancelledError:
            self.db.update_file(fid, status=self._cut())
            raise
        except ModelError as e:
            self.db.update_file(fid, status="error", note=str(e))
        except Exception as e:
            self.db.update_file(fid, status="error",
                                note=f"Unexpected error: {type(e).__name__}: {e}")
            raise
        finally:
            self.show_files(cid)

    def _save_page(self, fid, cid, number, text, status="done"):
        self.db.update_page(fid, number, text=text, status=status)
        self.show_files(cid)

    def _worker(self, fid):
        folder = self.folder(fid)
        mode = (self.db.file(fid) or {}).get("reader") or "auto"
        # -I: only the reader's own packages are loaded, nothing from this folder
        args = [str(config.PDF_PYTHON), "-I", str(Path(__file__).with_name("pdf_worker.py")),
                str(folder / "original"), str(folder), str(config.MAX_PAGES), "--mode", mode]
        skip = [p["number"] for p in self.db.pages(fid)
                if p["status"] == "done" or p["source"] == "scan"]
        return args + (["--skip", ",".join(map(str, skip))] if skip else [])

    async def _read_text(self, fid, cid):
        pages, listed = self.db.pages(fid), self.folder(fid) / "all-pages-listed"
        # Without the marker, reading was cut off before the later pages were even known.
        if pages and listed.exists() and all(
                p["status"] == "done" or p["source"] == "scan" for p in pages):
            return
        with open(self.folder(fid) / "reader.log", "ab") as errors:
            p = await asyncio.create_subprocess_exec(
                *self._worker(fid), stdout=asyncio.subprocess.PIPE, stderr=errors,
                stdin=asyncio.subprocess.DEVNULL, limit=2**25)
            try:
                plain, repeated = {}, set()
                async for line in p.stdout:
                    if not line.startswith(b"{"):
                        continue
                    row = json.loads(line)
                    if "error" in row:
                        raise ModelError(row["error"])
                    if "source" in row:
                        plain[row["page"]] = row["plain"]
                        self.db.run("INSERT OR IGNORE INTO pages (file_id, number, source, status)"
                                    " VALUES (?,?,?,'waiting')", fid, row["page"], row["source"])
                        self.show_files(cid)
                    elif "text" in row:
                        listed.touch()
                        if row.get("restore", True):
                            # all pages were announced before the first one was read
                            repeated = repeated or layout.repeated_lines(list(plain.values()))
                            text = layout.restore(row["text"], plain[row["page"]], repeated)
                        else:
                            text = row["text"]
                        self._save_page(fid, cid, row["page"], text)
                if await p.wait():
                    raise ModelError("The PDF reader stopped unexpectedly. Details are in "
                                     f"{self.folder(fid) / 'reader.log'}")
                listed.touch()
            finally:
                if p.returncode is None:
                    p.kill()
                    await p.wait()
        if not self.db.pages(fid):
            raise ModelError("The PDF reader returned nothing.")

    async def _read_scans(self, fid, cid):
        todo = [p["number"] for p in self.db.pages(fid)
                if p["source"] == "scan" and p["status"] != "done"]
        if not todo:
            return
        async with self.gpu:
            await self.studio.free()
            await self.ollama.unload(keep=catalog.SCAN_READER)
            for number in todo:
                self.db.update_page(fid, number, status="reading")
                self.show_files(cid)
                picture = (self.folder(fid) / f"page-{number:03d}.png").read_bytes()
                text = await self._transcribe(base64.b64encode(picture).decode())
                self._save_page(fid, cid, number, text or "", "done" if text else "error")

    async def _transcribe(self, picture):
        """The text of a scanned page, or None if the model did not manage it."""
        pieces, ended = [], None
        stream = self.ollama.chat(
            catalog.SCAN_READER, [{"role": "user", "content": prompts.SCAN, "images": [picture]}],
            options={"num_ctx": 8192, "num_predict": 4096, "temperature": 0, "seed": 1},
            think=False)
        try:
            async for kind, value in stream:
                if kind == "content":
                    pieces.append(value)
                    if len(pieces) % 100 == 0 and repeats(pieces):
                        return None
                elif kind == "done":
                    ended = value.get("done_reason")
        finally:
            await stream.aclose()
        text = prompts.unfenced("".join(pieces))
        return text if text and ended != "length" else None


def chosen(options):
    """Only the settings the user changed."""
    return {k: v for k, v in (options or {}).items() if v not in (None, "auto")}


def repeats(pieces):
    """Endless repetition in an answer. Stricter than for reasoning: tables and code repeat."""
    return detect_spiral("".join(pieces[-1500:]), line_repeats=12, block_repeats=8)
