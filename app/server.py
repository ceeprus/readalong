"""Local HTTP backend for the Readalong window. Listens on 127.0.0.1 only, with a per-run token."""
import hashlib
import json
import re
import math
import mimetypes
import os
import secrets
import threading
import time
import traceback
from pathlib import Path
from socketserver import ThreadingMixIn
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

import bottle

import transcribe as tr
import updater
from version import VERSION

WEB = Path(__file__).parent / "web"
DATA = Path(os.environ.get("APPDATA", Path.home())) / "Readalong"
STATE_FILE = DATA / "state.json"
LOG_FILE = DATA / "log.txt"
TOKEN = secrets.token_urlsafe(24)
MIME = {".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".m4b": "audio/mp4", ".aac": "audio/aac",
        ".flac": "audio/flac", ".ogg": "audio/ogg", ".opus": "audio/ogg", ".wav": "audio/wav"}
LANGS = {"": "Detect automatically", "en": "English", "tr": "Turkish", "de": "German", "fr": "French",
         "es": "Spanish", "it": "Italian", "pt": "Portuguese", "nl": "Dutch", "ru": "Russian",
         "ar": "Arabic", "ja": "Japanese", "zh": "Chinese"}

TRANSLATE_LANGS = {
    "af": "Afrikaans", "sq": "Albanian", "am": "Amharic", "ar": "Arabic", "hy": "Armenian", "az": "Azerbaijani",
    "eu": "Basque", "be": "Belarusian", "bn": "Bengali", "bs": "Bosnian", "bg": "Bulgarian", "ca": "Catalan",
    "zh-CN": "Chinese (Simplified)", "zh-TW": "Chinese (Traditional)", "hr": "Croatian", "cs": "Czech",
    "da": "Danish", "nl": "Dutch", "en": "English", "eo": "Esperanto", "et": "Estonian", "fil": "Filipino",
    "fi": "Finnish", "fr": "French", "gl": "Galician", "ka": "Georgian", "de": "German", "el": "Greek",
    "gu": "Gujarati", "ht": "Haitian Creole", "ha": "Hausa", "he": "Hebrew", "hi": "Hindi", "hu": "Hungarian",
    "is": "Icelandic", "id": "Indonesian", "ga": "Irish", "it": "Italian", "ja": "Japanese", "kn": "Kannada",
    "kk": "Kazakh", "km": "Khmer", "ko": "Korean", "ku": "Kurdish", "ky": "Kyrgyz", "lo": "Lao", "la": "Latin",
    "lv": "Latvian", "lt": "Lithuanian", "mk": "Macedonian", "ms": "Malay", "ml": "Malayalam", "mt": "Maltese",
    "mr": "Marathi", "mn": "Mongolian", "my": "Myanmar (Burmese)", "ne": "Nepali", "no": "Norwegian",
    "fa": "Persian", "pl": "Polish", "pt": "Portuguese", "pa": "Punjabi", "ro": "Romanian", "ru": "Russian",
    "sr": "Serbian", "si": "Sinhala", "sk": "Slovak", "sl": "Slovenian", "so": "Somali", "es": "Spanish",
    "sw": "Swahili", "sv": "Swedish", "tg": "Tajik", "ta": "Tamil", "te": "Telugu", "th": "Thai",
    "tr": "Turkish", "uk": "Ukrainian", "ur": "Urdu", "uz": "Uzbek", "vi": "Vietnamese", "cy": "Welsh",
    "yi": "Yiddish", "yo": "Yoruba", "zu": "Zulu",
}
THEMES = ("warm", "amoled", "light", "purple")

app = bottle.Bottle()
lock = threading.RLock()
window = None  # set by main.py when running inside the desktop window


problems = 0  # problems logged since start; Settings shows it


def log(msg, problem=True):
    global problems
    if problem:
        problems += 1
    try:
        DATA.mkdir(parents=True, exist_ok=True)
        with open(LOG_FILE, "a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
    except OSError:
        pass


# ---------- saved state ----------

def _default_state():
    return {"books": [], "positions": {}, "highlights": {}, "read": {}, "durations": {}, "bookmarks": {}, "stats": {}, "saved": 0,
            "settings": {"lang": "", "text_size": 20, "speed": 1.0, "volume": 1.0, "muted": False,
                         "translate": False, "translate_to": "en", "translate_fallback": "tr",
                         "theme": "warm", "auto_translate": False, "autoplay": True, "focus": True,
                         "font": "serif", "covers": True, "line_height": 1.7, "para_space": 1.15, "width": 34,
                         "justify": False, "hyphens": False, "auto_update": True, "tr_mode": "below",
                         "pauses": "normal", "pause_speed": 2.14},
            "last_update_check": 0}


def load_state():
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("settings", {}), dict):
            return _default_state()
        base = _default_state()
        base.update({k: data[k] for k in base if k in data})
        base["settings"] = {**_default_state()["settings"], **data.get("settings", {})}
        return base
    except (OSError, ValueError):
        return _default_state()


