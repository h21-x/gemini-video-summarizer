"""Offline checks (no API calls): python -m unittest discover tests"""
import os
import sys
import tempfile
import threading
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import completeness
import gemini_video_summarizer_v2 as gvs
import housekeeping
import keystore
import exports
import modes
import notes_html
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
                                               language_line="", playbooks=prompting.playbooks(), extra="",
                                               main=modes.chunk_main("lesson"))
        completeness.JOIN_PROMPT.format(header=prompting.header_block(), headings="Walkthrough", notes="n {x}",
                                        language_line="", extra="", framing=modes.framing("lesson"))
        completeness.CHECK_PROMPT.format(notes="n {x}", offset="", language_line="")

    def test_quota_error_is_not_a_length_error(self):
        self.assertFalse(gvs.looks_like_length_error(Exception("429 RESOURCE_EXHAUSTED: token quota")))
        self.assertTrue(gvs.looks_like_length_error(Exception("400 INVALID_ARGUMENT: input too long")))


class Answer:
    def __init__(self, text, reason="STOP"):
        self.text = text
        self.candidates = [type("C", (), {"finish_reason": reason})()]


class Completeness(unittest.TestCase):
    NOTES = ("TITLE: T\n\n# In short\nAbout it.\n\n# Walkthrough\n- 00:00:05 start\n- 00:02:00 end\n\n"
             "# Takeaways\n- one\n")

    def test_cut_off_answer_is_continued(self):
        replies = [Answer("The first half of the sentence and", "MAX_TOKENS"),
                   Answer(" of the sentence and the second half.")]
        asked = []
        text = completeness.whole_answer(lambda c: asked.append(c) or replies.pop(0), ["video", "prompt"])
        self.assertEqual(text, "The first half of the sentence and the second half.")
        self.assertEqual(len(asked), 2)

    def test_partial_answer_is_never_returned(self):
        for reply in (Answer("half", "MAX_TOKENS"), Answer("half", "SAFETY"), Answer("")):
            with self.assertRaises(completeness.IncompleteAnswer):
                completeness.whole_answer(lambda c: reply, ["p"])

    def test_missing_points_go_into_their_sections(self):
        answer = ("ADD UNDER: # Walkthrough\n- 00:01:00 the middle\nEND\nADD UNDER: Takeaways\n- two\nEND\n"
                  "ADD UNDER: Recipes\n- soup\nEND\nCOULD NOT VERIFY: the price on screen")
        notes, added, unverified = completeness.apply_check(self.NOTES, answer)
        self.assertEqual((added, unverified), (3, ["the price on screen"]))
        self.assertLess(notes.index("00:00:05"), notes.index("00:01:00"))
        self.assertLess(notes.index("00:01:00"), notes.index("00:02:00"))
        self.assertIn("- one\n- two", notes)
        self.assertLess(notes.index("# Also in this video"), notes.index("# Takeaways"))
        self.assertTrue(notes.startswith("TITLE: T"))
        self.assertEqual(completeness.apply_check(self.NOTES, "NOTHING MISSING")[:2], (self.NOTES, 0))
        with self.assertRaises(completeness.IncompleteAnswer):
            completeness.apply_check(self.NOTES, "Looks good to me.")

    def test_header_lines_and_copied_descriptions(self):
        fields, body = gvs.extract_header_fields("TITLE: T\nTAGS: a\n\nSTYLE: quick\nWEB: no\n\n# In short\nx")
        self.assertEqual((fields["STYLE"], fields["WEB"], body), ("quick", "no", "# In short\nx"))
        self.assertEqual(completeness.clean_headings("# In short - 2 or 3 sentences.\n# Key points \u2013 every one.\n# Cost - benefit"),
                         "# In short\n# Key points\n# Cost - benefit")

    def test_long_video_parts_are_kept_as_written(self):
        parts = ["# Walkthrough\n- 00:00:01 a\n\n# Numbers\n| n | v |\n|---|---|\n| a | 1 |",
                 "# Walkthrough\n- 00:45:01 b\n\n# Key numbers\n| n | v |\n|---|---|\n| b | 2 |",
                 "# Numbers\n| n | v |\n|---|---|\n| c | 3 |"]
        joined = completeness.join_parts(parts)
        final = completeness.finish_long(joined, "TITLE: T\n\n# In short\nShort.\n# Takeaways\n- t\nSAME: Key numbers = Numbers")
        for line in ("- 00:00:01 a", "- 00:45:01 b", "| a | 1 |", "| b | 2 |", "| c | 3 |"):
            self.assertIn(line, final)
        self.assertNotIn("# Key numbers", final)
        self.assertLess(final.index("# In short"), final.index("# Walkthrough"))
        self.assertLess(final.index("# Numbers"), final.index("# Takeaways"))

    def test_saved_result_depends_on_the_request(self):
        base = gvs.cache_key_for("https://youtu.be/abc123def", True, "https://youtu.be/abc123def", None, None)
        self.assertEqual(gvs.variant_suffix("English"), "")
        with mock.patch.object(gvs, "TEMPLATE", "Sports"):
            sports = gvs.variant_suffix("English")
        with mock.patch.object(gvs, "EXTRA_INSTRUCTIONS", "only goals"):
            extra = gvs.variant_suffix("English")
        self.assertEqual(len({base, base + sports, base + extra, base + gvs.variant_suffix("Hindi")}), 4)


