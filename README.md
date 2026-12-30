# TubeQueue

A YouTube download manager for Windows, in the style of JDownloader 2. Paste links, build a queue, and TubeQueue sorts everything into folders. It is built on [yt-dlp](https://github.com/yt-dlp/yt-dlp).

![The Downloads tab, with videos downloading, waiting and finished](images/downloads.png)

## Download

1. Install [Python](https://www.python.org/downloads/windows/), 64-bit, 3.10 or newer.
2. Download [TubeQueue.zip](download/TubeQueue.zip) and unzip it.
3. Open `TubeQueue.exe`. The first run downloads what it needs (about 85 MB).

Windows may say "Windows protected your PC" because the app isn't signed. If you trust it, click **More info**, then **Run anyway**.

## Features

### Adding links
- Single videos, Shorts, playlists and whole channels
- Pasted links join the queue straight away, and titles fill in a moment later
- Choose which videos to take from a channel or playlist, with thumbnails, lengths, dates and estimated sizes
- Tick the newest 10 or 25, or everything, while a long channel is still loading
- Optionally picks up YouTube links as you copy them
- Skips videos you have already downloaded when you add a channel or playlist

![Choosing which videos to take from a channel](images/choose-videos.png)

### Following channels
- Follow a channel from its link, its @name or any of its videos
- New uploads are listed on the Channels tab, ready to download or skip
- Checks every 3, 6, 12 or 24 hours, or only when asked
- Can download new uploads by itself

![The Channels tab, listing new uploads from followed channels](images/channels.png)

### Downloading
- Quality from 480p to 4K, best available, or audio only as MP3 or M4A
- Several downloads at once, with a speed limit
- Pause, resume, reorder, and automatic retries
- A schedule for downloading only between set times
- Can close itself, sleep or shut down the PC when everything is done
- Stops the queue if YouTube asks for proof that you aren't a bot

### Files
- A folder for each channel, with Shorts in their own folder inside it
- File names by title, date and title, or channel and title
- Optional subtitles, thumbnail pictures and descriptions
- Title, artist and cover art added to MP3 and M4A files

### The window
- Progress bars that fill as videos download and turn green when finished
- Downloading videos on top, then waiting ones, then finished ones with the newest first
- Double-click a finished video to play it, or right-click to show it in its folder
- Dark mode, thumbnails, resizable columns, sorting and search
- Undo for adding and removing
- Keeps downloading from an icon by the clock when the window is closed
- Fits half or a third of a wide screen

The channels and videos in these pictures are made up.

## Shortcuts

| Keys | What they do |
| --- | --- |
| Ctrl+V | Add copied links |
| Ctrl+Z | Undo |
| Ctrl+F | Find |
| Ctrl+A | Select all |
| Ctrl+Tab | Switch between Downloads and Channels |
| Enter | Play the video |
| Space | Pause or resume |
| Alt+Up / Alt+Down | Move in the queue |
| Delete | Remove from the list |

## If downloads stop working

YouTube changes often. Click **Update engine**, then reopen the app.

## Where things are kept

- Videos: `Downloads\TubeQueue`, unless you choose another folder
- Your list and settings: `%APPDATA%\TubeQueue`
- The download engine: `%LOCALAPPDATA%\TubeQueue`

To remove TubeQueue, delete `TubeQueue.exe` and the last two folders.

## Building it

The app is one file, `src/TubeQueue.pyw`. `packaging/` holds the first-run setup, the Windows launcher and the build script. The steps are at the top of `packaging/build.py`.

## Fair use of the app

Only download videos you own or have permission to save.
