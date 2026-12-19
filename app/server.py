"""Local HTTP backend for the Readalong window. Listens on 127.0.0.1 only, with a per-run token."""
import hashlib
import json
import re
import math
import mimetypes
import os
import pickle
import secrets
import shutil
import sys
import threading
import time
import traceback
from pathlib import Path
from socketserver import ThreadingMixIn
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

import bottle

bottle.BaseRequest.MEMFILE_MAX = 64 * 1024 * 1024  # the default 100 KB refused books with a few hundred notes

import transcribe as tr
import updater
from version import VERSION

WEB = Path(__file__).parent / "web"
DATA = Path(os.environ.get("APPDATA", Path.home())) / "Readalong"
STATE_FILE = DATA / "state.json"
BACKUP_FILE = DATA / "state.backup.json"  # the last file that opened fine, renewed at every start
LOG_FILE = DATA / "log.txt"
COVERS = DATA / "covers"  # pictures the user chose: <book id>.jpg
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


try:
    if LOG_FILE.stat().st_size > 1_000_000:
        LOG_FILE.replace(LOG_FILE.with_name("log.old.txt"))
except OSError:
    pass  # no log yet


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
    return {"books": [], "positions": {}, "highlights": {}, "read": {}, "progress": {}, "durations": {}, "bookmarks": {}, "stats": {}, "saved": 0,
            "settings": {"lang": "", "text_size": 20, "speed": 1.0, "volume": 1.0, "muted": False, "boost": False,
                         "translate": False, "translate_to": "en", "translate_fallback": "tr",
                         "theme": "warm", "auto_translate": False, "autoplay": True, "focus": True,
                         "font": "serif", "covers": True, "line_height": 1.7, "para_space": 1.15, "width": 34,
                         "justify": False, "hyphens": False, "auto_update": True, "tr_mode": "below",
                         "pauses": "normal", "pause_speed": 2.14, "words": True},
            "last_update_check": 0}


def read_state(path):
    """The saved state with defaults filled in; ValueError when the file is damaged."""
    data = json.loads(path.read_text(encoding="utf-8"))
    base = _default_state()
    if not isinstance(data, dict) or any(k in data and not isinstance(data[k], type(base[k])) for k in ("books", "positions", "highlights", "settings")):
        raise ValueError("not a Readalong library")
    base.update({k: data[k] for k in base if k in data})
    base["settings"] = {**_default_state()["settings"], **base["settings"]}
    if "progress" not in data:
        # "Listened" used to be guessed from the current place. Keep what was shown then, chapter by chapter.
        for bid, pos in base["positions"].items():
            marks = base["read"].setdefault(bid, {})
            for i in range(pos["chapter"]):
                marks.setdefault(str(i), True)
            base["read"][bid] = {i: True for i, on in marks.items() if on}
            base["progress"][bid] = {str(pos["chapter"]): pos["time"]}
    return base


def load_state():
    if not STATE_FILE.exists() and not BACKUP_FILE.exists():
        return _default_state()
    try:
        good = read_state(STATE_FILE)
        shutil.copyfile(STATE_FILE, BACKUP_FILE)
        return good
    except Exception as e:  # unreadable, cut off, or with parts of the wrong kind
        # Never start empty over a library that only failed to open: keep the file, use the backup.
        log(f"library file could not be read: {e!r}")
        try:
            if STATE_FILE.exists():
                shutil.copyfile(STATE_FILE, DATA / time.strftime("state.damaged-%Y%m%d-%H%M%S.json"))
            return read_state(BACKUP_FILE)
        except Exception as e2:
            log(f"library backup could not be read: {e2!r}")
            return _default_state()


def save_state():
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(state, fh, indent=1)
        fh.flush()
        os.fsync(fh.fileno())  # on disk before the swap, so a power cut can't leave an empty file
    for left in range(20, -1, -1):
        try:
            tmp.replace(STATE_FILE)
            return
        except PermissionError:  # antivirus or a backup program is reading the file: it lets go within moments
            if not left:
                raise
            time.sleep(0.05)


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