def save_state():
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1), encoding="utf-8")
    tmp.replace(STATE_FILE)  # atomic, so a crash never leaves a broken state file


state = load_state()
lib_version = 0


def bump():
    global lib_version
    lib_version += 1


def book_id(path):
    return hashlib.sha1(str(Path(path).resolve()).lower().encode()).hexdigest()[:12]


def find_book(bid):
    for b in state["books"]:
        if b["id"] == bid:
            return b
    bottle.abort(404, "Book not found")


def chapters(book):
    folder = Path(book["path"])
    return tr.audio_files(folder) if folder.is_dir() else []


def add_book(path):
    """Add a folder (or the folder of a file) to the library. Returns (book, error)."""
    raw = str(path or "").strip().strip('"').strip()
    if not raw:
        return None, "That folder doesn't exist."  # Path("") would mean the current folder
    p = Path(raw)
    if p.is_file():
        p = p.parent
    if not p.is_dir():
        return None, "That folder doesn't exist."
    if not tr.audio_files(p):
        return None, "No audio files in that folder (looked for MP3, M4A, M4B, AAC, FLAC, OGG, OPUS, WAV)."
    bid = book_id(p)
    with lock:
        for b in state["books"]:
            if b["id"] == bid:
                return b, None
        book = {"id": bid, "path": str(p.resolve()), "added": time.time()}
        state["books"].insert(0, book)
        save_state()
        bump()
    return book, None


def chapter_labels(stems):
    """Drop the part every file name shares: "book_03_reader_64kb" -> "Part 03"."""
    if len(stems) < 2:
        return [s.replace("_", " ").strip() for s in stems]
    pre = os.path.commonprefix(stems)
    suf = os.path.commonprefix([s[::-1] for s in stems])[::-1]
    # Never cut inside a word or number: "ch1" shared by ch1 and ch10 is not a real prefix.
    cut = max((i for i, c in enumerate(pre) if not c.isalnum()), default=-1)
    pre = pre[:cut + 1]
    cut = next((i for i, c in enumerate(suf) if not c.isalnum()), len(suf))
    suf = suf[cut:]
    out = []
    for s in stems:
        mid = s[len(pre):len(s) - len(suf)] if len(pre) + len(suf) < len(s) else s
        mid = mid.replace("_", " ").strip(" -.")
        out.append(f"Part {mid}" if mid.isdigit() else mid or s)
    return out


def names(files, folder):
    """Chapter names from paths inside the book, so Disk 1\\Track01 and Disk 2\\Track01 differ."""
    return [str(f.relative_to(folder).with_suffix("")).replace("\\", " / ") for f in files]


def probe(f):
    """Length, embedded cover (hash) and tag title of an audio file, read once and cached by size and time."""
    st = f.stat()
    key = str(f)
    cached = state["durations"].get(key)
    if isinstance(cached, dict) and cached["size"] == st.st_size and cached["mtime"] == int(st.st_mtime):
        return cached
    info = {"size": st.st_size, "mtime": int(st.st_mtime), "dur": 0.0, "cover": "", "tag": ""}
    try:
        import av
        with av.open(key) as c:
            info["dur"] = round((c.duration or 0) / 1_000_000, 2)
            info["tag"] = str(c.metadata.get("title", ""))[:200]
            pic = cover_bytes(c)
            if pic:
                info["cover"] = hashlib.sha1(pic[0]).hexdigest()[:16]
    except Exception:
        pass
    with lock:
        state["durations"][key] = info
    return info


def cover_bytes(container):
    """(bytes, mime) of the picture embedded in an audio file, or None."""
    for st in container.streams:
        if st.type == "video" and st.disposition & 1024:  # attached picture
            for packet in container.demux(st):
                data = bytes(packet)
                if data:
                    return data, "image/png" if st.codec_context.name == "png" else "image/jpeg"
    return None


def clean_tag(tag):
    """"01 - Surah 002: The cow" -> "Surah 002: The cow"."""
    return re.sub(r"^\s*\d+\s*[-.:_)]\s*", "", tag).strip()


