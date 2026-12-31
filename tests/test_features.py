"""Search, projects, export, joining videos and messages about finished videos."""
import asyncio
import contextlib
import io
import subprocess
import json
import unittest
import zipfile
from pathlib import Path
from unittest import mock

try:
    from test_media import Base, FakeStudio
    from test_app import QWEN
    import httpx
    from app import config, media, search, server
except ImportError as e:
    raise unittest.SkipTest(f"needs the program's own Python: {e}") from e

VIDEO = """import av, numpy as np, sys
with av.open(sys.argv[1], "w") as o:
    v = o.add_stream("libx264", rate=16); v.width, v.height, v.pix_fmt = 64, 48, "yuv420p"
    for i in range(32): o.mux(v.encode(av.VideoFrame.from_ndarray(np.full((48, 64, 3), int(sys.argv[2]), np.uint8), "rgb24")))
    o.mux(v.encode())
"""


class SearchTests(unittest.TestCase):
    def test_turkish_letters_and_accents_do_not_matter(self):
        for a, b in (("İSTANBUL", "istanbul"), ("ışık", "ISIK"), ("Şişli", "sisli"), ("café", "CAFE")):
            self.assertEqual(search.fold(a), search.fold(b))

    def test_the_snippet_shows_the_place(self):
        text = "word " * 50 + "Straße nach İzmir " + "word " * 50
        found = search.snippet(text, ["izmir"])
        self.assertIn("İzmir", found)
        self.assertTrue(found.startswith("...") and found.endswith("...") and len(found) < 130)