def home(book):
    """(folder, title): a book is a folder of audio files, or one file (a single .m4b) in its folder."""
    p = Path(book["path"])
    return (p.parent, p.stem) if p.is_file() else (p, p.name)


def chapters(book):
    p = Path(book["path"])
    if p.is_file():
        return [p]
    return tr.audio_files(p) if p.is_dir() else []


def add_book(path):
    """Add a folder, or one audio file as a book of its own, to the library. Returns (book, error)."""
    raw = str(path or "").strip().strip('"').strip()
    if not raw:
        return None, "That folder doesn't exist."  # Path("") would mean the current folder
    p = Path(raw)
    if p.is_file():  # its own book: taking the whole folder could mean scanning a full Downloads drive
        if p.suffix.lower() not in tr.AUDIO_EXT:
            return None, "That isn't an audio file (looked for MP3, M4A, M4B, AAC, FLAC, OGG, OPUS, WAV)."
    elif not p.is_dir():
        return None, "That folder doesn't exist."
    elif not tr.audio_files(p):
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
    global probed
    with lock:
        state["durations"][key] = info
        probed = True
    return info


probed = False  # a length was read that is not saved yet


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


def own_cover(bid):
    try:
        return (COVERS / f"{bid}.jpg").stat().st_mtime_ns // 1_000_000
    except OSError:
        return 0


def book_info(book):
    (folder, name), files = home(book), chapters(book)
    labels = chapter_labels(names(files, folder))
    srt = tr.srt_paths(files)
    chs = []
    for i, f in enumerate(files):
        pr = probe(f)
        chs.append({"i": i, "name": labels[i], "file": str(f.relative_to(folder)), "has_text": srt[f].exists(),
                    "size": pr["size"], "dur": pr["dur"], "cover": pr["cover"], "tag": clean_tag(pr["tag"])})
    covers = {c["cover"] for c in chs if c["cover"]}
    return {"id": book["id"], "title": name.replace("_", " ").strip() or name, "path": book["path"], "exists": Path(book["path"]).exists(),
            "chapters": chs, "with_text": sum(c["has_text"] for c in chs),
            "position": state["positions"].get(book["id"]),
            "size": sum(c["size"] for c in chs), "dur": sum(c["dur"] for c in chs),
            "read": state["read"].get(book["id"], {}), "progress": state["progress"].get(book["id"], {}), "highlights": state["highlights"].get(book["id"], []),
            "bookmarks": state["bookmarks"].get(book["id"], []),
            # one picture for the whole book, or a picture per chapter when they differ
            "cover": next((c["i"] for c in chs if c["cover"]), None), "chapter_covers": len(covers) > 1,
            # the user's own picture wins over both; the number changes with the file, so the page never shows an old one
            "own_cover": own_cover(book["id"])}


# ---------- the speech engine ----------

