"""Run: .venv\\Scripts\\python.exe -m unittest discover tests"""
import json
import os
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace as NS

TMP = tempfile.mkdtemp()
os.environ["APPDATA"] = TMP  # keep the real library untouched
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import server  # noqa: E402
import transcribe as tr  # noqa: E402


def words(*ws):
    return [NS(word=w, start=i, end=i + 0.5) for i, w in enumerate(ws)]


class Core(unittest.TestCase):
    def test_srt_time(self):
        self.assertEqual(tr.srt_time(3723.4567), "01:02:03,457")
        self.assertEqual(tr.srt_time(0), "00:00:00,000")
        self.assertEqual(tr.srt_time(59.9996), "00:01:00,000")

    def test_lines_split_on_sentence_and_length(self):
        segs = [NS(words=words(" Hello", " there.", " One", " two", " three", " four"))]
        out = list(tr.lines(segs, max_words=3))
        self.assertEqual([t for _, _, t in out], ["Hello there.", "One two three", "four"])
        self.assertEqual(out[0][:2], (0, 1.5))

    def test_lines_tolerates_segment_without_words(self):
        self.assertEqual(list(tr.lines([NS(words=None)])), [])

    def test_parse_srt(self):
        text = "\ufeff1\r\n00:00:01,500 --> 00:00:03,000\r\nHello\r\nworld\r\n\r\n\r\n2\r\n00:01:00.25 --> 00:01:02,000\r\nBye\r\n"
        self.assertEqual(tr.parse_srt(text), [(1.5, 3.0, "Hello world"), (60.25, 62.0, "Bye")])

    def test_parse_srt_skips_empty_cues(self):
        self.assertEqual(tr.parse_srt("1\n00:00:01,000 --> 00:00:02,000\n\n"), [])

    def test_stretched(self):
        self.assertTrue(tr.stretched((0.5, 25.5, "Surah I, the opening, Al-Fatiha, revealed at Makkah.")))
        self.assertFalse(tr.stretched((5, 14, " ".join(["w"] * 14))))
        self.assertFalse(tr.stretched((0, 5, "short line")))

    def test_speech_gaps(self):
        cues = [(0, 4, "a b c d e f g h i j"), (10, 30, "only four words here")]
        cues = [(0, 4, "a b c d e f g h i j"), (12, 30, "only four words here")]
        speech = [(0, 4), (5, 8), (8.2, 9.5), (12, 30), (31, 31.5)]
        # 5-9.5 is uncovered speech (two regions merged), 12-30 is a stretched line,
        # 31-31.5 is too short to matter
        self.assertEqual(tr.speech_gaps(speech, cues), [(5, 9.5), (12, 30)])
        self.assertEqual(tr.speech_gaps([(0, 4)], [(0, 4, "a b c d e f g h i j")]), [])
        # one long speech region, only its middle covered: both uncovered ends come back
        self.assertEqual(tr.speech_gaps([(0, 20)], [(5, 10, "a b c d e f g h i j k l")]), [(0, 4.7), (10.3, 20)])

    def test_lines_break_on_long_pause(self):
        ws = [NS(word=" one", start=0, end=0.5), NS(word=" two", start=5, end=5.5)]
        self.assertEqual([t for *_, t in tr.lines([NS(words=ws)])], ["one", "two"])

    def test_chapter_labels(self):
        self.assertEqual(server.chapter_labels(["holykoran_00_shakir_64kb", "holykoran_10_shakir_64kb"]), ["Part 00", "Part 10"])
        self.assertEqual(server.chapter_labels(["ch1 Intro", "ch10 End"]), ["ch1 Intro", "ch10 End"])
        self.assertEqual(server.chapter_labels(["Book - 01 - The Start", "Book - 02 - The End"]), ["01 - The Start", "02 - The End"])
        self.assertEqual(server.chapter_labels(["only_one"]), ["only one"])
        self.assertEqual(server.chapter_labels(["same", "same"]), ["same", "same"])

    def test_natural_order(self):
        d = Path(tempfile.mkdtemp())
        for n in ("ch10.mp3", "ch2.mp3", "ch1.mp3", "notes.txt"):
            (d / n).write_bytes(b"x")
        self.assertEqual([f.name for f in tr.audio_files(d)], ["ch1.mp3", "ch2.mp3", "ch10.mp3"])