def book_info(book):
    folder = Path(book["path"])
    files = chapters(book)
    labels = chapter_labels(names(files, folder))
    srt = tr.srt_paths(files)
    chs = []
    for i, f in enumerate(files):
        pr = probe(f)
        chs.append({"i": i, "name": labels[i], "file": str(f.relative_to(folder)), "has_text": srt[f].exists(),
                    "size": pr["size"], "dur": pr["dur"], "cover": pr["cover"], "tag": clean_tag(pr["tag"])})
    covers = {c["cover"] for c in chs if c["cover"]}
    return {"id": book["id"], "title": folder.name.replace("_", " ").strip() or folder.name, "path": book["path"], "exists": folder.is_dir(),
            "chapters": chs, "with_text": sum(c["has_text"] for c in chs),
            "position": state["positions"].get(book["id"]),
            "size": sum(c["size"] for c in chs), "dur": sum(c["dur"] for c in chs),
            "read": state["read"].get(book["id"], {}), "highlights": state["highlights"].get(book["id"], []),
            "bookmarks": state["bookmarks"].get(book["id"], []),
            # one picture for the whole book, or a picture per chapter when they differ
            "cover": next((c["i"] for c in chs if c["cover"]), None), "chapter_covers": len(covers) > 1}


# ---------- transcription jobs ----------

class Jobs:
    def __init__(self):
        self.queue = []
        self.stop = threading.Event()
        self.model = None
        self.device = None
        self.thread = None  # None whenever no worker runs; set and cleared under the lock
        self.status = {"state": "idle"}
        self.failed = {}  # book id -> chapter names that could not be transcribed

    def snapshot(self):
        with lock:
            return {**self.status, "queue": list(self.queue), "failed": dict(self.failed)}

    def set(self, **kw):
        with lock:
            self.status.update(kw)

    def enqueue(self, bid):
        with lock:
            running = self.thread is not None and self.status.get("book_id") == bid and not self.stop.is_set()
            if bid not in self.queue and not running:
                self.queue.append(bid)  # also re-queues a book whose Stop is still pending
            self.failed.pop(bid, None)
            if self.thread is None:
                self.thread = threading.Thread(target=self.run, daemon=True)
                self.thread.start()

    def cancel(self, bid=None):
        """Cancel one book (queued or running), or everything when bid is None."""
        with lock:
            if bid in self.queue:
                self.queue.remove(bid)
            if bid is None:
                self.queue.clear()
            if bid is None or self.status.get("book_id") == bid:
                if self.thread is not None:
                    self.stop.set()
                elif self.status.get("state") == "error":
                    self.status = {"state": "idle"}

    def run(self):
        while True:
            with lock:
                if not self.queue:
                    if self.status.get("state") != "error":
                        self.status = {"state": "idle"}
                    self.thread = None  # decided under the lock, so enqueue never misses a wakeup
                    return
                bid = self.queue.pop(0)
                self.stop.clear()  # a Stop meant for the previous book must not cancel this one
                self.status = {"state": "loading", "book_id": bid}
            try:
                self.do_book(bid)
            except tr.Cancelled:
                with lock:
                    self.status = {"state": "idle"}
            except Exception as e:  # the engine itself failed: report it, keep the queue going
                log(traceback.format_exc())
                self.set(state="error", message=friendly_error(e), book_id=bid)
            bump()

    def do_book(self, bid):
        book = next((b for b in state["books"] if b["id"] == bid), None)
        if not book:
            return
        files = chapters(book)
        label = dict(zip(files, chapter_labels(names(files, Path(book["path"])))))
        srt = tr.srt_paths(files)
        todo = [f for f in files if not srt[f].exists()]
        if not todo:
            return
        title = Path(book["path"]).name
        sizes = [f.stat().st_size or 1 for f in todo]
        total = sum(sizes)
        base = {"book_id": bid, "book_title": title, "total": len(todo), "done": 0,
                "chapter": label[todo[0]], "fraction": 0.0, "overall": 0.0, "eta": None}

        if self.model is None:
            downloading = not tr.model_is_downloaded()
            with lock:
                self.status = {**base, "state": "downloading" if downloading else "loading"}
            self.model, self.device = tr.load_model()
        if self.stop.is_set():
            raise tr.Cancelled

        started = time.time()
        done_bytes = 0
        failed, last_error = [], None
        for n, (f, size) in enumerate(zip(todo, sizes)):
            if srt[f].exists():  # made by another tool meanwhile
                done_bytes += size
                continue

            def progress(frac, n=n, f=f, size=size):
                overall = (done_bytes + frac * size) / total
                elapsed = time.time() - started
                eta = elapsed / overall * (1 - overall) if overall > 0.02 and elapsed > 5 else None
                self.set(state="running", device=self.device, done=n, chapter=label[f],
                         fraction=frac, overall=overall, eta=eta)

            with lock:
                keep = {k: self.status[k] for k in ("overall", "eta") if k in self.status and n > 0}
                self.status = {**base, **keep, "state": "running", "device": self.device, "done": n,
                               "chapter": label[f], "fraction": 0.0}
            try:
                tr.transcribe_file(self.model, f, state["settings"].get("lang") or None,
                                   on_progress=progress, should_stop=self.stop.is_set, out=srt[f])
            except tr.Cancelled:
                raise
            except Exception as e:  # one unreadable chapter must not block the rest of the book
                log(f"{f}: " + traceback.format_exc())
                failed.append(label[f])
                last_error = e
            done_bytes += size
            bump()
        with lock:
            if failed:
                self.failed[bid] = failed
            self.status.update(done=len(todo), overall=1.0, fraction=1.0, eta=0)
        if failed and len(failed) == len(todo):
            raise last_error  # nothing worked: most likely the engine, not the files