class NotesPage(unittest.TestCase):
    MD = ("# A <b>title</b>\n\n**Source:** https://www.youtube.com/watch?v=abc123\n\n**Category:** Other\n\n"
          "**Tags:** -\n\n# Walkthrough\n- 00:01:30 the point $\\rightarrow$ the result\n  - nested\n"
          "<script>alert(1)</script> [bad](javascript:alert(1)) <img src=x onerror=alert(1)>\n\n"
          "| a | b |\n|---|---|\n| 1 | **2** |\n")

    def test_video_text_cannot_run_anything(self):
        page = notes_html.page(self.MD)
        self.assertEqual(page.count("<script>"), 1)
        self.assertNotIn("<img", page)
        self.assertNotIn('href="javascript', page)
        self.assertIn("&lt;script&gt;", page)

    def test_layout_links_and_symbols(self):
        page = notes_html.page(self.MD)
        self.assertIn('<h2 id="s1">Walkthrough</h2>', page)
        self.assertIn("watch?v=abc123&amp;t=90s", page)
        self.assertIn("point → the result", page)
        self.assertIn("<td><strong>2</strong></td>", page)
        self.assertIn("<ul><li>nested</li></ul>", page)

    def test_local_path_is_not_shown(self):
        page = notes_html.page("# T\n\n**Source:** C:\\Users\\someone\\clip.mp4\n\ntext")
        self.assertIn("clip.mp4", page)
        self.assertNotIn("someone", page)