class Api(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv, cls.url = server.start()
        cls.book = Path(tempfile.mkdtemp()) / "My Book"
        cls.book.mkdir()
        (cls.book / "01 Start.mp3").write_bytes(bytes(range(256)) * 40)
        (cls.book / "02 End.mp3").write_bytes(b"\x00" * 100)
        (cls.book / "01 Start.srt").write_text("1\n00:00:00,000 --> 00:00:02,000\nIn the beginning.\n", encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def call(self, path, body=None, method=None, token=True, headers=None):
        req = urllib.request.Request(self.url.rstrip("/") + path, method=method or ("POST" if body is not None else "GET"))
        if token:
            req.add_header("X-Token", server.TOKEN)
        for k, v in (headers or {}).items():
            req.add_header(k, v)
        data = json.dumps(body).encode() if body is not None else None
        if data:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, data) as r:
                raw = r.read()
                return r.status, (json.loads(raw) if r.headers.get_content_type() == "application/json" else raw), r.headers
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}"), e.headers

    def test_flow(self):
        self.assertEqual(self.call("/api/library", token=False)[0], 403)
        code, body, _ = self.call("/api/books", {"path": "C:/does/not/exist"})
        self.assertEqual(code, 400)
        self.assertIn("doesn't exist", body["error"])

        code, body, _ = self.call("/api/books", {"path": f'"{self.book}"'})  # pasted with quotes
        self.assertEqual(code, 200)
        b = body["book"]
        self.assertEqual((b["title"], len(b["chapters"]), b["with_text"]), ("My Book", 2, 1))
        again = self.call("/api/books", {"path": str(self.book / "02 End.mp3")})[1]["book"]  # a file adds its folder
        self.assertEqual(again["id"], b["id"])
        self.assertEqual(len(self.call("/api/library")[1]["books"]), 1)

        cues = self.call(f"/api/books/{b['id']}/text/0")[1]["cues"]
        self.assertEqual(cues, [{"s": 0.0, "e": 2.0, "t": "In the beginning."}])
        self.assertIsNone(self.call(f"/api/books/{b['id']}/text/1")[1]["cues"])
        self.assertEqual(self.call(f"/api/books/{b['id']}/text/9")[0], 404)

        code, raw, h = self.call(f"/api/books/{b['id']}/audio/0?t={server.TOKEN}", token=False, headers={"Range": "bytes=100-199"})
        self.assertEqual((code, len(raw), h["Content-Type"]), (206, 100, "audio/mpeg"))

        self.call(f"/api/books/{b['id']}/position", {"chapter": 1, "time": 12.5})
        self.assertEqual(self.call(f"/api/books/{b['id']}")[1]["position"]["time"], 12.5)

        s = self.call("/api/settings", {"text_size": 99, "speed": 9, "lang": "xx"})[1]
        self.assertEqual((s["text_size"], s["speed"], s["lang"]), (36, 3.0, ""))
        self.assertTrue((Path(TMP) / "Readalong" / "state.json").exists())

        self.assertEqual(self.call(f"/api/books/{b['id']}", method="DELETE")[0], 200)
        self.assertEqual(self.call("/api/library")[1]["books"], [])
        self.assertTrue((self.book / "01 Start.srt").exists())  # removing never deletes files

    def test_index_has_token_and_no_cache(self):
        code, raw, h = self.call("/", token=False)
        self.assertEqual(code, 200)
        self.assertIn(server.TOKEN.encode(), raw)
        self.assertEqual(h["Cache-Control"], "no-store")

    def test_pick_folder_outside_app(self):
        self.assertTrue(self.call("/api/pick-folder", {})[1]["unsupported"])

    def test_cancel_when_idle(self):
        self.assertEqual(self.call("/api/jobs/cancel", {})[1]["state"], "idle")


