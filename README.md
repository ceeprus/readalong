# Readalong

Listen to an audiobook and read the words as they're spoken. The current line is highlighted and the page scrolls along with the narrator.

![The player: chapter list on the left, the text in the middle with the spoken line highlighted](docs/img/player.png)

You don't need the book's text. Readalong listens to the audio with Whisper, a speech recognition model, and writes down what the narrator actually says, with a timestamp for every word. An ebook would drift out of sync, because narrators add intros ("This is a LibriVox recording…"), skip footnotes and misread lines. A transcript of the recording always matches what you hear.

- Works with MP3, M4A, M4B, AAC, FLAC, OGG, OPUS and WAV.
- Runs on your NVIDIA graphics card in batches: about 2 minutes of audio per second, so a 24-hour book takes about 15 minutes. Without an NVIDIA card it uses the CPU, which is much slower but still works.
- Everything stays on your PC. After the one-time model download, nothing goes online except a daily update check, and translation if you turn it on.
- The text is saved as an `.srt` file next to each chapter, so mpv, VLC and other players can show it too.

## Install

Windows 10 or 11.

1. Download the latest release ([Releases](https://github.com/ceeprus/readalong/releases/latest), **Source code (zip)**) and unzip it somewhere permanent, for example `C:\Apps\readalong`.
2. Double-click **`install.bat`**.
3. Answer the desktop shortcut question. The installer:
   - finds Python 3.10 to 3.12 (or offers to install 3.11 with winget),
   - creates a private environment in `.venv` inside the folder,
   - installs the speech engine, plus the NVIDIA libraries if you have an NVIDIA card,
   - adds **Readalong** to the Start menu.

It downloads about 300 MB, or about 1.3 GB with an NVIDIA card. The first time you make text, the speech model downloads once (1.6 GB).

Readalong updates itself. Once a day it checks for a new release, installs it in the background and offers to restart. Only Readalong's own files are replaced: the environment, your library, positions, notes and audiobooks stay where they are. Turn this off, or check by hand, under **Settings > Updates**. If something is damaged (for example the GPU libraries), run `install.bat -Repair` from a command prompt in that folder. It reinstalls every package.

To remove it, close Readalong and run `uninstall.bat`. That removes the shortcuts and the environment. Your audiobooks and their text are never touched.

## Use

New to it? Read the [step-by-step tutorial](docs/TUTORIAL.md).

1. **Add book folder**, then choose the folder with the audio files. You can also drop a folder onto the window.
2. Click **Make text**. A progress bar shows how far along it is and how long is left. You can start listening right away: chapters get their text as they finish.
3. Click **Listen**. Click any sentence to jump there.

Readalong remembers where you stopped in every book.

| Key | Action |
|---|---|
| `Space` | Play or pause |
| `←` `→` | Back or forward 5 seconds |
| `Shift` + `←` `→` | Previous or next chapter |
| `[` `]` | Slower or faster |
| `-` `+` | Smaller or larger text |
| `↑` `↓` | Volume up or down |
| `M` | Mute or unmute |
| `T` | Translate the selected words, or the line being read |
| `H` / `N` | Highlight the selection / highlight it with a note |
| `B` | Bookmark this spot |
| `Ctrl` + wheel | Text size |
| `?` | Show all keyboard shortcuts |
| `F` | Jump back to the current line |
| `Esc` | Back to the library |

## Command line

For scripting, or to batch many books without the window:

```powershell
.venv\Scripts\python.exe make_subs.py "D:\Audiobooks\Some Book" --lang en
```

Or drag a folder onto **`Drop book folder here.bat`**. A folder whose name contains `&` and no spaces gets cut off by Windows when dropped on a `.bat`. Use the app, or run the command above with the path in quotes.

Options: `--lang`, `--max-words` (line length, default 14), `--batch-size` (default 16, `0` for one chunk at a time), `--model` (default `large-v3-turbo`), `--overwrite`, `--cpu`. Run with `--help` for details. The exit code is 0 when every file worked, 1 when a file failed or nothing matched, and 130 after Ctrl+C.

## Troubleshooting

See [docs/TUTORIAL.md#troubleshooting](docs/TUTORIAL.md#troubleshooting). The log is at `%APPDATA%\Readalong\log.txt`.

## How it works

- `app/transcribe.py` runs [faster-whisper](https://github.com/SYSTRAN/faster-whisper) with word timestamps. Words are grouped into lines at sentence ends, long pauses, or every 14 words. A short punctuated hint, repeated in every 30-second window, keeps most of the text capitalised and punctuated. Whisper sometimes drops a sentence, so afterwards voice detection lists every stretch of speech, and any speech that no line covers is transcribed again on its own and merged in.
- On an NVIDIA card the first pass decodes 16 chunks at once (`BatchedInferencePipeline`). If the card runs out of memory, for example because a game is using it, the batch is halved down to 2 and then falls back to one chunk at a time. It never leaves a half-written file.
- Measured on three chapters of a LibriVox recording (RTX 5070 Ti), against the matching chapters of the printed book:

  | | One at a time | Batch 8 | Batch 16 |
  |---|---|---|---|
  | 40.6-min chapter | 42 s | 20.3 s | 19.8 s |
  | Word error rate, 40-min chapter | 1.8% | 2.0% | 2.0% |
  | Word error rate, 7-min chapter | 7.2% | 7.2% | 7.2% |
  | Speech with no text | 0 s | 0 s | 0 s |
- `app/server.py` is a small local web server on `127.0.0.1`, protected by a random token per run. It streams the audio with seek support, serves the text, queues transcription jobs and saves the library and positions in `%APPDATA%\Readalong\state.json`.
- `app/main.py` opens the window with [pywebview](https://pywebview.flowrl.com/), using Windows' built-in Edge WebView2.
- `app/web/` is the interface: plain HTML, CSS and JavaScript.

Run the tests with:

```powershell
.venv\Scripts\python.exe -m unittest discover tests
```