def friendly_error(e):
    text = str(e)
    if "out of memory" in text.lower():
        return "The graphics card ran out of memory. Close games or other GPU apps and try again."
    if "cublas" in text.lower() or "cudnn" in text.lower():
        return "The GPU libraries didn't load. Run install.bat -Repair from a command prompt in the Readalong folder."
    if isinstance(e, OSError) and ("connection" in text.lower() or "resolve" in text.lower()):
        return "Couldn't download the speech model. Check the internet connection and try again."
    return f"Transcription stopped: {text[:200]}"


jobs = Jobs()


# ---------- HTTP ----------

@app.hook("before_request")
def check_token():
    host = bottle.request.get_header("Host", "").rsplit(":", 1)[0].strip("[]").lower()
    if host not in ("127.0.0.1", "localhost", "::1"):
        bottle.abort(403, "Bad host")
    path = bottle.request.path
    if path.startswith("/api/"):
        given = bottle.request.headers.get("X-Token") or bottle.request.query.get("t")
        if not given or not secrets.compare_digest(given, TOKEN):
            bottle.abort(403, "Bad token")


@app.error(404)
@app.error(403)
@app.error(400)
@app.error(500)
@app.error(502)
def json_error(err):
    bottle.response.content_type = "application/json"
    return json.dumps({"error": err.body or str(err.status_code)})


def body():
    return bottle.request.json or {}


@app.get("/")
def index():
    html = (WEB / "index.html").read_text(encoding="utf-8").replace("__TOKEN__", TOKEN)
    bottle.response.set_header("Cache-Control", "no-store")
    return html


@app.get("/web/<name:path>")
def web_file(name):
    resp = bottle.static_file(name, root=str(WEB))
    resp.set_header("Cache-Control", "no-store")
    return resp


@app.get("/api/library")
def library():
    with lock:
        listed, settings_now, version = list(state["books"]), dict(state["settings"]), lib_version
    books = [book_info(b) for b in listed]
    with lock:
        if any(k not in DURATIONS_SAVED for k in state["durations"]):
            DURATIONS_SAVED.update(state["durations"])
            save_state()  # keep the probed lengths, so the next start is instant
    return {"books": books, "settings": settings_now, "langs": LANGS, "translate_langs": TRANSLATE_LANGS,
            "themes": THEMES, "version": version, "in_app": window is not None, "problems": problems,
            "stats": dict(state["stats"]), "saved": state.get("saved", 0)}


DURATIONS_SAVED = set()


@app.post("/api/books")
def post_book():
    return _add_response(body().get("path", ""))


@app.delete("/api/books/<bid>")
def delete_book(bid):
    jobs.cancel(bid)
    with lock:
        state["books"] = [b for b in state["books"] if b["id"] != bid]
        state["positions"].pop(bid, None)
        state["highlights"].pop(bid, None)
        state["read"].pop(bid, None)
        state["bookmarks"].pop(bid, None)
        save_state()
        bump()
    return {"ok": True}


@app.get("/api/books/<bid>")
def get_book(bid):
    with lock:
        return book_info(find_book(bid))


def chapter_file(bid, i):
    files = chapters(find_book(bid))
    if not 0 <= i < len(files):
        bottle.abort(404, "Chapter not found")
    return files[i]