class Fixes(unittest.TestCase):
    """Regression tests for bugs found in review."""

    def test_srt_paths_same_stem(self):
        a, b, c = Path("d/ch1.mp3"), Path("d/ch1.m4a"), Path("d/ch2.mp3")
        self.assertEqual(tr.srt_paths([a, b, c]), {a: Path("d/ch1.mp3.srt"), b: Path("d/ch1.m4a.srt"), c: Path("d/ch2.srt")})

    def test_merge_clips_never_overlap(self):
        self.assertEqual(tr.merge_clips([(1, 2), (2.6, 3), (10, 11)], 100), [0.5, 3.5, 9.5, 11.5])

    def test_parse_srt_missing_blank_line(self):
        text = "1\n00:00:01,000 --> 00:00:02,000\nA\n2\n00:00:03,000 --> 00:00:04,000\nB\n"
        self.assertEqual(tr.parse_srt(text), [(1.0, 2.0, "A"), (3.0, 4.0, "B")])

    def test_batched_oom_halves_then_goes_sequential(self):
        import faster_whisper
        tried = []

        class FakePipe:
            def __init__(self, model):
                pass

            def transcribe(self, samples, batch_size, **kw):
                tried.append(batch_size)
                raise RuntimeError("CUDA failed with error out of memory")

        seg = NS(words=words(" Hello.", " Done."))
        model = NS(model=NS(device="cuda"),
                   transcribe=lambda samples, **kw: (iter([seg]), NS(language="en", duration=2)))
        real = faster_whisper.BatchedInferencePipeline
        faster_whisper.BatchedInferencePipeline = FakePipe
        try:
            cues, _ = tr.first_pass(model, None, "en", 14, lambda s, lo, span: s, 16)
        finally:
            faster_whisper.BatchedInferencePipeline = real
        self.assertEqual(tried, [16, 8, 4, 2])
        self.assertEqual([t for *_, t in cues], ["Hello.", "Done."])

    def test_other_errors_are_not_swallowed(self):
        import faster_whisper

        class Broken:
            def __init__(self, model):
                pass

            def transcribe(self, *a, **kw):
                raise RuntimeError("bad file")

        real = faster_whisper.BatchedInferencePipeline
        faster_whisper.BatchedInferencePipeline = Broken
        try:
            with self.assertRaisesRegex(RuntimeError, "bad file"):
                tr.first_pass(NS(model=NS(device="cuda")), None, "en", 14, lambda s, lo, span: s, 16)
        finally:
            faster_whisper.BatchedInferencePipeline = real

    def test_state_file_that_is_not_an_object(self):
        server.STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        saved = server.STATE_FILE.read_text(encoding="utf-8") if server.STATE_FILE.exists() else None
        try:
            server.STATE_FILE.write_text("[]", encoding="utf-8")
            self.assertEqual(server.load_state()["books"], [])
        finally:
            if saved is not None:
                server.STATE_FILE.write_text(saved, encoding="utf-8")

    def test_empty_path_is_refused(self):
        self.assertEqual(server.add_book("  ")[1], "That folder doesn't exist.")
        self.assertEqual(server.add_book('""')[1], "That folder doesn't exist.")


