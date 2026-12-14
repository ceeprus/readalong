"""Command line version of Readalong: make .srt subtitles for audiobook files.

Usage:
    python make_subs.py <file-or-folder> [more ...] [--model large-v3-turbo] [--lang en]

Each "chapter.mp3" gets "chapter.srt" beside it. Files that already have an .srt are
skipped, so an interrupted run can be restarted.
"""
import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "app"))
import transcribe as t  # noqa: E402


def collect(paths):
    files = []
    for p in map(Path, paths):
        if p.is_dir():
            files += t.audio_files(p)
        elif p.is_file() and p.suffix.lower() in t.AUDIO_EXT:
            files.append(p)
        else:
            print(f"skip (not audio or missing): {p}")
    return files


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="+", help="audio files or folders")
    ap.add_argument("--model", default=t.DEFAULT_MODEL, help=f"whisper model (default: {t.DEFAULT_MODEL})")
    ap.add_argument("--lang", default=None, help="language code like en; default: auto-detect")
    ap.add_argument("--max-words", type=int, default=14, help="longest subtitle line in words (default: 14)")
    ap.add_argument("--cpu", action="store_true", help="run on CPU instead of the NVIDIA GPU")
    ap.add_argument("--overwrite", action="store_true", help="redo files that already have an .srt")
    args = ap.parse_args()

    files = collect(args.paths)
    todo = [f for f in files if args.overwrite or not f.with_suffix(".srt").exists()]
    print(f"{len(files)} audio files, {len(todo)} to transcribe")
    if not todo:
        return

    if not t.model_is_downloaded(args.model):
        print(f"Downloading the {args.model} speech model (first time only)...")
    model, device = t.load_model(args.model, cpu=args.cpu)
    print(f"Running on {device}")

    for i, audio in enumerate(todo, 1):
        start = time.time()
        duration = t.transcribe_file(model, audio, args.lang, args.max_words)
        print(f"[{i}/{len(todo)}] {audio.name}: {duration / 60:.1f} min audio in {time.time() - start:.0f}s")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped. Run the same command again to continue.")
