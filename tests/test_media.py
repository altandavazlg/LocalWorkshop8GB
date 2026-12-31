"""Tests for pictures and videos, with a fake studio: no GPU, ComfyUI or models needed."""
import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "workspace"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import httpx
    from app import media, prompts, server
    from app.db import DB
    from app.engine import Busy, Engine
    from app.ollama import ModelError
    from test_app import DEEPSEEK, GEMMA, QWEN, TINY_PNG, FakeOllama
except ImportError as e:
    raise unittest.SkipTest(f"needs the program's own Python: {e}") from None

IMAGE = "Here you go.\n```image\nsize: portrait\nprompt: A red fox in the snow,\nsoft light\n```"


class FakeStudio:
    def __init__(self):
        self.jobs, self.freed, self.loaded, self.wait, self.fail = [], 0, False, None, None

    async def render(self, spec, seed, source, report):
        self.jobs.append((spec, seed, source))
        self.loaded = True
        report("Step 1 of 4")
        if self.wait:
            await self.wait.wait()
        if self.fail:
            raise ModelError(self.fail)
        return (b"png", ".png") if spec["kind"] == "image" else (b"mp4", ".mp4")

    async def free(self):
        self.freed += self.loaded
        self.loaded = False

    async def close(self):
        pass


class Base(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        patch = mock.patch.object(media, "installed", lambda model: True)
        patch.start()
        self.addCleanup(patch.stop)
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name)
        self.fake, self.studio = FakeOllama(), FakeStudio()