class Engine:
    """The speech model runs in a process of its own, started for work and closed when the work is done.
    Once used, the GPU libraries keep ~0.6 GB of memory and loading the model peaks at 1.8 GB;
    only ending the process gives that back."""

    inline = False  # tests: run tasks in this process, so fakes in transcribe apply

    def __init__(self):
        self.proc, self.box, self.lock = None, {}, threading.RLock()

    def run(self, op, *args, on_msg=None, stop=None):
        on_msg, stop = on_msg or (lambda *a: None), stop or (lambda: False)
        with self.lock:
            if self.inline:
                return tr.work(self.box, op, args, on_msg, stop)
            if self.proc is None or self.proc.poll() is not None:
                import subprocess
                self.proc = subprocess.Popen(
                    [sys.executable, "-c", "import transcribe; transcribe.engine_main()"], cwd=str(Path(tr.__file__).parent),
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=0x08000000)  # CREATE_NO_WINDOW
            stopping = False
            try:
                self.send((op, args))
                while True:
                    kind, *val = pickle.load(self.proc.stdout)
                    if kind == "ok":
                        return val[0]
                    if kind == "err":
                        if not isinstance(val[0], tr.Cancelled):
                            log("engine: " + val[1], problem=False)
                        raise val[0]
                    on_msg(*val[0])
                    if not stopping and stop():
                        self.send("stop")
                        stopping = True
            except (EOFError, OSError, pickle.UnpicklingError):
                self.close()
                raise RuntimeError("The speech engine stopped unexpectedly. The computer may be out of memory.")

    def send(self, msg):
        pickle.dump(msg, self.proc.stdin)
        self.proc.stdin.flush()

    def close(self):
        with self.lock:
            self.box.clear()
            if self.proc is None:
                return
            try:
                self.send(None)
                self.proc.wait(10)
            except Exception:
                self.proc.kill()
            self.proc.stdin.close()
            self.proc.stdout.close()
            self.proc = None


engine = Engine()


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
                    self.model = None
                    self.thread = None  # decided under the lock, so enqueue never misses a wakeup
                    break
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
        engine.close()  # graphics memory back to games, the engine's memory back to Windows (outside the lock: takes a moment)

    def do_book(self, bid):
        book = next((b for b in state["books"] if b["id"] == bid), None)
        if not book:
            return
        files = chapters(book)
        folder, title = home(book)
        label = dict(zip(files, chapter_labels(names(files, folder))))
        srt = tr.srt_paths(files)
        todo = [f for f in files if not srt[f].exists()]
        if not todo:
            return
        sizes = [f.stat().st_size or 1 for f in todo]
        total = sum(sizes)
        base = {"book_id": bid, "book_title": title, "total": len(todo), "done": 0,
                "chapter": label[todo[0]], "fraction": 0.0, "overall": 0.0, "eta": None}

        if self.model is None:
            downloading = not tr.model_is_downloaded()
            with lock:
                self.status = {**base, "state": "downloading" if downloading else "loading"}
            self.device = engine.run("load")
            self.model = engine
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
                words = engine.run("transcribe", f, state["settings"].get("lang") or None, srt[f], on_msg=progress, stop=self.stop.is_set)
                if words:  # timed while transcribing, so the chapter needs no separate word-timing pass
                    try:
                        WORDS_DIR.mkdir(parents=True, exist_ok=True)
                        (WORDS_DIR / f"{words_key(f, srt[f])}.json").write_text(json.dumps(words), encoding="utf-8")
                    except OSError as e:  # the text is saved; word timing is then worked out when the chapter opens
                        log(f"word timing for {f.name}: {e!r}", problem=False)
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
    if isinstance(e, PermissionError):
        return "Readalong can't save text in the book's folder. Check that the folder isn't read-only, or copy the book somewhere else."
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
@app.error(413)
@app.error(400)
@app.error(500)
@app.error(502)
def json_error(err):
    bottle.response.content_type = "application/json"
    return json.dumps({"error": err.body or str(err.status_code)})


def body():
    data = bottle.request.json
    return data if isinstance(data, dict) else {}


@app.get("/")
def index():
    bottle.response.set_header("Cache-Control", "no-store")
    return (WEB / "index.html").read_text(encoding="utf-8").replace("__TOKEN__", TOKEN)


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
    global probed
    with lock:
        stats, saved = dict(state["stats"]), state["saved"]
        if probed:
            probed = False
            save_state()  # keep the probed lengths, so the next start is instant
    return {"books": books, "settings": settings_now, "langs": LANGS, "translate_langs": TRANSLATE_LANGS,
            "themes": THEMES, "version": version, "in_app": window is not None, "problems": problems,
            "stats": stats, "saved": saved}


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
        state["progress"].pop(bid, None)
        state["bookmarks"].pop(bid, None)
        save_state()
        (COVERS / f"{bid}.jpg").unlink(missing_ok=True)
        bump()
    return {"ok": True}


