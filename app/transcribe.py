"""Speech-to-subtitle engine."""
import os
import re
import time
import sys
from pathlib import Path

AUDIO_EXT = {".mp3", ".m4a", ".m4b", ".aac", ".flac", ".ogg", ".opus", ".wav"}
DEFAULT_MODEL = "large-v3-turbo"
# A short punctuated example makes Whisper write capitals and punctuation. It must not resemble
# real narration: "This is a chapter..." made it skip "This is a LibriVox recording..." intros.
PROMPT = "Hello, welcome. Yes, it's done!"


class Cancelled(Exception):
    pass


def add_cuda_dlls():
    # The pip "nvidia-*" packages ship cuBLAS/cuDNN DLLs that Windows will not find on its own.
    base = Path(sys.prefix) / "Lib" / "site-packages" / "nvidia"
    for sub in ("cublas", "cudnn", "cuda_nvrtc"):
        bin_dir = base / sub / "bin"
        if bin_dir.is_dir():
            os.add_dll_directory(str(bin_dir))
            os.environ["PATH"] = str(bin_dir) + os.pathsep + os.environ["PATH"]


def has_gpu():
    add_cuda_dlls()
    try:
        import ctranslate2
        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


def model_is_downloaded(name=DEFAULT_MODEL):
    from faster_whisper.utils import download_model
    try:
        # an interrupted download leaves the folder with only the small files in it
        return (Path(download_model(name, local_files_only=True)) / "model.bin").exists()
    except Exception:
        return False


def load_model(name=DEFAULT_MODEL, cpu=False):
    add_cuda_dlls()
    from faster_whisper import WhisperModel
    local = model_is_downloaded(name)  # once it is here, loading it must not go online
    if not cpu and has_gpu():
        return WhisperModel(name, device="cuda", compute_type="float16", local_files_only=local), "GPU"
    return WhisperModel(name, device="cpu", compute_type="int8", local_files_only=local), "CPU"


def srt_time(seconds):
    ms = round(seconds * 1000)
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


class Line(tuple):
    """(start, end, text) of a subtitle line; .starts holds Whisper's (word, start time) pieces for it."""
    starts = None


def line(words, off=0.0):
    ln = Line((words[0].start + off, words[-1].end + off, "".join(x.word for x in words).strip()))
    ln.starts = [(w.word, w.start + off) for w in words]
    return ln


def lines(segments, max_words=14):
    """Regroup words into subtitle lines: break after . ? !, at a pause over 2 s, or at max_words."""
    buf = []
    for seg in segments:
        for w in seg.words or ():
            if buf and w.start - buf[-1].end > 2.0:
                yield line(buf)
                buf = []
            buf.append(w)
            if w.word.rstrip().endswith((".", "?", "!")) or len(buf) >= max_words:
                yield line(buf)
                buf = []
    if buf:
        yield line(buf)


def shifted(cue, off):
    out = Line((cue[0] + off, cue[1] + off, cue[2]))
    out.starts = [(w, t + off) for w, t in cue.starts] if getattr(cue, "starts", None) else None
    return out


def line_word_starts(cues):
    """Per line, the start of each word (split at spaces), as align() gives them: Whisper times every word
    while it transcribes, within ~6 ms of a separate alignment pass (median, 40-min chapter), so new text needs none."""
    out = []
    for c in cues:
        st = getattr(c, "starts", None) or []
        out += word_starts([{"word": w, "start": t} for w, t in st], [c], 0.0)
    return out


SR = 16000


def stretched(cue):
    """A line that lasts far longer than its words take to say: Whisper skipped speech inside it."""
    t0, t1, text = cue
    n = max(len(text.split()), 1)
    return t1 - t0 > 8 and (t1 - t0) / n > 1.2  # narration runs at about 2.5 words a second


