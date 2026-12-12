"""Offline checks (no API calls): python -m unittest discover tests"""
import os
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import gemini_video_summarizer_v2 as gvs
import housekeeping
import keystore
import prompting
from links import clean_url


class Links(unittest.TestCase):
    def test_tracking_removed(self):
        for raw, want in [
            ("https://www.instagram.com/reel/AbC123/?igsh=xyz&utm_source=a#x", "https://www.instagram.com/reel/AbC123/"),
            ("instagram.com/p/AbC/?img_index=2", "https://instagram.com/p/AbC/"),
            ("https://vm.tiktok.com/Z1/?k=1", "https://vm.tiktok.com/Z1/"),
            ("https://youtu.be/dQw4w9WgXcQ?si=abc", "https://youtu.be/dQw4w9WgXcQ"),
            ("https://www.youtube.com/watch?v=abc123&list=PL9&si=q&pp=z", "https://www.youtube.com/watch?v=abc123&list=PL9"),
            ("https://www.youtube.com/shorts/abc123?feature=share", "https://www.youtube.com/shorts/abc123"),
            ("https://www.facebook.com/watch/?v=55&mibextid=a", "https://www.facebook.com/watch/?v=55"),
            ("https://example.com/v?id=7&utm_medium=x&fbclid=y", "https://example.com/v?id=7"),
        ]:
            self.assertEqual(clean_url(raw), want, raw)

    def test_pasted_text(self):
        from links import split_sources
        self.assertEqual(split_sources("see https://www.instagram.com/reel/A/?igsh=1 https://youtu.be/B?si=2,", lambda p: False),
                         ["https://www.instagram.com/reel/A/", "https://youtu.be/B"])
        self.assertEqual(split_sources("a, b.mp4", lambda p: True), ["a, b.mp4"])

    def test_files_untouched(self):
        for path in (r"D:\videos\a, b?.mp4", "clip.mp4"):
            self.assertEqual(clean_url(path), path)


class Prompts(unittest.TestCase):
    def test_auto_offers_every_playbook(self):
        prompt = gvs.build_prompt("", "English")
        for name in prompting.category_names():
            self.assertIn(f"## {name}\n", prompt)

    def test_forced_template_only(self):
        gvs.TEMPLATE, gvs.EXTRA_INSTRUCTIONS = "Sports", "only the goals {x}"
        try:
            prompt = gvs.build_prompt("", "English")
        finally:
            gvs.TEMPLATE, gvs.EXTRA_INSTRUCTIONS = prompting.AUTO, ""
        self.assertIn("## Sports", prompt)
        self.assertNotIn("## Trading", prompt)
        self.assertIn("only the goals {x}", prompt)

    def test_chunk_and_merge_prompts_format(self):
        gvs.CHUNK_NOTES_PROMPT_TEMPLATE.format(idx=1, total=2, start_hms="00:00:00", recap_block="",
                                               language_line="", playbooks=prompting.playbooks())
        gvs.MERGE_PROMPT_TEMPLATE.format(total=2, header=prompting.header_block(),
                                         structure=prompting.report_structure(), combined_notes="n", language_line="")

    def test_quota_error_is_not_a_length_error(self):
        self.assertFalse(gvs.looks_like_length_error(Exception("429 RESOURCE_EXHAUSTED: token quota")))
        self.assertTrue(gvs.looks_like_length_error(Exception("400 INVALID_ARGUMENT: input too long")))