@app.get("/api/books/<bid>")
def get_book(bid):
    with lock:
        book = find_book(bid)
    return book_info(book)  # reads files, so not under the lock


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
        state["positions"][bid] = {"chapter": chapter, "time": at, "at": time.time()}
        state["progress"].setdefault(bid, {})[str(chapter)] = at
        save_state()
        return state["positions"][bid]


def _point(v):
    if not (isinstance(v, list) and len(v) == 2 and all(isinstance(x, int) and 0 <= x < 1_000_000 for x in v)):
        bottle.abort(400, "Bad highlight")
    return v


def clean_highlight(h):
    if not isinstance(h, dict) or not isinstance(h.get("ch"), int):
        bottle.abort(400, "Bad highlight")
    return {"id": str(h.get("id", ""))[:40], "ch": h["ch"], "a": _point(h.get("a")), "b": _point(h.get("b")),
            "text": str(h.get("text", ""))[:2000], "note": str(h.get("note", ""))[:5000],
            "s": round(float(h["s"]), 2) if isinstance(h.get("s"), (int, float)) and math.isfinite(h["s"]) else None,
            "at": float(h.get("at", 0)) if isinstance(h.get("at"), (int, float)) else time.time()}


def clean_bookmark(b):
    t = b.get("t") if isinstance(b, dict) else None
    if not isinstance(b, dict) or not isinstance(b.get("ch"), int) or not isinstance(t, (int, float)) or not math.isfinite(t) or t < 0:
        bottle.abort(400, "Bad bookmark")
    return {"id": str(b.get("id", ""))[:40], "ch": b["ch"], "t": round(float(t), 2),
            "text": str(b.get("text", ""))[:300], "note": str(b.get("note", ""))[:5000], "at": float(b["at"]) if isinstance(b.get("at"), (int, float)) else time.time()}


def change_items(bid, kind, clean):
    """{"set": [item, ...], "remove": [id, ...]}. Only the changes travel, so two
    quick edits can't overwrite each other."""
    data = body()
    items, gone = data.get("set", []), data.get("remove", [])
    if not isinstance(items, list) or not isinstance(gone, list):
        bottle.abort(400, "Bad change")
    items = [clean(i) for i in items]
    if not all(i["id"] for i in items):
        bottle.abort(400, "Missing id")
    with lock:
        find_book(bid)
        now = {i["id"]: i for i in state[kind].get(bid, [])}
        for i in gone:
            now.pop(str(i), None)
        now.update({i["id"]: i for i in items})
        if len(now) > 5000:
            bottle.abort(400, "This book already has 5000 of these.")
        state[kind][bid] = list(now.values())
        save_state()
        return {kind: state[kind][bid]}


@app.post("/api/books/<bid>/highlights")
def save_highlights(bid):
    return change_items(bid, "highlights", clean_highlight)


@app.post("/api/books/<bid>/bookmarks")
def save_bookmarks(bid):
    return change_items(bid, "bookmarks", clean_bookmark)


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


@app.get("/api/books/<bid>/cover")
def get_own_cover(bid):
    find_book(bid)
    resp = bottle.static_file(f"{bid}.jpg", root=str(COVERS), mimetype="image/jpeg")
    resp.set_header("Cache-Control", "max-age=86400")
    return resp


@app.post("/api/books/<bid>/cover")
def set_own_cover(bid):
    """The page sends a JPEG it already scaled down, whatever format the user picked."""
    if not 0 < bottle.request.content_length <= 5_000_000:
        bottle.abort(400, "That picture is too big.")
    data = bottle.request.body.read()
    if not data.startswith(b"\xff\xd8\xff"):
        bottle.abort(400, "That file isn't a picture Readalong can use.")
    with lock:
        find_book(bid)
        COVERS.mkdir(parents=True, exist_ok=True)
        tmp = COVERS / f"{bid}.tmp"
        tmp.write_bytes(data)
        tmp.replace(COVERS / f"{bid}.jpg")
        bump()
    return {"own_cover": own_cover(bid)}


