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


if __name__ == "__main__":
    unittest.main()