class ApiTests(Base):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.app = server.create_app(self.fake.client(), self.data, lambda: None, self.studio)
        context = self.app.router.lifespan_context(self.app)
        await context.__aenter__()
        self.addAsyncCleanup(context.__aexit__, None, None, None)
        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), headers={"X-Workshop": "1"},
                                      base_url=f"http://127.0.0.1:{config.PORT}/api/")
        self.addAsyncCleanup(self.http.aclose)
        self.db, self.engine = self.app.state.inner["db"], self.app.state.inner["engine"]

    async def call(self, method, path, body=None, status=200):
        r = await self.http.request(method, path, json=body)
        self.assertEqual(r.status_code, status, r.text)
        return r.json()

    async def done(self, cid):
        for _ in range(600):
            if not self.engine.busy(cid):
                return self.db.messages(cid)
            await asyncio.sleep(0.05)
        self.fail("not finished")

    async def test_search_finds_messages_titles_and_files(self):
        a, b, c = [(await self.call("POST", "/conversations"))["id"] for _ in range(3)]
        self.db.add_message(a, "user", "chat", "Der Hafen von İzmir im Nebel")
        self.db.add_message(a, "user", "chat", "izmir again")
        self.db.run("UPDATE conversations SET title='Trip to Izmir' WHERE id=?", b)
        self.db.create_file("f1", c, "izmir-plan.pdf", "pdf", "ready")
        found = {r["id"]: r for r in await self.call("GET", "/search?q=IZMIR")}
        self.assertEqual(set(found), {a, b, c})
        self.assertEqual(found[a]["count"], 2)
        self.assertEqual([r["id"] for r in await self.call("GET", "/search?q=nebel%20hafen")], [a])
        self.assertEqual(await self.call("GET", "/search?q=%20"), [])
        self.assertEqual(await self.call("GET", "/search?q=%25'"), [])

    async def test_files_of_a_project_reach_its_chats_only(self):
        p = (await self.call("POST", "/projects", {"title": "House"}))["id"]
        inside = (await self.call("POST", "/conversations", {"project_id": p}))["id"]
        outside = (await self.call("POST", "/conversations"))["id"]
        r = await self.http.post(f"/conversations/{p}/files?name=facts.txt", content=b"The roof is blue")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.engine.context(inside)[0], [("facts.txt", "The roof is blue")])
        self.assertEqual(self.engine.context(outside)[0], [])
        self.assertEqual([f["name"] for f in (await self.call("GET", f"/conversations/{inside}"))["project_files"]], ["facts.txt"])
        await self.call("PATCH", f"/conversations/{outside}", {"project_id": p})
        self.assertTrue(self.engine.context(outside)[0])
        await self.call("PATCH", f"/conversations/{outside}", {"project_id": ""})
        self.assertFalse(self.engine.context(outside)[0])
        # a project itself has no messages, and cannot be inside a project or a chat
        await self.call("POST", f"/conversations/{p}/messages", {"text": "x", "model": QWEN}, 400)
        await self.call("PATCH", f"/conversations/{p}", {"project_id": p}, 400)
        await self.call("PATCH", f"/conversations/{inside}", {"project_id": outside}, 404)
        folder = self.engine.folder(self.db.files(p)[0]["id"])
        self.assertTrue(folder.is_dir())
        await self.call("DELETE", f"/conversations/{p}")
        self.assertFalse(folder.exists())
        self.assertIsNone((await self.call("GET", f"/conversations/{inside}"))["project_id"])

    async def test_a_pin_stays_and_changes_nothing_else(self):
        cid = (await self.call("POST", "/conversations"))["id"]
        await self.call("PATCH", f"/conversations/{cid}", {"title": "Mine"})
        await self.call("PATCH", f"/conversations/{cid}", {"pinned": True})
        c = (await self.call("GET", "/conversations"))[0]
        self.assertEqual((c["pinned"], c["title"]), (1, "Mine"))

    async def test_the_user_hears_about_videos_but_not_pictures(self):
        cid = (await self.call("POST", "/conversations"))["id"]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            for kind in ("image", "video"):
                self.engine.create(cid, "a boat", {"kind": kind})
                await self.done(cid)
            self.db.set_settings({"notify": False})
            self.engine.create(cid, "a boat", {"kind": "video"})
            await self.done(cid)
        lines = [x for x in out.getvalue().splitlines() if x.startswith("@@done")]
        self.assertEqual(lines, [f"@@done\t{cid}\tThe video is ready\ta boat"])
        self.assertEqual(len((await self.call("GET", "/status"))["finished"]), 1)

    @unittest.skipUnless(config.PDF_PYTHON.is_file(), "needs the installed PDF part")
    async def test_word_and_pdf_contain_the_conversation(self):
        cid = (await self.call("POST", "/conversations"))["id"]
        await self.call("PATCH", f"/conversations/{cid}", {"title": 'Çatı: a/b "x"'})
        await self.call("POST", f"/conversations/{cid}/export", {"format": "pdf"}, 400)  # still empty
        self.db.add_message(cid, "user", "chat", "Is **ışık** \x07 good?")
        self.db.add_message(cid, "assistant", "chat", "| a | b |\n|---|---|\n| ş | 2 |\n\n# Yes\n- one", model=QWEN)
        for ending, start in (("docx", b"PK"), ("pdf", b"%PDF-")):
            address = (await self.call("POST", f"/conversations/{cid}/export", {"format": ending}))["address"]
            r = await self.http.get(f"http://127.0.0.1:{config.PORT}{address}")
            self.assertTrue(r.content.startswith(start))
            self.assertIn("attachment", r.headers["content-disposition"])
            if ending == "docx":
                xml = zipfile.ZipFile(io.BytesIO(r.content)).read("word/document.xml").decode()
                for part in ("ışık", "Qwen3.5 9B", "ş", "Yes"):
                    self.assertIn(part, xml)
        await self.call("GET", "/exports/..%2Fworkshop.db", status=404)
        await self.call("GET", "/exports/workshop.db", status=404)

    async def test_export_reports_clean_error_when_pdf_env_missing(self):
        cid = (await self.call("POST", "/conversations"))["id"]
        self.db.add_message(cid, "user", "chat", "Hello")
        with mock.patch.object(config, "PDF_PYTHON", self.data / "missing.exe"):
            r = await self.call("POST", f"/conversations/{cid}/export", {"format": "pdf"}, 400)
        self.assertIn("not installed", r["detail"])

    async def test_cancelled_improve_clears_phase_and_delete_stops_naming(self):
        cid = (await self.call("POST", "/conversations"))["id"]
        self.db.set_settings({"improve_prompts": True})
        m = self.db.add_message(cid, "user", "chat", "Write a short story about rain.")
        queue = self.engine.listen(cid)
        wait = asyncio.Event()

        async def hang(_):
            await wait.wait()

        with mock.patch.object(self.engine, "improve", hang):
            task = asyncio.create_task(self.engine._improve_message(m["id"]))
            await asyncio.sleep(0.02)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        phases = []
        while not queue.empty():
            ev = queue.get_nowait()
            if ev["type"] == "phase":
                phases.append(ev["text"])
        self.assertEqual(phases, ["Improving the prompt", None])

        # Deleting a conversation cancels any pending background naming task.
        self.engine.unnamed[cid] = ("Title", "hi")
        self.engine._start("name:" + cid, wait.wait(), cid)
        self.assertIn("name:" + cid, self.engine.tasks)
        await self.call("DELETE", f"/conversations/{cid}")
        self.assertNotIn("name:" + cid, self.engine.tasks)
        self.assertNotIn(cid, self.engine.unnamed)

    @unittest.skipUnless(config.COMFY_PYTHON.is_file(), "needs the installed ComfyUI")
    async def test_videos_are_joined(self):
        cid = (await self.call("POST", "/conversations"))["id"]
        ids = []
        for shade in ("40", "200"):
            m = self.db.add_message(cid, "assistant", "media", "clip " + shade)
            m = self.db.update_message(m["id"], meta={"kind": "video", "seconds": 2, "file": f"{m['id']}.mp4"})
            subprocess.run([str(config.COMFY_PYTHON), "-I", "-c", VIDEO, str(self.engine.media_file(m) or
                            self.engine.media_dir / m["meta"]["file"]), shade], check=True)
            ids.append(m["id"])
        await self.call("POST", f"/conversations/{cid}/join", {"fade": 0.5, "clips": [
            {"id": ids[0]}, {"id": ids[1], "start": 0.5}]})
        joined = (await self.done(cid))[-1]
        self.assertEqual((joined["status"], joined["meta"]["seconds"]), ("complete", 3.0), joined)
        self.assertEqual(len(await self.call("GET", "/videos")), 3)
        # joined videos are for the user: no model reads about them, and they are not made by a model
        await self.call("POST", f"/messages/{joined['id']}/make", {"prompt": "x"}, 400)
        await self.call("POST", f"/conversations/{cid}/join", {"clips": [{"id": 999}]}, 400)
        await self.call("POST", f"/conversations/{cid}/join", {"clips": [{"id": ids[0], "start": 1, "end": 1.1}]}, 400)
        self.assertFalse(list(self.engine.media_dir.glob("*.part*")))


class NewModelTests(unittest.TestCase):
    """A model that comes with an update must work from its manifest entry alone."""

    def setUp(self):
        self.old = next(m for m in media.MODELS.values() if m["kind"] == "video")
        self.new = {**self.old, "id": "new-video", "name": "New"}

    def test_a_second_video_model_can_be_chosen(self):
        with mock.patch.dict(media.MODELS, {"new-video": self.new}), mock.patch.object(media, "installed", lambda m: True):
            self.assertEqual(media.settle("video", {"model": "new-video"})["model"], "new-video")
            self.assertEqual(media.settle("video", {})["model"], self.old["id"])

    def test_the_old_one_is_used_until_the_new_standard_is_installed(self):
        with mock.patch.dict(media.MODELS, {"new-video": self.new}), \
                mock.patch.dict(media.ROLES, {"video": "new-video"}), \
                mock.patch.object(media, "installed", lambda m: m["id"] != "new-video"):
            self.assertIn("video", media.available())
            self.assertEqual(media.settle("video", {"model": "new-video"})["model"], self.old["id"])
            row = next(r for r in media.listing() if r["standard"] and r["kind"] == "video")
            self.assertEqual(row["id"], self.old["id"])


if __name__ == "__main__":
    unittest.main()