@app.delete("/api/books/<bid>/cover")
def remove_own_cover(bid):
    with lock:
        find_book(bid)
        (COVERS / f"{bid}.jpg").unlink(missing_ok=True)
        bump()
    return {"own_cover": 0}


@app.get("/api/books/<bid>/search")
def search(bid):
    """Lines containing the query, across every chapter's text, and how often it occurs in the book."""
    q = " ".join(bottle.request.query.get("q", "").split()).lower()
    if len(q) < 2:
        return {"results": []}
    with lock:
        files = chapters(find_book(bid))
    srt = tr.srt_paths(files)
    out, total, found_in = [], 0, set()
    for i, f in enumerate(files):
        if not srt[f].exists():
            continue
        for s, _e, t in tr.parse_srt(srt[f].read_text(encoding="utf-8", errors="replace")):
            n = t.lower().count(q)
            if n:
                total += n
                found_in.add(i)
                if len(out) < 300:  # enough to scroll through; the count still covers the whole book
                    out.append({"ch": i, "s": round(s, 2), "t": t})
    return {"results": out, "total": total, "chapters": len(found_in)}


# ---------- pauses (for skipping silence) ----------
PAUSES_DIR = DATA / "pauses"
_pause_lock = threading.Lock()


def pauses_for(f):
    """Silent stretches of an audio file as [[start, end], ...], from voice detection; cached on disk."""
    st = f.stat()
    key = hashlib.sha1(f"{f}|{st.st_size}|{int(st.st_mtime)}".encode()).hexdigest()[:20]
    cache = PAUSES_DIR / f"{key}.json"
    with _pause_lock:  # one at a time: decoding a long chapter is heavy, and the next caller finds it cached
        try:
            return json.loads(cache.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass  # not made yet
        from collections import deque
        from concurrent.futures import ThreadPoolExecutor
        from faster_whisper.vad import VadOptions, get_speech_timestamps
        opts = VadOptions(min_silence_duration_ms=150, speech_pad_ms=60)
        speech, at, ahead = [], 0, deque()

        def take():
            nonlocal at
            size, job = ahead.popleft()
            for n, sp in enumerate(job.result()):
                a, b = sp["start"] + at, sp["end"] + at
                if n == 0 and speech and speech[-1]["end"] >= at - 1600 and a <= at + 16000:  # detection restarts slowly after a cut
                    speech[-1]["end"] = b  # speech running over the cut between two pieces is one stretch
                else:
                    speech.append({"start": a, "end": b})
            at += size

        # 2-minute pieces, 4 at a time: voice detection uses one core per piece (48 s -> ~15 s for 6 hours),
        # and only a few pieces are held, where the whole 6-hour book would take 1.4 GB
        with ThreadPoolExecutor(4) as pool:
            for block in tr.stream_audio(f, 120):
                ahead.append((len(block), pool.submit(get_speech_timestamps, block, opts)))
                if len(ahead) >= 6:
                    take()
            while ahead:
                take()
        gaps = [[round(a["end"] / 16000, 3), round(b["start"] / 16000, 3)] for a, b in zip(speech, speech[1:])]
        if speech and speech[0]["start"] > 4800:  # silence before the first word
            gaps.insert(0, [0.0, round(speech[0]["start"] / 16000, 3)])
        PAUSES_DIR.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(gaps), encoding="utf-8")
    return gaps


@app.get("/api/books/<bid>/pauses/<i:int>")
def get_pauses(bid, i):
    return {"pauses": pauses_for(chapter_file(bid, i))}


# ---------- word timing (to light up each word as it is spoken) ----------
WORDS_DIR = DATA / "words"