def subtitle_file(bid, i):
    f = chapter_file(bid, i)
    return tr.srt_paths(chapters(find_book(bid)))[f]


@app.get("/api/books/<bid>/audio/<i:int>")
def audio(bid, i):
    f = chapter_file(bid, i)
    mime = MIME.get(f.suffix.lower()) or mimetypes.guess_type(f.name)[0] or "application/octet-stream"
    return bottle.static_file(f.name, root=str(f.parent), mimetype=mime)  # handles Range for seeking


@app.get("/api/books/<bid>/text/<i:int>")
def text(bid, i):
    srt = subtitle_file(bid, i)
    if not srt.exists():
        return {"cues": None}
    cues = tr.parse_srt(srt.read_text(encoding="utf-8", errors="replace"))
    return {"cues": [{"s": round(s, 3), "e": round(e, 3), "t": t} for s, e, t in cues]}


@app.post("/api/books/<bid>/position")
def position(bid):
    data = body()
    try:
        chapter, at = int(data.get("chapter", 0)), float(data.get("time", 0))
    except (TypeError, ValueError):
        bottle.abort(400, "Bad position")
    if not math.isfinite(at) or at < 0:
        bottle.abort(400, "Bad position")
    with lock:
        find_book(bid)
        state["positions"][bid] = {"chapter": chapter, "time": at,
                                   "at": time.time()}
        save_state()
    return {"ok": True}


def _point(v):
    if not (isinstance(v, list) and len(v) == 2 and all(isinstance(x, int) and 0 <= x < 1_000_000 for x in v)):
        bottle.abort(400, "Bad highlight")
    return v


@app.post("/api/books/<bid>/highlights")
def save_highlights(bid):
    items = body().get("highlights")
    if not isinstance(items, list) or len(items) > 5000:
        bottle.abort(400, "Bad highlights")
    clean = []
    for h in items:
        if not isinstance(h, dict) or not isinstance(h.get("ch"), int):
            bottle.abort(400, "Bad highlight")
        clean.append({"id": str(h.get("id", ""))[:40], "ch": h["ch"], "a": _point(h.get("a")), "b": _point(h.get("b")),
                      "text": str(h.get("text", ""))[:2000], "note": str(h.get("note", ""))[:5000],
                      "s": round(float(h["s"]), 2) if isinstance(h.get("s"), (int, float)) and math.isfinite(h["s"]) else None,
                      "at": float(h.get("at", 0)) if isinstance(h.get("at"), (int, float)) else time.time()})
    with lock:
        find_book(bid)
        state["highlights"][bid] = clean
        save_state()
    return {"highlights": clean}


@app.post("/api/books/<bid>/bookmarks")
def save_bookmarks(bid):
    items = body().get("bookmarks")
    if not isinstance(items, list) or len(items) > 5000:
        bottle.abort(400, "Bad bookmarks")
    clean = []
    for b in items:
        t = b.get("t") if isinstance(b, dict) else None
        if not isinstance(b, dict) or not isinstance(b.get("ch"), int) or not isinstance(t, (int, float)) or not math.isfinite(t) or t < 0:
            bottle.abort(400, "Bad bookmark")
        clean.append({"id": str(b.get("id", ""))[:40], "ch": b["ch"], "t": round(float(t), 2),
                      "text": str(b.get("text", ""))[:300], "at": float(b["at"]) if isinstance(b.get("at"), (int, float)) else time.time()})
    with lock:
        find_book(bid)
        state["bookmarks"][bid] = clean
        save_state()
    return {"bookmarks": clean}


@app.get("/api/books/<bid>/cover/<i:int>")
def cover(bid, i):
    import av
    f = chapter_file(bid, i)
    try:
        with av.open(str(f)) as c:
            pic = cover_bytes(c)
    except Exception:  # unreadable file: no picture, not an error page
        pic = None
    if not pic:
        bottle.abort(404, "No picture")
    bottle.response.content_type = pic[1]
    bottle.response.set_header("Cache-Control", "max-age=86400")
    return pic[0]


@app.get("/api/books/<bid>/search")
def search(bid):
    """Lines containing the query, across every chapter's text."""
    q = " ".join(bottle.request.query.get("q", "").split()).lower()
    if len(q) < 2:
        return {"results": []}
    with lock:
        files = chapters(find_book(bid))
    srt = tr.srt_paths(files)
    out = []
    for i, f in enumerate(files):
        if not srt[f].exists():
            continue
        for s, _e, t in tr.parse_srt(srt[f].read_text(encoding="utf-8", errors="replace")):
            if q in t.lower():
                out.append({"ch": i, "s": round(s, 2), "t": t})
                if len(out) >= 300:
                    return {"results": out, "more": True}
    return {"results": out}