class Keys(unittest.TestCase):
    """Key and model choice, with stand-in clients (no network)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.rotator = gvs.KeyRotator(["k" * 30 + str(i) for i in range(3)], Path(self.tmp.name))
        self.calls = []

    def tearDown(self):
        self.tmp.cleanup()

    def clients(self, behaviour):
        calls = self.calls

        def client(i):
            def generate_content(model, **_):
                calls.append((i, model))
                return behaviour(i, model)
            return type("C", (), {"models": type("M", (), {"generate_content": staticmethod(generate_content)})})()

        self.rotator.clients = [client(i) for i in range(3)]

    def ask(self, model):
        return gvs.call_with_retries(self.rotator.cursor(), "models.generate_content", model=model, rate_model=model)

    def test_daily_quota_moves_on_without_waiting(self):
        def behaviour(i, model):
            if i == 0:
                raise Exception("429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'details': [{'violations': "
                                "[{'quotaId': 'GenerateRequestsPerDayPerProjectPerModel-FreeTier', 'quotaValue': '20'}]}]}}")
            return "ok"
        self.clients(behaviour)
        self.assertEqual(self.ask("m"), "ok")
        self.assertEqual([k for k, _ in self.calls], [0, 1])
        self.assertIsNone(self.rotator.ledger.wait_for(0, "m"))

    def test_disabled_key_is_skipped(self):
        def behaviour(i, model):
            if i == 0:
                raise Exception("401 UNAUTHENTICATED")
            return "ok"
        self.clients(behaviour)
        self.ask("m")
        self.assertEqual(self.rotator.live_keys(), 2)

    def test_retired_model_is_asked_once_and_dropped(self):
        def behaviour(i, model):
            raise Exception("404 NOT_FOUND no longer available")
        self.clients(behaviour)
        with self.assertRaises(Exception):
            self.ask("old")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(gvs.order_models(self.rotator.cursor(), ["old", "new"]), ["new", "old"])

    def test_blocked_video_stops_after_two_keys(self):
        def behaviour(i, model):
            raise Exception("403 PERMISSION_DENIED")
        self.clients(behaviour)
        with self.assertRaises(gvs.VideoUnavailable):
            gvs.generate_text(self.rotator.cursor(), "p", ["m1", "m2", "m3"])
        self.assertEqual(len(self.calls), 2)

    def test_zero_quota_model_is_dropped(self):
        def behaviour(i, model):
            raise Exception("429 RESOURCE_EXHAUSTED limit: 0, model: gemini-3-pro")
        self.clients(behaviour)
        with self.assertRaises(Exception):
            self.ask("pro")
        self.assertEqual(len(self.calls), 1)

    def test_resting_model_raises_instead_of_sleeping(self):
        for i in range(3):
            self.rotator.ledger.cool(i, "m", 600)
        with self.assertRaises(RuntimeError):
            self.ask("m")
        self.assertEqual(self.calls, [])

    def test_parallel_workers_take_different_keys(self):
        a, b = self.rotator.cursor(), self.rotator.cursor()
        a.pick_available("m")
        b.pick_available("m")
        self.assertNotEqual(a.idx, b.idx)


class Files(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def summary(self, folder, name):
        path = self.root / "summaries" / folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(name, encoding="utf-8")
        return path

    def test_newest_view(self):
        old = self.summary("Old_Channel", "First_20260101_100000.md")
        self.summary("New_Channel", "Second_20261201_100000.md")
        root = self.root / "summaries"
        housekeeping.refresh_newest_view(root)
        latest = self.summary("Old_Channel", "Third_20261212_100000.md")
        housekeeping.refresh_newest_view(root)
        view = root / housekeeping.NEWEST_DIR
        names = sorted((p.name for p in view.iterdir()), reverse=True)
        self.assertEqual([n[:10] for n in names], ["2026-12-12", "2026-12-01", "2026-01-01"])
        self.assertTrue(os.path.samefile(view / names[0], latest))
        self.assertAlmostEqual(old.parent.stat().st_mtime, housekeeping.created_time(latest), delta=2)
        old.unlink()  # a deleted summary leaves the view too
        housekeeping.refresh_newest_view(root)
        self.assertEqual(len(list(view.iterdir())), 2)

    def test_cleanup_only_when_idle(self):
        video = self.root / "downloads" / "v.mp4"
        video.parent.mkdir()
        video.write_bytes(b"x" * 10)
        with housekeeping.RunLock(self.root):
            self.assertEqual(housekeeping.cleanup_temp(self.root, self.root), (0, 0))
        self.assertEqual(housekeeping.cleanup_temp(self.root, self.root), (1, 10))
        self.assertFalse(video.exists())

    def test_keys_stored(self):
        real, keystore.STORE = keystore.STORE, self.root / "keys.json"
        try:
            key = "test-key-" + "a" * 30
            self.assertIsNone(keystore.add_key(f' "{key}" '))
            self.assertNotIn(key, keystore.STORE.read_text())
            self.assertEqual(keystore.saved_keys(), [key])
            self.assertIn(key, gvs.discover_api_keys())
            keystore.remove_key(key)
            self.assertEqual(keystore.saved_keys(), [])
            self.assertIsNotNone(keystore.add_key("short"))
        finally:
            keystore.STORE = real

    @unittest.skipUnless(sys.platform == "win32", "reads the Windows settings")
    def test_removed_windows_key_disappears(self):
        old, new = "old-key-" + "x" * 30, "new-key-" + "y" * 30
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY_9": old}, clear=True):
            with mock.patch.object(keystore, "_windows_env", return_value={"GEMINI_API_KEY_2": new}):
                with mock.patch.object(keystore, "_from_terminal", return_value=False):
                    self.assertEqual(keystore.env_items(), [("GEMINI_API_KEY_2", new)])
                with mock.patch.object(keystore, "_from_terminal", return_value=True):
                    self.assertEqual(keystore.env_keys(), [new, old])

    def test_add_and_remove_env_key(self):
        first, second = "env-key-" + "q" * 30, "env-key-" + "r" * 30
        saved = {}

        def set_env(name, value):
            if value is None:
                return saved.pop(name, None) is not None
            saved[name] = value
            return True

        with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(keystore, "STORE", self.root / "k.json"), \
                mock.patch.object(keystore, "_set_user_env", set_env), \
                mock.patch.object(keystore, "env_items", lambda: sorted(saved.items())):
            self.assertIsNone(keystore.add_key(first))
            self.assertEqual(keystore.add_env_key(first), (None, "GEMINI_API_KEY"))
            self.assertEqual(keystore.add_env_key(second), (None, "GEMINI_API_KEY_2"))
            self.assertIsNotNone(keystore.add_env_key(second)[0])
            self.assertTrue(keystore.remove_env_key(first))
            self.assertEqual(saved, {"GEMINI_API_KEY_2": second})
            self.assertNotIn(first, keystore.all_keys())

    def test_commands_match_the_system(self):
        from gui_dialogs import terminal_commands
        for system, want in (("win32", ["Windows", "Windows"]), ("darwin", ["macOS"]), ("linux", ["Linux"])):
            self.assertEqual([h.split()[0] for h, _ in terminal_commands(system)], want)


if __name__ == "__main__":
    unittest.main()