class EngineTests(Base):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.fake.wanted = "image"
        self.db = DB(self.data / "t.db")
        self.engine = Engine(self.db, self.fake.client(), self.data, self.studio)
        self.cid = self.db.create_conversation(None)["id"]

    async def asyncTearDown(self):
        await self.engine.close()
        self.db.close()

    async def finish(self):
        while self.engine.tasks:
            await asyncio.gather(*self.engine.tasks.values(), return_exceptions=True)
            await asyncio.sleep(0)

    def last(self):
        return self.db.messages(self.cid)[-1]

    async def offered(self):
        self.fake.script[QWEN] = lambda path, body: IMAGE
        self.engine.ask(self.cid, "Draw a fox", QWEN)
        await self.finish()
        return self.last()

    async def test_a_model_offers_and_only_the_user_starts(self):
        m = await self.offered()
        answer = self.db.messages(self.cid)[-2]
        self.assertEqual(answer["content"], "Here you go.")
        self.assertEqual((m["kind"], m["status"], m["meta"]["size"], m["content"]),
                         ("media", "proposed", "portrait", "A red fox in the snow,\nsoft light"))
        self.assertEqual(self.studio.jobs, [])
        self.engine.make(m["id"], {"prompt": "A blue fox", "steps": 8, "seed": 5})
        await self.finish()
        spec, seed, source = self.studio.jobs[0]
        self.assertEqual((spec["prompt"], spec["steps"], spec["size"], seed, source),
                         ("A blue fox", 8, "portrait", 5, None))
        m = self.last()
        self.assertEqual((m["status"], m["content"], m["meta"]["used_seed"]),
                         ("complete", "A blue fox", 5))
        self.assertEqual(self.engine.media_file(m).read_bytes(), b"png")

    async def test_another_one_keeps_the_first(self):
        m = await self.offered()
        for _ in range(2):
            self.engine.make(m["id"])
            await self.finish()
        made = [x for x in self.db.messages(self.cid) if x["kind"] == "media"]
        self.assertEqual([x["status"] for x in made], ["complete"] * 2)
        self.assertEqual(len(list(self.engine.media_dir.iterdir())), 2)

    async def test_models_see_what_was_offered_and_changed(self):
        m = await self.offered()
        self.engine.make(m["id"], {"prompt": "A blue fox"})
        await self.finish()
        self.engine.ask(self.cid, "Now at night", QWEN)
        await self.finish()
        sent = self.fake.requests[-1][1]["messages"]
        self.assertEqual([x["role"] for x in sent], ["system", "user", "assistant", "user"])
        self.assertIn("prompt: A blue fox", sent[2]["content"])
        self.assertIn("```image", sent[0]["content"])

    async def test_answering_again_replaces_unused_offers_only(self):
        m = await self.offered()
        self.engine.retry(self.cid)
        await self.finish()
        self.assertIsNone(self.db.message(m["id"]))
        self.assertEqual([x["kind"] for x in self.db.messages(self.cid)], ["chat", "chat", "media"])
        self.engine.make(self.last()["id"])
        await self.finish()
        with self.assertRaises(ModelError):
            self.engine.retry(self.cid)

    async def test_own_words_are_made_at_once(self):
        self.engine.create(self.cid, "a lighthouse", {"kind": "video", "seconds": 3})
        await self.finish()
        self.assertEqual(self.fake.requests, [])
        self.assertEqual(self.studio.jobs[0][0]["prompt"], "a lighthouse")
        self.assertEqual(self.last()["meta"]["file"], f"{self.last()['id']}.mp4")

    async def test_a_model_writes_the_prompt_but_the_users_settings_count(self):
        self.fake.script[GEMMA] = lambda path, body: "```video\nseconds: 5\nprompt: Long text\n```"
        self.engine.create(self.cid, "deniz", {"kind": "video", "seconds": 2, "size": None}, GEMMA)
        await self.finish()
        m = self.last()
        self.assertEqual((m["status"], m["meta"]["seconds"]), ("proposed", 2))
        self.assertIn('"video"', self.fake.requests[0][1]["messages"][-1]["content"])
        self.fake.script[GEMMA] = lambda path, body: "Just a description."
        self.engine.retry(self.cid)
        await self.finish()
        self.assertEqual((self.last()["kind"], self.last()["content"]),
                         ("media", "Just a description."))

    async def test_the_gpu_changes_hands(self):
        self.engine.create(self.cid, "x", {"kind": "image"})
        await self.finish()
        self.assertTrue(self.studio.loaded)
        self.engine.ask(self.cid, "hello", QWEN)
        await self.finish()
        self.assertEqual((self.studio.loaded, self.studio.freed), (False, 1))

    async def test_stopping_and_errors_can_be_repeated(self):
        self.studio.wait = asyncio.Event()
        self.engine.create(self.cid, "x", {"kind": "image"})
        await asyncio.sleep(0.05)
        with self.assertRaises(Busy):
            self.engine.make(self.last()["id"])
        await self.engine.stop(self.cid)
        self.assertEqual(self.last()["status"], "stopped")
        self.studio.wait, self.studio.fail = None, "no memory"
        self.engine.make(self.last()["id"])
        await self.finish()
        self.assertEqual((self.last()["status"], self.last()["note"]), ("error", "no memory"))
        self.studio.fail = None
        self.engine.make(self.last()["id"])
        await self.finish()
        self.assertEqual((self.last()["status"], self.last()["note"]), ("complete", None))
        self.assertEqual(len(self.db.messages(self.cid)), 2)

    async def test_changing_a_picture(self):
        with self.assertRaises(ModelError):
            self.engine.create(self.cid, "x", {"kind": "image", "source": "other"})
        self.db.create_file("pic", self.cid, "a.png", "image", "ready", ready=1)
        self.engine.folder("pic").mkdir()
        (self.engine.folder("pic") / "original").write_bytes(TINY_PNG)
        self.fake.script[GEMMA] = lambda path, body: "```image\nchange: yes\nprompt: At night\n```"
        self.engine.ask(self.cid, "Make it night", GEMMA)
        await self.finish()
        self.assertIn("change: yes", self.fake.requests[-1][1]["messages"][0]["content"])
        self.engine.make(self.last()["id"])
        await self.finish()
        self.assertEqual(self.studio.jobs[0][2], TINY_PNG)

    async def test_only_the_conclusion_of_a_discussion_may_offer(self):
        for m in (QWEN, GEMMA, DEEPSEEK):
            self.fake.script[m] = lambda path, body: IMAGE
        self.engine.discuss(self.cid, "A film about a fox", [QWEN, GEMMA, DEEPSEEK], 1)
        await self.finish()
        self.assertEqual([m["kind"] for m in self.db.messages(self.cid)].count("media"), 1)
        self.assertEqual(self.last()["kind"], "media")
        self.assertEqual(self.db.last_run(self.cid)["status"], "complete")
        offers = ["```image" in b["messages"][0]["content"] for _, b in self.fake.requests]
        self.assertEqual(offers, [False] * 6 + [True])

    async def test_a_question_gets_an_answer_and_not_a_picture(self):
        def reply(path, body):
            return IMAGE if "```image" in body["messages"][0]["content"] else "In 1888."
        self.fake.script[QWEN], self.fake.wanted = reply, "text"
        self.engine.ask(self.cid, "What was the first film?", QWEN)
        await self.finish()
        self.assertEqual((self.last()["kind"], self.last()["content"], self.last()["status"]),
                         ("chat", "In 1888.", "complete"))

    async def test_an_offer_nobody_wanted_is_taken_back_after_a_discussion(self):
        for wanted, media_left in (("text", 0), (None, 1), ("image", 1)):
            cid, self.fake.wanted = self.db.create_conversation(None)["id"], wanted
            for m in (QWEN, GEMMA):
                self.fake.script[m] = lambda path, body: "Tea.\n\n" + IMAGE
            self.engine.discuss(cid, "Tea or coffee?", [QWEN, GEMMA], 0)
            await self.finish()
            kinds = [m["kind"] for m in self.db.messages(cid)]
            self.assertEqual((kinds.count("media"), kinds.count("conclusion")), (media_left, 1), wanted)
            self.assertEqual(self.db.last_run(cid)["status"], "complete")

    async def test_a_failed_second_question_loses_nothing(self):
        self.fake.wanted = None
        self.assertEqual((await self.offered())["kind"], "media")
        self.fake.script.clear()
        cid = self.db.create_conversation(None)["id"]
        self.engine.discuss(cid, "Tea or coffee?", [QWEN, GEMMA], 0)
        await self.finish()
        self.assertEqual(self.db.last_run(cid)["status"], "complete")

    async def test_a_forgotten_offer_is_made_up_for(self):
        def reply(path, body):
            text = body["messages"][-1]["content"]
            return "```video\nprompt: Waves\n```" if "pressed the button" in text else "Words"
        self.fake.wanted = "video"
        for m in (QWEN, GEMMA):
            self.fake.script[m] = reply
        self.engine.discuss(self.cid, "We need a video", [QWEN, GEMMA], 0)
        await self.finish()
        self.assertEqual((self.last()["kind"], self.last()["content"]), ("media", "Waves"))

    async def test_a_discussion_that_should_lead_to_a_video_always_does(self):
        replies = iter(["Position"] * 2 + ["Conclusion", "```video\nprompt: Waves\n```"])
        for m in (QWEN, GEMMA):
            self.fake.script[m] = lambda path, body: next(replies)
        self.engine.discuss(self.cid, "x", [QWEN, GEMMA], 0, make="video")
        await self.finish()
        self.assertEqual([m["kind"] for m in self.db.messages(self.cid)],
                         ["topic", "opening", "opening", "conclusion", "describe", "media"])
        self.assertEqual((self.last()["content"], self.last()["meta"]["kind"]), ("Waves", "video"))
        self.db.set_settings({"keep_summary": False})
        self.engine.ask(self.cid, "thanks", QWEN)
        await self.finish()
        self.assertNotIn("describe", [m["kind"] for m in self.db.messages(self.cid)])

    async def test_make_refuses_when_media_is_not_installed(self):
        m = await self.offered()
        with mock.patch.object(media, "installed", lambda model: False):
            with self.assertRaisesRegex(ModelError, "not installed"):
                self.engine.make(m["id"])

    async def test_discussion_broadcasts_run_status_updates(self):
        queue = self.engine.listen(self.cid)
        self.fake.script[GEMMA] = []
        self.engine.discuss(self.cid, "Broken", [QWEN, GEMMA], 0)
        await self.finish()
        runs = []
        while not queue.empty():
            ev = queue.get_nowait()
            if ev["type"] == "run":
                runs.append(ev["run"]["status"])
        self.assertEqual(runs, ["running", "error"])


