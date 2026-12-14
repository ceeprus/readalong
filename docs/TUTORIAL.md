# Readalong tutorial

This guide takes you from a folder of MP3s to reading along with the narrator. It takes about ten minutes, plus the time it takes to make the text.

## 1. Install

1. Unzip Readalong somewhere permanent, such as `C:\Apps\readalong`. Don't leave it in Downloads if you clean that folder: the shortcut points here.
2. Double-click **`install.bat`**. A console window opens and shows each step.
3. If Windows shows a security warning about a file downloaded from the internet, choose **Run** (on a "Windows protected your PC" screen: **More info**, then **Run anyway**).
4. If you don't have Python 3.10 to 3.12, the installer asks to install Python 3.11. Type `y` and press Enter. Afterwards, close the window and run `install.bat` again.
5. Type `y` or `n` when it asks about a desktop shortcut.
6. Wait for **Done**, then press any key to close the window.

Open **Readalong** from the Start menu.

## 2. Get an audiobook ready

Readalong needs a folder with the book's audio files. Each file is one chapter.

- **Zip or rar download:** right-click, choose **Extract All** (or 7-Zip, then **Extract to "name\"**), and use the extracted folder.
- **One big `.m4b` file:** works fine. It shows up as a single long chapter.
- **Files in subfolders** (CD1, CD2…): fine too. Readalong looks inside subfolders and sorts naturally, so 2 comes before 10.

LibriVox (librivox.org) has thousands of free public-domain audiobooks if you want something to try.

## 3. Add the book

![Empty library](img/library-empty.png)

Click **Add book folder** and choose the folder. You can also drag the folder from Explorer and drop it onto the window.

If the folder has no audio files, Readalong says so and adds nothing.

## 4. Make the text

![Making text, with progress and time left](img/making-text.png)

Click **Make text** next to the book.

- **The first time**, it downloads the speech model (1.6 GB). The bar slides back and forth while it does. This happens only once.
- Then each chapter is transcribed. The row shows the chapter, the percentage and the time left.
- **You can listen while it works.** Chapters get their text as they finish.
- **Stop** pauses the work. Finished chapters keep their text. Click **Make text** later and it continues where it stopped.
- Closing the app stops the work the same way.

Speed on an NVIDIA RTX card is about 2 minutes of audio per second. A 24-hour book takes about 15 minutes. Without an NVIDIA card it runs on the processor and can take as long as the book itself.

> Making text uses the graphics card heavily. If you play games at the same time, stop it first or expect lower frame rates.

## 5. Listen and read

![The player](img/player.png)

Click **Listen** (or **Resume** if you've listened before).

- The line being read is highlighted, and the text scrolls so it stays in view. The paragraph it belongs to stays bright and the rest is dimmed, so your eye has one place to look.
- **Click any sentence** to jump to it.
- If you scroll away to read ahead, following pauses. Click **Back to current line** or press `F` to return.
- The chapter list on the left shows a check mark next to chapters that have text. Click one to switch.
- At the bottom: speed (click to cycle 0.75× to 2×), previous/next chapter, back/forward 15 seconds, volume (the speaker mutes, the slider sets the level; `↑` `↓` and `M` work too), and text size. Volume, speed and text size are remembered.
- Media keys on your keyboard and headset work, and so does the Windows media overlay.

When a chapter ends, the next one starts. Your place is saved every few seconds, so closing the app at any point is safe.

**Selecting text.** Double-click a word or drag over a phrase and a small menu appears: **Translate**, **Highlight**, **Add note**, **Copy** and **Search on Google**. Right-click a word for the same menu plus **Play from here** (`Shift+F10` opens it from the keyboard). With text selected, `T` translates it, `H` highlights it and `N` adds a note. With nothing selected, `T` translates the line being read.

Highlights stay with the book. Highlights with a note get a dotted underline; right-click one to read, edit or remove the note. Playback pauses while a translation is open and carries on when you close it (`Esc` or click outside). The first time, Readalong asks before turning translation on, because it sends the words you chose to Google Translate. Nothing else leaves your computer. If you'd rather translate straight away when you select, turn on **Translate as soon as I select text** in Settings.

**The side panel** has four tabs. **Chapters** lists every chapter with its length and title (taken from the audio file's tags), a thin bar for how much you've heard, and the book's cover picture. Right-click a chapter to mark it as listened (or not), mark everything before it, or reset its progress. **Notes** lists your highlights and notes, **Bookmarks** your bookmarks (press `B`, or the bookmark button at the top right, to add one), and **Search** finds a word anywhere in the book; click any of them to jump there. The button next to the back arrow hides or shows the panel. `Ctrl` + mouse wheel changes the text size.

**Skipping pauses.** Click the speed (bottom left) and pick **Pauses: speed through** to play the silences between sentences faster, the way the Jump Cutter browser extension does, or **Pauses: skip** to jump over them. Readalong finds the pauses in advance, so the start of a word is never cut. The speed turns accent-coloured with a dot while this is on, and Listening stats shows how much time it has saved. How much depends on the narrator: about 1 to 9% on a fast reader, more on slow ones. You can set the speed used in pauses in Settings.

**Sleep timer.** The moon button at the top stops playback after 10 to 90 minutes, or at the end of the chapter. The sound fades out over the last 10 seconds.

**Translating the whole chapter.** The globe button at the top translates the chapter sentence by sentence. Pick **Translation under each paragraph** to read both side by side, or **Translation instead of the text** to read only the translation. Either way the translated sentence that matches what is being spoken lights up, and clicking one plays from there. Your choice is remembered; **Turn off** in the same menu brings back the plain text.

**Stats.** The chart button in the library shows how long you listened today, this week and overall, and about how much is left of each book at your speed.

Press `,` or `.` to step to the previous or next line. Press `?` at any time to see every keyboard shortcut.

## 6. Settings

Click the gear icon in the library.

- **Look:** four themes (warm, gray and purple, black for AMOLED screens, light), the text size with a preview, a book or clean font, line spacing, paragraph spacing, text width, justified text, hyphenation, whether paragraphs you're not reading are dimmed, and whether cover pictures show. **Reset the look** puts them back.
- **Language of the audiobooks:** leave it on *Detect automatically* unless the text comes out in the wrong language. Then pick the language and make the text again (see below).
- **Play the next chapter when one ends:** on by default.
- **Translation:** on or off, whether selecting translates straight away, the language to translate into (85 languages), and the language to use instead when the text is already in that one. For example, *English* with *Turkish* as the fallback translates Turkish books into English and English books into Turkish.
- **Updates:** Readalong checks for a new version once a day and installs it in the background, then offers to restart. It replaces only its own files; your books, text, notes and settings stay. You can turn this off or check by hand.
- **Problems:** how many problems were logged since the app started, and a button that opens the log folder. Send `log.txt` (and `crash.txt` if there is one) along with a bug report.
- **Keyboard shortcuts:** the button at the bottom lists them all (or press `?`).

## 7. Using the text in other players

Each chapter's text is saved next to it as an `.srt` subtitle file with the same name, for example `chapter01.mp3` and `chapter01.srt`. Most players pick these up automatically.

**mpv**, which needs a window for audio files:

```powershell
mpv --force-window=yes "D:\Audiobooks\Some Book"
```

**VLC:** open the MP3 and the text shows as subtitles.

## Troubleshooting

**"The graphics card ran out of memory."** A game or another app is using the GPU. Close it and click **Make text** again.

**"The GPU libraries didn't load."** Open a command prompt in the Readalong folder and run `install.bat -Repair`. It downloads every package again (about 1.3 GB).

**"Couldn't download the speech model."** Check your internet connection. Only the first run needs it.

**A word or name is spelled wrong.** Speech recognition writes names by sound. Open the chapter's `.srt` in Notepad, fix the word and save. The timing lines (`00:01:02,500 --> …`) must stay as they are. Reopen the chapter to see the change.

**The text is in the wrong language, or one chapter came out badly.** Delete that chapter's `.srt` file, pick the language in Settings, and click **Make text**. Only chapters without an `.srt` are redone. To redo the whole book, delete all its `.srt` files.

**"Folder not found."** The book was moved or renamed. Remove it (bin icon) and add the folder again from its new place. Removing never deletes files.

**"This audio file can't be played."** The file is damaged, or in a format the player doesn't support (for example WMA or DRM-protected Audible AAX). Convert it to MP3 or M4A first.

**"Readalong is already open."** It's running in another window, maybe minimized. Check the taskbar.

**Something else.** Look at `%APPDATA%\Readalong\log.txt` (paste that path into Explorer's address bar).

### Starting over

- **Reset the library and positions:** close Readalong and delete `%APPDATA%\Readalong`.
- **Uninstall:** run `uninstall.bat`. It asks before deleting your library list or the downloaded model.
