"""Tests for the manifest, setup and saved data of earlier versions."""
import hashlib
import http.server
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

WORKSPACE = Path(__file__).resolve().parent.parent / "workspace"
sys.path.insert(0, str(WORKSPACE))
import setup_env  # noqa: E402
from app import db  # noqa: E402

MANIFEST = json.loads((WORKSPACE / "manifest.json").read_text(encoding="utf-8"))


class ManifestTests(unittest.TestCase):
    def test_every_entry_is_complete(self):
        models = MANIFEST["models"]
        ids = [m["id"] for m in models]
        self.assertEqual(len(ids), len(set(ids)))
        for m in models:
            for key in ("name", "maker", "license", "base", "label", "good_for", "text_model",
                        "reads_documents", "optional", "default_install", "default_in_discussion",
                        "download_gb", "chat_format", "vision_model"):
                self.assertIn(key, m, m["id"])
            self.assertRegex(m["weights"], r"^[0-9a-f]{12}$")
            s = m["source"]
            if s["type"] == "huggingface_gguf":
                self.assertRegex(s["revision"], r"^[0-9a-f]{40}$")  # a fixed state, not "main"
                self.assertTrue(s["weights_sha256"].startswith(m["weights"]))
        for m in MANIFEST["media_models"]:
            self.assertRegex(m["revision"], r"^[0-9a-f]{40}$")
            for f in m["files"]:
                self.assertRegex(f["sha256"], r"^[0-9a-f]{64}$")
                self.assertGreater(f["bytes"], 10**6)
            self.assertTrue((WORKSPACE / "workflows" / m["workflow"]).is_file())
            self.assertIn(m["steps"]["standard"], m["steps"]["choices"])
        for part in ("comfyui", "comfyui_amd", "ollama", "uv"):
            self.assertRegex(MANIFEST["runtime"][part]["sha256"], r"^[0-9a-f]{64}$")
        roles = MANIFEST["roles"]
        for role in ("main", "critic", "closer", "brief_reader"):
            self.assertIn(roles[role], ids)
        self.assertIn(roles["scan_reader"], [m["vision_model"] for m in models])
        self.assertGreaterEqual(sum(m["default_in_discussion"] for m in models), 2)

    def test_models_can_be_swapped_in_the_manifest_alone(self):
        new = json.loads(json.dumps(MANIFEST).replace("qwen3.5-text:9b", "next-main:9b").replace(
            "gemma4:e4b", "next-critic:4b").replace("flux2-klein-4b", "next-image-4b"))
        new["models"].reverse()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "manifest.json"
            path.write_text(json.dumps(new), encoding="utf-8")
            code = ("from stage0.profiles import profile; "
                    "import importlib.util as u; "
                    "print(profile('next-main:9b')['ctx']); "
                    "ok = u.find_spec('httpx'); "
                    "from app import catalog, media, prompts; "
                    "s = prompts.plan(['next-critic:4b', 'next-main:9b'], 1); "
                    "print(s[2]['model'], s[-1]['model'], catalog.MAIN, media.ROLES['image'])")
            out = subprocess.run([sys.executable, "-c", code], cwd=WORKSPACE, text=True,
                                 env={**os.environ, "WORKSHOP_MANIFEST": str(path)},
                                 capture_output=True)
        self.assertEqual(out.stdout.split(), ["32768", "next-critic:4b", "next-main:9b",
                                              "next-main:9b", "next-image-4b"], out.stderr)

    def test_no_model_names_are_fixed_in_the_program(self):
        names = {t for m in MANIFEST["models"] for t in (m["id"], m["vision_model"]) if t} | {
            m["id"] for m in MANIFEST["media_models"]}
        for path in [*(WORKSPACE / "app").glob("*.py"), *(WORKSPACE / "ui" / "src").glob("*.js*"),
                     WORKSPACE / "setup_env.py"]:
            text = path.read_text(encoding="utf-8")
            self.assertEqual([n for n in names if n in text], [], path.name)

    def test_python_packages_are_pinned(self):
        for name, _ in setup_env.ENVS.values():
            for line in (WORKSPACE / "app" / name).read_text(encoding="utf-8").splitlines():
                self.assertRegex(line, r"^[\w.-]+==\S+$")

    def test_setup_install_selection_defaults_and_flags(self):
        default_ids = [m["id"] for m in setup_env.selected_models(MANIFEST, install=True)]
        core_ids = [m["id"] for m in setup_env.selected_models(MANIFEST, install=True, core_only=True)]
        all_ids = [m["id"] for m in setup_env.selected_models(MANIFEST, install=True, all_models=True)]
        expected_core = [m["id"] for m in MANIFEST["models"] if not m["optional"]]
        expected_default = [m["id"] for m in MANIFEST["models"]
                            if not m["optional"] or m.get("default_install")]
        self.assertEqual(core_ids, expected_core)
        self.assertEqual(default_ids, expected_default)
        self.assertIn("deepseek-v4.1-flash-distill-abliterated:9b", default_ids)
        self.assertNotIn("deepseek-v4.1-flash-distill-abliterated:9b", core_ids)
        self.assertEqual(len(all_ids), len(MANIFEST["models"]))