class Aligner:
    """Works out when each word is spoken, for text that already exists. About 8 s a chapter on the GPU."""

    RETRY = 60  # a full graphics card (a game) passes; try such a chapter again after a minute

    def __init__(self):
        self.queue, self.thread, self.failed, self.busy = [], None, {}, None
        self.part = {}  # key -> (words so far, fraction done) while a chapter is worked on

    def ask(self, key, f, srt):
        """False when it can't be done, else (words so far, fraction done, waiting for text first)."""
        with lock:
            if time.time() - self.failed.get(key, 0) < self.RETRY:
                return False
            if key != self.busy:  # newest first: the chapter you just opened, not the ones you skipped past
                self.queue = [q for q in self.queue if q[0] != key] + [(key, f, srt)]
            if self.thread is None:
                self.thread = threading.Thread(target=self.run, daemon=True)
                self.thread.start()
            words, frac = self.part.get(key, (None, 0.0))
            return words, frac, jobs.thread is not None

    def run(self):
        while True:
            with lock:
                if not self.queue:
                    self.thread = None
                    break
                key, f, srt = self.queue.pop()
                self.busy = key  # so nobody asks for it twice meanwhile
            try:
                while jobs.thread is not None:  # making text comes first, and needs the graphics memory
                    time.sleep(1)

                def part(words, frac, key=key):
                    with lock:
                        self.part[key] = (words, frac)
                words = engine.run("align", f, srt, state["settings"].get("lang") or None, on_msg=part)
                WORDS_DIR.mkdir(parents=True, exist_ok=True)
                (WORDS_DIR / f"{key}.json").write_text(json.dumps(words), encoding="utf-8")
            except Exception as e:  # the line still lights up as a whole
                log(f"word timing for {f.name}: {e!r}", problem=False)
                with lock:
                    self.failed[key] = time.time()
            with lock:
                self.busy = None
                self.part.pop(key, None)
        engine.close()  # gives the graphics memory back


aligner = Aligner()


def words_key(f, srt):
    a, b = f.stat(), srt.stat()  # the text changing (corrected by hand) makes new timing
    return hashlib.sha1(f"{f}|{a.st_size}|{int(a.st_mtime)}|{b.st_size}|{b.st_mtime_ns}".encode()).hexdigest()[:20]


@app.get("/api/books/<bid>/words/<i:int>")
def get_words(bid, i):
    f, srt = chapter_file(bid, i), subtitle_file(bid, i)
    if not srt.exists():
        return {"words": None}
    key = words_key(f, srt)
    start = max(0, int(bottle.request.query.get("from") or 0))  # the page already has the lines before this
    try:
        words = json.loads((WORDS_DIR / f"{key}.json").read_text(encoding="utf-8"))
        return {"words": words[start:], "from": start}
    except (OSError, ValueError):
        going = aligner.ask(key, f, srt)
        if not going:
            return {"words": None, "pending": False}
        words, frac, waiting = going
        return {"words": words and words[start:], "from": start, "pending": True, "progress": round(frac, 3), "waiting": waiting}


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
    """{"chapters": [i, ...], "read": true|false}. Not listened also forgets how far you got in those chapters."""
    data = body()
    chs, val = data.get("chapters"), data.get("read")
    if not isinstance(chs, list) or not all(isinstance(i, int) and 0 <= i < 100_000 for i in chs) or val not in (True, False, None):
        bottle.abort(400, "Bad read mark")
    with lock:
        find_book(bid)
        marks = state["read"].setdefault(bid, {})
        for i in chs:
            if val:
                marks[str(i)] = True
            else:
                marks.pop(str(i), None)
                state["progress"].get(bid, {}).pop(str(i), None)
        save_state()
        return {"read": marks, "progress": state["progress"].get(bid, {})}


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