class Speed(unittest.TestCase):
    def test_long_youtube_videos_are_read_in_parts_from_the_link(self):
        self.assertEqual(gvs.choose_plan(55 * 60, can_clip=True), "chunked")
        self.assertEqual(gvs.choose_plan(55 * 60), "single_low")
        self.assertEqual(gvs.choose_plan(20 * 60), "single_default")
        self.assertEqual(gvs.clip_boundaries(3600, []), [0.0, 1800.0, 3600.0])
        self.assertEqual(gvs.clip_boundaries(3600, [0, 1650, 2100]), [0.0, 1650.0, 3600.0])  # the nearest chapter
        self.assertEqual(gvs.clip_boundaries(3600, [0, 600]), [0.0, 1800.0, 3600.0])  # too far: even parts

    def test_times_counted_from_a_part_are_moved_to_the_full_video(self):
        self.assertEqual(gvs.absolute_times("- 00:00:10 a\n- 00:20:00 b", 1800, 3600), "- 00:30:10 a\n- 00:50:00 b")
        for right in ("- 00:30:10 a", "no times", "- 00:00:10 early"):
            self.assertEqual(gvs.absolute_times(right, 30 if "early" in right else 1800, 3600), right)

    def test_login_is_only_used_when_needed(self):
        calls = []

        class Tool:
            def __init__(self, options):
                self.options = options

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                pass

            def extract_info(self, url, download=False):
                calls.append("cookiefile" in self.options)
                if url == "members" and "cookiefile" not in self.options:
                    raise RuntimeError("Join this channel to get access to members-only content")
                return {"id": url}

        import yt_dlp
        with mock.patch.object(yt_dlp, "YoutubeDL", Tool), mock.patch.object(gvs, "COOKIES_FILE", "c.txt"):
            gvs._ydl_info("public")
            gvs._ydl_info("members")
        self.assertEqual(calls, [False, False, True])
        self.assertEqual(len(gvs._login_attempts()), 2)

    def test_every_request_has_a_time_limit(self):
        self.assertEqual(gvs.time_limit(["text"]), 150)
        self.assertEqual(gvs.time_limit([object(), "p"], 600), 210)
        self.assertEqual(gvs.time_limit([object(), "p"], 10 ** 6), 900)
        config = gvs.request_config("gemini-3.8-flash", 150, quick=True)
        self.assertEqual(config.http_options.timeout, 150000)
        self.assertIsNotNone(config.thinking_config)
        self.assertIsNone(gvs.request_config("gemini-2.5-flash", 150, quick=True).thinking_config)