class SettingsTests(unittest.TestCase):
    def test_what_does_not_fit_is_replaced(self):
        s = media.settle("video", {"prompt": " x ", "seconds": 600, "size": "huge", "steps": 1,
                                   "seed": -1, "source": "f", "model": "nothing"})
        self.assertEqual((s["seconds"], s["size"], s["steps"], s["seed"], s["source"]),
                         (4, "landscape", 30, None, None))
        self.assertIsNone(media.settle("image", {"prompt": "x", "seed": True})["seed"])
        self.assertEqual(media.settle("image", {"prompt": "x", "seed": 4294967295})["seed"],
                         4294967295)
        video = next(m for m in media.listing() if m["kind"] == "video")
        self.assertEqual(video["fps"], 16)

    def test_every_workflow_takes_its_settings(self):
        for model in media.MODELS.values():
            for size, (width, height) in model["sizes"].items():
                spec = media.settle(model["kind"], {"model": model["id"], "prompt": "abc",
                                                    "size": size, "steps": 20})
                text = json.dumps(media.workflow(spec, 77))
                for part in ('"abc"', "77", str(width), str(height)):
                    self.assertIn(part, text)
                self.assertEqual((width % 16, height % 16), (0, 0))
            if model["can_edit"]:
                self.assertIn('"image": "s.png"', json.dumps(media.workflow(spec, 1, "s.png")))
        self.assertEqual(media.workflow(media.settle("video", {"seconds": 5}), 1)["6"]["inputs"]
                         ["length"], 81)

    def test_blocks(self):
        text, found = media.offers("a\n```video\nseconds: 3\nPrompt: one: two\n```\nb")
        self.assertEqual((text, found), ("a\n\nb", [{"kind": "video", "prompt": "one: two",
                                                    "seconds": 3}]))
        for other in ("```python\nprompt: x\n```", "```image\nno description\n```", "plain"):
            self.assertEqual(media.offers(other)[1], [])
        self.assertEqual(media.offers("```image\nprompt: cut off")[1][0]["prompt"], "cut off")
        again = media.block({"kind": "video", "size": "square", "seconds": 3}, "p")
        self.assertEqual(media.offers(again)[1][0]["size"], "square")

    def test_models_are_told_only_what_is_installed(self):
        self.assertNotIn("```", prompts.offer([]))
        self.assertNotIn("```video", prompts.offer(["image"]))
        self.assertNotIn("change: yes", prompts.offer(["image", "video"]))


class StudioTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.home, self.calls, self.history = Path(temp.name), [], {}
        for name in ("input", "output"):
            (self.home / name).mkdir()
        self.studio = media.Studio(self.home, httpx.MockTransport(self.answer))
        for name, value in (("start", mock.AsyncMock()), ("_watch", mock.AsyncMock())):
            setattr(self.studio, name, value)
        self.studio.process = mock.Mock(poll=lambda: None)
        self.unused = 10 * 2**30

    def answer(self, request):
        path = request.url.path
        self.calls.append(path)
        if path == "/api/prompt":
            return httpx.Response(200, json={"prompt_id": "j"})
        if path.startswith("/api/history"):
            return httpx.Response(200, json=self.history)
        if path == "/api/view":
            return httpx.Response(200, content=b"data")
        if path == "/api/queue":
            return httpx.Response(200, json={"queue_running": [], "queue_pending": []})
        if path == "/api/system_stats":
            return httpx.Response(200, json={"devices": [{"vram_free": self.unused,
                                                          "vram_total": 10 * 2**30}]})
        return httpx.Response(200, json={})

    def render(self):
        return self.studio.render(media.settle("image", {"prompt": "x"}), 1, b"src", lambda t: None)

    async def test_result_is_fetched_and_leftovers_removed(self):
        (self.home / "output" / "a.png").write_bytes(b"data")
        self.history = {"j": {"outputs": {"13": {"images": [
            {"filename": "a.png", "subfolder": "", "type": "output"}]}}}}
        self.assertEqual(await self.render(), (b"data", ".png"))
        self.assertEqual([*(self.home / "output").iterdir(), *(self.home / "input").iterdir()], [])

    async def test_error_is_explained(self):
        self.history = {"j": {"status": {"status_str": "error", "messages": [
            ["execution_error", {"exception_message": "CUDA out of memory"}]]}}}
        with self.assertRaisesRegex(ModelError, "not enough graphics memory"):
            await self.render()

    async def test_stopping_cancels_the_job(self):
        task = asyncio.create_task(self.render())
        await asyncio.sleep(0.05)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertIn("/api/interrupt", self.calls)

    async def test_memory_that_is_not_given_back_ends_the_process(self):
        self.studio.loaded, process = True, self.studio.process
        await self.studio.free()
        process.kill.assert_not_called()
        self.studio.loaded, self.unused = True, 2**30
        with mock.patch.object(media.asyncio, "sleep", mock.AsyncMock()):
            await self.studio.free()
        process.kill.assert_called_once()
        self.assertFalse(self.studio.loaded)

    async def test_dead_comfyui_clears_loaded_state(self):
        self.studio.process = mock.Mock(poll=lambda: 1)
        with self.assertRaisesRegex(ModelError, "stopped unexpectedly"):
            await self.render()
        self.assertFalse(self.studio.loaded)
        self.assertIsNone(self.studio.process)
        self.studio.loaded = True
        self.studio.process = mock.Mock(poll=lambda: 1)
        await self.studio.free()
        self.assertFalse(self.studio.loaded)