class JobQueue(unittest.TestCase):
    """The job thread with a fake transcriber: no model, no GPU."""

    def setUp(self):
        self.real = tr.transcribe_file
        self.root = Path(tempfile.mkdtemp())
        server.jobs = self.jobs = server.Jobs()
        self.jobs.model, self.jobs.device = object(), "GPU"

    def tearDown(self):
        tr.transcribe_file = self.real

    def book(self, name, files):
        d = self.root / name
        d.mkdir()
        for f in files:
            (d / f).write_bytes(b"x")
        return server.add_book(d)[0]["id"], d

    def wait_idle(self):
        import time
        for _ in range(200):
            if self.jobs.thread is None:
                return
            time.sleep(0.02)
        self.fail("job thread did not finish")

    def test_bad_chapter_is_skipped_and_next_book_still_runs(self):
        def fake(model, audio, *a, out=None, **kw):
            if "broken" in audio.name:
                raise ValueError("Invalid data")
            Path(out).write_text("1\n00:00:00,000 --> 00:00:01,000\nok\n", encoding="utf-8")
        tr.transcribe_file = fake
        a, da = self.book("A", ["01 broken.mp3", "02 good.mp3"])
        b, db = self.book("B", ["01.mp3"])
        self.jobs.enqueue(a)
        self.jobs.enqueue(b)
        self.wait_idle()
        self.assertTrue((da / "02 good.srt").exists())
        self.assertTrue((db / "01.srt").exists())
        self.assertEqual(self.jobs.snapshot()["failed"], {a: ["01 broken"]})

    def test_stop_does_not_leak_into_the_next_book(self):
        import threading
        release = threading.Event()

        def fake(model, audio, *a, out=None, should_stop=None, **kw):
            if audio.parent.name == "A":
                self.jobs.cancel(self.a)  # Stop lands after the last stop check of A's only chapter
                release.wait(1)
            Path(out).write_text("1\n00:00:00,000 --> 00:00:01,000\nok\n", encoding="utf-8")
        tr.transcribe_file = fake
        self.a, da = self.book("A", ["a1.mp3"])
        b, db = self.book("B", ["b1.mp3"])
        self.jobs.enqueue(self.a)
        self.jobs.enqueue(b)
        release.set()
        self.wait_idle()
        self.assertTrue((db / "b1.srt").exists())