# ---------- pauses (for skipping silence) ----------
PAUSES_DIR = DATA / "pauses"
_pause_lock = threading.Lock()


def pauses_for(f):
    """Silent stretches of an audio file as [[start, end], ...], from voice detection; cached on disk."""
    st = f.stat()
    key = hashlib.sha1(f"{f}|{st.st_size}|{int(st.st_mtime)}".encode()).hexdigest()[:20]
    cache = PAUSES_DIR / f"{key}.json"
    if cache.exists():
        try:
            return json.loads(cache.read_text(encoding="utf-8"))
        except ValueError:
            pass
    with _pause_lock:  # one at a time: decoding a long chapter is heavy
        from faster_whisper.audio import decode_audio
        from faster_whisper.vad import VadOptions, get_speech_timestamps
        audio = decode_audio(str(f), sampling_rate=16000)
        speech = get_speech_timestamps(audio, VadOptions(min_silence_duration_ms=150, speech_pad_ms=60))
        gaps = [[round(a["end"] / 16000, 3), round(b["start"] / 16000, 3)] for a, b in zip(speech, speech[1:])]
        if speech and speech[0]["start"] > 4800:  # silence before the first word
            gaps.insert(0, [0.0, round(speech[0]["start"] / 16000, 3)])
    PAUSES_DIR.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(gaps), encoding="utf-8")
    return gaps


@app.get("/api/books/<bid>/pauses/<i:int>")
def get_pauses(bid, i):
    return {"pauses": pauses_for(chapter_file(bid, i))}


@app.post("/api/stats")
def add_stats():
    """Seconds actually listened, added up per day."""
    data = body()
    sec, saved = data.get("seconds", 0), data.get("saved", 0)
    ok = lambda v: isinstance(v, (int, float)) and math.isfinite(v) and v >= 0
    if not ok(sec) or not ok(saved) or sec + saved <= 0:
        bottle.abort(400, "Bad seconds")
    day = time.strftime("%Y-%m-%d")
    with lock:
        if sec:
            state["stats"][day] = round(state["stats"].get(day, 0) + min(float(sec), 600), 1)
        state["saved"] = round(state.get("saved", 0) + min(float(saved), 600), 1)
        save_state()
        return {"today": state["stats"].get(day, 0), "saved": state["saved"]}


@app.post("/api/books/<bid>/read")
def mark_read(bid):
    """{"chapters": [i, ...], "read": true|false|null}; null clears the mark (back to automatic)."""
    data = body()
    chs, val = data.get("chapters"), data.get("read")
    if not isinstance(chs, list) or not all(isinstance(i, int) and 0 <= i < 100_000 for i in chs) or val not in (True, False, None):
        bottle.abort(400, "Bad read mark")
    with lock:
        find_book(bid)
        marks = state["read"].setdefault(bid, {})
        for i in chs:
            if val is None:
                marks.pop(str(i), None)
            else:
                marks[str(i)] = val
        save_state()
        return {"read": marks}


@app.post("/api/log")
def client_log():
    """Errors from the page (it has no console in the app window)."""
    with lock:
        if client_log.count >= 200:
            return {"ok": False}
        client_log.count += 1
    log("page: " + str(body().get("message", ""))[:2000])
    return {"ok": True}


client_log.count = 0


@app.post("/api/reveal-log")
def reveal_log():
    DATA.mkdir(parents=True, exist_ok=True)
    os.startfile(str(DATA))
    return {"ok": True}


@app.post("/api/books/<bid>/transcribe")
def start_job(bid):
    with lock:
        find_book(bid)
        if jobs.status.get("state") == "error":
            jobs.status = {"state": "idle"}
    jobs.enqueue(bid)
    return jobs.snapshot()


@app.post("/api/jobs/cancel")
def cancel_job():
    jobs.cancel(body().get("book_id"))
    return jobs.snapshot()


@app.get("/api/jobs")
def job_status():
    return {**jobs.snapshot(), "version": lib_version, "update": dict(update)}