class ServerTests(Base):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.app = server.create_app(self.fake.client(), self.data, lambda: None, self.studio)
        self.life = self.app.router.lifespan_context(self.app)
        await self.life.__aenter__()
        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(self.app),
                                      base_url="http://127.0.0.1:8765", headers={"X-Workshop": "1"})
        self.cid = (await self.http.post("/api/conversations")).json()["id"]

    async def asyncTearDown(self):
        await self.http.aclose()
        await self.life.__aexit__(None, None, None)

    async def made(self, **body):
        r = await self.http.post(f"/api/conversations/{self.cid}/media", json=body)
        self.assertEqual(r.status_code, 200, r.text)
        engine = self.app.state.inner["engine"]
        while engine.tasks:
            await asyncio.sleep(0.01)
        return (await self.http.get(f"/api/conversations/{self.cid}")).json()["messages"][-1]

    async def test_make_view_use_and_delete(self):
        self.assertEqual(len((await self.http.get("/api/media")).json()), 2)
        m = await self.made(kind="image", text="kırmızı tilki / test")
        r = await self.http.get(f"/api/messages/{m['id']}/file?download=1")
        self.assertEqual((r.content, r.headers["content-type"]), (b"png", "image/png"))
        self.assertIn("attachment", r.headers["content-disposition"])
        f = (await self.http.post(f"/api/messages/{m['id']}/use")).json()
        self.assertEqual((f["kind"], f["active"]), ("image", 1))
        await self.http.delete(f"/api/conversations/{self.cid}")
        self.assertEqual(list((self.data / "media").iterdir()), [])

    async def test_wrong_requests(self):
        url = f"/api/conversations/{self.cid}/media"
        for body in ({"kind": "music", "text": "x"}, {"kind": "image", "text": ""}):
            self.assertEqual((await self.http.post(url, json=body)).status_code, 422)
        r = await self.http.post(url, json={"kind": "image", "text": "x", "writer": "no:1"})
        self.assertEqual(r.status_code, 400)
        self.assertEqual((await self.http.post("/api/messages/99/make",
                                               json={"prompt": "x"})).status_code, 404)
        m = await self.made(kind="video", text="x")
        self.assertEqual((await self.http.post(f"/api/messages/{m['id']}/use")).status_code, 400)


if __name__ == "__main__":
    unittest.main()