def speech_gaps(speech, cues, min_gap=1.0):
    """Pieces of detected speech that no line covers (stretched lines count as not covering)."""
    union = []
    for s, e in sorted((s - 0.3, e + 0.3) for s, e, t in cues if not stretched((s, e, t))):
        if union and s <= union[-1][1]:
            union[-1][1] = max(union[-1][1], e)
        else:
            union.append([s, e])
    gaps, j = [], 0
    for a, b in sorted(speech):
        while j < len(union) and union[j][1] <= a:
            j += 1
        cur, k = a, j
        while k < len(union) and union[k][0] < b:
            if union[k][0] - cur > min_gap:
                gaps.append([cur, union[k][0]])
            cur = max(cur, union[k][1])
            k += 1
        if b - cur > min_gap:
            gaps.append([cur, b])
    merged = []
    for a, b in gaps:
        if merged and a <= merged[-1][1] + 0.5:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return [(round(a, 3), round(b, 3)) for a, b in merged]


def replace_span(cues, found):
    """Merge new lines in, dropping old lines they overlap so nothing is shown twice."""
    keep = [c for c in cues if not any(c[0] < f[1] - 0.2 and c[1] > f[0] + 0.2 for f in found)]
    return sorted(keep + found)


BATCH_SIZE = 16  # measured on an RTX 5070 Ti: 2x faster than sequential, no gain above 16


def is_oom(e):
    return "out of memory" in str(e).lower()


def srt_paths(files):
    """Subtitle path for each audio file: name.srt, or name.ext.srt when two files share a name."""
    from collections import Counter
    files = [Path(f) for f in files]
    count = Counter(f.with_suffix("") for f in files)
    return {f: f.with_name(f.name + ".srt") if count[f.with_suffix("")] > 1 else f.with_suffix(".srt")
            for f in files}


def merge_clips(gaps, duration, pad=0.5):
    """Pad gaps and merge any that then overlap; clip_timestamps must not overlap."""
    out = []
    for a, b in gaps:
        a, b = max(0.0, a - pad), min(duration, b + pad)
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [x for a, b in out for x in (a, b)]


def first_pass(model, samples, lang, max_words, watched, batch_size):
    """Whole-file pass. Batched on the GPU; on out-of-memory, halve the batch, then go sequential."""
    on_gpu = getattr(getattr(model, "model", None), "device", "cpu") == "cuda"
    size = batch_size if on_gpu else 0
    while True:
        try:
            if size >= 2:
                from faster_whisper import BatchedInferencePipeline
                segments, info = BatchedInferencePipeline(model).transcribe(
                    samples, language=lang, vad_filter=True, word_timestamps=True,
                    hotwords=PROMPT, batch_size=size)
            else:
                # Not conditioning on earlier text stops errors snowballing (lost punctuation, loops);
                # hotwords repeat the punctuated example in every 30 s window.
                segments, info = model.transcribe(samples, language=lang, vad_filter=True, word_timestamps=True,
                                                  condition_on_previous_text=False, hotwords=PROMPT)
            return list(lines(watched(segments, 0, 0.95), max_words)), info
        except Exception as e:
            if not is_oom(e) or size < 2:
                raise
            size = size // 2 if size >= 4 else 0  # 16 -> 8 -> 4 -> 2 -> sequential


PIECE = 300  # seconds worked on at once. Measured on a 41-min chapter: whole +1.45 GB, 30 min +0.94 GB, 5 min +0, same speed


