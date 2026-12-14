"""Speech-to-subtitle engine shared by the app and the command line tool."""
import os
import re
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
        download_model(name, local_files_only=True)
        return True
    except Exception:
        return False


def load_model(name=DEFAULT_MODEL, cpu=False):
    add_cuda_dlls()
    from faster_whisper import WhisperModel
    if not cpu and has_gpu():
        return WhisperModel(name, device="cuda", compute_type="float16"), "GPU"
    return WhisperModel(name, device="cpu", compute_type="int8"), "CPU"


def srt_time(seconds):
    ms = round(seconds * 1000)
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


def lines(segments, max_words=14):
    """Regroup words into subtitle lines: break after . ? !, at a pause over 2 s, or at max_words."""
    buf = []
    for seg in segments:
        for w in seg.words or ():
            if buf and w.start - buf[-1].end > 2.0:
                yield buf[0].start, buf[-1].end, "".join(x.word for x in buf).strip()
                buf = []
            buf.append(w)
            if w.word.rstrip().endswith((".", "?", "!")) or len(buf) >= max_words:
                yield buf[0].start, buf[-1].end, "".join(x.word for x in buf).strip()
                buf = []
    if buf:
        yield buf[0].start, buf[-1].end, "".join(x.word for x in buf).strip()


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


def transcribe_file(model, audio, lang=None, max_words=14, on_progress=None, should_stop=None):
    """Write <audio>.srt next to the file. on_progress(fraction) is called as text comes in.

    Pass 1 transcribes the whole file. Whisper sometimes drops a sentence or two, so voice
    detection then finds speech that no line covers, and up to two more passes transcribe
    only those spots. The .srt appears only when complete, so a crash or cancel never
    leaves a half file.
    """
    from faster_whisper.audio import decode_audio
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    path = Path(audio)
    report = on_progress or (lambda f: None)
    stop = should_stop or (lambda: False)
    samples = decode_audio(str(path), sampling_rate=SR)
    duration = len(samples) / SR or 1

    def watched(segs, lo, span):
        for seg in segs:
            if stop():
                raise Cancelled
            yield seg
            report(lo + span * min(seg.end / duration, 1.0))

    # Not conditioning on earlier text stops errors from snowballing (lost punctuation, loops);
    # hotwords repeat the punctuated example in every 30 s window.
    segments, info = model.transcribe(samples, language=lang, vad_filter=True, word_timestamps=True,
                                      condition_on_previous_text=False, hotwords=PROMPT)
    cues = list(lines(watched(segments, 0, 0.95), max_words))
    lang = lang or info.language

    speech = [(s["start"] / SR, s["end"] / SR)
              for s in get_speech_timestamps(samples, VadOptions(min_silence_duration_ms=500))]
    for _ in range(2):
        gaps = speech_gaps(speech, cues)
        if not gaps:
            break
        clips = [x for a, b in gaps for x in (max(0.0, a - 0.5), min(duration, b + 0.5))]
        extra, _ = model.transcribe(samples, language=lang, word_timestamps=True, clip_timestamps=clips,
                                    condition_on_previous_text=False, hotwords=PROMPT)
        found = [c for c in lines(watched(extra, 0.95, 0), max_words)
                 if any(a - 0.5 <= (c[0] + c[1]) / 2 <= b + 0.5 for a, b in gaps)]
        if not found:
            break
        cues = replace_span(cues, found)

    out = path.with_suffix(".srt")
    tmp = out.with_suffix(".srt.part")
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            for n, (t0, t1, text) in enumerate(cues, 1):
                fh.write(f"{n}\n{srt_time(t0)} --> {srt_time(t1)}\n{text}\n\n")
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    tmp.replace(out)
    report(1.0)
    return info.duration


_TIME = r"(\d+):(\d+):(\d+)[,.](\d+)"
_CUE = re.compile(_TIME + r"\s*-->\s*" + _TIME)


def parse_srt(text):
    """Return [(start, end, text)] from SRT text. Tolerates extra blank lines and dot decimals."""
    def sec(h, m, s, ms):
        return int(h) * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, "0")[:3]) / 1000

    cues = []
    for block in re.split(r"\r?\n\s*\r?\n", text.lstrip("\ufeff")):
        rows = block.strip().splitlines()
        for i, row in enumerate(rows):
            m = _CUE.search(row)
            if m:
                body = " ".join(r.strip() for r in rows[i + 1:] if r.strip())
                if body:
                    cues.append((sec(*m.groups()[:4]), sec(*m.groups()[4:]), body))
                break
    return cues


def audio_files(folder):
    """Audio files in a folder and its subfolders, in natural order (2 before 10)."""
    def key(p):
        return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", str(p.relative_to(folder)))]
    folder = Path(folder)
    return sorted((f for f in folder.rglob("*") if f.is_file() and f.suffix.lower() in AUDIO_EXT), key=key)
