# Readalong

Listen to an audiobook on Windows and read the words as they're spoken.

![The Prince playing, with the spoken line lit up in the text](docs/img/player.png)

Give it a folder of audio files and it writes the text itself, using Whisper on your own PC. You don't need the ebook. The spoken line and word light up as you listen, and clicking any line jumps there.

You can highlight, bookmark and add notes, skip the pauses between sentences, or set a sleep timer. It remembers your place in every book.

| Search the whole book | Read a translation next to it |
|---|---|
| ![Searching for a word finds it 69 times in 14 chapters](docs/img/search.png) | ![A Turkish translation under each paragraph](docs/img/translation.png) |

## Install

1. Download **Source code (zip)** from the [latest release](https://github.com/ceeprus/readalong/releases/latest) and unzip it somewhere you'll keep it.
2. Run `install.bat`.
3. Open Readalong, add a book folder and press **Make text**.

It runs on Windows 10 and 11. With an NVIDIA RTX card, a 24-hour book takes about 15 minutes. Without an NVIDIA card it can take as long as the book itself. The speech model is a one-time 1.6 GB download, and updates install themselves.

Your books and notes stay on your PC. Readalong only goes online for downloads, updates, and translation through Google, which is off until you turn it on.

Stuck? There's a [tutorial](docs/TUTORIAL.md).

## License

[GPL-3.0](LICENSE). Copyright (C) 2026 ceeprus.