def clean_settings(data):
    """Only the known settings with usable values."""
    out = {}
    number = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
    choices = {"lang": LANGS, "translate_to": TRANSLATE_LANGS, "translate_fallback": TRANSLATE_LANGS, "theme": THEMES,
               "pauses": ("normal", "speed", "skip"), "tr_mode": ("below", "replace"), "font": ("serif", "sans")}
    for key, allowed in choices.items():
        if isinstance(data.get(key), str) and data[key] in allowed:
            out[key] = data[key]
    for key in ("translate", "auto_translate", "autoplay", "focus", "covers", "justify", "hyphens", "auto_update", "muted", "boost", "words"):
        if isinstance(data.get(key), bool):
            out[key] = data[key]
    for key, lo, hi in (("line_height", 1.2, 2.4), ("para_space", 0.4, 2.5), ("width", 24, 60), ("pause_speed", 1.25, 5.0), ("speed", 0.5, 3.0)):
        if number(data.get(key)):
            out[key] = round(max(lo, min(hi, float(data[key]))), 2)
    if number(data.get("volume")):
        out["volume"] = max(0.0, min(3.0, float(data["volume"])))  # over 1 only counts while boost is on
    if number(data.get("text_size")):
        out["text_size"] = int(max(14, min(36, data["text_size"])))
    return out


@app.post("/api/settings")
def settings():
    new = clean_settings(body())
    with lock:
        state["settings"].update(new)
        save_state()
        return dict(state["settings"])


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
update = {"state": "idle", "current": VERSION}  # idle / checking / current / available / waiting / installing / ready / error
restart_hook = None  # set by main.py: restarts the app into the new version


def check_update():
    update.update(state="checking")
    try:
        info = updater.check()
        update.update(state="available" if info["newer"] else "current", latest=info["latest"], notes=info["notes"], url=info["url"])
    except Exception as e:
        update.update(state="error", message="Couldn't check for updates. " + str(e)[:150])
        return dict(update)  # not counted as today's check, so the next hourly try runs
    with lock:
        state["last_update_check"] = time.time()
        save_state()
    return dict(update)


def install_update():
    with lock:
        if update.get("state") != "available":
            return  # nothing to install, or another thread is already on it
        update.update(state="waiting")
    while jobs.thread is not None or aligner.thread is not None:  # never swap the engine under a running transcription
        time.sleep(1)
    update.update(state="installing")
    try:
        how = updater.apply(update["latest"], update["url"], DATA / "update-backup" / VERSION)
        log(f"updated {VERSION} -> {update['latest']} ({how})", problem=False)
        update.update(state="ready")
    except Exception as e:
        log("update: " + traceback.format_exc())
        update.update(state="error", message="The update didn't install: " + str(e)[:200])


def auto_update_loop():
    time.sleep(15)  # after start-up, so it never slows the window down
    while True:
        auto_update()
        time.sleep(3600)


def auto_update():
    """Once a day: check, and install when that setting is on. Called every hour."""
    if update.get("state") in ("waiting", "installing", "ready"):
        return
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
    if update.get("state") not in ("available", "waiting", "installing", "ready"):
        check_update()
    if update.get("state") == "available":
        threading.Thread(target=install_update, daemon=True).start()
        return dict(update, state="waiting" if jobs.thread is not None else "installing")
    return dict(update)


@app.post("/api/restart")
def post_restart():
    if not restart_hook:
        bottle.abort(400, "Close Readalong and open it again to finish the update.")
    threading.Timer(0.3, restart_hook).start()  # answer the page first
    return {"ok": True}


@app.post("/api/playing")
def playing():
    """Sound just started: name it in the Windows volume mixer."""
    if window is None:
        return {"labelled": 0}
    import audiosession
    try:
        return {"labelled": audiosession.label("Readalong", str(WEB / "icon.ico"))}
    except OSError as e:  # only the name in the mixer is missing
        log("volume mixer name: " + repr(e), problem=False)
        return {"labelled": 0}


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
    if Path(folder).is_file():  # startfile would play it: show it in its folder instead
        import subprocess
        subprocess.Popen(["explorer", "/select,", folder])
    else:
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