class Choices(unittest.TestCase):
    MD = ("# Title\n\n**Source:** C:\\Users\\someone\\clip.mp4\n\n# In short\n**Bold** $\\rightarrow$ text & <more>\n\n"
          "- one\n  - two\n\n| a | b |\n|---|---|\n| 1 |\n")

    def test_word_and_text_files(self):
        import zipfile
        from xml.dom import minidom
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            md = Path(tmp) / "n.md"
            md.write_text(self.MD, encoding="utf-8")
            made, problems = exports.export(md, ["md", "txt", "docx", "html"])
            self.assertEqual((sorted(made), problems), (["docx", "html", "md", "txt"], []))
            with zipfile.ZipFile(made["docx"]) as z:
                for name in z.namelist():
                    minidom.parseString(z.read(name))
                document = z.read("word/document.xml").decode("utf-8")
            text = made["txt"].read_text(encoding="utf-8")
            for out in (document, text):
                self.assertIn("→", out)
                self.assertNotIn("someone", out)
            self.assertIn("IN SHORT", text)

    def test_any_file_types_can_be_chosen_without_markdown(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            source = Path(tmp) / "sources" / "Clip_20261213_101010.md"
            source.parent.mkdir()
            source.write_text(self.MD, encoding="utf-8")
            folder = Path(tmp) / "summaries" / "Channel"
            made, problems = exports.export(source, ["txt", "docx"], folder)
            self.assertEqual((sorted(p.name for p in folder.iterdir()), problems),
                             (["Clip_20261213_101010.docx", "Clip_20261213_101010.txt"], []))
            self.assertEqual(gvs.main_file(made).suffix, ".docx")
            self.assertEqual(gvs.notes_source(made["txt"], Path(tmp)), source)
            self.assertEqual([p.suffix for _, p in housekeeping.list_summaries(Path(tmp) / "summaries")], [".docx"])
            self.assertEqual(exports.chosen([]), ["md"])
            self.assertEqual(modes.DEFAULTS["formats"], ["md"])
            with mock.patch.object(exports, "write_pdf", side_effect=RuntimeError("no browser")):
                made, problems = exports.export(source, ["pdf"], Path(tmp) / "other")
            self.assertEqual(list(made), ["md"])  # never left without a file to open
            self.assertEqual(len(problems), 2)

    def test_links_stay_whole_and_an_unclosed_block_is_read(self):
        md = "# T\n\n**Source:** https://www.youtube.com/watch?v=abc\n\n# Walkthrough\n- 00:00:01 a\n"
        self.assertIn("https://www.youtube.com/watch?v=abc", exports.to_text(md))
        notes, added, _ = completeness.apply_check(md, "ADD UNDER: # Walkthrough\n- 00:00:05 b")
        self.assertEqual(added, 1)
        self.assertIn("00:00:05 b", notes)
        notes, added, _ = completeness.apply_check(md, "**Add under: Walkthrough**\n- 00:00:07 c\n**End**")
        self.assertEqual((added, "**" in notes.split("00:00:07")[1]), (1, False))
        replies = iter(["gibberish", "NOTHING MISSING"])
        cursor = mock.Mock()
        with mock.patch.object(gvs, "order_models", lambda c, m: list(m)), mock.patch.object(gvs, "ask", lambda *a, **k: next(replies)):
            self.assertEqual(gvs.check_notes(cursor, "v", md, ["one"], "English", None), (md, []))

    def test_each_video_can_have_its_own_settings(self):
        seen = {}

        def run(name, style, subject):
            gvs.use_choices({"STYLE": style, "TEMPLATE": subject, "WEB": "off", "EXTRA_INSTRUCTIONS": ""})
            barrier.wait()
            seen[name] = (gvs.current_style(), gvs.variant_suffix("English"))

        barrier = threading.Barrier(2)
        threads = [threading.Thread(target=run, args=a) for a in (("a", "lesson", "Sports"), ("b", "quick", prompting.AUTO))]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(seen, {"a": ("lesson", "|subject=Sports|style=lesson"), "b": ("quick", "|style=quick")})
        self.assertEqual(gvs.current_style(), "standard")  # this thread was not touched

    def test_every_style_has_its_sections(self):
        for style, layout in modes.LAYOUT.items():
            text = prompting.report_structure("Auto", "", style)
            for heading in (*layout["front"], layout["main"], layout["back"]):
                self.assertIn(f"# {heading}", text)
                self.assertIn(f"# {heading}", modes.structure(style))
            self.assertIn(f"# {layout['main']}", modes.chunk_main(style))

    def test_auto_reads_its_choice(self):
        self.assertEqual(modes.read_choice({"STYLE": "Lesson.", "WEB": "yes", "WHY": "a course"}), ("lesson", True, "a course"))
        self.assertEqual(modes.read_choice({"STYLE": "fancy"}), (None, None, ""))
        with mock.patch.object(gvs, "STYLE", "auto"), mock.patch.object(gvs, "WEB", "auto"):
            gvs._CHOSEN.style = gvs._CHOSEN.web = None
            prompt = gvs.build_prompt("", "English")
        for word in ("STYLE:", "WEB:", "# Lessons", "# Key points", "# Walkthrough"):
            self.assertIn(word, prompt)

    def test_web_additions_need_real_sources(self):
        notes = "# In short\nx\n\n# Walkthrough\n- a\n"
        answer = "ADD UNDER: In short\nNewer: see https://made.up/link [here](https://made.up/2)\nEND"
        self.assertEqual(modes.add_research(notes, answer, []), (notes, 0))
        out, added = modes.add_research(notes, answer, [("Real", "https://real.example/a")])
        self.assertEqual(added, 1)
        self.assertNotIn("made.up", out)
        self.assertIn("> **From the web**", out)
        self.assertIn("[Real](https://real.example/a)", out)

    def test_saved_choices_and_what_auto_learns(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            with mock.patch.object(modes, "settings_file", lambda: Path(tmp) / "settings.json"):
                self.assertEqual(modes.load_settings()["style"], "standard")
                modes.save_settings({"style": "auto", "formats": ["pdf"], "nonsense": 1})
                modes.learn("Channel", "lesson", "on")
                saved = modes.load_settings()
                self.assertEqual((saved["style"], saved["formats"]), ("auto", ["pdf"]))
                self.assertEqual(modes.learned_for("Channel"), {"style": "lesson", "web": "on"})
                modes.forget_learned()
                self.assertEqual(modes.learned_for("Channel"), {})


class Pipeline(unittest.TestCase):
    """A short video from end to end with a stand-in model: the notes, the check, and nothing partial."""

    def run_with(self, replies):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            rotator = gvs.KeyRotator(["k" * 30], Path(tmp))
            asked = []

            def generate_content(model, contents, **_):
                asked.append(contents)
                reply = replies.pop(0)
                if isinstance(reply, Exception):
                    raise reply
                return reply

            rotator.clients = [type("C", (), {"models": type("M", (), {"generate_content": staticmethod(generate_content)})})()]
            text, _ = gvs.generate_summary(rotator.cursor(), "video", False, None, ["m"])
            return text, asked

    def test_two_requests_and_the_gap_is_filled(self):
        text, asked = self.run_with([Answer("# In short\nx\n\n# Takeaways\n- one"),
                                     Answer("ADD UNDER: Takeaways\n- two\nEND")])
        self.assertEqual(len(asked), 2)
        self.assertIn("- one\n- two", text)

    def test_failed_check_keeps_the_notes_and_says_so(self):
        text, _ = self.run_with([Answer("# In short\nx"), Exception("400 INVALID_ARGUMENT")])
        self.assertIn("Completeness was not checked", text)
        self.assertIn("# In short", text)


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

    def test_times_follow_the_system(self):
        from datetime import datetime
        import appdir
        stamp = "2026-12-12T16:16:06+05:30"
        shown = appdir.local_time(stamp)
        self.assertNotIn("T1", shown)
        self.assertEqual(shown, appdir.local_time(datetime.fromisoformat(stamp).timestamp()))
        self.assertEqual(appdir.local_time("?"), "?")


class InstagramSignIn(unittest.TestCase):
    """A post shown only to signed-in viewers: sign in once, then the same run carries on."""

    URL = "https://www.instagram.com/reel/AbC/"

    def run_download(self, signed_in_states):
        refused = Exception("Instagram sent an empty media response")
        results = [refused, ("video.mp4", "title")]
        states = iter(signed_in_states)

        def attempt(url, opts):
            r = results.pop(0)
            if isinstance(r, Exception):
                raise r
            return r

        with mock.patch.object(gvs, "_download_attempts", attempt), mock.patch.object(gvs, "COOKIES_BROWSER", "firefox"), \
                mock.patch.object(gvs, "COOKIES_FILE", None), mock.patch.object(gvs, "_sign_in_gave_up", False), \
                mock.patch.object(gvs, "_firefox_exe", lambda: "firefox"), mock.patch.object(gvs.time, "sleep"), \
                mock.patch.object(gvs, "instagram_signed_in", lambda b: next(states)), \
                mock.patch.object(gvs, "subprocess") as launcher:
            return gvs.download_with_ytdlp(self.URL, Path(".")), launcher.Popen

    def test_opens_sign_in_then_retries(self):
        result, opened = self.run_download([False, False, True])
        self.assertEqual(result, ("video.mp4", "title"))
        self.assertEqual(opened.call_count, 1)

    def test_already_signed_in_and_refused_says_why(self):
        with self.assertRaisesRegex(RuntimeError, "signed-in viewers"):
            self.run_download([True])


if __name__ == "__main__":
    unittest.main()


class PlaylistNumberTests(unittest.TestCase):
    def test_prefix_follows_playlist_order(self):
        import gemini_video_summarizer_v2 as g
        g._playlist_order["PLtest"] = ["a", "b", "c"]
        self.assertEqual(g.playlist_prefix("PLtest", "b"), "02_")
        self.assertEqual(g.playlist_prefix("PLtest", "zzz"), "")
        self.assertEqual(g.playlist_prefix("UCchannel", "a"), "")
        g._playlist_order["PLbig"] = [str(i) for i in range(120)]
        self.assertEqual(g.playlist_prefix("PLbig", "4"), "005_")