class Files(http.server.BaseHTTPRequestHandler):
    content, ranges, cut = b"model " * 50000, [], False

    def do_GET(self):
        asked = re.match(r"bytes=(\d+)-", self.headers.get("Range") or "")
        start = int(asked.group(1)) if asked else 0
        self.ranges.append(start)
        body = self.content[start:]
        self.send_response(206 if asked else 200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if type(self).cut:
            type(self).cut = False
            body = body[:len(body) // 2]
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class DownloadTests(unittest.TestCase):
    def setUp(self):
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Files)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_port}/f"
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "f.gguf"
        Files.ranges.clear()
        out = mock.patch("builtins.print")
        out.start()
        self.addCleanup(out.stop)

    def test_continues_after_the_connection_breaks(self):
        Files.cut = True
        setup_env.download(self.url, self.path, hashlib.sha256(Files.content).hexdigest())
        self.assertEqual(self.path.read_bytes(), Files.content)
        self.assertEqual(Files.ranges, [0, len(Files.content) // 2])

    def test_a_changed_file_is_not_accepted(self):
        with self.assertRaises(setup_env.SetupError):
            setup_env.download(self.url, self.path, "0" * 64)
        self.assertEqual(list(self.path.parent.iterdir()), [])

    def test_picture_models_are_downloaded_once(self):
        f = {"path": "vae/x.safetensors", "bytes": len(Files.content),
             "sha256": hashlib.sha256(Files.content).hexdigest()}
        model = {"name": "X", "files": [f], "repo": "a/b", "revision": "c", "repo_folder": "d",
                 "base_url": self.url}
        with mock.patch.object(setup_env, "HOME", self.path.parent):
            self.assertIn("x.safetensors", setup_env.media_state(model))
            setup_env.install_media(model)
            setup_env.install_media(model)
            self.assertEqual(setup_env.media_state(model), "installed")
        self.assertEqual(Files.ranges, [0])

    def test_image_part_is_removed_from_a_model(self):
        text = "# note\nFROM a\nFROM b\nTEMPLATE x\n"
        self.assertEqual(setup_env.text_only(text), "FROM a\nTEMPLATE x\n")
        with self.assertRaises(setup_env.SetupError):
            setup_env.text_only("FROM a\n")


class InstallTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        for patch in (mock.patch.object(setup_env, "HOME", self.home), mock.patch("builtins.print")):
            patch.start()
            self.addCleanup(patch.stop)

    def test_changed_packages_are_noticed_after_an_update(self):
        python = setup_env.env_python("app")
        python.parent.mkdir(parents=True)
        python.touch()
        with mock.patch.object(setup_env.subprocess, "run", return_value=mock.Mock(returncode=0)):
            self.assertTrue(setup_env.env_ready("app"))  # made before there was a stamp
            stamp = self.home / "app" / "requirements.txt"
            stamp.write_bytes(setup_env.requirements("app"))
            self.assertTrue(setup_env.env_ready("app"))
            stamp.write_bytes(b"old==1\n")
            self.assertFalse(setup_env.env_ready("app"))

    def test_deleting_a_model_keeps_what_others_use(self):
        models = [{"id": "a", "name": "A", "text_model": "a", "vision_model": "shared", "weights": "1"},
                  {"id": "b", "name": "B", "text_model": "b", "vision_model": "shared", "weights": "1"}]
        shared = {"path": "x/shared.bin"}
        media = [{"id": "m", "name": "M", "files": [shared, {"path": "x/m.bin"}]},
                 {"id": "n", "name": "N", "files": [shared]}]
        (self.home / "models" / "x").mkdir(parents=True)
        for name in ("shared.bin", "m.bin"):
            (self.home / "models" / "x" / name).touch()
        with mock.patch.object(setup_env, "installed_weights", lambda tag: "1"), \
                mock.patch.object(setup_env, "ollama") as run:
            setup_env.remove_models({"models": models, "media_models": media}, ["a", "m"])
        run.assert_called_once_with("rm", "a")
        self.assertEqual([f.name for f in (self.home / "models" / "x").iterdir()], ["shared.bin"])

    def test_deleting_a_model_frees_files_shared_only_with_uninstalled_models(self):
        shared = {"path": "x/shared.bin"}
        media = [{"id": "m", "name": "M", "files": [shared, {"path": "x/m.bin"}]},
                 {"id": "n", "name": "N", "files": [shared, {"path": "x/n-missing.bin"}]}]
        (self.home / "models" / "x").mkdir(parents=True)
        for name in ("shared.bin", "m.bin"):
            (self.home / "models" / "x" / name).touch()
        setup_env.save_media_sums({"x/shared.bin": "abc", "x/m.bin": "def"})
        setup_env.remove_models({"models": [], "media_models": media}, ["m"])
        self.assertEqual(list((self.home / "models" / "x").iterdir()), [])
        self.assertEqual(setup_env.media_sums(), {})

    def test_a_changed_picture_model_is_fetched_again(self):
        old, new = (hashlib.sha256(x).hexdigest() for x in (b"old!", b"new!"))
        path = self.home / "models" / "vae" / "v.bin"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"old!")
        model = {"id": "m", "name": "M", "repo": "r", "revision": "1", "repo_folder": "f",
                 "files": [{"path": "vae/v.bin", "bytes": 4, "sha256": old}]}
        self.assertEqual(setup_env.media_state(model), "installed")  # from before there was a list
        setup_env.note_media({"media_models": [model]})
        model["files"] = [{"path": "vae/v.bin", "bytes": 4, "sha256": new, "repo": "other", "repo_path": "x/y.bin"}]
        self.assertIn("missing", setup_env.media_state(model))

        def download(url, target, expected):
            self.assertTrue(url.endswith("/other/resolve/1/f/x/y.bin"), url)
            target.write_bytes(b"new!")
        with mock.patch.object(setup_env, "download", download):
            setup_env.install_media(model)
        self.assertEqual(setup_env.media_state(model), "installed")

    def test_models_with_a_task_are_selected_by_default(self):
        """Otherwise an update could give a task to a model that nobody was offered."""
        everything = {m["id"]: m for m in MANIFEST["models"] + MANIFEST["media_models"]}
        by_tag = {t: m for m in MANIFEST["models"] for t in setup_env.tags(m)}
        for role, name in MANIFEST["roles"].items():
            m = everything.get(name) or by_tag[name]
            self.assertTrue(not m.get("optional") or m.get("default_install"), role)

    def test_only_a_missing_or_old_ollama_is_replaced(self):
        with mock.patch.object(setup_env.local_ollama, "find", return_value=Path("ollama.exe")):
            wanted = MANIFEST["runtime"]["ollama_min_version"]
            self.assertIsNone(setup_env.ollama_problem(MANIFEST, wanted))
            self.assertIsNone(setup_env.ollama_problem(MANIFEST, "99.0.0"))
            self.assertIn("older", setup_env.ollama_problem(MANIFEST, "0.1.0"))
        with mock.patch.object(setup_env.local_ollama, "find", return_value=None):
            self.assertIn("missing", setup_env.ollama_problem(MANIFEST, None))

    def test_finished_steps_are_left_out(self):
        chat, picture = MANIFEST["models"][0], MANIFEST["media_models"][0]
        with mock.patch.object(setup_env, "env_ready", lambda name: name == "app"), \
                mock.patch.object(setup_env, "model_state", lambda m: "installed"):
            names = [n for n, _ in setup_env.steps(MANIFEST, [chat], [picture], True)]
        self.assertEqual(names, ["Python packages, PDF reader", "ComfyUI", picture["name"]])


class ReleaseTests(unittest.TestCase):
    def test_the_setup_program_contains_only_the_program(self):
        root = WORKSPACE.parent
        sys.path.insert(0, str(root))
        import build_release
        files = {f.relative_to(root).as_posix() for p in build_release.FILES for f in root.glob(p)
                 if f.is_file()}
        for needed in ("workspace/manifest.json", "workspace/app/server.py", "workspace/setup_env.py",
                       "workspace/app/requirements-pdf.txt", "workspace/ui/dist/index.html"):
            self.assertIn(needed, files)
        for name in files:
            self.assertNotRegex(name, r"(?i)\.(pdf|db|log|jsonl|pyc|png|mp4)$|^(docs|logs|tests|chats)/")
            text = (root / name).read_bytes().lower()
            self.assertNotIn(b"c:\\users\\", text, name)


class SavedDataTests(unittest.TestCase):
    def test_older_conversations_are_upgraded_and_copied_first(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "w.db"
            with mock.patch.object(db, "CHANGES", db.CHANGES[:1]):
                old = db.DB(path)
                cid = "c"
                old.run("INSERT INTO conversations VALUES ('c', 'T', NULL, 1, 1)")
                old.close()
            new = db.DB(path)
            new.create_file("f", cid, "a", "pdf", "ready")
            self.assertEqual((new.file("f")["page_range"], new.file("f")["reader"]), ("", "auto"))
            new.close()
            self.assertEqual(len(list(Path(folder).glob("w.db.before-*"))), 1)
            with mock.patch.object(db, "CHANGES", db.CHANGES[:1]):
                with self.assertRaises(RuntimeError):
                    db.DB(path)


if __name__ == "__main__":
    unittest.main()