def cut_at_pause(speech, n):
    """Where to end a piece of n samples: the middle of its last pause in the final fifth, so no sentence is split.
    speech is [(start, end), ...] in samples. With no pause there, the whole piece."""
    cuts = [(a[1] + b[0]) // 2 for a, b in zip(speech, speech[1:]) if (a[1] + b[0]) // 2 >= n * 0.8]
    return cuts[-1] if cuts else n


def transcribe_file(model, audio, lang=None, max_words=14, on_progress=None, should_stop=None,
                    out=None, batch_size=BATCH_SIZE, piece=PIECE):
    """Write the .srt for one audio file. on_progress(fraction) is called as text comes in.

    The audio is worked on in pieces of about `piece` seconds, cut in pauses. For each piece,
    pass 1 transcribes it. Whisper sometimes drops a sentence or two, so voice detection then finds
    speech that no line covers, and up to two more passes transcribe only those spots (the second
    without the style hint, which can itself cause a skip).
    The .srt appears only when complete, so a crash or cancel never leaves a half file.
    """
    import av
    import numpy as np
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    path = Path(audio)
    report = on_progress or (lambda f: None)
    stop = should_stop or (lambda: False)
    out = Path(out) if out else path.with_suffix(".srt")
    tmp = out.with_name(out.name + ".part")
    tmp.touch()  # a read-only folder fails here, before minutes of work
    tmp.unlink()
    with av.open(str(path), mode="r", metadata_errors="ignore") as c:
        total = (c.duration or 0) / 1_000_000 or 1.0

    on_gpu = getattr(getattr(model, "model", None), "device", "cpu") == "cuda"
    if on_gpu:
        _install_vad_ahead()

    def pieces():
        at, carry = 0, np.zeros(0, np.float32)
        blocks = stream_audio(path, piece)
        more = next(blocks, None)
        while more is not None:
            buf = np.concatenate([carry, more])
            more = next(blocks, None)
            speech = [(s["start"], s["end"]) for s in get_speech_timestamps(buf, VadOptions(min_silence_duration_ms=500))]
            cut = cut_at_pause(speech, len(buf)) if more is not None else len(buf)
            samples = buf[:cut]
            if on_gpu:
                _vad_found[id(samples)] = (samples, get_speech_timestamps(samples, BATCH_VAD))
            yield samples, at / SR, speech, cut
            carry, at = buf[cut:], at + cut

    # Reading and voice detection (CPU) of the next piece run in a thread while this piece is on the GPU:
    # done one after the other, the GPU sat idle half the time (40-min chapter: 19.3 s -> 12.2 s).
    from concurrent.futures import ThreadPoolExecutor
    cues = []
    with ThreadPoolExecutor(1) as reader:
        gen = pieces()
        ahead = reader.submit(next, gen, None)
        try:
            while (item := ahead.result()) is not None:
                ahead = reader.submit(next, gen, None)
                samples, off, speech, cut = item
                found, lang = _piece(model, samples, off, speech, cut, lang, max_words, stop, report, total, batch_size)
                cues += found
        finally:
            _vad_found.clear()

    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            for n, (t0, t1, text) in enumerate(cues, 1):
                fh.write(f"{n}\n{srt_time(t0)} --> {srt_time(t1)}\n{text}\n\n")
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    tmp.replace(out)
    report(1.0)
    return line_word_starts(cues)


# The batched pass runs its own voice detection with these settings (faster-whisper's default for it).
# The reader thread does it ahead into _vad_found; the patched lookup hands that over instead of redoing it.
_vad_found = {}


def _install_vad_ahead():
    import faster_whisper.transcribe as ft
    from faster_whisper.vad import VadOptions
    global BATCH_VAD
    if getattr(ft.get_speech_timestamps, "ahead", False):
        return
    BATCH_VAD = VadOptions(max_speech_duration_s=30, min_silence_duration_ms=160)
    real = ft.get_speech_timestamps

    # shortcut: replaces a faster-whisper module global; drop it if an update lets clip chunks be passed in
    def vad(audio, opts=None, *a, **kw):
        hit = _vad_found.pop(id(audio), None)
        if hit is not None and hit[0] is audio and opts == BATCH_VAD:
            return hit[1]
        return real(audio, opts, *a, **kw)
    vad.ahead = True
    ft.get_speech_timestamps = vad


BATCH_VAD = None


def _piece(model, samples, off, speech, cut, lang, max_words, stop, report, total, batch_size):
    """(lines of one piece in file time, language): the batched pass, then up to two passes over speech it missed."""
    def watched(segs, lo, span):
        for seg in segs:
            if stop():
                raise Cancelled
            yield seg
            report(min((off + seg.end) / total, 1.0) * 0.98)

    found, info = first_pass(model, samples, lang, max_words, watched, batch_size)
    lang = lang or info.language
    spoken = [(a / SR, min(b, cut) / SR) for a, b in speech if a < cut]
    for hint in (PROMPT, None):
        gaps = speech_gaps(spoken, found)
        if not gaps:
            break
        extra, _ = model.transcribe(samples, language=lang, word_timestamps=True,
                                    clip_timestamps=merge_clips(gaps, len(samples) / SR),
                                    condition_on_previous_text=False, hotwords=hint)
        fill = [c for c in lines(watched(extra, 0, 0), max_words)
                if any(a - 0.5 <= (c[0] + c[1]) / 2 <= b + 0.5 for a, b in gaps)]
        if fill:
            found = replace_span(found, fill)
    return [shifted(c, off) for c in found], lang


def stream_audio(path, block=600):
    """16 kHz mono float32 in pieces of `block` seconds, so a 6-hour book never sits in memory whole (1.4 GB)."""
    import av
    import numpy as np
    # shortcut: uses faster-whisper's private frame helpers; copy them here if an update renames them
    from faster_whisper.audio import _group_frames, _ignore_invalid_frames, _resample_frames
    resampler = av.audio.resampler.AudioResampler(format="s16", layout="mono", rate=SR)
    want, buf, have = block * SR, [], 0
    with av.open(str(path), mode="r", metadata_errors="ignore") as c:
        frames = _resample_frames(_group_frames(_ignore_invalid_frames(c.decode(audio=0)), 500000), resampler)
        for frame in frames:
            a = frame.to_ndarray().reshape(-1)
            buf.append(a)
            have += len(a)
            if have >= want:
                joined = np.concatenate(buf)
                yield joined[:want].astype(np.float32) / 32768.0
                buf, have = [joined[want:]], len(joined) - want
    if have:
        yield np.concatenate(buf).astype(np.float32) / 32768.0


def align(model, blocks, cues, lang, on_part=None):
    """When each word is spoken: for every line, the start time of each of its words (split at spaces).

    blocks is the audio from stream_audio. on_part(words so far, fraction done) is called now and then,
    so the start of a long chapter follows words while the rest is still being worked out.
    The text is taken as it is, so this also works for books made earlier and lines corrected by hand.
    """
    import numpy as np
    from faster_whisper.audio import pad_or_trim
    from faster_whisper.tokenizer import Tokenizer
    tok = Tokenizer(model.hf_tokenizer, model.model.is_multilingual, task="transcribe", language=lang)
    blocks = iter(blocks)
    buf, b0 = np.zeros(0, np.float32), 0  # the audio held now, and the sample buf[0] is at
    out, i, last = [], 0, time.time()
    while i < len(cues):
        j = i + 1  # as many whole lines as fit in one 30 s window; a short one at a time would lose context
        t0 = max(0.0, cues[i][0] - 0.3)
        while j < len(cues) and cues[j][1] - t0 < 28:
            j += 1
        s0, s1 = int(t0 * SR), int(min(cues[j - 1][1] + 0.3, t0 + 30) * SR)
        while b0 + len(buf) < s1 and (more := next(blocks, None)) is not None:
            buf = np.concatenate([buf, more])
        if s0 > b0:  # lines come in time order: what is behind is never needed again
            drop = min(s0 - b0, len(buf))
            buf, b0 = buf[drop:], b0 + drop
        part = buf[max(0, s0 - b0):max(0, s1 - b0)]
        found = []
        if len(part):
            feats = model.feature_extractor(part)
            frames = feats.shape[-1]
            enc = model.encode(pad_or_trim(feats))
            tokens = tok.encode(" " + " ".join(c[2] for c in cues[i:j]))
            found = model.find_alignment(tok, [tokens], enc, frames)[0] if len(tokens) < 440 else []
        out += word_starts(found, cues[i:j], t0)
        i = j
        if on_part and time.time() - last > 2:
            on_part(list(out), i / len(cues))
            last = time.time()
    return out


def word_starts(found, cues, t0):
    """Spread the model's timed pieces over the words of the lines (split at spaces).

    The pieces do not always end where a word ends ("don" + "'t"), so they are matched by counting letters.
    """
    starts = [round(t0 + float(w["start"]), 2) for w in found for ch in w["word"] if not ch.isspace()]
    out, pos = [], 0
    for s, e, text in cues:
        row = []
        for word in text.split():
            row.append(min(max(starts[pos], s), e) if pos < len(starts) else None)
            pos += len(word)
        out.append(row if None not in row else [])  # no timing for this line: it lights up as a whole
    return out


_TIME = r"(\d+):(\d+):(\d+)[,.](\d+)"
_CUE = re.compile(_TIME + r"\s*-->\s*" + _TIME)


def parse_srt(text):
    """Return [(start, end, text)] from SRT text. Each timing line starts a new cue, so a missing
    blank line between cues is tolerated; so are dot decimals and a byte-order mark."""
    def sec(h, m, s, ms):
        return int(h) * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, "0")[:3]) / 1000

    rows = text.lstrip("\ufeff").splitlines()
    cues, cur = [], None
    for i, row in enumerate(rows):
        m = _CUE.search(row)
        if m:
            if cur and cur[2]:
                cues.append((cur[0], cur[1], " ".join(cur[2])))
            cur = (sec(*m.groups()[:4]), sec(*m.groups()[4:]), [])
            continue
        line = row.strip()
        nxt = rows[i + 1] if i + 1 < len(rows) else ""
        if cur is None or not line or (line.isdigit() and _CUE.search(nxt)):
            continue  # blank line, or the index number of the next cue
        cur[2].append(line)
    if cur and cur[2]:
        cues.append((cur[0], cur[1], " ".join(cur[2])))
    return cues


