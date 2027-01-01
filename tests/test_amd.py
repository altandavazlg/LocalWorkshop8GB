"""Tests for AMD cards: detection, the right packages, and the problem report. No AMD card is needed."""
import io
import json
import re
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

WORKSPACE = Path(__file__).resolve().parent.parent / "workspace"
sys.path.insert(0, str(WORKSPACE))
import setup_env  # noqa: E402
from app import db, graphics  # noqa: E402

MANIFEST = json.loads((WORKSPACE / "manifest.json").read_text(encoding="utf-8"))
RX6600 = {"maker": "amd", "name": "AMD Radeon RX 6600", "total_mb": 8176, "used_mb": 0, "driver": None,
          "chip": "gfx1032"}
RTX = {**RX6600, "maker": "nvidia", "name": "RTX", "chip": None}
GB = 2**30


class CardTests(unittest.TestCase):
    def setUp(self):
        for p in (mock.patch.object(graphics, "_used", return_value=3 * GB),
                  mock.patch.object(graphics.os, "name", "nt")):
            p.start()
            self.addCleanup(p.stop)

    def read(self, cards, nvidia=None):
        with mock.patch.object(graphics, "_nvidia", return_value=nvidia), \
                mock.patch.object(graphics, "_windows_cards", return_value=cards):
            return graphics.read()

    def test_cards_are_recognized(self):
        card = self.read([(0x1002, 0x73FF, "AMD Radeon RX 6600", 8 * GB, "luid")])
        self.assertEqual((card["maker"], card["chip"], card["total_mb"], card["used_mb"]),
                         ("amd", "gfx1032", 8192, 3072))
        for device, chip in ((0x73BF, "gfx1030"), (0x73DF, "gfx1031"), (0x743F, "gfx1034"),
                             (0x744C, "gfx1100"), (0x747E, "gfx1101"), (0x7480, "gfx1102"),
                             (0x7550, "gfx1201"), (0x7590, "gfx1200"), (0x731F, None)):
            self.assertEqual(graphics.chip(0x1002, device), chip, hex(device))

    def test_the_right_card_is_taken(self):
        inside = (0x1002, 0x164E, "AMD Radeon(TM) Graphics", GB // 2, "a")
        self.assertIsNone(self.read([inside]))  # part of the processor
        self.assertIsNone(self.read([(0x8086, 1, "Intel", 8 * GB, "a")]))
        card = (0x1002, 0x73FF, "RX 6600", 8 * GB, "b")
        self.assertEqual(self.read([inside, card])["name"], "RX 6600")
        self.assertEqual(self.read([card], RTX)["maker"], "nvidia")


class PackageTests(unittest.TestCase):
    def test_only_the_packages_of_the_chip(self):
        chips = {c for _, _, c in graphics.CHIPS}
        for chip in chips:
            text = setup_env.amd_packages(chip)
            self.assertNotIn("device-gfx", re.sub(rf"device-({chip}|gfx110x|gfx12-0)==", "", text))
            for part in ("amd-torch-device", "amd-torchvision-device", "rocm-sdk-device"):
                self.assertIn(f"\n{part}-{chip}==", text)
            names = re.findall(r"^([a-z0-9][a-z0-9.-]*)==", text, re.M)
            self.assertEqual(len(names), len(re.findall(r"== ?\S+ \\\n +--hash=sha256:", text)), chip)
            for needed in ("torch", "torchvision", "numpy", "av", "aiohttp", "rocm"):
                self.assertIn(needed, names)
        self.assertIn("gfx110x==", setup_env.amd_packages("gfx1102"))
        self.assertNotIn("gfx110x==", setup_env.amd_packages("gfx1032"))
        self.assertIn("gfx12-0==", setup_env.amd_packages("gfx1200"))

    def test_one_package_is_split_off_with_its_checksums(self):
        whole = setup_env.amd_packages("gfx1032")
        most, one = setup_env.split_packages(whole, "rocm-sdk-core")
        self.assertRegex(one, r"^rocm-sdk-core==\S+ \\\n +--hash=sha256:\w{64}\n$")
        self.assertNotIn("rocm-sdk-core==", most)
        self.assertEqual(sorted(whole.split()), sorted((most + one).split()))

    @unittest.skipUnless(sys.platform == "win32", "about Windows")
    def test_long_paths_are_removed(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            deep = "\\\\?\\" + str(root / "a.dist-info" / ("x" * 100) / ("y" * 100) / "z")
            setup_env.os.makedirs(deep)
            for place in (deep, "\\\\?\\" + str(root)):
                with open(place + "\\LICENSE.txt", "w") as f:
                    f.write("x")
            setup_env.remove_long_paths(root)
            left = [p for p in root.rglob("*") if p.is_file()]
            self.assertEqual(left, [root / "LICENSE.txt"])
            self.assertLess(max(len(str(p)) for p in root.rglob("*")), 260)

    def test_setup_chooses_by_card(self):
        picture = MANIFEST["media_models"][0]
        with tempfile.TemporaryDirectory() as home, mock.patch.object(setup_env, "HOME", Path(home)):
            def names(card):
                with mock.patch.object(graphics, "read", return_value=card):
                    return [n for n, _ in setup_env.steps(MANIFEST, [], [picture], False)]
            self.assertEqual(names(RX6600)[0], "ComfyUI for AMD")
            self.assertEqual(names(RTX)[0], "ComfyUI")
            with self.assertRaisesRegex(setup_env.SetupError, "untick"):
                names({**RX6600, "chip": None})
            ready = Path(home) / "comfyui" / "amd" / "ready.txt"
            ready.parent.mkdir(parents=True)
            ready.write_text(setup_env.amd_stamp(MANIFEST["runtime"]["comfyui_amd"], "gfx1032"))
            self.assertEqual(names(RX6600), [picture["name"]])
            self.assertEqual(names({**RX6600, "chip": "gfx1201"})[0], "ComfyUI for AMD")  # another card
            self.assertEqual(names(RTX)[0], "ComfyUI")

    def test_the_check_mentions_amd_without_calling_it_a_problem(self):
        with tempfile.TemporaryDirectory() as home, mock.patch.object(setup_env, "HOME", Path(home)), \
                mock.patch.object(setup_env.local_ollama, "version", return_value=None):
            for card, media in ((RX6600, True), ({**RX6600, "chip": None}, False)):
                with mock.patch.object(graphics, "read", return_value=card):
                    report = setup_env.check(MANIFEST)
                self.assertIn("still being tested", report["note"])
                self.assertFalse([p for p in report["problems"] if "graphics card" in p])
                self.assertEqual({m["default_install"] for m in report["media"]}, {media})


class ReportTests(unittest.TestCase):
    def test_nothing_private_is_in_the_report(self):
        from app import report
        home = Path.home()
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            (folder / "logs").mkdir()
            (folder / "logs" / "comfyui.log").write_text(f"error in {home}\\x and {home.as_posix()}/y", "utf-8")
            data = db.DB(folder / "w.db")
            c = data.create_conversation("m", title="SECRET title")["id"]
            data.add_message(c, "user", "chat", "SECRET question")
            m = data.add_message(c, "assistant", "media", "SECRET picture", model="x")
            data.update_message(m["id"], status="error", note="ComfyUI reported an error: no kernel",
                                meta={"kind": "image", "size": "wide", "source": "SECRET file", "time_s": 9})
            buffer = io.BytesIO()
            with mock.patch.object(report.config, "HOME", folder):
                report.write(buffer, data, {"gpu": RX6600, "finished": [{"title": "SECRET"}]})
            data.close()
        with zipfile.ZipFile(buffer) as z:
            everything = "".join(z.read(n).decode() for n in z.namelist())
            facts = json.loads(z.read("report.json"))
        self.assertNotIn("SECRET", everything)
        self.assertNotIn(home.name.lower() + "\\x", everything.lower())
        self.assertIn("%USERPROFILE%", everything)
        self.assertEqual(facts["answers"][0], {"kind": "image", "model": "x", "status": "error", "size": "wide",
                                               "time_s": 9, "note": "ComfyUI reported an error: no kernel"})
        self.assertEqual(facts["gpu"]["chip"], "gfx1032")


class ServerReportTests(unittest.IsolatedAsyncioTestCase):
    async def test_problem_report_still_works_when_ollama_is_down(self):
        try:
            import httpx
            from app import server
            from app.ollama import ModelError
            from test_app import FakeOllama
        except ImportError as e:
            raise unittest.SkipTest(f"needs the program's own Python: {e}") from e
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            fake = FakeOllama()
            app = server.create_app(fake.client(), Path(folder), lambda: RX6600)
            life = app.router.lifespan_context(app)
            await life.__aenter__()
            try:
                async def down(*a, **k):
                    raise ModelError("Ollama is not running.")
                app.state.inner["ollama"].models = down
                app.state.inner["ollama"].version = down
                async with httpx.AsyncClient(
                        transport=httpx.ASGITransport(app), base_url="http://127.0.0.1:8765",
                        headers={"X-Workshop": "1"}) as http:
                    r = await http.post("/api/report")
                    self.assertEqual(r.status_code, 200, r.text)
                    dl = await http.get(r.json()["address"])
                    self.assertEqual(dl.status_code, 200)
                    with zipfile.ZipFile(io.BytesIO(dl.content)) as z:
                        facts = json.loads(z.read("report.json"))
                    self.assertEqual(facts["gpu"]["chip"], "gfx1032")
                    self.assertIn("not running", facts["problem"])
            finally:
                await life.__aexit__(None, None, None)


if __name__ == "__main__":
    unittest.main()