class Hardening(Api):
    """HTTP checks that reuse the Api test server."""

    def test_flow(self):
        pass  # covered by Api

    def test_volume_setting(self):
        s = self.call("/api/settings", {"volume": 7, "muted": True})[1]
        self.assertEqual((s["volume"], s["muted"]), (1.0, True))
        s = self.call("/api/settings", {"volume": -1, "muted": "yes"})[1]  # bad mute value is ignored
        self.assertEqual((s["volume"], s["muted"]), (0.0, True))
        self.call("/api/settings", {"volume": 1.0, "muted": False})

    def test_highlights_read_marks_and_settings(self):
        bid = self.call("/api/books", {"path": str(self.book)})[1]["book"]["id"]
        h = {"id": "x1", "ch": 0, "a": [0, 2], "b": [1, 4], "text": "hi", "note": "n"}
        saved = self.call(f"/api/books/{bid}/highlights", {"highlights": [h]})[1]["highlights"]
        self.assertEqual((saved[0]["a"], saved[0]["note"]), ([0, 2], "n"))
        self.assertEqual(self.call(f"/api/books/{bid}/highlights", {"highlights": [{"ch": 0, "a": [-1, 0], "b": [0, 0]}]})[0], 400)
        self.assertEqual(self.call(f"/api/books/{bid}/read", {"chapters": [0, 1], "read": True})[1]["read"], {"0": True, "1": True})
        self.assertEqual(self.call(f"/api/books/{bid}/read", {"chapters": [0], "read": None})[1]["read"], {"1": True})
        s = self.call("/api/settings", {"theme": "purple", "font": "comic", "auto_translate": True, "translate_to": "ja"})[1]
        self.assertEqual((s["theme"], s["font"], s["auto_translate"], s["translate_to"]), ("purple", "serif", True, "ja"))
        self.call("/api/settings", {"theme": "warm", "auto_translate": False, "translate_to": "en"})
        self.assertTrue(self.call("/api/log", {"message": "test"})[1]["ok"])
        self.call(f"/api/books/{bid}", method="DELETE")

    def test_bookmarks_search_stats_cover(self):
        bid = self.call("/api/books", {"path": str(self.book)})[1]["book"]["id"]
        saved = self.call(f"/api/books/{bid}/bookmarks", {"bookmarks": [{"id": "b", "ch": 0, "t": 3.5, "text": "x"}]})[1]
        self.assertEqual(saved["bookmarks"][0]["t"], 3.5)
        self.assertEqual(self.call(f"/api/books/{bid}/bookmarks", {"bookmarks": [{"ch": 0, "t": "nan"}]})[0], 400)
        found = self.call(f"/api/books/{bid}/search?q=beginning", method="GET")[1]["results"]
        self.assertTrue(found and found[0]["ch"] == 0)
        self.assertEqual(self.call(f"/api/books/{bid}/search?q=h", method="GET")[1]["results"], [])
        self.assertGreaterEqual(self.call("/api/stats", {"seconds": 30})[1]["today"], 30)
        self.assertEqual(self.call("/api/stats", {"seconds": -5})[0], 400)
        self.assertEqual(self.call(f"/api/books/{bid}/cover/0", method="GET")[0], 404)  # test audio has no picture
        s = self.call("/api/settings", {"line_height": 9, "width": 10, "covers": False})[1]
        self.assertEqual((s["line_height"], s["width"], s["covers"]), (2.4, 24, False))
        self.call("/api/settings", {"line_height": 1.7, "width": 34, "covers": True})
        self.call(f"/api/books/{bid}", method="DELETE")

    def test_pause_settings_and_saved_time(self):
        s = self.call("/api/settings", {"pauses": "skip", "pause_speed": 99})[1]
        self.assertEqual((s["pauses"], s["pause_speed"]), ("skip", 5.0))
        self.assertEqual(self.call("/api/settings", {"pauses": "fast"})[1]["pauses"], "skip")  # unknown mode ignored
        self.call("/api/settings", {"pauses": "normal", "pause_speed": 2.14})
        before = self.call("/api/library", method="GET")[1]["saved"]
        self.assertAlmostEqual(self.call("/api/stats", {"saved": 12.5})[1]["saved"], before + 12.5)
        self.assertEqual(self.call("/api/stats", {"saved": -1})[0], 400)

    def test_translate_is_off_until_turned_on(self):
        self.assertEqual(self.call("/api/translate", {"text": "hello"})[0], 403)
        s = self.call("/api/settings", {"translate_to": "xx", "translate_fallback": "tr"})[1]
        self.assertEqual((s["translate_to"], s["translate_fallback"]), ("en", "tr"))  # unknown language ignored

    def test_translate_falls_back_when_already_in_target(self):
        calls = []

        def fake(text, target):
            calls.append(target)
            return ("merhaba" if target == "tr" else text), "en", []
        real = server.google_translate
        server.google_translate = fake
        server._translations.clear()
        try:
            self.call("/api/settings", {"translate": True, "translate_to": "en", "translate_fallback": "tr"})
            r = self.call("/api/translate", {"text": "  hello   there "})[1]
            self.assertEqual((r["translation"], r["from"], r["to"], r["text"]), ("merhaba", "en", "tr", "hello there"))
            self.assertEqual(calls, ["en", "tr"])
            self.assertEqual(self.call("/api/translate", {"text": " "})[0], 400)
        finally:
            server.google_translate = real
            self.call("/api/settings", {"translate": False})

    def test_foreign_host_is_refused(self):
        code, _, _ = self.call("/", token=False, headers={"Host": "attacker.example"})
        self.assertEqual(code, 403)

    def test_bad_position_is_refused(self):
        bid = self.call("/api/books", {"path": str(self.book)})[1]["book"]["id"]
        self.assertEqual(self.call(f"/api/books/{bid}/position", {"chapter": 0, "time": "nan"})[0], 400)
        again = self.call("/api/books", {"path": str(self.book)})[1]
        self.assertTrue(again["existed"])
        self.call(f"/api/books/{bid}", method="DELETE")


if __name__ == "__main__":
    unittest.main()