@app.post("/api/settings")
def settings():
    data = body()
    with lock:
        s = state["settings"]
        if data.get("lang") in LANGS:
            s["lang"] = data["lang"]
        if isinstance(data.get("text_size"), (int, float)):
            s["text_size"] = max(14, min(36, int(data["text_size"])))
        if isinstance(data.get("translate"), bool):
            s["translate"] = data["translate"]
        for key in ("translate_to", "translate_fallback"):
            if data.get(key) in TRANSLATE_LANGS:
                s[key] = data[key]
        if data.get("theme") in THEMES:
            s["theme"] = data["theme"]
        if data.get("pauses") in ("normal", "speed", "skip"):
            s["pauses"] = data["pauses"]
        v = data.get("pause_speed")
        if isinstance(v, (int, float)) and math.isfinite(v):
            s["pause_speed"] = round(max(1.25, min(5.0, float(v))), 2)
        if data.get("tr_mode") in ("below", "replace"):
            s["tr_mode"] = data["tr_mode"]
        if data.get("font") in ("serif", "sans"):
            s["font"] = data["font"]
        for key in ("auto_translate", "autoplay", "focus", "covers", "justify", "hyphens", "auto_update"):
            if isinstance(data.get(key), bool):
                s[key] = data[key]
        for key, lo, hi in (("line_height", 1.2, 2.4), ("para_space", 0.4, 2.5), ("width", 24, 60)):
            v = data.get(key)
            if isinstance(v, (int, float)) and math.isfinite(v):
                s[key] = round(max(lo, min(hi, float(v))), 2)
        if isinstance(data.get("volume"), (int, float)) and math.isfinite(data["volume"]):
            s["volume"] = max(0.0, min(1.0, float(data["volume"])))
        if isinstance(data.get("muted"), bool):
            s["muted"] = data["muted"]
        if isinstance(data.get("speed"), (int, float)):
            s["speed"] = max(0.5, min(3.0, float(data["speed"])))
        save_state()
        return s


TRANSLATE_URL = "https://translate.googleapis.com/translate_a/single?client=gtx&sl=auto&dt=t&dt=bd&dj=1&tl="
_translations = {}


def google_translate(text, target):
    """Google Translate's free web endpoint (no key; unofficial, may change). Text goes in the POST
    body, not the URL. Returns (translation, detected source language, dictionary entries)."""
    import urllib.parse
    import urllib.request
    req = urllib.request.Request(
        TRANSLATE_URL + urllib.parse.quote(target), data=urllib.parse.urlencode({"q": text}).encode(),
        headers={"User-Agent": "Mozilla/5.0", "Content-Type": "application/x-www-form-urlencoded;charset=utf-8"})
    with urllib.request.urlopen(req, timeout=8) as r:
        d = json.loads(r.read().decode("utf-8"))
    out = "".join(s.get("trans", "") for s in d.get("sentences", []))
    meanings = [{"pos": e.get("pos", ""), "terms": e.get("terms", [])[:5]} for e in (d.get("dict") or [])[:3]]
    return out, d.get("src", ""), meanings


@app.post("/api/translate")
def translate():
    with lock:
        s = dict(state["settings"])
    if not s.get("translate"):
        bottle.abort(403, "Translation is turned off in Settings.")
    text = " ".join(str(body().get("text", "")).split())[:500]
    if not text:
        bottle.abort(400, "Nothing selected to translate.")
    key = (text, s["translate_to"], s["translate_fallback"])
    if key not in _translations:
        try:
            out, src, meanings = google_translate(text, s["translate_to"])
            target = s["translate_to"]
            # already in the target language (an English book with English as target): use the fallback
            if src == target and s["translate_fallback"] != target:
                out, src, meanings = google_translate(text, s["translate_fallback"])
                target = s["translate_fallback"]
        except Exception as e:
            log("translate: " + repr(e))
            bottle.abort(502, "Couldn't reach Google Translate. Check the internet connection.")
        if len(_translations) > 500:
            _translations.clear()
        _translations[key] = {"text": text, "translation": out, "from": src, "to": target, "meanings": meanings}
    return _translations[key]


@app.post("/api/translate-batch")
def translate_batch():
    """Translate up to 40 paragraphs at once (a chapter in a few calls instead of hundreds)."""
    with lock:
        s = dict(state["settings"])
    if not s.get("translate"):
        bottle.abort(403, "Translation is turned off in Settings.")
    texts = body().get("texts")
    if not isinstance(texts, list) or not texts or len(texts) > 40:
        bottle.abort(400, "Send 1 to 40 paragraphs.")
    texts = [" ".join(str(t).split())[:3000] for t in texts]
    out = [None] * len(texts)
    target = s["translate_to"]
    try:
        batch = []
        for idx, t in enumerate(texts + [None]):
            size = sum(len(texts[j]) for j in batch)
            if t is None or (batch and size + len(t) > 4500):
                joined = "\n\n".join(texts[j] for j in batch)
                res, src, _ = google_translate(joined, target)
                if src == target and s["translate_fallback"] != target:
                    target = s["translate_fallback"]
                    res, src, _ = google_translate(joined, target)
                parts = [x.strip() for x in res.split("\n\n")]
                if len(parts) != len(batch):
                    parts = [google_translate(texts[j], target)[0] for j in batch]
                for j, part in zip(batch, parts):
                    out[j] = part
                batch = []
            if t is not None:
                batch.append(idx)
    except Exception as e:
        log("translate batch: " + repr(e))
        bottle.abort(502, "Couldn't reach Google Translate. Check the internet connection.")
    return {"translations": out, "to": target}