def audio_files(folder):
    """Audio files in a folder and its subfolders, in natural order (2 before 10)."""
    def key(p):
        return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", str(p.relative_to(folder)))]
    folder = Path(folder)
    return sorted((f for f in folder.rglob("*") if f.is_file() and f.suffix.lower() in AUDIO_EXT), key=key)


# ---------- the engine process (see server.Engine) ----------

def work(box, op, args, send, stopped):
    """One task for the speech engine. box keeps the model between tasks; send(...) reports progress."""
    if op not in ("load", "transcribe", "align"):
        raise ValueError(f"unknown task {op}")
    if "model" not in box:
        if op == "align" and (not has_gpu() or not model_is_downloaded()):
            raise RuntimeError("needs an NVIDIA card and the speech model")
        box["model"], box["device"] = load_model()
    model = box["model"]
    if op == "load":
        return box["device"]
    if op == "transcribe":
        path, lang, out = args
        return transcribe_file(model, Path(path), lang, on_progress=send, should_stop=stopped, out=out)
    if op == "align":
        path, srt, lang = args
        cues = parse_srt(Path(srt).read_text(encoding="utf-8", errors="replace"))
        lang = lang or model.detect_language(next(stream_audio(path, 30)))[0]
        return align(model, stream_audio(path), cues, lang, on_part=send)
    raise ValueError(op)


def engine_main():
    """Runs in its own process: reads (op, args) from stdin, answers on stdout, ends at None or EOF."""
    import ctypes
    import msvcrt
    import pickle
    import traceback
    from ctypes import wintypes
    out = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)  # libraries that print (download bars) must not break the messages
    inp, stop = sys.stdin.buffer, [False]
    # No reader thread: on Windows a thread waiting on a pipe blocks every other check of that pipe,
    # which froze model loading. A peek sees a Stop without waiting.
    peek = ctypes.WinDLL("kernel32").PeekNamedPipe
    peek.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    handle, ready = msvcrt.get_osfhandle(inp.fileno()), wintypes.DWORD()

    def stopped():
        while not stop[0] and peek(handle, None, 0, None, ctypes.byref(ready), None) and ready.value:
            stop[0] = pickle.load(inp) == "stop"
        return stop[0]

    def send(*m):
        try:
            data = pickle.dumps(m)
        except Exception:  # an error that can't travel
            data = pickle.dumps(("err", RuntimeError(str(m[1])), m[2] if len(m) > 2 else ""))
        out.write(data)
        out.flush()

    box = {}
    while True:
        try:
            task = pickle.load(inp)
        except Exception:  # the app closed
            return
        if task is None:
            return
        if task == "stop":  # meant for the last task, which ended first
            continue
        stop[0] = False
        try:
            send("ok", work(box, *task, lambda *v: send("msg", v), stopped))
        except BaseException as e:
            send("err", e, traceback.format_exc())