# ---------- updates ----------
update = {"state": "idle", "current": VERSION}  # idle / checking / current / available / installing / ready / error
restart_hook = None  # set by main.py: restarts the app into the new version


def check_update():
    update.update(state="checking")
    try:
        info = updater.check()
        update.update(state="available" if info["newer"] else "current", latest=info["latest"], notes=info["notes"], url=info["url"])
    except Exception as e:
        update.update(state="error", message="Couldn't check for updates. " + str(e)[:150])
    with lock:
        state["last_update_check"] = time.time()
        save_state()
    return dict(update)


def install_update():
    if update.get("state") != "available":
        return
    if jobs.thread is not None:  # never swap the engine under a running transcription
        update.update(state="error", message="Making text is running. The update waits until it's done.")
        return
    update.update(state="installing")
    try:
        how = updater.apply(update["latest"], update["url"], DATA / "update-backup" / VERSION)
        log(f"updated {VERSION} -> {update['latest']} ({how})", problem=False)
        update.update(state="ready")
    except Exception as e:
        log("update: " + traceback.format_exc())
        update.update(state="error", message="The update didn't install: " + str(e)[:200])


def auto_update():
    """At start, once a day: check, and install when that setting is on."""
    with lock:
        due = state["settings"].get("auto_update", True) and time.time() - state.get("last_update_check", 0) > 20 * 3600
    if due and check_update().get("state") == "available":
        install_update()


@app.get("/api/update")
def get_update():
    return dict(update)


@app.post("/api/update/check")
def post_update_check():
    return check_update()


@app.post("/api/update/install")
def post_update_install():
    if update.get("state") != "available":
        check_update()
    threading.Thread(target=install_update, daemon=True).start()
    return dict(update, state="installing" if update.get("state") == "available" else update.get("state"))


@app.post("/api/restart")
def post_restart():
    if not restart_hook:
        bottle.abort(400, "Close Readalong and open it again to finish the update.")
    threading.Timer(0.3, restart_hook).start()  # answer the page first
    return {"ok": True}


@app.post("/api/search")
def web_search():
    """Open a Google search for the selected words in the default browser. The URL is built here,
    so the page can never make the app open an arbitrary address."""
    import urllib.parse
    import webbrowser
    text = " ".join(str(body().get("text", "")).split())[:300]
    if not text:
        bottle.abort(400, "Nothing selected to search for.")
    webbrowser.open("https://www.google.com/search?q=" + urllib.parse.quote(text))
    return {"ok": True}


@app.post("/api/pick-folder")
def pick_folder():
    if window is None:
        return {"path": None, "unsupported": True}
    import webview
    kind = getattr(getattr(webview, "FileDialog", None), "FOLDER", None) or webview.FOLDER_DIALOG
    picked = window.create_file_dialog(kind)
    if not picked:
        return {"path": None}
    return _add_response(picked[0])


def _add_response(path):
    with lock:
        before = {b["id"] for b in state["books"]}
    book, err = add_book(path)
    if err:
        bottle.response.status = 400
        return {"error": err}
    return {"book": book_info(book), "existed": book["id"] in before}


@app.post("/api/reveal")
def reveal():
    with lock:
        folder = find_book(body().get("book_id", ""))["path"]
    os.startfile(folder)
    return {"ok": True}


# ---------- server ----------

class ThreadedServer(ThreadingMixIn, WSGIServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        pass  # the audio element drops connections when seeking; not an error


class QuietHandler(WSGIRequestHandler):
    def log_message(self, *args):
        pass


def start(port=0):
    srv = make_server("127.0.0.1", port, app, ThreadedServer, QuietHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_port}/"


if __name__ == "__main__":
    # Development: run the backend alone and open the printed URL in a browser.
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    a = ap.parse_args()
    _, url = start(a.port)
    print(url)
    threading.Event().wait()
