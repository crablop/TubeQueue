"""TubeQueue - a small YouTube download manager built on yt-dlp."""
import base64
import datetime
import glob
import io
import json
import math
import os
import queue
import random
import re
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import tkinter as tk
import tkinter.font
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
import zlib
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

try:
    import yt_dlp
    from yt_dlp.postprocessor.common import PostProcessor
    from yt_dlp.utils import PostProcessingError
except ImportError as exc:
    # There is no console window, so say what is wrong instead of silently not opening.
    tk.Tk().withdraw()
    messagebox.showerror("TubeQueue", f"The download engine is missing or damaged ({exc}).\n\n"
                         "Delete the 'env' folder next to TubeQueue, then run Start TubeQueue again.")
    sys.exit(1)

# These two are extras: without them there are no thumbnails, or no icon by the clock.
try:
    from PIL import Image, ImageChops, ImageDraw
except ImportError:
    Image = None
try:
    import pystray
except Exception:
    pystray = None

APP = "TubeQueue"
STATE_DIR = Path(os.environ.get("APPDATA") or Path.home() / ".config") / APP
STATE_FILE = STATE_DIR / "state.json"
HISTORY_FILE = STATE_DIR / "history.txt"
CHANNELS_FILE = STATE_DIR / "channels.json"
LOCAL_DIR = Path(os.environ["LOCALAPPDATA"]) / APP if os.environ.get("LOCALAPPDATA") else STATE_DIR
THUMB_DIR = LOCAL_DIR / "thumbs"
FACE_DIR = LOCAL_DIR / "channels"        # pictures of the channels you follow
NAME_URL = "https://www.youtube.com/oembed?format=json&url={}"      # YouTube's quick "what is this link?" page
NAMELESS = re.compile(r"^(unknown|YouTube video [\w-]{11})$")        # titles still to be filled in
THUMB_URL = "https://i.ytimg.com/vi/{}/mqdefault.jpg"
PORT = 47653                             # only this computer can reach it
DEFAULT_FOLDER = Path.home() / "Downloads" / APP

# Links with http(s)://, or YouTube links pasted without it. A comma only ends a link if another follows.
URL_RE = re.compile(
    r"https?://(?:(?!,\s*https?://)[^\s<>\"'])+"
    r"|(?<![\w./@-])(?:(?:www|m|music)\.)?(?:youtube\.com|youtu\.be)/(?:(?!,\s*https?://)[^\s<>\"'])+", re.I)
YOUTUBE_RE = re.compile(
    r"^https?://((www|m|music)\.)?(youtube\.com/(watch|shorts/|live/|playlist|@|channel/|c/|user/)|youtu\.be/)",
    re.I)

CHANNEL_RE = re.compile(
    r"^(https?://(?:(?:www|m)\.)?youtube\.com/(?:@[^/?#]+|(?:channel|c|user)/[^/?#]+))(?:/([a-z]+))?/?(?:[?#].*)?$",
    re.I)
TABS = {"videos": "Videos", "shorts": "Shorts", "streams": "Live"}   # address on YouTube -> label
VIDEO_ID_RE = re.compile(r"(?:[?&]v=|youtu\.be/|/shorts/|/live/)([\w-]{11})")
LIMITS = ["All", "10", "25", "50", "100", "250", "500"]

QUALITIES = ["Best available", "2160p (4K)", "1440p", "1080p", "720p", "480p",
             "Audio only (MP3)", "Audio only (M4A)"]
MEDIA_TYPES = {".mp4", ".mkv", ".webm", ".mov", ".mp3", ".m4a", ".opus", ".ogg"}
SPEEDS = ["No limit", "100 KB/s", "250 KB/s", "500 KB/s", "1 MB/s", "2 MB/s", "5 MB/s", "10 MB/s", "25 MB/s"]
WHEN_DONE = ["Do nothing", "Close TubeQueue", "Sleep", "Shut down"]
NAMES = {"Title": "%(title).150B", "Date - Title": "%(upload_date>%Y-%m-%d|Unknown date)s - %(title).140B",
         "Channel - Title": "%(channel,uploader|Unknown channel).50B - %(title).100B"}
CHECKS = {"Every 3 hours": 3, "Every 6 hours": 6, "Every 12 hours": 12, "Once a day": 24, "Only when I ask": 0}
ON_NEW = ["Let me choose", "Download them for me"]
CLEAR_FINISHED = ["Never", "Straight away", "When TubeQueue opens"]
# Rough sizes in megabits per second, used until real downloads show better figures.
TYPICAL = {"Best available": 3.2, "2160p (4K)": 14, "1440p": 7, "1080p": 2.6, "720p": 1.4, "480p": 0.75,
           "Audio only (MP3)": 0.24, "Audio only (M4A)": 0.13}
SHORT_LENGTH = 30                        # YouTube doesn't list how long Shorts are, so assume this many seconds
TIMES = [f"{h:02}:{m:02}" for h in range(24) for m in (0, 30)]
# Everything in the Settings window that is simply remembered: name -> (default, allowed values)
OPTIONS = {"speed": ("No limit", SPEEDS), "names": ("Title", list(NAMES)), "clear": ("Never", CLEAR_FINISHED),
           "retry": (True, None), "skip_done": (True, None), "notify": (True, None),
           "awake": (True, None), "choose": (True, None), "paste_adds": (True, None), "tray": (True, None), "thumbs": (True, None), "channel_folders": (True, None), "shorts_folder": (True, None),
           "subtitles": (False, None), "auto_subtitles": (False, None), "thumbnail": (False, None),
           "description": (False, None), "tag_audio": (False, None),
           "schedule": (False, None), "from": ("22:00", TIMES), "until": ("07:00", TIMES),
           "check": ("Every 6 hours", list(CHECKS)), "on_new": (ON_NEW[0], ON_NEW), "follow_shorts": (True, None),
           "follow_live": (False, None), "follow_tray": (False, None)}
# Retrying can't help with these.
PERMANENT = re.compile(r"private|removed|unavailable|members|sign in|age.restrict|copyright|not available|deleted|"
                       r"disk space|unsupported url|no space|404", re.I)
# YouTube has had enough of this connection for now. Carrying on would only fail the whole list.
BOT_CHECK = re.compile(r"not a bot|HTTP Error 429|too many requests|rate.?limited", re.I)
DARK = {"bg": "#1b1d21", "field": "#24272d", "button": "#30343c", "hover": "#3b404a", "border": "#3d424c",
        "text": "#e9ebee", "muted": "#8d939e", "select": "#28508c", "select_text": "#ffffff", "picked": "#22364f", "accent": "#3d82f6",
        "accent_hover": "#5a96fa", "bar": "#14161a", "Finished": "#7fd49a", "Failed": "#ff8d85"}
LIGHT = {"bg": "#f3f4f7", "field": "#ffffff", "button": "#ffffff", "hover": "#e6eaf1", "border": "#c9ced8",
         "text": "#1c1f25", "muted": "#6b7280", "select": "#cfe0ff", "select_text": "#10131a", "picked": "#e4edff", "accent": "#2563eb",
         "accent_hover": "#3f78f0", "bar": "#e2e5eb", "Finished": "#1a7f37", "Failed": "#c0362c"}
# Progress bar colour by status; anything active is blue.
BAR_FILL = {"Finished": "#22a34b", "Failed": "#c9402f", "Paused": "#8a8f99", "Queued": "#8a8f99"}
BAR_ACTIVE = "#3d82f6"
UNFINISHED = {"Queued", "Starting", "Downloading", "Processing"}
DONE = {"Finished", "Failed"}
ACTIVE = {"Starting", "Downloading", "Processing"}


def find_links(text):
    links = []
    for link in URL_RE.findall(text):
        link = link.rstrip(".,;:!?)]}*")
        links.append(link if link.lower().startswith("http") else "https://" + link)
    return links


def single_instance():
    """Two copies would overwrite each other's list. Returns None if one is already open."""
    for _ in range(12):
        lock = socket.socket()
        if os.name != "nt":              # on Windows this would let two copies share the port
            lock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            lock.bind(("127.0.0.1", PORT))
            lock.listen(5)
            return lock
        except OSError:
            lock.close()
        try:
            socket.create_connection(("127.0.0.1", PORT), timeout=2).close()
            return None                  # somebody answered, so a copy really is open
        except OSError:
            time.sleep(0.25)             # just closed; the port will be free in a moment
    return None


def rgb(colour):
    return tuple(int(colour[i:i + 2], 16) for i in (1, 3, 5))


def clamp(value):
    return 0.0 if value < 0 else 1.0 if value > 1 else value


def png_bytes(width, height, shade, wider=0, taller=0):
    """Make a PNG from shade(x, y) -> (r, g, b, opacity 0..1). The middle can be stretched afterwards."""
    lines = []
    for y in range(height):
        line = [bytes((int(red), int(green), int(blue), int(alpha * 255 + 0.5)))
                for red, green, blue, alpha in (shade(x + 0.5, y + 0.5) for x in range(width))]
        half = width // 2
        lines.append(b"\0" + b"".join(line[:half]) + line[half] * wider + b"".join(line[half:]))
    half = height // 2
    rows = b"".join(lines[:half] + [lines[half]] * taller + lines[half:])
    width, height = width + wider, height + taller

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def as_image(png):
    return tk.PhotoImage(data=base64.b64encode(png))


def picture(width, height, shade, wider=0, taller=0):
    return as_image(png_bytes(width, height, shade, wider, taller))


def box_edge(x, y, left, top, right, bottom, radius):
    """Distance from the edge of a rounded box: negative inside, positive outside."""
    across = abs(x - (left + right) / 2) - ((right - left) / 2 - radius)
    down = abs(y - (top + bottom) / 2) - ((bottom - top) / 2 - radius)
    return math.hypot(max(across, 0), max(down, 0)) + min(max(across, down), 0) - radius


def line_distance(x, y, x1, y1, x2, y2):
    along = clamp(((x - x1) * (x2 - x1) + (y - y1) * (y2 - y1)) / ((x2 - x1) ** 2 + (y2 - y1) ** 2))
    return math.hypot(x - x1 - along * (x2 - x1), y - y1 - along * (y2 - y1))


def rounded(size, radius, fill, border, line=1.0):
    """The middle is large because Tk fills a box with copies of it, and many small copies make resizing slow."""
    inner, outer = rgb(fill), rgb(border)

    def shade(x, y):
        edge = box_edge(x, y, 0, 0, size, size, radius)
        mix = clamp(0.5 + edge + line)
        return (*(a + (b - a) * mix for a, b in zip(inner, outer)), clamp(0.5 - edge))
    return picture(size, size, shade, size * 40, size * 3)


def tick_box(size, gap, fill, border, tick):
    inner, outer = rgb(fill), rgb(border)

    def shade(x, y):
        edge = box_edge(x, y, 0, 0, size, size, size * 0.24)
        mix = clamp(0.5 + edge + size / 15)
        colour = [a + (b - a) * mix for a, b in zip(inner, outer)]
        if tick:
            near = min(line_distance(x, y, size * .25, size * .53, size * .43, size * .71),
                       line_distance(x, y, size * .43, size * .71, size * .76, size * .32))
            white = clamp(0.5 + size * .07 - near)
            colour = [a + (255 - a) * white for a in colour]
        return (*colour, clamp(0.5 - edge))
    return picture(size + gap, size, shade)


def chevron(size, colour):
    ink = rgb(colour)

    def shade(x, y):
        near = min(line_distance(x, y, size * .28, size * .4, size * .5, size * .62),
                   line_distance(x, y, size * .5, size * .62, size * .72, size * .4))
        return (*ink, clamp(0.5 + size * .055 - near))
    return picture(size, size, shade)


def icon_file(path):
    """Write the icon as a Windows .ico file, for the taskbar."""
    images = [(size, app_icon(size)) for size in (16, 32, 48, 128)]
    head, offset = struct.pack("<HHH", 0, 1, len(images)), 6 + 16 * len(images)
    for size, png in images:
        head += struct.pack("<BBBBHHII", size, size, 0, 0, 1, 32, len(png), offset)
        offset += len(png)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(head + b"".join(png for _, png in images))


def app_icon(size):
    """A blue tile with a download arrow."""
    def shade(x, y):
        edge = box_edge(x, y, 0, 0, size, size, size * 0.23)
        near = min(line_distance(x, y, size * .5, size * .22, size * .5, size * .6),
                   line_distance(x, y, size * .33, size * .45, size * .5, size * .62),
                   line_distance(x, y, size * .67, size * .45, size * .5, size * .62),
                   line_distance(x, y, size * .28, size * .78, size * .72, size * .78))
        white = clamp(0.5 + size * .045 - near)
        base = (61 - 25 * y / size, 130 - 40 * y / size, 246 - 30 * y / size)
        return (*(a + (255 - a) * white for a in base), clamp(0.5 - edge))
    return png_bytes(size, size, shade)


class Thumbnails:
    """Fetch small pictures in the background, newest request first, and keep them on disk."""

    def __init__(self, size, report):
        self.size, self.report, self.started = size, report, False
        self.wanted, self.asked, self.failed = queue.LifoQueue(), set(), {}

    def ask(self, video):
        if video in self.asked or Image is None:
            return
        if not self.started:
            self.started = True
            for _ in range(2):
                threading.Thread(target=self.work, daemon=True).start()
        self.asked.add(video)
        self.wanted.put(video)

    @staticmethod
    def original(video):
        path = THUMB_DIR / f"{video}.jpg"
        try:
            data = path.read_bytes()
        except OSError:
            with urllib.request.urlopen(THUMB_URL.format(video), timeout=20) as reply:
                data = reply.read(2_000_000)
            THUMB_DIR.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        return data

    @staticmethod
    def shrink(data, size):
        """Crop to fill the space, with rounded corners."""
        picture_ = Image.open(io.BytesIO(data)).convert("RGB")
        width, height = size
        scale = max(width / picture_.width, height / picture_.height)
        picture_ = picture_.resize((max(width, round(picture_.width * scale)), max(height, round(picture_.height * scale))))
        left, top = (picture_.width - width) // 2, (picture_.height - height) // 2
        picture_ = picture_.crop((left, top, left + width, top + height)).convert("RGBA")
        mask = Image.new("L", (width * 4, height * 4), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, width * 4 - 1, height * 4 - 1), height * 4 // 7, fill=255)
        picture_.putalpha(ImageChops.multiply(picture_.getchannel("A"), mask.resize((width, height))))
        out = io.BytesIO()
        picture_.save(out, "PNG")
        return out.getvalue()

    def work(self):
        while True:
            video = self.wanted.get()
            try:
                self.report(video, self.shrink(self.original(video), self.size))
            except Exception:
                # Try again in a while, but not for ever. Until then the row keeps its blank picture.
                self.failed[video] = self.failed.get(video, 0) + 1
                if self.failed[video] < 3:
                    timer = threading.Timer(30, self.asked.discard, (video,))
                    timer.daemon = True
                    timer.start()

    @staticmethod
    def tidy():
        """Don't let the folder grow for ever."""
        try:
            files = sorted(THUMB_DIR.glob("*.jpg"), key=lambda path: path.stat().st_mtime)
            for path in files[:-3000]:
                path.unlink()
        except OSError:
            pass


def tell_running_copy(word):
    """Ask the copy that is already open to show itself."""
    try:
        with socket.create_connection(("127.0.0.1", PORT), timeout=3) as link:
            link.sendall(word.encode())
            return link.recv(16) == b"ok"
    except OSError:
        return False


class Names:
    """Look up titles in the background, so a link can join the list the moment it is added."""

    def __init__(self, report):
        self.report, self.started = report, False
        self.wanted, self.asked, self.failed = queue.LifoQueue(), set(), {}

    def ask(self, video):
        if not video or video in self.asked:
            return
        if not self.started:
            self.started = True
            for _ in range(2):
                threading.Thread(target=self.work, daemon=True).start()
        self.asked.add(video)
        self.wanted.put(video)

    def work(self):
        while True:
            video = self.wanted.get()
            try:
                link = urllib.parse.quote(f"https://www.youtube.com/watch?v={video}", safe="")
                with urllib.request.urlopen(NAME_URL.format(link), timeout=15) as reply:
                    found = json.loads(reply.read(200_000))
                if found.get("title"):
                    self.report(video, str(found["title"]), str(found.get("author_name") or ""))
            except urllib.error.HTTPError:
                pass                     # private or removed: the download will say so
            except Exception:
                self.failed[video] = self.failed.get(video, 0) + 1
                if self.failed[video] < 3:
                    timer = threading.Timer(10, self.asked.discard, (video,))
                    timer.daemon = True
                    timer.start()


class Stopped(Exception):
    """Raised inside a download to stop it. Partial files stay, so it can resume."""


def find_ffmpeg():
    found = shutil.which("ffmpeg")
    if found:
        return found
    for path in (r"C:\FFmpeg\bin\ffmpeg.exe",):
        if os.path.isfile(path):
            return path
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def find_deno():
    """YouTube needs a JavaScript runtime; the 'deno' package supplies one."""
    found = shutil.which("deno")
    if found:
        return found
    try:
        import deno
        return str(deno.find_deno_bin())
    except Exception:
        return None


def quality_options(quality):
    if quality.startswith("Audio"):
        codec = "mp3" if "MP3" in quality else "m4a"
        return {
            "format": "ba/b",
            # Original language first, so YouTube's auto-dubbed tracks are never picked.
            "format_sort": ["lang", "acodec:aac"] if codec == "m4a" else ["lang"],
            "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": codec,
                                "preferredquality": "0"}],
        }
    match = re.match(r"(\d+)p", quality)
    # "res" is the shorter side, so 1080p also means full quality for vertical Shorts.
    # After resolution, prefer the codecs that play on most devices.
    res = f"res:{match.group(1)}" if match else "res"
    return {
        "format": "bv*+ba/b",
        "format_sort": ["lang", res, "fps", "vcodec:h264", "acodec:aac"],
        "merge_output_format": "mp4/mkv",
    }


def safe_name(name, fallback):
    name = yt_dlp.utils.sanitize_filename(name or fallback).strip(". ")[:100].strip(". ") or fallback
    if re.match(r"(con|prn|aux|nul|com\d|lpt\d)(\.|$)", name, re.I):   # names Windows reserves
        name = "_" + name
    return name


def quality_label(quality):
    match = re.search(r"\d+p|MP3|M4A", quality)
    return f" {match.group(0)}" if match else ""


def human_size(n):
    if not n:
        return ""
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024


def human_time(s):
    if s is None:
        return ""
    s = int(s)
    h, m, s = s // 3600, s % 3600 // 60, s % 60
    return f"{h}:{m:02}:{s:02}" if h else f"{m}:{s:02}"


def is_short(url, info):
    """Shorts are vertical and at most 3 minutes. A Short inside a playlist has an ordinary link."""
    if "/shorts/" in url:
        return True
    duration = info.get("duration")
    if not duration or duration > 180:
        return False
    sizes = [(f["width"], f["height"]) for f in info.get("formats") or [info]
             if f.get("width") and f.get("height") and f.get("vcodec") != "none"]
    return bool(sizes) and all(h > w for w, h in sizes)


class SpeedLimit:
    """One limit shared by every download. It can be changed while they run."""

    def __init__(self):
        self.rate, self.free_at, self.lock = 0, 0.0, threading.Lock()

    def set(self, text):
        match = re.match(r"(\d+) (KB|MB)/s", text)
        self.rate = int(match.group(1)) * (1024 if match.group(2) == "KB" else 1024 ** 2) if match else 0
        self.free_at = 0.0

    def wait(self, size, stop):
        rate = self.rate
        if not rate or size <= 0:
            return
        with self.lock:
            until = self.free_at = max(time.monotonic(), self.free_at) + size / rate
        while self.rate == rate and not stop.is_set():
            left = until - time.monotonic()
            if left <= 0:
                break
            time.sleep(min(0.2, left))


class ChannelSorter(PostProcessor):
    """Before a download starts, point it at <save folder>/<channel>[/Shorts]."""

    def __init__(self, url, base, report, by_channel=True, shorts_apart=True):
        super().__init__()
        self.url, self.base, self.report = url, base, report
        self.by_channel, self.shorts_apart = by_channel, shorts_apart

    def run(self, info):
        channel = info.get("channel") or info.get("uploader") or "Unknown channel"
        target = Path(self.base)
        if self.by_channel:
            target /= safe_name(channel, "Unknown channel")
        if self.shorts_apart and is_short(self.url, info):
            target /= "Shorts"
        self._downloader.params["paths"]["home"] = str(target)
        self.report(channel, str(target), info.get("duration"), info.get("channel_url"),
                    info.get("title"))
        return [], info


class SizeReader(PostProcessor):
    """Once the formats are chosen, report how many files there are and their total size."""

    def __init__(self, report):
        super().__init__()
        self.report = report

    def run(self, info):
        parts = info.get("requested_formats") or [info]
        sizes = [part.get("filesize") or part.get("filesize_approx") for part in parts]
        self.report(len(parts), sum(sizes) if all(sizes) else None)
        return [], info


def human_span(seconds):
    if seconds < 90 * 60:
        return f"{max(1, round(seconds / 60))} min"
    if seconds < 48 * 3600:
        return f"{round(seconds / 3600)} hours"
    return f"{round(seconds / 86400)} days"


def video_id(url):
    match = VIDEO_ID_RE.search(url)
    return match.group(1) if match else None


class QuietLogger:
    def __init__(self):
        self.last_error = ""

    def debug(self, msg):
        pass

    info = warning = debug

    def error(self, msg):
        self.last_error = msg


class App:
    def __init__(self, root):
        self.root = root
        self.events = queue.Queue()      # worker threads -> window
        self.jobs = {}                   # row id -> job dict
        self.busy = {}                   # row id -> key of a download whose thread is still running
        self.known = set()               # (url, quality, folder) already in the list
        self.stops = {}                  # row id -> threading.Event
        self.threads = {}                # row id -> Thread
        self.pending_lookups = 0
        self.last_clip = None
        self.ffmpeg = find_ffmpeg()
        self.deno = find_deno()
        self.closing = False

        state = self.load_state()
        self.folder = tk.StringVar(value=str(state.get("folder") or DEFAULT_FOLDER))
        self.quality = tk.StringVar(value=state.get("quality") if state.get("quality") in QUALITIES
                                    else QUALITIES[0])
        parallel = state.get("parallel")
        self.parallel = tk.IntVar(value=parallel if parallel in (1, 2, 3, 4, 5) else 2)
        self.watch = tk.BooleanVar(value=bool(state.get("watch", True)))
        tabs = state.get("tabs")
        if not isinstance(tabs, list):
            tabs = ["videos", "shorts"]
        self.tabs = {key: tk.BooleanVar(value=key in tabs) for key in TABS}
        self.limit = tk.StringVar(value=state.get("limit") if state.get("limit") in LIMITS else "All")
        self.whole_list = tk.BooleanVar(value=bool(state.get("whole_list")))
        self.dark = tk.BooleanVar(value=bool(state.get("dark")))
        self.auto_start = tk.BooleanVar(value=bool(state.get("auto_start", True)))
        saved = state.get("options")
        saved = saved if isinstance(saved, dict) else {}
        self.options = {}
        for name, (default, allowed) in OPTIONS.items():
            value = saved.get(name, default)
            if type(value) is not type(default) or (allowed and value not in allowed):
                value = default
            self.options[name] = (tk.BooleanVar if isinstance(default, bool) else tk.StringVar)(value=value)
        self.limiter = SpeedLimit()
        self.limiter.set(self.options["speed"].get())
        self.when_done = tk.StringVar(value=WHEN_DONE[0])    # never remembered, so it can't surprise you
        self.search = tk.StringVar()
        self.history = self.load_history()
        self.skipped = 0
        self.awake = False
        self.blocked = False
        learned = state.get("learned")
        self.learned = {k: v for k, v in (learned if isinstance(learned, dict) else {}).items()
                        if isinstance(v, (int, float)) and v > 0}      # "channel|quality" -> bytes a second of video
        average = state.get("average")
        self.average = average if isinstance(average, (int, float)) and average > 0 else 0     # usual speed
        self.guesses_stale = False
        self.lengths_read = set()
        self.choices, self.picker = [], None
        self.thumb_images, self.thumb_rows = {}, {}      # video id -> picture; row -> video id shown
        self.tray = None
        self.was_maximised = False
        self.told_about_tray = bool(state.get("told_about_tray"))
        self.saves = 0
        self.names = Names(lambda *found: self.events.put(("named", *found)))
        self.last_change = None          # ("removed", [(place, job)]) or ("added", [rows]), for undo
        self.added = []                  # rows added by the lookup that is running
        self.normal_place = None
        self.colours = DARK
        folders = state.get("folders")
        self.recent_folders = [f for f in folders if isinstance(f, str)][:8] if isinstance(folders, list) else []
        self.was_allowed = True          # whether the schedule allowed downloading at the last check
        self.countdown = None
        self.bubble = None
        self.stopped_by_user = False     # Stop queue was pressed, so copied links must not restart it
        self.message_until = 0           # keep an important message in the status bar until then
        self.rates = {}                  # row id -> current download speed
        self.settings_window = None
        window = state.get("window")
        self.saved_window = window if isinstance(window, dict) else {}
        self.last_state = "zoomed" if self.saved_window.get("maximised") else "normal"
        columns = state.get("columns")
        self.saved_widths = {key: width for key, width in (columns if isinstance(columns, dict) else {}).items()
                             if isinstance(width, (int, float)) and 39 <= width <= 3000}
        if self.saved_widths and not state.get("bars"):      # saved before Progress had a bar in it
            extra = 150 - self.saved_widths.get("progress", 80)
            if extra > 0:
                self.saved_widths["progress"] = 150
                self.saved_widths["title"] = max(120, self.saved_widths.get("title", 270) - extra)
        if self.saved_widths and not state.get("thumb_column") and Image is not None:   # make room for thumbnails
            need = 80
            for key, least in (("title", 150), ("channel", 90), ("quality", 100)):
                spare = min(need, max(0, self.saved_widths.get(key, least) - least))
                if spare:
                    self.saved_widths[key] -= spare
                    need -= spare
        self.status = tk.StringVar(value="Ready")
        self.running = False
        self.top_done = None             # first finished row in the list, "?" when that has to be looked up

        self.build_window()
        jobs = state.get("jobs")
        for job in jobs if isinstance(jobs, list) else []:
            if not isinstance(job, dict) or not isinstance(job.get("url"), str):
                continue
            base, saved_in = job.get("folder") or self.folder.get(), job.get("saved_in", "")
            if state.get("layout") != 2:      # saved by a version that put the subfolder in "folder"
                if job.get("status") == "Finished":
                    saved_in = base
                if Path(self.folder.get()) in Path(base).parents:
                    base = self.folder.get()
            self.add_job(job["url"], job.get("title") or job["url"], job.get("quality") if job.get("quality") in QUALITIES else QUALITIES[0],
                         base, job.get("status", "Queued"), job.get("channel", ""), saved_in, job.get("file", ""),
                         job.get("percent"), job.get("duration"), place="end")
        if not state.get("newest_first"):          # saved when finished videos were listed oldest first
            rows = self.tree.get_children()
            done = [row for row in rows if self.jobs[row]["status"] in DONE]
            for row in reversed(done):
                self.tree.move(row, "", "end")
        self.top_done = "?"
        for job in self.jobs.values():
            if job["status"] == "Finished":
                self.remember_download(job)
        if self.options["clear"].get() == CLEAR_FINISHED[2]:
            self.clear_finished()
        try:
            self.last_clip = root.clipboard_get()   # ignore whatever was copied before launch
        except tk.TclError:
            pass
        root.protocol("WM_DELETE_WINDOW", self.window_closed)
        if state.get("running") and any(j["status"] == "Queued" for j in self.jobs.values()):
            root.after(500, self.start_queue)      # carry on with what was downloading when it was closed
        self.refresh_status()
        self.check_engine_age()
        root.after(100, self.poll_events)
        root.after(700, self.poll_clipboard)
        root.after(1000, self.tick)
        if not self.ffmpeg:
            self.show_message("FFmpeg not found: high resolutions and MP3 won't work")

    # ---------- window ----------
    def build_window(self):
        r = self.root
        r.title(APP)
        scale = max(1.0, r.winfo_fpixels("1i") / 96)       # Windows display scaling
        width = min(int(1140 * scale), r.winfo_screenwidth() - 40)
        height = min(int(680 * scale), r.winfo_screenheight() - 100)
        smallest = min(int(800 * scale), width), min(int(470 * scale), height)
        r.minsize(*smallest)
        # Reopen at the size it was closed at, so the remembered column widths still fit.
        self.normal_size = [width, height]
        size = self.saved_window.get("size")
        if isinstance(size, list) and len(size) == 2 and all(isinstance(n, (int, float)) for n in size):
            self.normal_size = [round(min(max(n * scale, low), high)) for n, low, high in
                                zip(size, smallest, (r.winfo_screenwidth() - 40, r.winfo_screenheight() - 100))]
        r.geometry("{}x{}".format(*self.normal_size) + self.saved_position())
        if self.saved_window.get("maximised"):
            try:
                r.state("zoomed")
            except tk.TclError:
                pass                     # only Windows has this
        r.bind("<Configure>", self.window_resized)
        style = ttk.Style()
        self.scale = scale
        self.thumb_size = (round(68 * scale), round(38 * scale))
        self.thumbs = Thumbnails(self.thumb_size, lambda video, png: self.events.put(("thumb", video, png)))
        threading.Thread(target=Thumbnails.tidy, daemon=True).start()
        for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
            tkinter.font.nametofont(name).configure(size=10)
        self.pictures = {}               # Tk drops images that nothing refers to
        self.make_theme(style, "tubequeue-light", LIGHT)
        self.make_theme(style, "tubequeue-dark", DARK)
        wide, tall = self.thumb_size
        self.blank = picture(wide, tall, lambda x, y: (128, 134, 145, 0.22 * clamp(
            0.5 - box_edge(x, y, 0, 0, wide, tall, tall / 7))))
        self.icon = as_image(app_icon(64))
        r.iconphoto(True, self.icon)

        self.bold = tkinter.font.nametofont("TkDefaultFont").copy()
        self.bold.configure(weight="bold")
        self.large = self.bold.copy()
        self.large.configure(size=12)
        self.small = tkinter.font.nametofont("TkDefaultFont").copy()
        self.small.configure(size=9)
        self.strip = ttk.Frame(r, padding=(14, 8, 14, 0))
        self.strip.pack(fill="x")
        self.home = ttk.Frame(r)
        self.home.pack(fill="both", expand=True)
        self.page = "downloads"
        top = ttk.Frame(self.home, padding=(14, 12, 14, 6))
        top.pack(fill="x")
        ttk.Label(top, text="Links").grid(row=0, column=0, sticky="nw", padx=(0, 8))
        self.box = tk.Text(top, height=2, padx=8, pady=6, wrap="none", font="TkDefaultFont", undo=True)
        self.box.grid(row=0, column=1, columnspan=5, sticky="ew")
        for keys in ("<Return>", "<Control-Return>"):         # Shift+Enter still starts a new line
            self.box.bind(keys, lambda e: (self.add_from_box(), "break")[1])
        self.box.bind("<<Paste>>", lambda e: self.root.after_idle(self.just_pasted), add="+")
        self.box_hint = tk.Label(self.box, text="Paste or type a YouTube link: a video, Short, playlist or channel",
                                 cursor="xterm", font="TkTextFont", borderwidth=0, padx=0, pady=0)
        self.box_hint.bind("<Button-1>", lambda e: self.box.focus_set())
        ttk.Button(top, text="Add to queue", style="Accent.TButton", command=self.add_from_box).grid(
            row=0, column=6, sticky="ns", padx=(8, 0))

        ttk.Label(top, text="Save to").grid(row=1, column=0, sticky="w", pady=(8, 0), padx=(0, 8))
        self.folder_box = ttk.Combobox(top, textvariable=self.folder, values=self.recent_folders)
        self.folder_box.grid(row=1, column=1, columnspan=5, sticky="ew", pady=(8, 0))
        ttk.Button(top, text="Browse", command=self.browse).grid(
            row=1, column=6, sticky="ew", padx=(8, 0), pady=(8, 0))

        ttk.Label(top, text="Quality").grid(row=2, column=0, sticky="w", pady=(8, 0), padx=(0, 8))
        quality_box = ttk.Combobox(top, textvariable=self.quality, values=QUALITIES, state="readonly", width=20)
        quality_box.grid(row=2, column=1, sticky="w", pady=(8, 0))
        ttk.Label(top, text="Downloads at once").grid(row=2, column=2, sticky="w", padx=(16, 6), pady=(8, 0))
        count_box = ttk.Combobox(top, textvariable=self.parallel, values=(1, 2, 3, 4, 5), width=3, state="readonly")
        count_box.grid(row=2, column=3, sticky="w", pady=(8, 0))
        count_box.bind("<<ComboboxSelected>>", lambda e: (self.pump(), self.save_state()))
        ttk.Checkbutton(top, text="Add YouTube links I copy", variable=self.watch).grid(
            row=2, column=4, sticky="w", padx=(16, 0), pady=(8, 0))
        ttk.Label(top, text="Channels").grid(row=3, column=0, sticky="w", pady=(8, 0), padx=(0, 8))
        line = ttk.Frame(top)
        line.grid(row=3, column=1, columnspan=6, sticky="w", pady=(8, 0))
        for key, name in TABS.items():
            ttk.Checkbutton(line, text=name, variable=self.tabs[key]).pack(side="left", padx=(0, 12))
        ttk.Label(line, text="Max per list").pack(side="left", padx=(8, 6))
        limit_box = ttk.Combobox(line, textvariable=self.limit, values=LIMITS, state="readonly", width=5)
        limit_box.pack(side="left")
        self.combos = [quality_box, limit_box, self.folder_box, count_box]
        ttk.Checkbutton(line, text="Get the whole playlist when a video link includes one",
                        variable=self.whole_list).pack(side="left", padx=(20, 0))
        top.columnconfigure(5, weight=1)

        bar = ttk.Frame(self.home, padding=(14, 8))
        bar.pack(fill="x")
        self.tools = ttk.Frame(bar), ttk.Frame(bar)      # the second group moves to its own line in a narrow window
        self.tools[0].grid(row=0, column=0, sticky="w")
        bar.columnconfigure(1, weight=1)
        self.narrow = None
        self.home.bind("<Configure>", self.fit_tools)
        self.start_btn = ttk.Button(self.tools[0], text="\u25b6  Start queue", style="Accent.TButton", width=14, command=self.toggle_queue)
        self.start_btn.pack(side="left")
        for text, cmd in (("Pause selected", self.pause_selected), ("Resume / retry", self.resume_selected),
                          ("Remove", self.remove_selected), ("Clear finished", self.clear_finished_button)):
            ttk.Button(self.tools[0], text=text, command=cmd).pack(side="left", padx=(6, 0))
        self.select_btn = ttk.Button(self.tools[0], text="Select all", width=11, command=self.select_all_or_none)
        self.select_btn.pack(side="left", padx=(6, 0))
        ttk.Button(self.tools[1], text="Open folder", command=self.open_folder).pack(side="right")
        self.update_btn = ttk.Button(self.tools[1], text="Update engine", command=self.update_engine)
        self.update_btn.pack(side="right", padx=(0, 6))
        ttk.Button(self.tools[1], text="Settings", command=self.open_settings).pack(side="right", padx=(0, 6))

        foot = ttk.Frame(self.home, padding=(14, 8))
        foot.pack(side="bottom", fill="x")
        done_box = ttk.Combobox(foot, textvariable=self.when_done, values=WHEN_DONE, state="readonly", width=15)
        done_box.pack(side="right")
        ttk.Label(foot, text="When all done").pack(side="right", padx=(14, 6))
        speed_box = ttk.Combobox(foot, textvariable=self.options["speed"], values=SPEEDS, state="readonly", width=9)
        speed_box.pack(side="right")
        speed_box.bind("<<ComboboxSelected>>", lambda e: (self.limiter.set(self.options["speed"].get()),
                                                          self.save_state()))
        self.combos += [speed_box, done_box]
        ttk.Label(foot, text="Speed limit").pack(side="right", padx=(14, 6))
        finder = self.finder = ttk.Frame(top)
        self.find_box = ttk.Entry(finder, textvariable=self.search, width=22)
        self.find_box.pack(side="right")
        self.find_box.bind("<Return>", self.find)
        self.find_box.bind("<Escape>", lambda e: (self.search.set(""), self.tree.focus_set()))
        ttk.Label(finder, text="Find").pack(side="right", padx=(0, 8))
        self.least = [line, self.tools[0]]
        self.fit_tools()
        ttk.Label(foot, textvariable=self.status, anchor="w").pack(side="left", fill="x", expand=True)
        mid = ttk.Frame(self.home, padding=(14, 0))
        mid.pack(fill="both", expand=True)
        cols = (("title", "Title", 270, "w"), ("channel", "Channel", 140, "w"), ("quality", "Quality", 120, "w"), ("status", "Status", 95, "w"),
                ("progress", "Progress", 150, "center"), ("size", "Size", 85, "e"),
                ("speed", "Speed", 95, "e"), ("eta", "Time left", 80, "e"))
        self.titles, self.sorted = {}, None      # heading texts; (column, backwards) last sorted by
        self.tree = ttk.Treeview(mid, columns=[c[0] for c in cols], show="headings", selectmode="extended")
        self.tree.column("#0", width=self.thumb_size[0] + round(12 * scale), minwidth=20, stretch=False)
        for key, text, width, anchor in cols:
            self.tree.heading(key, text=text, anchor=anchor)
            self.titles[key] = text
            if key not in ("speed", "eta"):
                self.tree.heading(key, command=lambda k=key: self.sort_by(k))
            width = self.saved_widths.get(key, width)
            self.tree.column(key, width=round(width * scale), anchor=anchor, stretch=False, minwidth=int(40 * scale))
        scroll = ttk.Scrollbar(mid, command=self.tree.yview)
        self.side_scroll = ttk.Scrollbar(mid, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=lambda *a: (scroll.set(*a), self.redraw_bars()), xscrollcommand=self.set_side_scroll)
        mid.rowconfigure(0, weight=1)
        mid.columnconfigure(0, weight=1)
        self.tree.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")
        self.side_scroll.grid(row=1, column=0, sticky="ew")
        self.bars = []                   # canvases drawn over the Progress cells of visible rows
        self.bar_job = None
        self.list_width = None           # width of the list the last time it changed size
        self.dragging = None             # (column, where the drag began, its width then)
        self.tree.bind("<Configure>", self.list_resized)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.redraw_bars())
        self.tree.bind("<Motion>", self.edge_hover)
        self.tree.bind("<Motion>", self.tip_later, add="+")
        for event in ("<Leave>", "<ButtonPress>", "<MouseWheel>", "<KeyPress>"):
            self.tree.bind(event, self.hide_tip, add="+")
        self.tip = self.tip_job = self.tip_row = None
        self.empty = ttk.Label(self.tree, justify="center", style="Empty.TLabel", text="Nothing here yet\n\n"
                               "Paste YouTube links in the box above, or just copy them.\n"
                               "Videos, Shorts, playlists and whole channels all work.")
        self.tree.bind("<ButtonPress-1>", self.edge_press)
        self.tree.bind("<B1-Motion>", self.edge_drag)
        self.tree.bind("<ButtonRelease-1>", self.edge_release)
        self.tree.bind("<Delete>", lambda e: self.remove_selected())
        self.tree.bind("<Double-1>", self.double_click)
        self.tree.bind("<Button-3>", self.right_click)
        self.tree.bind("<Return>", lambda e: self.open_video(self.tree.focus()))
        self.tree.bind("<Control-a>", lambda e: (self.tree.selection_set(self.tree.get_children()), "break")[1])
        r.bind("<Control-f>", lambda e: (self.open_page("downloads"), self.find_box.focus_set(), self.find_box.selection_range(0, "end")))
        r.bind("<Control-v>", self.paste_links)
        r.bind("<Control-z>", self.undo)
        r.bind("<Control-Tab>", lambda e: (self.open_page("channels" if self.page == "downloads" else "downloads"), "break")[1])
        self.tree.bind("<Alt-Up>", lambda e: (self.move_selected("up"), "break")[1])
        self.tree.bind("<Alt-Down>", lambda e: (self.move_selected("down"), "break")[1])
        self.tree.bind("<space>", lambda e: (self.pause_or_resume(), "break")[1])
        self.box_menu = tk.Menu(r, tearoff=False)
        self.box_menu.add_command(label="Paste", command=lambda: self.box.event_generate("<<Paste>>"))
        self.box_menu.add_command(label="Paste and add to queue", command=self.paste_and_add)
        self.box_menu.add_command(label="Copy", command=lambda: self.box.event_generate("<<Copy>>"))
        self.box_menu.add_command(label="Clear", command=lambda: self.box.delete("1.0", "end"))
        self.box.bind("<Button-3>", lambda e: self.box_menu.tk_popup(e.x_root, e.y_root))
        self.menu = tk.Menu(r, tearoff=False)
        self.move_menu = tk.Menu(self.menu, tearoff=False)
        for text, where in (("To the top", "top"), ("Up", "up"), ("Down", "down"), ("To the bottom", "bottom")):
            self.move_menu.add_command(label=text, command=lambda w=where: self.move_selected(w))
        self.quality_menu = tk.Menu(self.menu, tearoff=False)
        for quality in QUALITIES:
            self.quality_menu.add_command(label=quality, command=lambda q=quality: self.change_quality(q))
        self.channels = Channels(self)
        self.window_combos = len(self.combos)
        self.apply_theme()

    def open_page(self, name):
        if name == self.page:
            return
        self.page = name
        self.hide_tip()
        shown, hidden = (self.home, self.channels.frame)[::1 if name == "downloads" else -1]
        hidden.pack_forget()
        shown.pack(fill="both", expand=True)
        (self.tree if name == "downloads" else self.channels.people).focus_set()
        self.channels.refresh()

    def target_folder(self):
        return os.path.abspath(os.path.expanduser(self.folder.get().strip() or str(DEFAULT_FOLDER)))

    # ---------- column widths ----------
    # The built-in resizing only trades space with one column and is hard to grab on a 4K
    # screen. Here a dragged edge changes just the column to its left, as in File Explorer.
    def window_resized(self, event):
        if event.widget is self.root and self.root.state() in ("normal", "zoomed"):
            self.last_state = self.root.state()          # still known while minimised or hidden
        if event.widget is self.root and self.root.state() == "normal":
            self.normal_size = [event.width, event.height]
            self.normal_place = [self.root.winfo_x(), self.root.winfo_y()]

    def fit_tools(self, event=None):
        """In a window too narrow for one line, move Find and the buttons on the right to lines of their own."""
        room = event.width if event else self.normal_size[0]
        narrow = room < sum(group.winfo_reqwidth() for group in self.tools) + 28 + 12 * self.scale
        if narrow != self.narrow and self.tools[1].winfo_children():
            self.narrow = narrow
            self.tools[1].grid(row=int(narrow), column=0 if narrow else 1, sticky="w" if narrow else "e",
                               pady=(6 if narrow else 0, 0))
            self.finder.grid(row=4 if narrow else 2, column=1 if narrow else 5, columnspan=5 if narrow else 2,
                             sticky="w" if narrow else "e", pady=(8, 0))

    def thumbs_on(self):
        return Image is not None and self.options["thumbs"].get()

    def lead(self):
        """Width of the thumbnail column, which comes before the ordinary ones."""
        return self.tree.column("#0", "width") if self.thumbs_on() else 0

    def widths(self):
        return {key: self.tree.column(key, "width") for key in self.tree["columns"]}

    # ---------- full details when the mouse rests on a row ----------
    def tip_later(self, event):
        row = self.tree.identify_row(event.y) if self.tree.identify_region(
            event.x, event.y) in ("cell", "tree") else None
        if row != self.tip_row:
            self.hide_tip()
            self.tip_row = row
            if row:
                self.tip_job = self.root.after(700, self.show_tip, row)

    def hide_tip(self, _event=None):
        if self.tip_job:
            self.root.after_cancel(self.tip_job)
        if self.tip:
            self.tip.destroy()
        self.tip = self.tip_job = self.tip_row = None

    def show_tip(self, row):
        self.tip_job = None
        job = self.jobs.get(row)
        if not job or self.closing:
            return
        lines = [job["title"], f"{job['channel'] or 'Channel not known yet'}  \u00b7  {job['quality']}"]
        if job["saved_in"]:
            lines.append(job["saved_in"])
        if job["error"]:
            lines.append(job["error"][:300])
        if job.get("duration"):
            lines[1] += f"  \u00b7  {human_time(job['duration'])}"
        self.tip_picture = None
        video = video_id(job["url"])
        if self.thumbs_on() and video in self.thumb_images:
            try:
                size = (round(240 * self.scale), round(135 * self.scale))
                self.tip_picture = as_image(Thumbnails.shrink((THUMB_DIR / f"{video}.jpg").read_bytes(), size))
            except Exception:
                pass
        tip = self.tip = tk.Toplevel(self.root)
        tip.overrideredirect(True)
        tip.attributes("-topmost", True)
        tk.Label(tip, text="\n".join(lines), justify="left", compound="top",
                 image=self.tip_picture or "", wraplength=int(480 * self.scale),
                 background=self.colours["button"], foreground=self.colours["text"], font="TkDefaultFont",
                 highlightthickness=1, highlightbackground=self.colours["border"],
                 padx=int(10 * self.scale), pady=int(7 * self.scale)).pack()
        tip.geometry(f"+{self.root.winfo_pointerx() + 16}+{self.root.winfo_pointery() + 20}")

    # ---------- choosing from a channel or playlist ----------
    def add_videos(self, videos, quality, folder, from_list):
        for url, title, channel, *more in videos:
            if from_list and self.options["skip_done"].get() and self.history_key(url, quality) in self.history:
                self.skipped += 1
                continue
            row = self.add_job(url, title, quality, folder, channel=channel, duration=more[0] if more else None)
            if row:
                self.added.append(row)
        self.pump()

    def add_found(self, batch, videos):
        self.add_videos([(v["url"], v["title"], v["channel"], v["duration"]) for v in videos],
                        batch["quality"], batch["folder"], True)

    def more_videos(self, batch, videos):
        """Another page of a channel or playlist has arrived."""
        if batch["closed"]:
            return
        if not batch["choose"]:
            self.add_found(batch, [video for video in videos if batch["accept"](video)])
            return
        batch["videos"] += videos
        if self.picker and self.picker.batch is batch:
            self.picker.extend(videos)
        elif not batch["shown"] and len(batch["videos"]) > 1:
            batch["shown"] = True
            self.choices.append(batch)
            self.next_choice()

    def next_choice(self):
        if self.choices and not (self.picker and self.picker.window.winfo_exists()):
            self.show_window()
            self.picker = Picker(self, self.choices.pop(0))

    def chosen(self, videos, quality, folder, asked=True):
        rows = [self.add_job(v["url"], v["title"], quality, folder, channel=v["channel"], duration=v["duration"])
                for v in videos]
        rows = [row for row in rows if row]
        if rows:
            self.last_change = ("added", rows)
            self.show_message(f"Added {len(rows)}. Ctrl+Z to undo")
            if self.auto_start.get() and (asked or not self.stopped_by_user):
                self.start_queue()
        self.save_state()
        self.pump()
        return rows

    # ---------- the icon by the clock ----------
    def start_tray(self):
        if pystray is None or Image is None or sys.platform != "win32":
            return
        send = lambda word: lambda *_: self.events.put(("remote", word))
        try:
            menu = pystray.Menu(
                pystray.MenuItem("Open TubeQueue", send("show"), default=True),
                pystray.MenuItem(lambda _: "Stop queue" if self.running else "Start queue", send("toggle")),
                pystray.Menu.SEPARATOR, pystray.MenuItem("Quit", send("quit")))
            self.tray = pystray.Icon(APP, Image.open(io.BytesIO(app_icon(64))), APP, menu)
            self.tray.run_detached()
        except Exception:
            self.tray = None

    def window_closed(self):
        """Closing the window mid-download only hides it; with nothing to do, it quits."""
        busy = self.threads or (self.running and any(j["status"] == "Queued" for j in self.jobs.values()))
        checking = self.options["follow_tray"].get() and self.channels.followed and CHECKS[self.options["check"].get()]
        if not (self.tray and ((self.options["tray"].get() and busy) or checking)):
            self.close()
            return
        self.was_maximised = "zoomed" in (self.root.state(), self.last_state) and self.root.state() != "normal"
        self.save_state()
        self.hide_tip()
        self.root.withdraw()
        if not self.told_about_tray:
            self.told_about_tray = True
            self.notify(("Still downloading" if busy else "Still checking your channels") + ". Click the icon by the clock to open me again,\n"
                        "or right-click it to quit.")

    def show_window(self):
        if self.root.state() in ("withdrawn", "iconic"):
            self.root.deiconify()
            if self.was_maximised:
                try:
                    self.root.state("zoomed")
                except tk.TclError:
                    pass
        self.was_maximised = False
        self.root.lift()
        self.root.attributes("-topmost", True)
        self.root.after(200, lambda: self.root.attributes("-topmost", False))
        self.root.focus_force()

    def listen(self, lock):
        """Opening TubeQueue again shows this window; a newer version asks this one to make way."""
        def work():
            while not self.closing:
                try:
                    link, _ = lock.accept()
                    with link:
                        link.settimeout(3)
                        word = link.recv(16).decode("ascii", "ignore")
                        if word in ("show", "quit"):
                            link.sendall(b"ok")
                            self.events.put(("remote", word))
                except OSError:
                    if self.closing:
                        return
                    time.sleep(0.5)
        threading.Thread(target=work, daemon=True).start()

    def name_taskbar_button(self):
        """Tell Windows what to open when this window is pinned to the taskbar; otherwise it would pin Python."""
        exe = os.environ.get("TUBEQUEUE_EXE", "")
        if sys.platform != "win32" or not os.path.isfile(exe):
            return
        try:
            import ctypes
            icon = LOCAL_DIR / "TubeQueue.ico"
            if not icon.exists():
                icon_file(icon)

            class Guid(ctypes.Structure):
                _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16), ("c", ctypes.c_uint16),
                            ("d", ctypes.c_ubyte * 8)]

            class Key(ctypes.Structure):
                _fields_ = [("group", Guid), ("number", ctypes.c_uint32)]

            class Value(ctypes.Structure):
                _fields_ = [("kind", ctypes.c_uint16), ("pad", ctypes.c_uint16 * 3),
                            ("text", ctypes.c_wchar_p), ("more", ctypes.c_void_p)]

            def guid(a, b, c, d):
                return Guid(a, b, c, (ctypes.c_ubyte * 8)(*bytes.fromhex(d)))
            ctypes.windll.ole32.CoInitialize(None)
            store = ctypes.c_void_p()
            window = ctypes.c_void_p(ctypes.windll.user32.GetParent(self.root.winfo_id()))
            wanted = guid(0x886d8eeb, 0x8cf2, 0x4446, "8d02cdba1dbdcf99")          # IPropertyStore
            if ctypes.windll.shell32.SHGetPropertyStoreForWindow(window, ctypes.byref(wanted), ctypes.byref(store)):
                return
            table = ctypes.cast(ctypes.cast(store, ctypes.POINTER(ctypes.c_void_p))[0],
                                ctypes.POINTER(ctypes.c_void_p))
            put = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(table[6])
            plain = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p)
            names = guid(0x9f4c2855, 0x9f79, 0x4b39, "a8d0e1d42de1d5f3")           # AppUserModel properties
            for number, text in ((2, f'"{exe}"'), (4, APP), (3, f"{icon},0"), (5, "TubeQueue.App")):
                key, value = Key(names, number), Value(31, (0, 0, 0), text, None)
                put(store, ctypes.byref(key), ctypes.byref(value))
            plain(table[7])(store)       # save
            plain(table[2])(store)       # release
        except Exception:
            pass                         # only pinning is affected

    # ---------- sorting ----------
    def sort_by(self, key):
        backwards = self.sorted == (key, False)
        self.sorted = (key, backwards)

        def value(row):
            job = self.jobs[row]
            if key == "progress":
                return 100 if job["status"] == "Finished" else job.get("percent") or 0
            if key == "size":
                return job.get("bytes") or job.get("guess") or 0
            if key == "quality":
                return QUALITIES.index(job["quality"]) if job["quality"] in QUALITIES else 99
            return str(job[key]).lower()
        rows = [row for row in self.tree.get_children() if row not in self.threads]
        rows.sort(key=value, reverse=backwards)
        first = len(self.threads)
        for place, row in enumerate(rows):
            self.tree.move(row, "", first + place)
        self.top_done = "?"
        self.show_sort()
        self.save_state()
        self.redraw_bars()

    def show_sort(self):
        for key, text in self.titles.items():
            arrow = "" if not self.sorted or self.sorted[0] != key else "  \u25bc" if self.sorted[1] else "  \u25b2"
            self.tree.heading(key, text=text + arrow)

    # ---------- undo ----------
    def undo(self, event=None):
        """Bring back what was just removed, or take out what was just added."""
        if event and event.widget.winfo_class() in ("Text", "TEntry", "TCombobox"):
            return
        if self.page == "channels":
            self.channels.undo()
            return
        self.undo_change()

    def undo_change(self):
        if not self.last_change:
            self.show_message("Nothing to undo")
            return
        kind, items = self.last_change
        self.last_change = None
        if kind == "removed":
            count = 0
            for place, job in items:
                row = self.add_job(job["url"], job["title"], job["quality"], job["folder"], job["status"],
                                   job["channel"], job["saved_in"], job.get("file", ""), job.get("percent"),
                                   job.get("duration"))
                if row:
                    self.tree.move(row, "", place)
                    count += 1
            self.top_done = "?"
            self.show_message(f"Brought back {count}")
        else:
            rows = [row for row in items if row in self.jobs and self.jobs[row]["status"] != "Finished"]
            for row in rows:
                if row in self.stops:
                    self.stops[row].set()
                self.forget(row)
            self.show_message(f"Took out {len(rows)} again")
        self.save_state()
        self.pump()

    def pause_or_resume(self):
        rows = self.tree.selection()
        if any(self.jobs[row]["status"] in ("Queued", "Starting", "Downloading") for row in rows):
            self.pause_selected()
        elif rows:
            self.resume_selected()

    def paste_and_add(self):
        self.box.event_generate("<<Paste>>")
        self.root.after(30, lambda: self.box.compare("end-1c", "==", "1.0") or self.add_from_box())

    # ---------- keeping the PC awake ----------
    def keep_awake(self):
        """The screen can still turn off; this only stops the PC sleeping mid-download."""
        wanted = bool(self.threads) and self.options["awake"].get()
        if wanted != self.awake:
            self.awake = wanted
            if sys.platform == "win32":
                try:
                    import ctypes
                    ctypes.windll.kernel32.SetThreadExecutionState(ctypes.c_uint(0x80000001 if wanted else 0x80000000))
                except Exception:
                    pass

    def saved_position(self):
        """Where the window was, if that spot is still on a connected monitor."""
        place = self.saved_window.get("place")
        if not (isinstance(place, list) and len(place) == 2 and all(type(n) is int for n in place)):
            return ""
        left, top, width, height = 0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        if sys.platform == "win32":
            try:
                import ctypes
                left, top, width, height = (ctypes.windll.user32.GetSystemMetrics(n) for n in (76, 77, 78, 79))
            except Exception:
                pass
        x, y = place
        if left - 40 <= x <= left + width - 300 and top - 20 <= y <= top + height - 200:
            self.normal_place = place
            return f"+{x}+{y}"
        return ""

    # ---------- progress bars ----------
    def redraw_bars(self):
        if self.bar_job is None and not self.closing:
            self.bar_job = self.root.after_idle(self.draw_bars)

    def draw_bars(self):
        """A table cell can't hold a bar, so small canvases sit on top of the rows on screen."""
        self.bar_job = None
        if self.closing:
            return
        blank = self.box.compare("end-1c", "==", "1.0")
        if blank != bool(self.box_hint.winfo_manager()):
            self.box_hint.place(x=0, y=0) if blank else self.box_hint.place_forget()
        tree, used, last = self.tree, 0, None
        height = max(1, ttk.Style().lookup("Treeview", "rowheight") or 26)
        first = next((y for y in range(0, height * 3, 2) if tree.identify_row(y)), None)
        rows = dict.fromkeys(tree.identify_row(y) for y in
                             range(first, tree.winfo_height(), height)) if first is not None else {}
        # A row cut off at the bottom is drawn, but Tk doesn't report it, so ask for the one after the last.
        shown = [row for row in rows if row]
        after = tree.next(shown[-1]) if shown else ""
        if after:
            rows[after] = None
        if self.thumbs_on():
            self.paint_thumbs(tree, [(row, self.jobs[row]["url"]) for row in rows if row in self.jobs], self.thumb_rows)
        for row in rows:
            if row in self.jobs and NAMELESS.match(self.jobs[row]["title"]):
                self.names.ask(video_id(self.jobs[row]["url"]))
        chosen = set(tree.selection())
        # Runs after every change to the list or the selection, so the button is always right.
        text = "Unselect all" if self.jobs and len(chosen) == len(self.jobs) else "Select all"
        if self.select_btn.cget("text") != text:
            self.select_btn.configure(text=text)
        if self.jobs:
            self.empty.place_forget()
        elif not self.empty.winfo_ismapped():
            self.empty.place(relx=0.5, rely=0.45, anchor="center")
        for row in rows:
            job = self.jobs.get(row)
            if not job:
                continue
            percent = 100 if job["status"] == "Finished" else job.get("percent") or 0
            box = tree.bbox(row, "progress")
            if not box and last:                  # the row cut off at the bottom has no box of its own
                box = (last[0], last[1] + height, last[2], last[3])
            if not box:
                continue
            last = box
            if used == len(self.bars):
                self.bars.append(self.new_bar())
            self.draw_bar(self.bars[used], row, job["status"], percent, box, row in chosen)
            used += 1
        for bar in self.bars[used:]:
            if bar.drawn:
                bar.place_forget()
                bar.drawn = None

    def paint_thumbs(self, tree, rows, shown):
        """Put pictures on the rows on screen, asking for any that aren't here yet."""
        for row, url in rows:
            video = video_id(url)
            if video and shown.get(row) != video:
                if video in self.thumb_images:
                    tree.item(row, image=self.thumb_images[video])
                    shown[row] = video
                else:
                    self.thumbs.ask(video)
        if len(self.thumb_images) > 900 and not self.picker:         # keep memory in check in huge lists
            near = {video_id(url) for _, url in rows}
            drop = [video for video in self.thumb_images if video not in near][:400]
            for row in [row for row, video in shown.items() if video in set(drop)]:
                if tree.exists(row):
                    tree.item(row, image=self.blank)
                del shown[row]
            for video in drop:
                del self.thumb_images[video]
                self.thumbs.asked.discard(video)

    def new_bar(self):
        bar = tk.Canvas(self.tree, highlightthickness=0, borderwidth=0)
        bar.drawn = bar.drawn_row = None

        def pass_on(name, **extra):
            # Clicks on a bar act as clicks on the row beneath it.
            def handler(event):
                more = {key: getattr(event, value) for key, value in extra.items()}
                self.tree.event_generate(name, x=bar.winfo_x() + event.x, y=bar.winfo_y() + event.y,
                                         rootx=event.x_root, rooty=event.y_root, state=event.state,
                                         time=event.time, **more)
                return "break"
            return handler

        for name in ("<ButtonRelease-1>", "<ButtonPress-3>", "<ButtonRelease-3>",
                     "<ButtonPress-4>", "<ButtonPress-5>"):
            bar.bind(name, pass_on(name))
        select = pass_on("<ButtonPress-1>")
        last = [None, 0]                 # row and time of the previous click

        def press(event):
            # Passing clicks on hides double-clicks from Tk, so spot them here.
            again = last[0] == bar.drawn_row and 0 <= event.time - last[1] < 500
            last[:] = [None, 0] if again else [bar.drawn_row, event.time]
            if again:
                self.open_video(bar.drawn_row)
                return "break"
            return select(event)

        bar.bind("<ButtonPress-1>", press)
        bar.bind("<MouseWheel>", pass_on("<MouseWheel>", delta="delta"))
        return bar

    def bar_end(self, side, height, behind):
        """Cover the bar's square corners with the row's colour, leaving a smooth round end."""
        key = (side, height, behind)
        if key not in self.pictures:
            radius, ink = height / 2, rgb(behind)
            width = math.ceil(radius)
            centre = radius if side == "left" else width - radius
            self.pictures[key] = picture(width, height, lambda x, y: (
                *ink, clamp(0.5 + math.hypot(x - centre, y - radius) - radius)))
        return self.pictures[key]

    def draw_bar(self, bar, row, status, percent, box, chosen):
        c = self.colours
        x, y, width, height = box
        gap, tall = max(2, round(6 * self.scale)), min(height - 4, round(18 * self.scale))
        x, y, width, height = x + gap, y + (height - tall) // 2, max(1, width - 2 * gap), max(1, tall)
        done = round(width * min(100, max(0, percent)) / 100)
        look = (x, y, width, height, done, int(percent), status, chosen, c["bg"])
        bar.drawn_row = row
        if bar.drawn == look:
            return
        behind = c["select"] if chosen else c["field"]
        bar.delete("all")
        bar.configure(background=c["bar"])
        if done:
            bar.create_rectangle(0, 0, done, height, fill=BAR_FILL.get(status, BAR_ACTIVE), width=0)
        text = "#ffffff" if done > width * 0.6 else c["text"]
        bar.create_text(width // 2, height // 2, text=f"{int(percent)}%", fill=text, font="TkDefaultFont")
        for side, place, anchor in (("left", 0, "nw"), ("right", width, "ne")):
            bar.create_image(place, 0, image=self.bar_end(side, height, behind), anchor=anchor)
        bar.place(x=x, y=y, width=width, height=height)
        bar.drawn = look

    def set_side_scroll(self, first, last):
        self.redraw_bars()
        self.side_scroll.set(first, last)
        if float(first) <= 0 and float(last) >= 1:
            self.side_scroll.grid_remove()
        else:
            self.side_scroll.grid()

    def edge_at(self, event):
        """The column whose right edge is under the mouse in the heading row, or None."""
        header = ("heading", "separator")
        if (self.tree.identify_region(event.x, event.y) not in header
                and self.tree.identify_region(2, event.y) not in header):     # just past the last column
            return None
        widths = self.widths()
        right = self.lead() - self.tree.xview()[0] * (self.lead() + sum(widths.values()))
        reach, best = 8 * self.scale, None
        for key, width in widths.items():
            right += width
            if abs(event.x - right) <= reach:
                reach, best = abs(event.x - right), key
        return best

    def edge_hover(self, event):
        edge = self.edge_at(event)
        self.tree.configure(cursor="sb_h_double_arrow" if edge else "")
        return "break" if edge else None

    def edge_press(self, event):
        key = self.edge_at(event)
        self.dragging = (key, event.x, self.tree.column(key, "width")) if key else None
        return "break" if key or self.tree.identify_region(event.x, event.y) == "separator" else None

    def edge_drag(self, event):
        if not self.dragging:
            return None
        key, start, width = self.dragging
        self.tree.column(key, width=max(int(40 * self.scale), width + event.x - start))
        self.redraw_bars()
        return "break"

    def edge_release(self, event):
        if not self.dragging:
            return None
        self.dragging = None
        self.save_state()
        return "break"

    def list_resized(self, event):
        """When the window changes size, Title takes up the difference."""
        before, self.list_width = self.list_width, event.width
        widths = self.widths()
        total, title = self.lead() + sum(widths.values()), widths["title"]
        if before is None:
            if not self.saved_widths:
                title += event.width - total - 4
            elif total > event.width - 4:        # never open with columns out of sight if Title can give way
                title -= total - event.width + 4
        elif event.width > before and total >= before - 8:
            title += max(0, event.width - total - 4)
        elif event.width < before and total > event.width - 4:
            title -= min(total - event.width + 4, before - event.width)
        title = max(int(120 * self.scale), title) if title != widths["title"] else title
        if title != widths["title"]:
            self.tree.column("title", width=title)

    # ---------- appearance ----------
    def make_theme(self, style, name, c):
        """Both looks are drawn from one recipe, so light and dark match."""
        px = lambda n: max(1, round(n * self.scale))
        edges = {"bordercolor": c["border"], "lightcolor": c["field"], "darkcolor": c["field"]}
        style.theme_create(name, parent="clam", settings={
            ".": {"configure": {"background": c["bg"], "foreground": c["text"], "font": "TkDefaultFont",
                                "troughcolor": c["bg"], "focuscolor": c["accent"], **edges}},
            "TButton": {"configure": {"anchor": "center", "padding": (px(12), px(6))},
                        "map": {"foreground": [("disabled", c["muted"])]}},
            "Accent.TButton": {"configure": {"foreground": "#ffffff"}},
            "Empty.TLabel": {"configure": {"background": c["field"], "foreground": c["muted"]}},
            "TCheckbutton": {"configure": {"padding": (0, px(2))}, "map": {"background": []}},
            "TNotebook": {"configure": {"background": c["bg"], "tabmargins": (0, 0, 0, 0),
                                        "lightcolor": c["border"], "darkcolor": c["border"]}},
            "TNotebook.Tab": {"configure": {"background": c["button"], "foreground": c["text"],
                                            "padding": (px(14), px(6)), "lightcolor": c["button"]},
                              "map": {"background": [("selected", c["bg"]), ("active", c["hover"])],
                                      "lightcolor": [("selected", c["bg"])]}},
            "Treeview": {"configure": {"background": c["field"], "fieldbackground": c["field"],
                                       "foreground": c["text"], "rowheight": px(30), **edges},
                         "map": {"background": [("selected", c["select"])],
                                 "foreground": [("selected", c["select_text"])]}},
            "Treeview.Heading": {"configure": {"background": c["button"], "foreground": c["muted"],
                                               "relief": "raised", "borderwidth": 1, "padding": (px(4), px(5)),
                                               "bordercolor": c["border"], "lightcolor": c["button"],
                                               "darkcolor": c["button"]},
                                 "map": {"background": [("active", c["hover"])]}},
        })
        before = style.theme_use()
        style.theme_use(name)
        keep = self.pictures[name] = {}

        def box(key, fill, border):
            keep[key] = rounded(px(20), px(6), fill, border, self.scale * 0.8)
            return keep[key]

        slices = {"border": px(8), "sticky": "nswe", "padding": px(1), "width": px(20), "height": px(20)}
        style.element_create("Round.button", "image", box("button", c["button"], c["border"]),
                             ("disabled", box("button off", c["bg"], c["border"])),
                             ("pressed", box("button down", c["border"], c["border"])),
                             ("active", box("button over", c["hover"], c["border"])),
                             ("focus", box("button focus", c["button"], c["accent"])), **slices)
        style.element_create("Bold.button", "image", box("accent", c["accent"], c["accent"]),
                             ("disabled", box("accent off", c["bg"], c["border"])),
                             ("pressed", box("accent down", c["select"], c["accent"])),
                             ("active", box("accent over", c["accent_hover"], c["accent_hover"])), **slices)
        for look, element in (("TButton", "Round.button"), ("Accent.TButton", "Bold.button")):
            style.layout(look, [(element, {"sticky": "nswe", "children": [("Button.padding", {
                "sticky": "nswe", "children": [("Button.label", {"sticky": "nswe"})]})]})])
        style.element_create("Round.field", "image", box("field", c["field"], c["border"]),
                             ("focus", box("field focus", c["field"], c["accent"])),
                             ("active", box("field over", c["field"], c["muted"])), **slices)
        keep["chevron"] = chevron(px(18), c["muted"])
        style.element_create("Chevron.downarrow", "image", keep["chevron"], sticky="")
        style.layout("TEntry", [("Round.field", {"sticky": "nswe", "children": [("Entry.padding", {
            "sticky": "nswe", "children": [("Entry.textarea", {"sticky": "nswe"})]})]})])
        style.layout("TCombobox", [("Round.field", {"sticky": "nswe", "children": [
            ("Chevron.downarrow", {"side": "right", "sticky": ""}),
            ("Combobox.padding", {"sticky": "nswe", "children": [("Combobox.textarea", {"sticky": "nswe"})]})]})])
        for look in ("TEntry", "TCombobox"):
            style.configure(look, foreground=c["text"], insertcolor=c["text"], padding=(px(8), px(5), px(5), px(5)),
                            fieldbackground=c["field"], background=c["field"])
            style.map(look, fieldbackground=[], background=[], foreground=[("disabled", c["muted"])],
                      selectbackground=[("readonly", c["field"]), ("!readonly", c["accent"])],
                      selectforeground=[("readonly", c["text"]), ("!readonly", "#ffffff")])
        size, gap = px(16), px(6)
        keep["off"] = tick_box(size, gap, c["field"], c["muted"], False)
        keep["over"] = tick_box(size, gap, c["hover"], c["accent"], False)
        keep["on"] = tick_box(size, gap, c["accent"], c["accent"], True)
        style.element_create("Tick.indicator", "image", keep["off"], ("selected", keep["on"]),
                             ("active", keep["over"]), sticky="")
        style.layout("TCheckbutton", [("Checkbutton.padding", {"sticky": "nswe", "children": [
            ("Tick.indicator", {"side": "left", "sticky": ""}),
            ("Checkbutton.label", {"side": "left", "sticky": "nswe"})]})])

        def pill(colour):
            long, wide, ink = px(30), px(12), rgb(colour)
            inset, half = wide * 0.2, wide * 0.3
            up = picture(wide, long, lambda x, y: (*ink, clamp(0.5 - box_edge(
                x, y, inset, 1, wide - inset, long - 1, half))), 0, long * 12)
            flat = picture(long, wide, lambda x, y: (*ink, clamp(0.5 - box_edge(
                x, y, 1, inset, long - 1, wide - inset, half))), long * 12)
            return up, flat
        keep["pill"], keep["pill over"] = pill(c["border"]), pill(c["muted"])
        for index, way, border in ((0, "Vertical", (0, px(7))), (1, "Horizontal", (px(7), 0))):
            style.element_create(f"{way}.Pill.thumb", "image", keep["pill"][index],
                                 ("active", keep["pill over"][index]), ("pressed", keep["pill over"][index]),
                                 border=border, sticky="nswe", width=(px(12), px(30))[index], height=(px(30), px(12))[index])
            style.layout(f"{way}.TScrollbar", [(f"{way}.Scrollbar.trough", {"sticky": "nswe", "children": [
                (f"{way}.Pill.thumb", {"expand": "1", "sticky": "nswe"})]})])
            style.configure(f"{way}.TScrollbar", troughcolor=c["bg"], borderwidth=0, relief="flat",
                            bordercolor=c["bg"], lightcolor=c["bg"], darkcolor=c["bg"])
        style.theme_use(before)

    def apply_theme(self):
        dark = self.dark.get()
        c = self.colours = DARK if dark else LIGHT
        ttk.Style().theme_use("tubequeue-dark" if dark else "tubequeue-light")
        self.box.configure(background=c["field"], foreground=c["text"], insertbackground=c["text"],
                           selectbackground=c["accent"], selectforeground="#ffffff", relief="flat", borderwidth=0,
                           highlightthickness=1, highlightbackground=c["border"], highlightcolor=c["accent"])
        self.box_hint.configure(background=c["field"], foreground=c["muted"])
        for menu in (self.menu, self.move_menu, self.quality_menu, self.box_menu, self.channels.menu):
            menu.configure(background=c["button"], foreground=c["text"], activebackground=c["select"],
                           activeforeground=c["select_text"], disabledforeground=c["muted"])
        rows = round((46 if self.thumbs_on() else 30) * self.scale)
        ttk.Style().configure("Treeview", rowheight=rows)
        self.tree.configure(show="tree headings" if self.thumbs_on() else "headings")
        for status in ("Finished", "Failed"):
            self.tree.tag_configure(status, foreground=c[status])
        self.channels.recolour()
        self.combos = [combo for combo in self.combos if combo.winfo_exists()]
        for combo in self.combos:      # the drop-down lists are not themed widgets
            popdown = self.root.tk.call("ttk::combobox::PopdownWindow", combo)
            self.root.tk.call(f"{popdown}.f.l", "configure", "-background", c["field"], "-foreground", c["text"],
                              "-selectbackground", c["select"], "-selectforeground", c["select_text"])
        self.root.update_idletasks()
        room = min(max(self.least[0].winfo_reqwidth() + round(90 * self.scale), self.least[1].winfo_reqwidth()) + 28, self.root.winfo_screenwidth() - 40)      # never squash the buttons
        self.root.minsize(max(room, self.root.minsize()[0]), self.root.minsize()[1])
        self.root.configure(background=c["bg"])
        self.colour_title_bar(self.root)
        self.redraw_bars()
        if self.settings_window and self.settings_window.winfo_exists():
            self.settings_window.configure(background=c["bg"])
            self.colour_title_bar(self.settings_window)

    def colour_title_bar(self, window):
        if sys.platform != "win32":
            return
        try:
            import ctypes
            window.update_idletasks()
            handle = ctypes.windll.user32.GetParent(window.winfo_id())
            value = ctypes.c_int(1 if self.dark.get() else 0)
            for attribute in (20, 19):         # 19 was used by older Windows 10 versions
                if ctypes.windll.dwmapi.DwmSetWindowAttribute(
                        ctypes.c_void_p(handle), attribute, ctypes.byref(value), ctypes.sizeof(value)) == 0:
                    break
        except Exception:
            pass                               # cosmetic only

    def open_settings(self):
        if self.settings_window and self.settings_window.winfo_exists():
            self.settings_window.lift()
            self.settings_window.focus_set()
            return
        window = self.settings_window = tk.Toplevel(self.root)
        window.withdraw()
        window.title("Settings")
        window.resizable(False, False)
        window.transient(self.root)
        frame = ttk.Frame(window, padding=int(20 * self.scale))
        frame.pack(fill="both", expand=True)
        self.combos = self.combos[:self.window_combos]
        self.fill_settings(frame)
        ttk.Button(frame, text="Close", command=window.destroy).pack(anchor="e", pady=(int(14 * self.scale), 0))
        window.bind("<Escape>", lambda e: window.destroy())
        self.apply_theme()
        window.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - window.winfo_reqwidth()) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - window.winfo_reqheight()) // 3
        window.geometry(f"+{x}+{y}")
        window.deiconify()
        window.focus_set()

    def fill_settings(self, frame):
        book = ttk.Notebook(frame)
        book.pack(fill="both", expand=True)
        gap = int(6 * self.scale)

        def page(title):
            tab = ttk.Frame(book, padding=int(16 * self.scale))
            book.add(tab, text=title)
            return tab

        def check(tab, text, variable, command=None, indent=0):
            ttk.Checkbutton(tab, text=text, variable=variable, command=command or self.save_state).pack(
                anchor="w", pady=(0, gap), padx=(indent * 3 * gap, 0))

        def choice(tab, text, name, values, width):
            line = ttk.Frame(tab)
            line.pack(anchor="w", pady=(0, gap))
            ttk.Label(line, text=text).pack(side="left", padx=(0, gap))
            box = ttk.Combobox(line, textvariable=self.options[name], values=values, state="readonly", width=width)
            box.pack(side="left")
            box.bind("<<ComboboxSelected>>", lambda e: (self.save_state(), self.tick(again=False)))
            self.combos.append(box)
            return line

        def note(tab, text):
            ttk.Label(tab, text=text, wraplength=int(430 * self.scale), justify="left").pack(
                anchor="w", pady=(gap, 0))

        o = self.options
        tab = page("General")
        check(tab, "Dark mode", self.dark, self.switch_theme)
        if Image is not None:
            check(tab, "Show thumbnails", o["thumbs"], self.switch_thumbs)
        check(tab, "Let me choose videos when I add a channel or playlist", o["choose"])
        check(tab, "Add links as soon as I paste them", o["paste_adds"])
        check(tab, "Start downloading as soon as links are added", self.auto_start)
        check(tab, "Retry failed downloads automatically (3 times)", o["retry"])
        check(tab, "Skip videos I've already downloaded when adding a channel or playlist", o["skip_done"])
        check(tab, "Show a notification when everything has finished", o["notify"])
        check(tab, "Keep the PC awake while downloading", o["awake"])
        if pystray is not None:
            check(tab, "Keep downloading by the clock when I close the window", o["tray"])
        choice(tab, "Clear finished downloads from the list", "clear", CLEAR_FINISHED, 22)
        ttk.Button(tab, text="Forget download history", command=self.clear_history).pack(anchor="w", pady=(gap, 0))

        tab = page("Files")
        check(tab, "Put each channel in its own folder", o["channel_folders"])
        check(tab, "Put Shorts in a separate Shorts folder", o["shorts_folder"])
        choice(tab, "File names", "names", list(NAMES), 18)
        ttk.Label(tab, text="Also save").pack(anchor="w", pady=(gap, gap))
        check(tab, "English subtitles (.srt)", o["subtitles"], indent=1)
        check(tab, "Use automatic subtitles if there are no proper ones", o["auto_subtitles"], indent=2)
        check(tab, "Thumbnail picture (.jpg)", o["thumbnail"], indent=1)
        check(tab, "Description (text file)", o["description"], indent=1)
        check(tab, "Add title, artist and cover art to MP3 and M4A files", o["tag_audio"])
        note(tab, "The video's ID is always part of the file name, so videos with the same title can't replace "
                  "each other. Changes here apply to downloads that haven't started yet.")

        tab = page("Channels")
        choice(tab, "Check for new videos", "check", list(CHECKS), 15)
        choice(tab, "When I find some", "on_new", ON_NEW, 21)
        check(tab, "Include Shorts", o["follow_shorts"])
        check(tab, "Include past live streams", o["follow_live"])
        if pystray is not None:
            check(tab, "Keep checking by the clock when I close the window", o["follow_tray"])
        note(tab, "TubeQueue only checks while it is running. If a check was missed, it happens the next time you "
                  "open it. Checks are spaced out so YouTube doesn't mistake TubeQueue for a bot.")

        tab = page("Shortcuts")
        keys = (("Ctrl+V", "Add copied links"), ("Ctrl+Z", "Undo the last add or remove"), ("Ctrl+F", "Find"),
                ("Ctrl+A", "Select all"), ("Enter", "Play the video"), ("Space", "Pause or resume"),
                ("Alt+Up / Down", "Move in the queue"), ("Ctrl+Tab", "Switch between Downloads and Channels"), ("Delete", "Remove from the list"))
        for place, (key, use) in enumerate(keys):
            ttk.Label(tab, text=key).grid(row=place, column=0, sticky="w", pady=(0, gap))
            ttk.Label(tab, text=use).grid(row=place, column=1, sticky="w", padx=(gap * 5, 0), pady=(0, gap))

        tab = page("Schedule")
        check(tab, "Only download between these times", o["schedule"],
              lambda: (self.save_state(), self.tick(again=False)))
        choice(tab, "From", "from", TIMES, 7)
        choice(tab, "Until", "until", TIMES, 7)
        note(tab, "Outside these times downloads pause, then carry on from where they were. TubeQueue has to stay "
                  "open. To ignore the schedule for a video, right-click it and choose Download now.")

    def switch_thumbs(self):
        change = self.thumb_size[0] + round(12 * self.scale)
        title = self.tree.column("title", "width") + (-change if self.thumbs_on() else change)
        self.tree.column("title", width=max(int(120 * self.scale), title))
        self.switch_theme()

    def switch_theme(self):
        self.apply_theme()
        self.save_state()

    # ---------- adding links ----------
    def just_pasted(self):
        """If the box holds nothing but links, there is no need to press Add."""
        text = self.box.get("1.0", "end")
        if self.options["paste_adds"].get() and find_links(text) and not URL_RE.sub("", text).strip(" \t\r\n,;"):
            self.add_from_box()

    def add_from_box(self):
        urls = find_links(self.box.get("1.0", "end"))
        if not urls:
            self.status.set("Paste one or more links first")
            return
        if self.lookup(urls):
            self.box.delete("1.0", "end")
            if self.auto_start.get():
                self.start_queue()

    def poll_clipboard(self):
        if self.closing:
            return
        try:
            clip = self.root.clipboard_get()
        except tk.TclError:
            clip = None
        if clip and clip != self.last_clip:
            self.last_clip = clip
            if self.watch.get() and self.root.focus_get() is not self.box:
                urls = [u for u in find_links(clip) if YOUTUBE_RE.match(u)]
                if urls and self.lookup(urls) and self.auto_start.get() and not self.stopped_by_user:
                    self.start_queue()
        self.root.after(700, self.poll_clipboard)

    def lookup(self, urls):
        """Read titles (and expand playlists and channels) without blocking the window."""
        urls = list(dict.fromkeys(urls))
        tabs = [key for key in TABS if self.tabs[key].get()]
        if not tabs and any(self.is_whole_channel(u) for u in urls):
            self.status.set("Tick Videos, Shorts or Live to choose what to get from the channel")
            return False
        if not self.folder.get().strip():
            self.folder.set(str(DEFAULT_FOLDER))
        folder = self.target_folder()
        self.recent_folders = [folder, *(f for f in self.recent_folders if f != folder)][:8]
        self.folder_box.configure(values=self.recent_folders)
        urls = self.add_at_once(urls, folder)
        if not urls:
            return True
        self.pending_lookups += 1
        self.status.set(f"Reading {len(urls)} link{'s' if len(urls) != 1 else ''}... "
                        "Big channels keep loading while you choose.")
        settings = {"choose": self.options["choose"].get(), "quality": self.quality.get(), "tabs": tabs, "whole_list": self.whole_list.get(),
                    "limit": None if self.limit.get() == "All" else int(self.limit.get())}
        threading.Thread(target=self.lookup_worker, args=(urls, settings, folder), daemon=True).start()
        return True

    def add_at_once(self, urls, folder):
        """Put plain video links straight in the list. Returns the links that need reading first."""
        rest, rows, known = [], [], 0
        for url in urls:
            video = video_id(url) if YOUTUBE_RE.match(url) else None
            if not video or ("list=" in url and self.whole_list.get()):
                rest.append(url)
                continue
            link = f"https://www.youtube.com/{'shorts/' if '/shorts/' in url else 'watch?v='}{video}"
            row = self.add_job(link, f"YouTube video {video}", self.quality.get(), folder)
            if row:
                rows.append(row)
                self.names.ask(video)
            else:
                known += 1
        if rows:
            self.last_change = ("added", rows)
            self.tree.see(rows[-1])
            self.show_message("Added to the queue" if len(rows) == 1 else f"Added {len(rows)}. Ctrl+Z to undo")
            self.save_state()
            self.pump()
        elif known:
            self.show_message("That's already in the list")
        return rest

    def name_video(self, video, title, channel):
        for row, job in self.jobs.items():
            if video and video_id(job["url"]) == video:
                if NAMELESS.match(job["title"]):
                    job["title"] = title
                    self.tree.set(row, "title", title)
                if channel and not job["channel"]:
                    job["channel"] = channel
                    self.tree.set(row, "channel", channel)
        if self.picker:
            self.picker.name_video(video, title)
        self.channels.name_video(video, title)

    @staticmethod
    def is_whole_channel(url):
        match = CHANNEL_RE.match(url)
        return bool(match and (match.group(2) or "featured").lower() in ("featured", "home"))

    def base_options(self, logger):
        options = {"quiet": True, "no_warnings": True, "noprogress": True, "logger": logger,
                   "noplaylist": True, "color": "never"}
        if self.ffmpeg:
            options["ffmpeg_location"] = self.ffmpeg
        if self.deno:
            options["js_runtimes"] = {"deno": {"path": self.deno}}
        return options

    def lookup_worker(self, urls, settings, folder):
        problems = []
        for url in urls:
            # Filled in while the pages arrive; the window shows it from the first page on.
            batch = {"videos": [], "name": "", "quality": settings["quality"], "folder": folder, "done": False,
                     "choose": settings.get("choose"), "shown": False, "closed": False, "stop": threading.Event(),
                     "accept": lambda video: True}
            try:
                if self.is_whole_channel(url):
                    self.read_channel(CHANNEL_RE.match(url).group(1), settings, batch)
                else:
                    self.read_link(url, settings, batch)
            except Exception as exc:
                problems.append(str(exc))
            self.events.put(("ended", batch))
        self.events.put(("lookup_done", problems))

    def read_channel(self, base, settings, batch):
        """Read the chosen sections side by side. A channel without Shorts, say, is not an error."""
        errors = []

        def read(tab):
            try:
                self.read_link(f"{base}/{tab}", settings, batch)
            except Exception as exc:
                if not re.search(r"does not have an? .*tab", str(exc), re.I) or len(settings["tabs"]) == 1:
                    errors.append(exc)
        threads = [threading.Thread(target=read, args=(tab,), daemon=True) for tab in settings["tabs"]]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        if errors:
            raise errors[0]

    def read_link(self, url, settings, batch, depth=0):
        options = self.base_options(QuietLogger())
        options["extract_flat"] = "in_playlist"
        options["extractor_args"] = {"youtubetab": {"approximate_date": ["true"]}}
        options["noplaylist"] = not settings["whole_list"]
        with yt_dlp.YoutubeDL(options) as ydl:
            # process=False hands over the entries page by page instead of after the last one.
            info = ydl.extract_info(url, download=False, process=False)
            for _ in range(3):
                if not info or info.get("_type") not in ("url", "url_transparent"):
                    break
                info = ydl.extract_info(info["url"], download=False, process=False)
            if not info:
                return
            if info.get("_type") not in ("playlist", "multi_video"):
                link = url if "/shorts/" in url else info.get("webpage_url") or url
                channel = info.get("channel") or info.get("uploader") or ""
                self.events.put(("add_many", [(link, info.get("title") or url, channel, info.get("duration"))],
                                 batch["quality"], batch["folder"], False))
                return
            # On a channel's own pages the entries may not repeat the channel's name.
            tab = CHANNEL_RE.match(url)
            owner = (info.get("channel") or info.get("uploader") or "") if tab else ""
            batch["name"] = batch["name"] or owner or info.get("title") or ""
            live = bool(tab and tab.group(2) == "streams")
            problems, ready, count, first = [], [], 0, True
            for entry in info.get("entries") or []:
                if batch["stop"].is_set() or self.closing or (settings["limit"] and count >= settings["limit"]):
                    break
                link = (entry or {}).get("url") or (entry or {}).get("webpage_url")
                if not link or entry.get("title") in ("[Private video]", "[Deleted video]"):
                    continue
                if "/playlist?" in link:          # a channel's Playlists page lists playlists, not videos
                    count += 1
                    if depth < 1:
                        try:
                            self.read_link(link, settings, batch, depth + 1)
                        except Exception as exc:
                            problems.append(exc)
                    continue
                count += 1
                ready.append({
                    "url": link, "title": entry.get("title") or link, "duration": entry.get("duration"),
                    "channel": entry.get("channel") or entry.get("uploader") or owner,
                    "when": entry.get("timestamp"),
                    "kind": "Short" if "/shorts/" in link else "Live" if live else "Video"})
                if len(ready) >= (15 if first else 50):
                    self.events.put(("more", batch, ready))
                    ready, first = [], False
            if ready:
                self.events.put(("more", batch, ready))
            if problems:
                raise problems[0]

    @staticmethod
    def job_key(url, quality, folder):
        """The same video can turn up through different links, so compare video ids."""
        match = VIDEO_ID_RE.search(url)
        return (match.group(1) if match else url, quality, folder)

    def add_job(self, url, title, quality, folder, status="Queued", channel="", saved_in="", file="", percent=None,
                duration=None, place=None):
        key = self.job_key(url, quality, folder)
        if key in self.known:
            return None
        self.known.add(key)
        if status not in ("Queued", "Paused", "Finished", "Failed"):
            status = "Queued"
        row = self.tree.insert("", place or self.done_place(), values=(title, channel, quality, status, "", "", "", ""), tags=(status,),
                               image=self.blank)
        self.jobs[row] = {"url": url, "title": title, "quality": quality, "folder": folder,
                          "status": status, "error": "", "channel": channel, "saved_in": saved_in, "file": file,
                          "percent": percent if isinstance(percent, (int, float)) else None,
                          "duration": duration if isinstance(duration, (int, float)) else None}
        if status == "Finished":
            self.show_finished(row)
        else:
            self.show_estimate(row)
        return row

    def done_place(self):
        """Where the finished videos begin. The newest goes there, and videos still waiting stay above it."""
        if self.top_done == "?" or (self.top_done and self.top_done not in self.jobs):
            self.top_done = next((row for row in self.tree.get_children()
                                  if row in self.jobs and self.jobs[row]["status"] in DONE), None)
        return self.tree.index(self.top_done) if self.top_done else "end"

    def move_to_done(self, row):
        """Put a row just above the finished ones."""
        place = self.done_place()
        if place != "end" and self.tree.index(row) < place:
            place -= 1                   # the list closes up behind it first
        self.tree.move(row, "", place)

    # ---------- rough sizes ----------
    def estimate(self, url, duration, quality, channel):
        """Bytes this is likely to take, or None if its length isn't known."""
        short = "/shorts/" in url
        length = duration or (SHORT_LENGTH if short else None)
        if not length:
            return None
        kind = " short" if short else ""
        rate = (self.learned.get(f"{channel}|{quality}{kind}") or self.learned.get(f"|{quality}{kind}")
                or TYPICAL.get(quality, 3) * 125_000)
        return length * rate

    def learn(self, job):
        """Real sizes make later guesses better, first for the same channel, then for everything."""
        if not job.get("duration") or not job.get("bytes"):
            return
        rate = job["bytes"] / job["duration"]
        kind = " short" if "/shorts/" in job["url"] else ""
        for key in (f"{job['channel']}|{job['quality']}{kind}", f"|{job['quality']}{kind}"):
            before = self.learned.get(key)
            self.learned[key] = rate if before is None else before * 0.7 + rate * 0.3
        self.guesses_stale = True

    def show_estimate(self, row):
        job = self.jobs[row]
        job["guess"] = self.estimate(job["url"], job.get("duration"), job["quality"], job["channel"])
        if job["status"] in ("Queued", "Paused", "Failed") and row not in self.threads and not job.get("bytes"):
            self.tree.set(row, "size", f"\u2248 {human_size(job['guess'])}" if job["guess"] else "")

    def show_estimates(self):
        self.guesses_stale = False
        for row, job in self.jobs.items():
            if job["status"] != "Finished":
                self.show_estimate(row)

    def want_lengths(self, channel, channel_url):
        """Videos added before lengths were kept: read the channel's list once to fill them in."""
        if not channel_url or channel_url in self.lengths_read:
            return
        if any(j["channel"] == channel and not j.get("duration") and "/shorts/" not in j["url"]
               and j["status"] in ("Queued", "Paused") for j in self.jobs.values()):
            self.lengths_read.add(channel_url)

            def work():
                options = self.base_options(QuietLogger())
                options.update(extract_flat="in_playlist", noplaylist=False)
                try:
                    with yt_dlp.YoutubeDL(options) as ydl:
                        info = ydl.extract_info(channel_url + "/videos", download=False)
                    self.events.put(("lengths", {entry["id"]: entry["duration"] for entry in info.get("entries") or []
                                                 if entry and entry.get("duration")}))
                except Exception:
                    pass                 # only the guesses are missing
            threading.Thread(target=work, daemon=True).start()

    def work_left(self):
        """Bytes still to download as far as we can tell, and how many videos we can't guess."""
        left = unknown = 0
        for job in self.jobs.values():
            if job["status"] in UNFINISHED:
                size = job.get("bytes") or job.get("guess")
                if size:
                    left += size * (1 - (job.get("percent") or 0) / 100)
                else:
                    unknown += 1
        return left, unknown

    def show_finished(self, row):
        """Show the real size of the finished file, not just the last part downloaded."""
        self.jobs[row]["percent"] = 100
        path = self.find_file(self.jobs[row])
        if path:
            self.jobs[row]["guess"] = None
            self.jobs[row]["bytes"] = os.path.getsize(path)
            self.tree.set(row, "size", human_size(self.jobs[row]["bytes"]))

    # ---------- queue ----------
    def start_queue(self):
        if not self.running and not self.closing:
            self.toggle_queue()

    def take_a_break(self):
        """Start nothing new; anything already downloading may finish. Only you can start it again."""
        self.blocked = True
        if self.running:
            self.running, self.stopped_by_user = False, True
            self.show_queue_button()
            if self.options["notify"].get():
                self.notify("YouTube has paused downloads from this connection.\nTry again in a few hours.")

    def show_queue_button(self):
        self.start_btn.configure(text="\u25a0  Stop queue" if self.running else "\u25b6  Start queue",
                                 style="TButton" if self.running else "Accent.TButton")

    def toggle_queue(self):
        self.running = not self.running
        self.stopped_by_user = not self.running
        self.blocked = False
        self.show_queue_button()
        if not self.running:
            for row, job in self.jobs.items():
                if job["status"] in ("Starting", "Downloading"):
                    job["requeue"] = True
                    self.stops[row].set()
        self.pump()

    def pump(self):
        """Start queued jobs until the parallel limit is reached."""
        if self.running and not self.closing and self.allowed_now():
            for row in self.tree.get_children():
                if len(self.threads) >= self.parallel.get():
                    break
                if self.jobs[row]["status"] == "Queued" and self.jobs[row].get("retry_at", 0) <= time.time():
                    self.try_start(row)
        self.refresh_status()

    def try_start(self, row):
        job = self.jobs[row]
        key = self.job_key(job["url"], job["quality"], job["folder"])
        # A removed download may still be stopping; never write the same file twice at once.
        if row in self.threads or key in self.busy.values():
            return False
        self.busy[row] = key
        self.start_job(row)
        return True

    def allowed_now(self):
        if not self.options["schedule"].get():
            return True
        now, start, end = time.strftime("%H:%M"), self.options["from"].get(), self.options["until"].get()
        if start == end:
            return True
        return start <= now < end if start < end else now >= start or now < end

    def tick(self, again=True):
        """Once a second: follow the schedule and start retries that are due."""
        if self.closing:
            return
        allowed = self.allowed_now()
        if self.was_allowed and not allowed:
            for row, stop in self.stops.items():
                if row in self.jobs and not self.jobs[row].get("forced"):
                    self.jobs[row]["requeue"] = True
                    stop.set()
        self.was_allowed = allowed
        self.keep_awake()
        self.channels.tick()
        speed = sum(self.rates.values())
        if speed:
            self.average = self.average * 0.97 + speed * 0.03 if self.average else speed
        if self.guesses_stale:
            self.show_estimates()
        self.saves += 1
        if self.saves % 60 == 0 and self.threads:
            self.save_state()            # so little is lost if the PC is switched off
        if self.running and allowed and len(self.threads) < self.parallel.get():
            self.pump()
        else:
            self.refresh_status()
        if again:
            self.root.after(1000, self.tick)

    def start_job(self, row):
        job = self.jobs[row]
        self.stops[row] = threading.Event()
        # Active downloads go to the top, where they can be seen even in a very long list.
        at_top = not self.tree.get_children() or self.tree.yview()[0] <= 0
        self.tree.move(row, "", len(self.threads))
        if at_top or not self.threads:
            self.tree.yview_moveto(0)
        self.set_status(row, "Starting")
        thread = threading.Thread(target=self.download_worker, args=(row, dict(job), self.stops[row],
                                        {name: var.get() for name, var in self.options.items()}), daemon=True)
        self.threads[row] = thread
        thread.start()

    def download_worker(self, row, job, stop, chosen):
        last = [0.0]
        plan = {"files": 1, "size": None}      # filled in once the formats are chosen
        finished = {}                          # file name -> size, for parts already complete

        seen = {}                              # file name -> bytes counted towards the speed limit
        home = [job["folder"]]

        def planned(files, size):
            plan.update(files=files, size=size)
            self.events.put(("planned", row, size))
            try:
                free = shutil.disk_usage(home[0] if os.path.isdir(home[0]) else job["folder"]).free
            except OSError:
                return
            if size and free < size * 1.05:
                raise PostProcessingError(f"Not enough disk space: this needs {human_size(size)} and only "
                                          f"{human_size(free)} is free")

        def sorted_into(channel, folder, duration, channel_url, title):
            home[0] = folder
            self.events.put(("sorted", row, channel, folder, duration, channel_url, title))

        def progress(d):
            if stop.is_set():
                raise Stopped()
            name = d.get("filename") or ""
            if d["status"] == "downloading":
                got = d.get("downloaded_bytes") or 0
                self.limiter.wait(got - seen.get(name, got), stop)
                seen[name] = got
                now = d.get("elapsed") or 0
                if 0 <= now - last[0] < 0.25:
                    return
                last[0] = now
                part = d.get("total_bytes") or d.get("total_bytes_estimate")
                done = d.get("downloaded_bytes") or 0
                # Video and sound arrive as separate files; show them as one download.
                before = sum(finished.values())
                if plan["size"]:
                    total = max(plan["size"], before + (part or done))
                    if len(finished) + 1 >= plan["files"] and part:
                        total = before + part
                    percent = (before + done) * 100 / total
                else:
                    total = part if plan["files"] == 1 else None
                    percent = (len(finished) + done / part) * 100 / plan["files"] if part else None
                speed = d.get("speed")
                eta = (total - before - done) / speed if total and speed else d.get("eta")
                self.events.put(("progress", row, min(99.9, percent) if percent is not None else None,
                                 total, speed, eta))
            elif d["status"] == "finished":
                finished[name] = d.get("total_bytes") or d.get("downloaded_bytes") or 0
                if len(finished) >= plan["files"]:
                    self.events.put(("status", row, "Processing"))

        logger = QuietLogger()
        try:
            os.makedirs(job["folder"], exist_ok=True)
            options = self.base_options(logger)
            options.update(quality_options(job["quality"]))
            options.update({
                "paths": {"home": job["folder"]},
                # The quality is part of the name so two versions of a video never overwrite each other.
                "outtmpl": NAMES[chosen["names"]] + f" [%(id)s]{quality_label(job['quality'])}.%(ext)s",
                "buffersize": 64 * 1024,       # small steps keep the speed limit smooth
                "noresizebuffer": True,
                "windowsfilenames": True,
                "continuedl": True,
                "retries": 10,
                "fragment_retries": 10,
                "concurrent_fragment_downloads": 4,
                "progress_hooks": [progress],
            })
            if chosen["tag_audio"] and job["quality"].startswith("Audio"):
                options["writethumbnail"] = True
                options["postprocessors"] = [{"key": "FFmpegThumbnailsConvertor", "format": "jpg", "when": "before_dl"},
                                             *options["postprocessors"], {"key": "FFmpegMetadata"},
                                             {"key": "EmbedThumbnail"}]
            with yt_dlp.YoutubeDL(options) as ydl:
                ydl.add_post_processor(ChannelSorter(
                    job["url"], job["folder"], sorted_into, chosen["channel_folders"], chosen["shorts_folder"]),
                    when="pre_process")
                ydl.add_post_processor(SizeReader(planned), when="before_dl")
                info = ydl.extract_info(job["url"], download=True)
            self.clean_pieces(info)
            files = [d.get("filepath") for d in (info or {}).get("requested_downloads") or []]
            if files and files[0]:
                self.events.put(("file", row, files[0]))
            if not stop.is_set():
                self.save_extras(row, job, chosen, home[0], options["outtmpl"])
            self.events.put(("done", row, "Finished", ""))
        except BaseException as exc:
            if stop.is_set():
                self.events.put(("done", row, "Paused", ""))
            else:
                self.events.put(("done", row, "Failed", logger.last_error or str(exc) or repr(exc)))

    def save_extras(self, row, job, chosen, folder, outtmpl):
        """Subtitles, thumbnail and description. A problem here never fails the video itself."""
        if not (chosen["subtitles"] or chosen["thumbnail"] or chosen["description"]):
            return
        options = self.base_options(QuietLogger())
        options.update({
            "skip_download": True, "paths": {"home": folder}, "outtmpl": outtmpl, "windowsfilenames": True,
            "writethumbnail": chosen["thumbnail"], "writedescription": chosen["description"],
            "writesubtitles": chosen["subtitles"],
            "writeautomaticsub": chosen["subtitles"] and chosen["auto_subtitles"],
            "subtitleslangs": ["en", "en-orig", "en-US", "en-GB", "en-AU"], "subtitlesformat": "srt/vtt/best",
            "postprocessors": [{"key": "FFmpegSubtitlesConvertor", "format": "srt", "when": "before_dl"},
                               {"key": "FFmpegThumbnailsConvertor", "format": "jpg", "when": "before_dl"}],
        })
        try:
            with yt_dlp.YoutubeDL(options) as ydl:
                ydl.extract_info(job["url"], download=True)
        except Exception as exc:
            self.events.put(("message", f"{job['title'][:50]}: video saved, but not all the extras ({str(exc)[:90]})"))

    @staticmethod
    def clean_pieces(info):
        """Stopping a live-stream download can leave small pieces behind after it completes."""
        for item in (info or {}).get("requested_downloads") or []:
            if item.get("filepath"):
                stem = os.path.splitext(item["filepath"])[0]
                for piece in glob.glob(glob.escape(stem) + ".*part-Frag*"):
                    try:
                        os.remove(piece)
                    except OSError:
                        pass

    def poll_events(self):
        while True:
            try:
                event = self.events.get_nowait()
            except queue.Empty:
                break
            kind = event[0]
            if kind == "add_many":
                _, videos, quality, folder, from_list = event
                self.add_videos(videos, quality, folder, from_list)
            elif kind == "lookup_done":
                self.pending_lookups -= 1
                self.save_state()
                self.refresh_status()
                if not self.pending_lookups:
                    parts = []
                    if len(self.added) > 1:
                        parts.append(f"Added {len(self.added)}. Ctrl+Z to undo")
                    if self.skipped:
                        parts.append(f"Skipped {self.skipped} you already downloaded")
                    if self.added:
                        self.last_change = ("added", self.added)
                    if parts:
                        self.show_message(". ".join(parts))
                    self.added, self.skipped = [], 0
                if event[1]:
                    self.show_message(f"{len(event[1])} link(s) could not be read: {event[1][0][:160]}")
            elif kind == "progress":
                _, row, percent, total, speed, eta = event
                if row in self.jobs and row in self.threads:
                    self.set_status(row, "Downloading")
                    if percent is not None:
                        self.jobs[row]["percent"] = round(percent, 1)
                    self.tree.set(row, "size", human_size(total))
                    self.jobs[row]["bytes"] = total or 0
                    self.tree.set(row, "speed", human_size(speed) + "/s" if speed else "")
                    self.rates[row] = speed or 0
                    self.tree.set(row, "eta", human_time(eta))
            elif kind == "sorted":
                _, row, channel, folder, duration, channel_url, *title = event
                if row in self.jobs:
                    self.jobs[row].update(channel=channel, saved_in=folder)
                    self.jobs[row]["duration"] = duration or self.jobs[row].get("duration")
                    self.want_lengths(channel, channel_url)
                    if title and title[0]:
                        self.name_video(video_id(self.jobs[row]["url"]), title[0], channel)
                    self.tree.set(row, "channel", channel)
            elif kind == "planned":
                if event[1] in self.jobs and event[2]:
                    self.jobs[event[1]]["bytes"] = event[2]
                    self.learn(self.jobs[event[1]])
            elif kind == "lengths":
                for row, job in self.jobs.items():
                    if not job.get("duration") and video_id(job["url"]) in event[1]:
                        job["duration"] = event[1][video_id(job["url"])]
                self.show_estimates()
            elif kind == "thumb":
                self.thumb_images[event[1]] = as_image(event[2])
            elif kind == "channel":
                self.channels.handle(*event[1:])
            elif kind == "named":
                self.name_video(*event[1:])
            elif kind == "more":
                self.more_videos(event[1], event[2])
            elif kind == "ended":
                batch = event[1]
                batch["done"] = True
                if batch["choose"] and not batch["shown"] and batch["videos"]:     # a list of one
                    self.add_found(batch, batch["videos"])
                if self.picker and self.picker.batch is batch:
                    self.picker.loaded()
            elif kind == "remote":
                if event[1] == "quit":
                    self.close()
                    return
                if event[1] == "show":
                    self.show_window()
                elif event[1] == "toggle":
                    self.toggle_queue()
            elif kind == "file":
                if event[1] in self.jobs:
                    self.jobs[event[1]]["file"] = event[2]
            elif kind == "status":
                if event[1] in self.jobs and event[1] in self.threads:
                    self.set_status(event[1], event[2])
            elif kind == "done":
                self.finish_job(*event[1:])
            elif kind == "message":
                self.show_message(event[1])
            elif kind == "updated":
                self.update_btn.configure(state="normal")
                self.status.set(event[1])
        if not self.closing:
            if self.picker is None or not self.picker.window.winfo_exists():
                self.picker = None
            if self.rates:
                self.refresh_status()
            self.redraw_bars()
            self.root.after(100, self.poll_events)

    def finish_job(self, row, status, error):
        self.threads.pop(row, None)
        self.stops.pop(row, None)
        self.busy.pop(row, None)
        self.rates.pop(row, None)
        job = self.jobs.get(row)
        if job:
            if job.pop("requeue", False) and status == "Paused":
                status = "Queued"
            job["error"] = error
            job.pop("forced", None)
            if status == "Failed" and BOT_CHECK.search(error):
                status = "Queued"
                self.take_a_break()
            elif status == "Failed" and self.options["retry"].get() and not PERMANENT.search(error) \
                    and job.get("tries", 0) < 3:
                job["tries"] = job.get("tries", 0) + 1
                job["retry_at"] = time.time() + 20 * 3 ** (job["tries"] - 1)      # 20 s, 1 min, 3 min
                status = "Queued"
            self.set_status(row, status)
            if job.get("retry_at", 0) > time.time():
                self.tree.set(row, "status", "Retrying soon")
            self.tree.set(row, "speed", "")
            self.tree.set(row, "eta", "")
            if status == "Finished":
                self.show_finished(row)
                self.remember_download(job)
            if status in DONE:
                self.move_to_done(row)
                self.top_done = row
            if status == "Finished" and self.options["clear"].get() == CLEAR_FINISHED[1]:
                self.forget(row)
        self.save_state()
        self.pump()
        if status in ("Finished", "Failed") and self.running and not self.threads and not self.pending_lookups \
                and not any(j["status"] in UNFINISHED for j in self.jobs.values()):
            self.all_done()

    # ---------- when everything has finished ----------
    def all_done(self):
        failed = sum(j["status"] == "Failed" for j in self.jobs.values())
        action = self.when_done.get()
        if self.options["notify"].get() and action == WHEN_DONE[0]:
            self.notify("All downloads have finished" + (f", {failed} failed" if failed else ""))
        if action != WHEN_DONE[0]:
            self.start_countdown(action, 60)

    def notify(self, text, page=None):
        """A small note in the corner of the screen. Clicking it brings TubeQueue forward."""
        if self.bubble and self.bubble.winfo_exists():
            self.bubble.destroy()
        bubble = self.bubble = tk.Toplevel(self.root)
        bubble.overrideredirect(True)
        bubble.attributes("-topmost", True)
        label = tk.Label(bubble, text=f"TubeQueue\n{text}", justify="left", background="#23a34a", foreground="#ffffff",
                         padx=int(18 * self.scale), pady=int(12 * self.scale), font="TkDefaultFont")
        label.pack()
        bubble.update_idletasks()
        edge = int(24 * self.scale)
        bubble.geometry(f"+{bubble.winfo_screenwidth() - bubble.winfo_reqwidth() - edge}"
                        f"+{bubble.winfo_screenheight() - bubble.winfo_reqheight() - edge * 3}")
        label.bind("<Button-1>", lambda e: (bubble.destroy(), self.show_window(), page and self.open_page(page)))
        bubble.after(8000, bubble.destroy)

    def start_countdown(self, action, seconds):
        """Always leave time to cancel."""
        window = self.countdown = tk.Toplevel(self.root)
        window.title("TubeQueue")
        window.resizable(False, False)
        window.attributes("-topmost", True)
        frame = ttk.Frame(window, padding=int(22 * self.scale))
        frame.pack()
        text = tk.StringVar()
        ttk.Label(frame, textvariable=text).pack()
        ttk.Button(frame, text="Cancel", command=window.destroy).pack(pady=(int(14 * self.scale), 0))
        window.configure(background=self.root.cget("background"))
        self.colour_title_bar(window)
        doing = {WHEN_DONE[1]: "TubeQueue will close", WHEN_DONE[2]: "Your PC will go to sleep",
                 WHEN_DONE[3]: "Your PC will shut down"}[action]

        def count(left):
            if not window.winfo_exists():
                return
            if any(j["status"] in ACTIVE for j in self.jobs.values()) or self.pending_lookups:
                window.destroy()              # something new was added
            elif left <= 0:
                window.destroy()
                self.when_done.set(WHEN_DONE[0])
                self.do_action(action)
            else:
                text.set(f"All downloads have finished. {doing} in {left} seconds.")
                window.after(1000, count, left - 1)
        count(seconds)

    def do_action(self, action):
        if action == WHEN_DONE[1]:
            self.close()
        elif sys.platform == "win32" and action == WHEN_DONE[2]:
            import ctypes
            threading.Thread(target=ctypes.windll.powrprof.SetSuspendState, args=(0, 0, 0), daemon=True).start()
        elif sys.platform == "win32" and action == WHEN_DONE[3]:
            self.close()
            subprocess.Popen(["shutdown", "/s", "/t", "0"], creationflags=subprocess.CREATE_NO_WINDOW)

    # ---------- history ----------
    @staticmethod
    def history_key(url, quality):
        match = VIDEO_ID_RE.search(url)
        return (match.group(1) if match else url) + (" audio" if quality.startswith("Audio") else " video")

    def load_history(self):
        try:
            return set(HISTORY_FILE.read_text(encoding="utf-8").splitlines())
        except (OSError, ValueError):
            return set()

    def remember_download(self, job):
        key = self.history_key(job["url"], job["quality"])
        self.channels.drop([video_id(job["url"])])
        if key not in self.history:
            self.history.add(key)
            try:
                STATE_DIR.mkdir(parents=True, exist_ok=True)
                with open(HISTORY_FILE, "a", encoding="utf-8") as file:
                    file.write(key + "\n")
            except OSError:
                pass

    def clear_history(self):
        if messagebox.askyesno(APP, "Forget which videos you've downloaded? Your files aren't touched, but adding a "
                                    "channel again will download everything again.", parent=self.settings_window):
            self.history.clear()
            try:
                HISTORY_FILE.unlink(missing_ok=True)
            except OSError:
                pass

    def set_status(self, row, status):
        again = self.jobs[row]["status"] in DONE and status not in DONE
        self.jobs[row]["status"] = status
        self.tree.set(row, "status", status)
        self.tree.item(row, tags=(status,))
        if again:                        # back to waiting, so back above the finished ones
            if row == self.top_done:
                self.top_done = "?"
            self.move_to_done(row)

    def show_message(self, text):
        self.message_until = time.time() + 15
        self.status.set(text)

    def refresh_title(self):
        """Progress in the title shows on the taskbar too."""
        active = [self.jobs[row] for row in self.threads if row in self.jobs]
        title = APP
        if active:
            average = sum(job.get("percent") or 0 for job in active) / len(active)
            title = f"{average:.0f}%  \u00b7  {len(active)} downloading  \u00b7  {APP}"
        if title != self.root.title():
            self.root.title(title)
            if self.tray:
                try:
                    self.tray.title = title[:120]
                except Exception:
                    pass

    def refresh_status(self):
        self.refresh_title()
        if self.pending_lookups or time.time() < self.message_until:
            return
        counts = {}
        for job in self.jobs.values():
            key = "Downloading" if job["status"] in ACTIVE else job["status"]
            counts[key] = counts.get(key, 0) + 1
        parts = []
        for name in ("Downloading", "Queued", "Paused", "Finished", "Failed"):
            if counts.get(name):
                speed = human_size(sum(self.rates.values())) if name == "Downloading" else ""
                parts.append(f"{counts[name]} {name.lower()}" + (f" at {speed}/s" if speed else ""))
        text = ", ".join(parts)
        left, unknown = self.work_left()
        if left and counts.get("Queued"):
            text += f". About {human_size(left)} to go"
            if self.average:
                text += f", {human_span(left / self.average)}"
        if counts.get("Queued") and self.running and not self.allowed_now():
            text += f". Waiting until {self.options['from'].get()} (schedule)."
        elif self.blocked:
            text = (f"YouTube wants proof this isn't a bot, so I stopped. {counts.get('Queued', 0)} still queued. "
                    "Try again in a few hours.")
        elif counts.get("Queued") and not self.running:
            text += ". Click Start queue to begin."
        elif self.running and self.jobs and not any(j["status"] in UNFINISHED for j in self.jobs.values()):
            text += ". New links will start by themselves."
        if text != self.status.get():
            self.status.set(text or "Ready")

    # ---------- buttons ----------
    def select_all_or_none(self):
        rows = self.tree.get_children()
        self.tree.selection_set(() if len(self.tree.selection()) == len(rows) else rows)
        self.tree.focus_set()
        self.redraw_bars()

    def pause_selected(self):
        for row in self.tree.selection():
            if row in self.stops:
                self.jobs[row].pop("requeue", None)
                self.stops[row].set()
            elif self.jobs[row]["status"] == "Queued":
                self.set_status(row, "Paused")
        self.refresh_status()

    def resume_selected(self):
        for row in self.tree.selection():
            if row in self.stops and self.stops[row].is_set():
                self.jobs[row]["requeue"] = True          # still pausing: start again once it has stopped
            elif self.jobs[row]["status"] in ("Paused", "Failed"):
                self.jobs[row].update(error="", tries=0, retry_at=0)
                self.set_status(row, "Queued")
        if not self.running:
            self.toggle_queue()
        else:
            self.pump()

    def download_now(self):
        """Start the selected videos at once, whatever the queue, the limit or the schedule say."""
        for row in self.tree.selection():
            job = self.jobs[row]
            if job["status"] in ("Queued", "Paused", "Failed") and row not in self.threads:
                job.update(error="", tries=0, retry_at=0, forced=True)
                if not self.try_start(row):
                    job.pop("forced", None)
        self.refresh_status()

    def retry_failed(self):
        for row, job in self.jobs.items():
            if job["status"] == "Failed":
                job.update(error="", tries=0, retry_at=0)
                self.set_status(row, "Queued")
        self.start_queue()
        self.pump()

    def move_selected(self, where):
        """Reorder waiting videos. Active ones always stay at the top."""
        rows = [row for row in self.tree.selection() if row not in self.threads]
        rows.sort(key=self.tree.index)
        first = len(self.threads)
        if where == "top":
            for place, row in enumerate(rows):
                self.tree.move(row, "", first + place)
        elif where == "bottom":
            for row in rows:
                if self.jobs[row]["status"] in DONE:
                    self.tree.move(row, "", "end")
                else:
                    self.move_to_done(row)
        elif where == "up":
            for place, row in enumerate(rows):
                self.tree.move(row, "", max(first + place, self.tree.index(row) - 1))
        else:
            last = len(self.tree.get_children()) - 1
            for place, row in enumerate(reversed(rows)):
                self.tree.move(row, "", min(last - place, self.tree.index(row) + 1))
        if rows:
            self.tree.see(rows[0])
        self.sorted, self.top_done = None, "?"
        self.show_sort()
        self.save_state()
        self.redraw_bars()

    def change_quality(self, quality):
        changed = busy = 0
        for row in self.tree.selection():
            job = self.jobs[row]
            key = self.job_key(job["url"], quality, job["folder"])
            if row in self.threads or job["status"] == "Finished":
                busy += 1
            elif key not in self.known:
                self.known.discard(self.job_key(job["url"], job["quality"], job["folder"]))
                self.known.add(key)
                job.update(quality=quality, percent=None, file="", bytes=None)
                self.tree.set(row, "quality", quality)
                for column in ("size", "speed", "eta"):
                    self.tree.set(row, column, "")
                self.show_estimate(row)
                changed += 1
        self.show_message(f"Changed {changed} to {quality}"
                          + (f". {busy} already started or finished, so left alone." if busy else ""))
        self.save_state()
        self.redraw_bars()

    def find(self, _event=None):
        words = self.search.get().lower().split()
        rows = [row for row, job in self.jobs.items()
                if words and all(word in f"{job['title']} {job['channel']} {job['status']}".lower() for word in words)]
        rows.sort(key=self.tree.index)
        self.tree.selection_set(rows)
        if rows:
            self.tree.see(rows[0])
        if words:
            self.show_message(f"{len(rows)} found and selected" if rows else "Nothing found")

    def paste_links(self, event):
        if event.widget.winfo_class() in ("Text", "TEntry", "Entry"):
            return
        try:
            self.last_clip = self.root.clipboard_get()
        except tk.TclError:
            return
        urls = find_links(self.last_clip)
        if self.page == "channels" and urls and all(CHANNEL_RE.match(url) for url in urls):
            self.channels.follow(urls)
            return
        if urls and self.lookup(urls) and self.auto_start.get():
            self.start_queue()

    def remember_removed(self, rows):
        rows = sorted(rows, key=self.tree.index)
        if rows:
            self.last_change = ("removed", [(self.tree.index(row), dict(self.jobs[row])) for row in rows])
            self.show_message(f"Removed {len(rows)} from the list. Ctrl+Z to undo")

    def remove_selected(self):
        self.remember_removed(self.tree.selection())
        for row in self.tree.selection():
            if row in self.stops:
                self.stops[row].set()
            self.forget(row)
        self.save_state()
        self.refresh_status()

    def forget(self, row):
        job = self.jobs.pop(row)
        self.thumb_rows.pop(row, None)
        self.known.discard(self.job_key(job["url"], job["quality"], job["folder"]))
        self.tree.delete(row)

    def clear_finished_button(self):
        self.remember_removed([row for row, job in self.jobs.items() if job["status"] == "Finished"])
        self.clear_finished()

    def clear_finished(self):
        for row in [r for r, j in self.jobs.items() if j["status"] == "Finished"]:
            self.forget(row)
        self.save_state()
        self.refresh_status()

    @staticmethod
    def find_file(job):
        """The finished file on disk, or None if it was moved, renamed or deleted."""
        if job.get("file") and os.path.isfile(job["file"]):
            return job["file"]
        match = VIDEO_ID_RE.search(job["url"])      # downloads made before file names were remembered
        if match and job.get("saved_in"):
            ending = f"[{match.group(1)}]{quality_label(job['quality'])}"
            for path in glob.glob(os.path.join(glob.escape(job["saved_in"]), f"*{glob.escape(ending)}.*")):
                if os.path.splitext(path)[1].lower() in MEDIA_TYPES:
                    return path
        return None

    def double_click(self, event):
        row = self.tree.identify_row(event.y)
        if row and self.tree.identify_region(event.x, event.y) in ("cell", "tree"):
            self.open_video(row)

    def right_click(self, event):
        row = self.tree.identify_row(event.y)
        if not row:
            return
        if row not in self.tree.selection():
            self.tree.selection_set(row)
        self.tree.focus(row)
        job = self.jobs[row]
        finished = "normal" if job["status"] == "Finished" else "disabled"
        self.menu.delete(0, "end")
        self.menu.add_command(label="Open video", state=finished, command=lambda: self.open_video(row))
        self.menu.add_command(label="Show in folder", state="normal" if job["saved_in"] else "disabled",
                              command=lambda: self.show_in_folder(row))
        many = len(self.tree.selection()) > 1
        self.menu.add_command(label="Copy links" if many else "Copy link", command=self.copy_links)
        self.menu.add_command(label="Open on YouTube", command=lambda: webbrowser.open(job["url"]))
        if YOUTUBE_RE.match(job["url"]) and not self.channels.has_name(job["channel"]):
            self.menu.add_command(label=f"Follow {job['channel'][:40] or 'this channel'}",
                                  command=lambda: self.channels.follow([job["url"]]))
        self.menu.add_separator()
        self.menu.add_command(label="Download now", command=self.download_now)
        self.menu.add_cascade(label="Move", menu=self.move_menu)
        waiting = [self.jobs[r] for r in self.tree.selection()
                   if r not in self.threads and self.jobs[r]["status"] != "Finished"]
        for place, quality in enumerate(QUALITIES):
            sizes = [self.estimate(j["url"], j.get("duration"), quality, j["channel"]) for j in waiting]
            total = sum(size for size in sizes if size)
            self.quality_menu.entryconfigure(place, label=quality + (f"    about {human_size(total)}" if total else ""))
        self.menu.add_cascade(label="Change quality", menu=self.quality_menu)
        self.menu.add_separator()
        if job["status"] == "Failed":
            self.menu.add_command(label="Show error", command=lambda: self.open_video(row))
        self.menu.add_command(label="Pause", command=self.pause_selected)
        self.menu.add_command(label="Resume / retry", command=self.resume_selected)
        if any(j["status"] == "Failed" for j in self.jobs.values()):
            self.menu.add_command(label="Retry all failed", command=self.retry_failed)
        self.menu.add_command(label="Remove from list", command=self.remove_selected)
        try:
            self.menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.menu.grab_release()

    def open_video(self, row):
        job = self.jobs.get(row)
        if not job:
            return
        if job["status"] == "Failed":
            messagebox.showerror(APP, (job["error"] or "This download failed. Use Resume / retry.")[:1500])
        elif job["status"] != "Finished":
            self.status.set("That video hasn't finished downloading yet")
        else:
            path = self.find_file(job)
            if path:
                self.open_path(path)
            else:
                messagebox.showinfo(APP, "That file isn't there any more. It may have been moved, renamed or deleted.")

    def show_in_folder(self, row):
        job = self.jobs.get(row)
        if not job:
            return
        path = self.find_file(job)
        if path and sys.platform == "win32":
            # Opens the folder with the file already selected.
            subprocess.Popen(f'explorer /select,"{os.path.normpath(path)}"')
        elif os.path.isdir(job["saved_in"]):
            self.open_path(job["saved_in"])
        else:
            messagebox.showinfo(APP, "That folder isn't there any more.")

    def open_path(self, path):
        try:
            if sys.platform == "win32":
                os.startfile(path)
            else:
                subprocess.Popen(["xdg-open", path])
        except OSError as exc:
            messagebox.showerror(APP, f"Windows couldn't open it:\n{exc}")

    def copy_links(self):
        links = [self.jobs[row]["url"] for row in self.tree.selection()]
        self.last_clip = "\n".join(links)          # so the copied-links watcher doesn't add them again
        self.root.clipboard_clear()
        self.root.clipboard_append(self.last_clip)

    def browse(self):
        chosen = filedialog.askdirectory(initialdir=self.folder.get())
        if chosen:
            self.folder.set(os.path.normpath(chosen))

    def open_folder(self):
        selected = self.tree.selection()
        job = self.jobs[selected[0]] if selected else {}
        folder = job.get("saved_in") or job.get("folder") or self.folder.get().strip() or str(DEFAULT_FOLDER)
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError as exc:
            messagebox.showerror(APP, f"Can't open that folder:\n{exc}")
            return
        self.open_path(folder)

    def check_engine_age(self):
        try:
            parts = [int(n) for n in yt_dlp.version.__version__.split(".")[:3]]
            days = (datetime.date.today() - datetime.date(*parts)).days
        except (ValueError, TypeError, AttributeError):
            return
        if days > 45:
            self.show_message(f"The download engine is {days} days old. If downloads fail, click Update engine.")

    def update_engine(self):
        """YouTube changes often, and a newer yt-dlp is the usual fix."""
        self.update_btn.configure(state="disabled")
        self.status.set("Updating yt-dlp...")

        def work():
            python = sys.executable
            if python.lower().endswith("pythonw.exe"):
                python = python[:-5] + ".exe"
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            try:
                result = subprocess.run([python, "-m", "pip", "install", "-U", "yt-dlp[default]", "deno"],
                                        capture_output=True, text=True, creationflags=flags)
                ok = result.returncode == 0
            except OSError:
                ok = False
            self.events.put(("updated", "Engine updated. Restart TubeQueue to use it." if ok
                             else "Update failed. Check your internet connection and try again."))
        threading.Thread(target=work, daemon=True).start()

    # ---------- saving ----------
    def load_state(self):
        try:
            data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def save_state(self):
        data = {"layout": 2, "newest_first": True, "thumb_column": True, "learned": self.learned, "average": self.average,
                "told_about_tray": self.told_about_tray, "bars": True, "running": self.running, "auto_start": self.auto_start.get(),
                "options": {name: var.get() for name, var in self.options.items()},
                "columns": {k: round(w / self.scale, 3) for k, w in self.widths().items()},
                "window": {"maximised": "zoomed" in (self.root.state(), self.last_state) and self.root.state() != "normal",
                           "size": [round(n / self.scale, 2) for n in self.normal_size],
                           "place": self.normal_place},
                "folders": self.recent_folders,
                "dark": self.dark.get(), "folder": self.folder.get(), "quality": self.quality.get(), "parallel": self.parallel.get(),
                "watch": self.watch.get(), "limit": self.limit.get(), "whole_list": self.whole_list.get(),
                "tabs": [key for key in TABS if self.tabs[key].get()],
                "jobs": [{k: self.jobs[r][k] for k in ("url", "title", "quality", "folder", "status", "channel", "saved_in", "file", "percent",
                                                         "duration")}
                         for r in self.tree.get_children()]}
        try:
            STATE_DIR.mkdir(parents=True, exist_ok=True)
            temp = STATE_FILE.with_suffix(".tmp")
            temp.write_text(json.dumps(data, indent=1), encoding="utf-8")
            os.replace(temp, STATE_FILE)
        except OSError:
            pass

    def close(self):
        self.closing = True
        self.save_state()
        for stop in self.stops.values():
            stop.set()
        if self.tray:
            try:
                self.tray.stop()
            except Exception:
                pass
        self.root.destroy()


class Picker:
    """Choose which videos to take from a channel or playlist."""
    COLUMNS = (("pick", "", 44, "center"), ("title", "Title", 400, "w"), ("kind", "Type", 70, "w"),
               ("length", "Length", 75, "e"), ("when", "Uploaded", 110, "e"), ("size", "About", 90, "e"))

    def __init__(self, app, batch):
        self.app, self.batch, self.folder, self.videos = app, batch, batch["folder"], []
        self.ticked, self.shown, self.last, self.sorted = set(), {}, None, None
        self.wanted = None               # "Newest 25" or "Tick all" also covers videos still to load
        scale, c = app.scale, app.colours
        window = self.window = tk.Toplevel(app.root)
        window.withdraw()
        window.title(f"Choose videos: {batch['name']}"[:120])
        window.transient(app.root)
        window.configure(background=c["bg"])
        window.protocol("WM_DELETE_WINDOW", self.cancel)

        top = ttk.Frame(window, padding=(14, 14, 14, 8))
        top.pack(fill="x")
        ttk.Button(top, text="Newest 10", command=lambda: self.tick_newest(10)).pack(side="left")
        ttk.Button(top, text="Newest 25", command=lambda: self.tick_newest(25)).pack(side="left", padx=(6, 0))
        ttk.Button(top, text="Tick all", command=lambda: self.tick_newest(None)).pack(side="left", padx=(6, 0))
        ttk.Button(top, text="Untick all", command=self.untick).pack(side="left", padx=(6, 0))
        self.words, self.kind = tk.StringVar(), tk.StringVar(value="Everything")
        find = ttk.Entry(top, textvariable=self.words, width=22)
        find.pack(side="right")
        ttk.Label(top, text="Find").pack(side="right", padx=(12, 8))
        self.kind_box = ttk.Combobox(top, textvariable=self.kind, values=["Everything"], state="readonly", width=11)
        self.kind_box.pack(side="right")
        combos = [self.kind_box]
        self.words.trace_add("write", lambda *_: self.refill())
        self.kind.trace_add("write", lambda *_: self.refill())

        foot = ttk.Frame(window, padding=(14, 8, 14, 14))
        foot.pack(side="bottom", fill="x")
        self.add = ttk.Button(foot, style="Accent.TButton", command=self.finish)
        self.add.pack(side="right")
        ttk.Button(foot, text="Cancel", command=self.cancel).pack(side="right", padx=(0, 6))
        self.quality = tk.StringVar(value=batch["quality"])
        ttk.Label(foot, text="Quality").pack(side="left", padx=(0, 8))
        box = ttk.Combobox(foot, textvariable=self.quality, values=QUALITIES, state="readonly", width=18)
        box.pack(side="left")
        combos.append(box)
        self.quality.trace_add("write", lambda *_: self.update_sizes())
        self.summary = tk.StringVar()
        ttk.Label(foot, textvariable=self.summary).pack(side="left", padx=(14, 0))

        mid = ttk.Frame(window, padding=(14, 0))
        mid.pack(fill="both", expand=True)
        mid.rowconfigure(0, weight=1)
        mid.columnconfigure(0, weight=1)
        tree = self.tree = ttk.Treeview(mid, columns=[col[0] for col in self.COLUMNS], selectmode="none",
                                        show="tree headings" if app.thumbs_on() else "headings")
        tree.column("#0", width=app.thumb_size[0] + round(12 * scale), stretch=False)
        for key, text, width, anchor in self.COLUMNS:
            tree.heading(key, text=text, anchor=anchor, command=lambda k=key: self.sort_by(k))
            tree.column(key, width=round(width * scale), anchor=anchor, stretch=key == "title")
        scroll = ttk.Scrollbar(mid, command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        tree.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")
        tree.tag_configure("on", background=c["picked"])
        tree.tag_configure("had", foreground=c["muted"])
        tree.bind("<ButtonPress-1>", self.click)
        tree.bind("<space>", lambda e: (setattr(self, "wanted", None), self.toggle([tree.focus()])))
        window.bind("<Escape>", lambda e: self.cancel())
        window.bind("<Return>", lambda e: self.finish())
        window.bind("<Control-f>", lambda e: find.focus_set())

        self.extend(list(batch["videos"]))
        app.combos += combos
        app.apply_theme()
        app.colour_title_bar(window)
        width = min(round(960 * scale), window.winfo_screenwidth() - 60)
        height = min(round(640 * scale), window.winfo_screenheight() - 120)
        x = app.root.winfo_rootx() + (app.root.winfo_width() - width) // 2
        y = app.root.winfo_rooty() + (app.root.winfo_height() - height) // 3
        window.geometry(f"{width}x{height}+{x}+{max(y, app.root.winfo_rooty() - 20)}")
        window.minsize(round(720 * scale), round(380 * scale))
        window.deiconify()
        window.lift()
        tree.focus_set()
        self.paint()

    def extend(self, videos):
        """Add videos to the list, as more of the channel loads."""
        app, quality = self.app, self.quality.get()
        for video in videos:
            place = len(self.videos)
            self.videos.append(video)
            video["had"] = app.options["skip_done"].get() and app.history_key(video["url"], quality) in app.history
            when = ""
            if video["when"]:
                day = datetime.datetime.fromtimestamp(video["when"])
                when = day.strftime("%d %b %Y").lstrip("0")
                if (datetime.datetime.now() - day).days > 60:       # YouTube only says "5 months ago"
                    when = day.strftime("%b %Y")
            size = self.guess(video, quality)
            self.tree.insert("", "end", iid=str(place), image=app.blank, tags=("had",) if video["had"] else (), values=(
                "\u2610", video["title"] + ("   (already downloaded)" if video["had"] else ""), video["kind"],
                human_time(video["duration"]) if video["duration"] else "", when,
                f"\u2248 {human_size(size)}" if size else ""))
        names = {"Video": "Videos", "Short": "Shorts", "Live": "Live"}
        have = {video["kind"] for video in self.videos}
        self.kind_box.configure(values=["Everything"] + [names[kind] for kind in names if kind in have])
        self.refill()
        if self.wanted:
            self.tick_newest(None if self.wanted == "all" else self.wanted)
        self.count()

    def loaded(self):
        self.count()

    def name_video(self, video, title):
        for row, item in enumerate(self.videos):
            if video_id(item["url"]) == video and NAMELESS.match(item["title"]):
                item["title"] = title
                self.tree.set(str(row), "title", title + ("   (already downloaded)" if item["had"] else ""))

    def paint(self):
        if not self.window.winfo_exists():
            return
        step = max(8, round(20 * self.app.scale))
        rows = dict.fromkeys(self.tree.identify_row(y) for y in range(0, self.tree.winfo_height(), step))
        for row in rows:
            if row and NAMELESS.match(self.videos[int(row)]["title"]):
                self.app.names.ask(video_id(self.videos[int(row)]["url"]))
        if self.app.thumbs_on():
            self.app.paint_thumbs(self.tree, [(row, self.videos[int(row)]["url"]) for row in rows if row], self.shown)
        self.window.after(150, self.paint)

    def guess(self, video, quality):
        return self.app.estimate(video["url"], video["duration"], quality, video["channel"]) or 0

    def mark(self, rows):
        for row in rows:
            on = row in self.ticked
            tags = (["on"] if on else []) + (["had"] if self.videos[int(row)]["had"] else [])
            self.tree.item(row, tags=tags)
            self.tree.set(row, "pick", "\u2611" if on else "\u2610")
        self.count()

    def count(self):
        videos, quality = [self.videos[int(row)] for row in self.ticked], self.quality.get()
        loading = "" if self.batch["done"] else f"Still loading, {len(self.videos)} so far. "
        self.add.configure(text=f"Add {len(videos)} video{'' if len(videos) == 1 else 's'}" if videos else "Add",
                           state="normal" if videos else "disabled")
        if not videos:
            self.summary.set(loading + "Tick the ones you want." if loading
                             else f"{len(self.videos)} videos. Tick the ones you want.")
            return
        size = sum(self.guess(video, quality) for video in videos)
        text = f"About {human_size(size)}" if size else ""
        if size and self.app.average:
            text += f", {human_span(size / self.app.average)} at your usual speed"
        lower = sum(self.guess(video, "720p") for video in videos)
        if size and quality in QUALITIES[:4] and lower < size * 0.8:
            text += f". 720p: about {human_size(lower)}"
        self.summary.set(loading + text)

    def update_sizes(self):
        for row, video in enumerate(self.videos):
            size = self.guess(video, self.quality.get())
            self.tree.set(str(row), "size", f"\u2248 {human_size(size)}" if size else "")
        self.count()

    def toggle(self, rows, on=None):
        rows = [row for row in rows if row]
        for row in rows:
            if row in self.ticked if on is None else not on:
                self.ticked.discard(row)
            else:
                self.ticked.add(row)
        self.mark(rows)

    def click(self, event):
        row = self.tree.identify_row(event.y)
        if not row or self.tree.identify_region(event.x, event.y) not in ("cell", "tree"):
            return None
        rows = list(self.tree.get_children())
        if event.state & 1 and self.last in rows:         # Shift: everything from the last one clicked
            first, second = sorted((rows.index(self.last), rows.index(row)))
            self.toggle(rows[first:second + 1], self.last in self.ticked)
        else:
            self.toggle([row])
            self.last = row
        self.wanted = None
        self.tree.focus(row)
        self.tree.focus_set()
        return "break"

    def tick_newest(self, number):
        """Tick from the top of what is listed, leaving out what you already have."""
        rows = [row for row in self.tree.get_children() if not self.videos[int(row)]["had"]]
        if number is not None:
            self.untick()
            rows = sorted(rows, key=self.natural)[:number]         # channels list the newest first
        self.wanted = number or "all"
        self.toggle(rows, True)

    def untick(self):
        self.wanted = None
        rows = list(self.ticked)
        self.ticked.clear()
        self.mark(rows)

    def filter(self):
        """A test for what Find and the type box currently let through."""
        words, kind = self.words.get().lower().split(), self.kind.get().rstrip("s")
        return lambda video: (kind in ("Everything", video["kind"])
                              and all(word in video["title"].lower() for word in words))

    def refill(self):
        fits, place = self.filter(), 0
        for row in self.order():
            if fits(self.videos[int(row)]):
                self.tree.reattach(row, "", place)
                place += 1
            else:
                self.tree.detach(row)

    def natural(self, row):
        """YouTube's own order, videos before Shorts, however the pages happened to arrive."""
        return ("Video", "Short", "Live").index(self.videos[int(row)]["kind"]), int(row)

    def order(self):
        rows = sorted((str(place) for place in range(len(self.videos))), key=self.natural)
        if self.sorted:
            key, backwards = self.sorted
            value = {"pick": lambda r: r not in self.ticked, "title": lambda r: self.videos[int(r)]["title"].lower(),
                     "kind": lambda r: self.videos[int(r)]["kind"], "length": lambda r: self.videos[int(r)]["duration"] or 0,
                     "when": lambda r: self.videos[int(r)]["when"] or 0,
                     "size": lambda r: self.guess(self.videos[int(r)], self.quality.get())}[key]
            rows.sort(key=value, reverse=backwards)
        return rows

    def sort_by(self, key):
        self.sorted = (key, self.sorted == (key, False))
        for name, text, _, _ in self.COLUMNS:
            arrow = "" if name != key else "  \u25bc" if self.sorted[1] else "  \u25b2"
            self.tree.heading(name, text=text + arrow)
        self.refill()

    def leave(self):
        if self.batch["choose"]:
            self.batch["closed"] = True
            self.batch["stop"].set()     # no need to read the rest
        self.window.destroy()
        self.app.picker = None
        self.app.root.after(50, self.app.next_choice)

    def cancel(self):
        self.leave()
        self.app.show_message("Nothing added")

    def finish(self):
        videos = [self.videos[int(row)] for row in sorted(self.ticked, key=self.natural)]
        if videos:
            quality = self.quality.get()
            if self.wanted == "all" and not self.batch["done"]:       # the rest is still on its way
                self.batch.update(choose=False, quality=quality, accept=self.filter())
            self.leave()
            self.app.chosen(videos, quality, self.folder)


def time_ago(when):
    """How long ago, as precisely as YouTube says."""
    if not when:
        return ""
    then, now = datetime.datetime.fromtimestamp(when), datetime.datetime.now()
    seconds, days = (now - then).total_seconds(), (now.date() - then.date()).days
    if seconds < 3600:
        return f"{max(1, round(seconds / 60))} min ago"
    if days < 1 or seconds < 12 * 3600:
        hours = round(seconds / 3600)
        return f"{hours} hour{'' if hours == 1 else 's'} ago"
    if days == 1:
        return "Yesterday"
    return then.strftime("%d %b" if days < 300 else "%b %Y").lstrip("0")


class Cards(tk.Canvas):
    """A scrolling list that draws only the rows on screen, each one however it likes."""

    def __init__(self, parent, app, tall, draw, click, menu):
        super().__init__(parent, highlightthickness=1, borderwidth=0, takefocus=True, width=10, height=10)
        self.app, self.draw, self.clicked, self.menu = app, draw, click, menu
        self.tall, self.items, self.top, self.hover, self.at, self.job = tall, [], 0, None, 0, None
        self.message, self.keys = "", False
        self.scroll = ttk.Scrollbar(parent, command=self.moved)
        self.bind("<Configure>", lambda e: self.paint())
        self.bind("<Motion>", lambda e: self.point(self.row_at(e.y)))
        self.bind("<Leave>", lambda e: self.point(None))
        self.bind("<ButtonPress-1>", self.press)
        self.bind("<Button-3>", self.right_press)
        self.bind("<MouseWheel>", lambda e: self.shift(-e.delta / 120 * self.tall))
        self.bind("<Button-4>", lambda e: self.shift(-self.tall))
        self.bind("<Button-5>", lambda e: self.shift(self.tall))
        self.bind("<Up>", lambda e: self.step(-1))
        self.bind("<Down>", lambda e: self.step(1))
        for key in ("<space>", "<Return>"):
            self.bind(key, lambda e: self.items and self.clicked(self.at, False))
        for event in ("<FocusIn>", "<FocusOut>"):
            self.bind(event, lambda e: self.paint(), add="+")

    def show(self, items, message=""):
        self.items, self.message = items, message
        self.at = max(0, min(self.at, len(items) - 1))
        self.paint()

    def row_at(self, y):
        row = int((y + self.top) // self.tall)
        return row if 0 <= row < len(self.items) else None

    def press(self, event):
        self.focus_set()
        row = self.row_at(event.y)
        if row is not None:
            self.at = row
            self.clicked(row, bool(event.state & 1))

    def right_press(self, event):
        row = self.row_at(event.y)
        if row is not None:
            self.menu(row, event)

    def point(self, row):
        if row != self.hover:
            self.hover = row
            self.paint()

    def step(self, by):
        if self.items:
            self.at = max(0, min(len(self.items) - 1, self.at + by))
            low, high = (self.at + 1) * self.tall - self.winfo_height(), self.at * self.tall
            self.top = min(max(self.top, low), high)
            self.paint()

    def shift(self, by):
        self.top += by
        self.paint()

    def moved(self, how, amount, unit=None):
        if how == "moveto":
            self.top = float(amount) * len(self.items) * self.tall
        else:
            self.top += int(amount) * (self.tall if unit == "units" else self.winfo_height())
        self.paint()

    def paint(self):
        if self.job is None:
            self.job = self.after_idle(self.paint_now)

    def paint_now(self):
        self.job = None
        c, wide, high = self.app.colours, self.winfo_width(), self.winfo_height()
        total = len(self.items) * self.tall
        self.top = max(0, min(self.top, total - high + 2))
        self.delete("all")
        self.configure(background=c["field"], highlightbackground=c["border"], highlightcolor=c["border"])
        if total > high > 1:
            self.scroll.set(self.top / total, (self.top + high) / total)
            self.scroll.grid()
        else:
            self.scroll.grid_remove()
        for row in range(int(self.top // self.tall), min(len(self.items), int((self.top + high) // self.tall) + 1)):
            y = round(row * self.tall - self.top) + 1
            self.draw(self, self.items[row], y, wide, self.tall, row == self.hover)
            if row == self.at and self.focus_displayed():
                self.create_rectangle(2, y + 1, wide - 3, y + self.tall - 2, outline=c["accent"])
        if not self.items and self.message:
            self.create_text(wide // 2, round(high * 0.42), text=self.message, fill=c["muted"], font="TkDefaultFont",
                             justify="center", width=max(100, wide - self.tall))

    def focus_displayed(self):
        """Outline a row only for people using the keyboard."""
        return self.keys and self.app.root.focus_get() is self

    def words(self, x, y, text, width, font, colour, anchor="w"):
        """Text that ends in dots when it doesn't fit."""
        if font.measure(text) > width:
            low, high = 0, len(text)
            while low < high:
                middle = (low + high + 1) // 2
                if font.measure(text[:middle] + "\u2026") <= width:
                    low = middle
                else:
                    high = middle - 1
            text = text[:low].rstrip() + "\u2026"
        self.create_text(x, y, text=text, font=font, fill=colour, anchor=anchor)


class Channels:
    """The Channels page: follow channels, and see what they have uploaded since."""
    FACES = ("#3a8f5c", "#b5623a", "#6b4fb3", "#c7506b", "#2f7f91", "#9a7a1f", "#4a63b8", "#8a4a9e")

    def __init__(self, app):
        self.app = app
        saved = self.load()
        self.followed = [c for c in saved.get("followed") or [] if isinstance(c, dict) and c.get("id") and c.get("url")
                         and isinstance(c.get("seen"), dict)]
        ids = {channel["id"] for channel in self.followed}
        self.found = [v for v in saved.get("found") or [] if isinstance(v, dict) and v.get("id") and v.get("url")
                      and v.get("owner") in ids]
        rest = saved.get("rest_until")
        self.rest_until = rest if isinstance(rest, (int, float)) else 0     # YouTube asked for a break until then
        self.picked, self.ticked, self.last = None, set(), None
        self.checking, self.now, self.fresh = [], None, []       # ids still to check, the one being read, what it found
        self.last_change, self.window, self.saved = None, None, None
        self.faces, self.shapes, self.pictures = {}, {}, {}
        self.first_tick = time.time()
        self.build()
        app.root.after(50, self.load_faces)

    # ---------- the page ----------
    def build(self):
        app, scale = self.app, self.app.scale
        px = self.px = lambda n: round(n * scale)
        self.names = {}
        for name, text in (("downloads", "Downloads"), ("channels", "Channels")):
            tab = tk.Frame(app.strip, cursor="hand2")
            tab.pack(side="left", padx=(0, px(22)))
            line = tk.Frame(tab)
            line.pack(fill="x")
            label = tk.Label(line, text=text, font=app.large, borderwidth=0)
            label.pack(side="left")
            under = tk.Frame(tab, height=max(2, px(3)))
            under.pack(fill="x", pady=(px(5), 0))
            self.names[name] = (tab, line, label, under)
            for part in (tab, line, label, under):
                part.bind("<Button-1>", lambda e, n=name: app.open_page(n))
        self.badge = tk.Label(self.names["channels"][1], font=app.small, compound="center", foreground="#ffffff",
                              borderwidth=0, cursor="hand2")
        self.badge.bind("<Button-1>", lambda e: app.open_page("channels"))
        self.rule = tk.Frame(app.root, height=1)
        self.rule.pack(fill="x", padx=14, after=app.strip)

        self.frame = ttk.Frame(app.root)
        foot = ttk.Frame(self.frame, padding=(14, 8))
        foot.pack(side="bottom", fill="x")
        for text, name, values, width in (("Check for new videos", "check", list(CHECKS), 14),
                                          ("When I find some", "on_new", ON_NEW, 20)):
            ttk.Label(foot, text=text).pack(side="left", padx=(0, 8))
            box = ttk.Combobox(foot, textvariable=app.options[name], values=values, state="readonly", width=width)
            box.pack(side="left", padx=(0, 18))
            box.bind("<<ComboboxSelected>>", lambda e: (app.save_state(), self.refresh()))
            app.combos.append(box)
        self.status = tk.StringVar()
        ttk.Label(foot, textvariable=self.status, anchor="e").pack(side="right", fill="x", expand=True)

        body = ttk.Frame(self.frame, padding=(14, 12, 14, 0))
        body.pack(fill="both", expand=True)
        body.rowconfigure(0, weight=1)
        body.columnconfigure(1, weight=1)
        left = ttk.Frame(body, width=px(280))
        left.grid(row=0, column=0, sticky="ns")
        left.grid_propagate(False)
        body.bind("<Configure>", lambda e: left.configure(width=px(280 if e.width > px(1000) else 225)))
        left.rowconfigure(0, weight=1)
        left.columnconfigure(0, weight=1)
        self.people = Cards(left, app, px(58), self.draw_channel, self.pick, self.channel_menu)
        self.people.grid(row=0, column=0, sticky="nsew")
        self.people.scroll.grid(row=0, column=1, sticky="ns")
        ttk.Button(left, text="+  Follow a channel", style="Accent.TButton", command=self.ask).grid(
            row=1, column=0, columnspan=2, sticky="ew", pady=(px(8), 0))

        right = ttk.Frame(body)
        right.grid(row=0, column=1, sticky="nsew", padx=(px(12), 0))
        right.rowconfigure(2, weight=1)
        right.columnconfigure(0, weight=1)
        head = ttk.Frame(right)
        head.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, px(8)))
        self.check_btn = ttk.Button(head, text="Check now", command=self.check_now)
        self.check_btn.pack(side="right")
        self.tick_btn = ttk.Button(head, text="Tick all", width=9, command=self.tick_all)
        self.tick_btn.pack(side="right", padx=(0, 6))
        self.title = tk.StringVar()
        ttk.Label(head, textvariable=self.title, font=app.large).pack(side="left")
        self.warning = ttk.Label(right, justify="left", wraplength=px(560))
        self.warning.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(0, px(8)))
        self.warning.grid_remove()
        self.videos = Cards(right, app, px(58), self.draw_video, self.toggle, self.video_menu)
        self.videos.grid(row=2, column=0, sticky="nsew")
        self.videos.scroll.grid(row=2, column=1, sticky="ns")
        act = ttk.Frame(right)
        act.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(px(8), 0))
        self.get_btn = ttk.Button(act, style="Accent.TButton", command=self.download)
        self.get_btn.pack(side="right")
        self.skip_btn = ttk.Button(act, text="Skip all", command=self.skip)
        self.skip_btn.pack(side="right", padx=6)
        quality = ttk.Combobox(act, textvariable=app.quality, values=QUALITIES, state="readonly", width=16)
        quality.pack(side="left", padx=(0, 10))
        app.combos.append(quality)
        self.watching = app.quality.trace_add("write", lambda *_: self.refresh())
        self.summary = tk.StringVar()
        ttk.Label(act, textvariable=self.summary).pack(side="left")
        for cards in (self.people, self.videos):
            cards.bind("<KeyPress>", lambda e, c=cards: (setattr(c, "keys", True), c.paint()), add="+")
            cards.bind("<ButtonPress>", lambda e, c=cards: setattr(c, "keys", False), add="+")
        self.videos.bind("<Control-a>", lambda e: (self.tick_all(True), "break")[1])
        self.people.bind("<Delete>", lambda e: self.picked and self.unfollow(self.picked))
        self.menu = tk.Menu(app.root, tearoff=False)
        self.thumb_size = (px(80), px(45))
        self.thumbs = Thumbnails(self.thumb_size, lambda video, png: app.events.put(("channel", "picture", video, png)))

    def recolour(self):
        c = self.app.colours
        self.rule.configure(background=c["border"])
        self.refresh()

    def refresh(self):
        """Bring everything on the page, and the tab with its count, up to date."""
        app, c = self.app, self.app.colours
        for name, (tab, line, label, under) in self.names.items():
            on = app.page == name
            for part in (tab, line, label):
                part.configure(background=c["bg"])
            label.configure(foreground=c["text"] if on else c["muted"])
            under.configure(background=c["accent"] if on else c["bg"])
        if self.found:
            text = f"{len(self.found)} new"
            self.badge.configure(text=text, image=self.pill(app.small.measure(text)), background=c["bg"])
            self.badge.pack(side="left", padx=(self.px(8), 0))
        else:
            self.badge.pack_forget()
        if app.page != "channels":
            return
        shown = self.shown()
        ids = {video["id"] for video in shown}
        self.ticked &= {video["id"] for video in self.found}
        chosen = [video for video in shown if video["id"] in self.ticked]
        channel = self.channel(self.picked)
        self.people.show([None, *self.followed] if self.followed else [],
                         "Follow your favourite channels and their new uploads will show up here.")
        when = max((ch.get("checked") or 0 for ch in ([channel] if channel else self.followed)), default=0)
        self.title.set(channel["name"][:45] if channel else "New videos")
        self.videos.show(shown, "" if not self.followed else
                         "Checking..." if self.checking and (not channel or channel["id"] in self.checking) else
                         f"Nothing new\n\nLast checked {time_ago(when)}" if when else "Not checked yet")
        self.get_btn.configure(text=f"Download {len(chosen)} video{'' if len(chosen) == 1 else 's'}" if chosen
                               else "Download", state="normal" if chosen else "disabled")
        self.skip_btn.configure(text="Skip the rest" if chosen and len(chosen) < len(shown) else "Skip all",
                                state="normal" if shown and len(chosen) < len(shown) else "disabled")
        self.tick_btn.configure(text="Untick all" if shown and ids <= self.ticked else "Tick all",
                                state="normal" if shown else "disabled")
        size = sum(self.guess(video) for video in chosen)
        text = f"About {human_size(size)}" if size else ""
        if size and app.average:
            text += f", {human_span(size / app.average)} at your usual speed"
        self.summary.set(text or ("Tick the ones you want" if shown else ""))
        self.refresh_status()

    def refresh_status(self):
        app = self.app
        left = len(self.checking)
        self.check_btn.configure(text="Checking..." if left else "Check now",
                                 state="normal" if self.followed and not left else "disabled")
        if time.time() < app.message_until:
            text = app.status.get()
        elif left:
            text = f"Checking {left} channel{'' if left == 1 else 's'}..."
        else:
            when = max((channel.get("checked") or 0 for channel in self.followed), default=0)
            text = f"Last checked {time_ago(when)}" if when else ""
        if text != self.status.get():
            self.status.set(text)
        warning = ""
        if self.resting():
            again = datetime.datetime.fromtimestamp(self.rest_until).strftime("%H:%M")
            warning = f"YouTube wants proof this isn't a bot, so I've stopped checking. I'll try again after {again}."
        if warning != self.warning.cget("text"):
            self.warning.configure(text=warning)
            self.warning.grid() if warning else self.warning.grid_remove()

    def pill(self, width):
        size = (width + self.px(16), self.px(20), self.app.colours["accent"])
        if size not in self.shapes:
            wide, tall, colour = size
            ink = rgb(colour)
            self.shapes[size] = picture(wide, tall, lambda x, y: (*ink, clamp(
                0.5 - box_edge(x, y, 0, 0, wide, tall, tall / 2))))
        return self.shapes[size]

    def disc(self, colour):
        size = self.px(38)
        if colour not in self.shapes:
            ink, half = rgb(colour), size / 2
            self.shapes[colour] = picture(size, size, lambda x, y: (*ink, clamp(
                0.5 + half - math.hypot(x - half, y - half))))
        return self.shapes[colour]

    def draw_channel(self, cards, channel, y, wide, tall, hover):
        app, c, px = self.app, self.app.colours, self.px
        key = channel["id"] if channel else None
        if key == self.picked or hover:
            cards.create_rectangle(1, y, wide - 1, y + tall, width=0, fill=c["picked"] if key == self.picked else c["button"])
        middle, count = y + tall // 2, len(self.found) if not channel else sum(v["owner"] == key for v in self.found)
        name, x = channel["name"] if channel else "All channels", px(12) + px(19)
        if key in self.faces:
            cards.create_image(x, middle, image=self.faces[key])
        else:
            colour = self.FACES[sum(map(ord, key)) % len(self.FACES)] if channel else c["accent"]
            cards.create_image(x, middle, image=self.disc(colour))
            letter = next((ch for ch in name if ch.isalnum()), "?").upper()
            cards.create_text(x, middle, text=letter if channel else "\u2605", font=app.large, fill="#ffffff")
        room = wide - px(62) - px(12)
        if count:
            width = app.small.measure(str(count))
            shape = self.pill(width)
            place = wide - px(12) - shape.width() // 2
            cards.create_image(place, middle, image=shape)
            cards.create_text(place, middle, text=str(count), font=app.small, fill="#ffffff")
            room -= shape.width() + px(8)
        colour = c["muted"]
        if not channel:
            text = f"{len(self.followed)} followed"
        elif key == self.now:
            text = "Checking..."
        elif key in self.checking:
            text = "Waiting to be checked"
        elif channel.get("problem"):
            text, colour = channel["problem"], c["Failed"]
        elif count:
            text = f"Checked {time_ago(channel.get('checked'))}"
        else:
            text = "Up to date"
        cards.words(px(62), middle - px(10), name, room, app.bold, c["text"])
        cards.words(px(62), middle + px(10), text, room, app.small, colour)

    def draw_video(self, cards, video, y, wide, tall, hover):
        app, c, px = self.app, self.app.colours, self.px
        on = video["id"] in self.ticked
        if on or hover:
            cards.create_rectangle(1, y, wide - 1, y + tall, width=0, fill=c["picked"] if on else c["button"])
        cards.create_line(1, y + tall - 1, wide - 1, y + tall - 1, fill=c["border"] if on else c["button"])
        middle, looks = y + tall // 2, app.pictures["tubequeue-dark" if app.dark.get() else "tubequeue-light"]
        cards.create_image(px(24), middle, image=looks["on" if on else "off"])
        x = px(44)
        if app.thumbs_on():
            image = self.pictures.get(video["id"])
            if image is None:
                self.thumbs.ask(video["id"])
                image = self.blank()
            cards.create_image(x, middle, image=image, anchor="w")
            x += self.thumb_size[0] + px(12)
        if NAMELESS.match(video["title"]):
            app.names.ask(video["id"])
        size, right = self.guess(video), wide - px(12)
        for text, width in ((f"\u2248 {human_size(size)}" if size else "", 100), (time_ago(video.get("when")), 96),
                            (human_time(video["duration"]) if video.get("duration") else
                             video["kind"] if video["kind"] != "Video" else "", 58)):
            cards.create_text(right, middle, text=text, anchor="e", font="TkDefaultFont", fill=c["muted"])
            right -= px(width)
        room = right - x - px(4)
        cards.words(x, middle - px(10), video["title"], room, tkinter.font.nametofont("TkDefaultFont"), c["text"])
        channel = self.channel(video["owner"])
        cards.words(x, middle + px(10), channel["name"] if channel else "", room, app.small, c["muted"])

    def blank(self):
        if "blank" not in self.shapes:
            wide, tall = self.thumb_size
            self.shapes["blank"] = picture(wide, tall, lambda x, y: (128, 134, 145, 0.22 * clamp(
                0.5 - box_edge(x, y, 0, 0, wide, tall, tall / 7))))
        return self.shapes["blank"]

    # ---------- what is on the page ----------
    def channel(self, key):
        return next((channel for channel in self.followed if channel["id"] == key), None)

    def has_name(self, name):
        return bool(name) and any(channel["name"] == name for channel in self.followed)

    def shown(self):
        return sorted((video for video in self.found if self.picked in (None, video["owner"])),
                      key=lambda video: video.get("when") or video.get("found") or 0, reverse=True)

    def guess(self, video):
        channel = self.channel(video["owner"])
        return self.app.estimate(video["url"], video.get("duration"), self.app.quality.get(),
                                 channel["name"] if channel else "") or 0

    def pick(self, row, _shift=False):
        item = self.people.items[row]
        self.picked = item["id"] if item else None
        self.videos.top, self.last = 0, None
        self.refresh()

    def toggle(self, row, shift):
        ids = [video["id"] for video in self.videos.items]
        if shift and self.last in ids:
            first, second = sorted((ids.index(self.last), row))
            change = self.ticked.update if self.last in self.ticked else self.ticked.difference_update
            change(ids[first:second + 1])
        else:
            self.ticked ^= {ids[row]}
            self.last = ids[row]
        self.refresh()

    def tick_all(self, on=None):
        ids = {video["id"] for video in self.shown()}
        if on is None:
            on = not ids <= self.ticked
        self.ticked = self.ticked | ids if on else self.ticked - ids
        self.refresh()

    def drop(self, ids):
        """These have been dealt with some other way."""
        before = len(self.found)
        self.found = [video for video in self.found if video["id"] not in ids]
        if len(self.found) != before:
            self.save()
            self.refresh()

    def name_video(self, video, title):
        for item in self.found:
            if item["id"] == video and NAMELESS.match(item["title"]):
                item["title"] = title
                self.save()
                self.videos.paint()

    # ---------- doing something with them ----------
    def for_queue(self, videos):
        """What the download list needs to know about each video."""
        return [{"url": v["url"], "title": v["title"], "duration": v.get("duration"),
                 "channel": (self.channel(v["owner"]) or {}).get("name", "")} for v in videos]

    def download(self, videos=None):
        app = self.app
        videos = videos or [video for video in self.shown() if video["id"] in self.ticked]
        if not videos:
            return
        rows = app.chosen(self.for_queue(videos), app.quality.get(), app.target_folder())
        self.last_change = ("got", videos, app.last_change if rows else None)
        self.drop({video["id"] for video in videos})
        app.show_message(f"Added {len(rows)} to your downloads" if rows else "Already in your downloads")
        self.refresh_status()

    def skip(self, videos=None):
        videos = videos or [video for video in self.shown() if video["id"] not in self.ticked]
        if videos:
            self.last_change = ("skipped", videos)
            self.drop({video["id"] for video in videos})
            self.app.show_message(f"Skipped {len(videos)}. Ctrl+Z to undo")
            self.refresh_status()

    def undo(self):
        change, self.last_change = self.last_change, None
        if not change:
            self.app.show_message("Nothing to undo")
        else:
            kind, videos = change[:2]
            if kind == "unfollowed":
                place, channel = change[2]
                if not self.channel(channel["id"]):
                    self.followed.insert(place, channel)
            if kind == "got" and change[2] and self.app.last_change is change[2]:
                self.app.undo_change()
            have = {video["id"] for video in self.found}
            self.found += [video for video in videos if video["id"] not in have]
            self.app.show_message("Brought back" if kind != "unfollowed" else f"Following {channel['name'][:40]} again")
        self.save()
        self.refresh()

    def popup(self, event):
        try:
            self.menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.menu.grab_release()

    def channel_menu(self, row, event):
        channel = self.people.items[row]
        if not channel:
            return
        self.pick(row)
        self.menu.delete(0, "end")
        self.menu.add_command(label="Check now", command=self.check_now, state="disabled" if self.checking else "normal")
        self.menu.add_command(label="Choose from all its videos...", command=lambda: self.app.lookup([channel["url"]]))
        self.menu.add_command(label="Open on YouTube", command=lambda: webbrowser.open(channel["url"]))
        self.menu.add_separator()
        self.menu.add_command(label="Unfollow", command=lambda: self.unfollow(channel["id"]))
        self.popup(event)

    def video_menu(self, row, event):
        video = self.videos.items[row]
        self.menu.delete(0, "end")
        self.menu.add_command(label="Download", command=lambda: self.download([video]))
        self.menu.add_command(label="Skip", command=lambda: self.skip([video]))
        self.menu.add_separator()
        self.menu.add_command(label="Open on YouTube", command=lambda: webbrowser.open(video["url"]))
        self.menu.add_command(label="Copy link", command=lambda: self.copy(video["url"]))
        self.popup(event)

    def copy(self, text):
        self.app.root.clipboard_clear()
        self.app.root.clipboard_append(text)
        self.app.last_clip = text            # copying it from here isn't a request to download it

    # ---------- following ----------
    def ask(self):
        if self.window and self.window.winfo_exists():
            self.window.lift()
            return
        app, px = self.app, self.px
        window = self.window = tk.Toplevel(app.root)
        window.withdraw()
        window.title("Follow a channel")
        window.resizable(False, False)
        window.transient(app.root)
        window.configure(background=app.colours["bg"])
        frame = ttk.Frame(window, padding=px(20))
        frame.pack()
        ttk.Label(frame, text="Paste a link to the channel, or to any of its videos").pack(anchor="w")
        self.link = tk.StringVar()
        entry = ttk.Entry(frame, textvariable=self.link, width=56)
        entry.pack(fill="x", pady=(px(8), px(6)))
        self.reply = tk.StringVar(value="You can also type its name, like @YouTube")
        ttk.Label(frame, textvariable=self.reply, wraplength=px(420), justify="left").pack(anchor="w")
        line = ttk.Frame(frame)
        line.pack(fill="x", pady=(px(14), 0))
        self.follow_btn = ttk.Button(line, text="Follow", style="Accent.TButton", command=self.answer)
        self.follow_btn.pack(side="right")
        ttk.Button(line, text="Cancel", command=window.destroy).pack(side="right", padx=(0, 6))
        try:
            clip = app.root.clipboard_get().strip()
        except tk.TclError:
            clip = ""
        if CHANNEL_RE.match(clip):
            self.link.set(clip)
            entry.selection_range(0, "end")
        window.bind("<Return>", lambda e: self.answer())
        window.bind("<Escape>", lambda e: window.destroy())
        window.update_idletasks()
        app.colour_title_bar(window)
        x = app.root.winfo_rootx() + (app.root.winfo_width() - window.winfo_reqwidth()) // 2
        y = app.root.winfo_rooty() + (app.root.winfo_height() - window.winfo_reqheight()) // 3
        window.geometry(f"+{x}+{y}")
        window.deiconify()
        entry.focus_set()

    def answer(self):
        if str(self.follow_btn.cget("state")) == "disabled":
            return
        text = self.link.get().strip()
        links = find_links(text) or [f"https://www.youtube.com/{name}" for name in re.findall(r"^@[\w.\-]+$", text)]
        if not links:
            self.reply.set("That doesn't look like a YouTube link or an @name.")
            return
        self.follow_btn.configure(state="disabled")
        self.reply.set("Looking...")
        self.follow(links)

    def follow(self, links):
        tabs = self.tabs()
        self.app.show_message("Looking up the channel...")
        self.refresh_status()

        def work():
            for link in links:
                try:
                    match = CHANNEL_RE.match(link)
                    base = match.group(1) if match else self.owner_of(link)
                    if not base:
                        raise ValueError("That isn't a link to a channel or a video.")
                    about, lists = self.read(base, tabs, {})
                    if not about.get("id"):
                        raise ValueError("I couldn't find that channel.")
                    self.save_face(about)
                    self.app.events.put(("channel", "followed", about, lists))
                except Exception as exc:
                    self.app.events.put(("channel", "refused", self.explain(exc)))
        threading.Thread(target=work, daemon=True).start()

    @staticmethod
    def owner_of(link):
        video = video_id(link) if YOUTUBE_RE.match(link) else None
        if not video:
            return None
        about = urllib.parse.quote(f"https://www.youtube.com/watch?v={video}", safe="")
        try:
            with urllib.request.urlopen(NAME_URL.format(about), timeout=15) as reply:
                match = CHANNEL_RE.match(str(json.loads(reply.read(200_000)).get("author_url") or ""))
        except urllib.error.HTTPError:
            raise ValueError("That video is private or has been removed, so I can't tell whose it is.") from None
        return match.group(1) if match else None

    @staticmethod
    def explain(exc):
        text = re.sub(r"^ERROR:\s*(\[[^\]]*\]\s*[^:]*:\s*)?", "", str(exc))
        if BOT_CHECK.search(text):
            return "YouTube wants proof this isn't a bot. Try again in a few hours."
        if re.search(r"404|does not exist|not found", text, re.I):
            return "I couldn't find that channel."
        if re.search(r"getaddrinfo|urlopen|timed out|connection|resolve", text, re.I):
            return "I couldn't reach YouTube. Check your internet connection."
        return text[:160]

    def unfollow(self, key):
        channel = self.channel(key)
        if not channel:
            return
        self.last_change = ("unfollowed", [v for v in self.found if v["owner"] == key],
                            (self.followed.index(channel), channel))
        self.followed.remove(channel)
        self.found = [video for video in self.found if video["owner"] != key]
        self.checking = [k for k in self.checking if k != key]
        self.picked = None
        self.people.at = 0
        self.app.show_message(f"Unfollowed {channel['name'][:40]}. Ctrl+Z to undo")
        self.save()
        self.refresh()

    # ---------- checking ----------
    def tabs(self):
        o = self.app.options
        return ["videos"] + ["shorts"] * o["follow_shorts"].get() + ["streams"] * o["follow_live"].get()

    def resting(self):
        return time.time() < self.rest_until

    def tick(self):
        """Once a second: start a check when one is due."""
        now = time.time()
        if self.app.page == "channels":
            self.refresh_status()
            if int(now) % 60 == 0:
                self.refresh()               # "5 min ago" moves on
        hours = CHECKS[self.app.options["check"].get()]
        if not hours or self.checking or self.app.blocked or self.resting() or now - self.first_tick < 8:
            return
        due = [channel["id"] for channel in self.followed if now >= max(
            (channel.get("checked") or 0) + hours * 3600, (channel.get("tried") or 0) + 900)]
        if due:
            self.check(due)

    def check_now(self):
        self.rest_until = 0
        self.check([self.picked] if self.picked else [channel["id"] for channel in self.followed])

    def check(self, ids):
        if self.checking or not ids:
            return
        self.checking, self.fresh = list(ids), []
        tabs = self.tabs()
        plan = [(ch["id"], ch["url"], {tab: list(seen) for tab, seen in ch["seen"].items()}, ch["id"] in self.faces)
                for ch in map(self.channel, ids) if ch]

        def work():
            for place, (key, url, seen, face) in enumerate(plan):
                if place:
                    time.sleep(random.uniform(1.5, 3.5))     # one at a time, without hurrying
                if self.app.closing or key not in self.checking:
                    continue
                self.app.events.put(("channel", "reading", key))
                try:
                    about, lists = self.read(url, tabs, seen)
                    if not face:
                        self.save_face(about)
                    self.app.events.put(("channel", "read", key, about, lists))
                except Exception as exc:
                    blocked = bool(BOT_CHECK.search(str(exc)))
                    self.app.events.put(("channel", "failed", key, self.explain(exc), blocked))
                    if blocked:
                        break
            self.app.events.put(("channel", "checked"))
        threading.Thread(target=work, daemon=True).start()
        self.refresh()

    def read(self, base, tabs, seen):
        """The top of each section: at least 30 videos, or as far as the last one already seen."""
        about, lists, missing = {}, {}, None
        for tab in tabs:
            options = self.app.base_options(QuietLogger())
            options.update(extract_flat="in_playlist", noplaylist=False,
                           extractor_args={"youtubetab": {"approximate_date": ["true"]}})
            videos, known = [], set(seen.get(tab, ()))
            try:
                with yt_dlp.YoutubeDL(options) as ydl:
                    info = ydl.extract_info(f"{base}/{tab}", download=False, process=False)
                    for _ in range(3):
                        if not info or info.get("_type") not in ("url", "url_transparent"):
                            break
                        info = ydl.extract_info(info["url"], download=False, process=False)
                    info = info or {}
                    if not about.get("id"):
                        faces = [t for t in info.get("thumbnails") or [] if t.get("url") and (
                            t.get("id") == "avatar_uncropped" or (t.get("width") and t.get("width") == t.get("height")))]
                        about = {"id": info.get("channel_id"), "face": faces[-1]["url"] if faces else "",
                                 "name": info.get("channel") or info.get("uploader") or info.get("title") or ""}
                    met = False
                    for count, entry in enumerate(info.get("entries") or []):
                        if count >= 200 or (count >= 30 and (met or not known)) or self.app.closing:
                            break
                        link = (entry or {}).get("url") or ""
                        video = video_id(link)
                        # Not out yet, still being streamed, or for paying members: look again next time.
                        if not video or entry.get("live_status") in ("is_upcoming", "is_live", "post_live") \
                                or entry.get("availability") in ("subscriber_only", "premium_only", "private") \
                                or entry.get("title") in ("[Private video]", "[Deleted video]"):
                            continue
                        met = met or video in known
                        videos.append({"id": video, "url": link, "title": entry.get("title") or f"YouTube video {video}",
                                       "duration": entry.get("duration"), "when": entry.get("timestamp"),
                                       "kind": {"shorts": "Short", "streams": "Live"}.get(tab, "Video")})
            except Exception as exc:
                if not re.search(r"does not have an? .*tab", str(exc), re.I):
                    raise
                missing = exc
            lists[tab] = videos
        if not about.get("id") and missing:
            raise missing
        return about, lists

    @staticmethod
    def new_ones(seen, videos):
        """Unseen videos above the last seen one. Older ones only move up when something is deleted."""
        places = [place for place, video in enumerate(videos) if video["id"] in seen]
        return [video for video in videos[:places[-1] if places else None] if video["id"] not in seen]

    def handle(self, what, *more):
        """News from the threads above."""
        app = self.app
        if what == "picture":
            self.pictures[more[0]] = as_image(more[1])
            if len(self.pictures) > 400:
                self.pictures.pop(next(iter(self.pictures)))
            self.videos.paint()
            return
        if what == "face":
            self.faces[more[0]] = as_image(more[1])
            self.people.paint()
            return
        if what == "followed":
            about, lists = more
            if self.channel(about["id"]):
                app.show_message(f"You already follow {about['name'][:40]}")
            else:
                self.followed.append({
                    "id": about["id"], "url": f"https://www.youtube.com/channel/{about['id']}", "name": about["name"],
                    "checked": time.time(), "seen": {tab: [v["id"] for v in videos] for tab, videos in lists.items()}})
                self.followed.sort(key=lambda channel: channel["name"].lower())
                app.show_message(f"Following {about['name'][:40]}")
            if self.window and self.window.winfo_exists():
                self.window.destroy()
        elif what == "refused":
            app.show_message(more[0])
            if self.window and self.window.winfo_exists():
                self.reply.set(more[0])
                self.follow_btn.configure(state="normal")
        elif what == "reading":
            self.now = more[0]
        elif what in ("read", "failed"):
            key, self.now = more[0], None
            self.checking = [k for k in self.checking if k != key]
            channel = self.channel(key)
            if channel and what == "read":
                self.take(channel, more[1], more[2])
            elif channel:
                channel["tried"] = time.time()
                channel["problem"] = "" if more[2] else ("Channel not found" if "find" in more[1] else "Couldn't check")
                if more[2]:
                    self.rest_until = time.time() + 12 * 3600
        elif what == "checked":
            self.checking, self.now = [], None
            self.announce()
        self.save()
        self.refresh()

    def take(self, channel, about, lists):
        app, now = self.app, time.time()
        channel.update(checked=now, tried=now, problem="", name=about.get("name") or channel["name"])
        have = {video["id"] for video in self.found} | {video_id(job["url"]) for job in app.jobs.values()}
        for tab, videos in lists.items():
            before = channel["seen"].get(tab)
            ids = [video["id"] for video in videos]
            # The first look at a section only notes what is there already.
            fresh = [] if before is None else self.new_ones(set(before), videos)
            channel["seen"][tab] = list(dict.fromkeys(ids + (before or [])))[:400]
            for video in fresh:
                done = app.options["skip_done"].get() and app.history_key(video["url"], app.quality.get()) in app.history
                if video["id"] not in have and not done:
                    self.fresh.append(dict(video, owner=channel["id"], found=now))
                    have.add(video["id"])
                    self.found.append(self.fresh[-1])

    def announce(self):
        """Say what turned up, or fetch it straight away if that's what was asked for."""
        app = self.app
        fresh = [video for video in self.fresh if video in self.found]
        self.fresh = []
        if not fresh:
            return
        owners = list(dict.fromkeys((self.channel(video["owner"]) or {}).get("name", "") for video in fresh))
        text = f"{len(fresh)} new video{'' if len(fresh) == 1 else 's'} from " + (
            " and ".join(owners) if len(owners) < 3 else f"{len(owners)} channels")
        if app.options["on_new"].get() == ON_NEW[1]:
            app.chosen(self.for_queue(fresh), app.quality.get(), app.target_folder(), asked=False)
            self.drop({video["id"] for video in fresh})
            text = f"Added {text}"
        app.show_message(text)
        looking = app.page == "channels" and app.root.state() in ("normal", "zoomed") and app.root.focus_displayof()
        if app.options["notify"].get() and not looking:
            app.notify(text, "channels" if self.found else "downloads")

    # ---------- channel pictures ----------
    def save_face(self, about):
        """Runs in the background. Without a picture the channel just keeps its coloured letter."""
        link = str(about.get("face") or "")
        host = urllib.parse.urlsplit(link).hostname or ""
        if Image is None or not link.startswith("https://") or not host.endswith((".googleusercontent.com", ".ggpht.com")):
            return
        try:
            with urllib.request.urlopen(re.sub(r"=s\d+[^/]*$", "=s176", link), timeout=20) as reply:
                data = reply.read(3_000_000)
            face = self.round_face(data)
            FACE_DIR.mkdir(parents=True, exist_ok=True)
            (FACE_DIR / f"{about['id']}.jpg").write_bytes(data)
            self.app.events.put(("channel", "face", about["id"], face))
        except Exception:
            pass

    def round_face(self, data):
        size = self.px(38)
        face = Image.open(io.BytesIO(data)).convert("RGB").resize((size, size), Image.LANCZOS).convert("RGBA")
        mask = Image.new("L", (size * 4, size * 4), 0)
        ImageDraw.Draw(mask).ellipse((0, 0, size * 4 - 1, size * 4 - 1), fill=255)
        face.putalpha(mask.resize((size, size), Image.LANCZOS))
        out = io.BytesIO()
        face.save(out, "PNG")
        return out.getvalue()

    def load_faces(self):
        for channel in self.followed:
            try:
                self.faces[channel["id"]] = as_image(self.round_face((FACE_DIR / f"{channel['id']}.jpg").read_bytes()))
            except Exception:
                pass
        self.people.paint()

    # ---------- saving ----------
    @staticmethod
    def load():
        try:
            data = json.loads(CHANNELS_FILE.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def save(self):
        text = json.dumps({"followed": self.followed, "found": self.found, "rest_until": self.rest_until})
        if text == self.saved:
            return
        try:
            STATE_DIR.mkdir(parents=True, exist_ok=True)
            temp = CHANNELS_FILE.with_suffix(".tmp")
            temp.write_text(text, encoding="utf-8")
            os.replace(temp, CHANNELS_FILE)
            self.saved = text
        except OSError:
            pass




def main():
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)   # sharp text on 4K monitors
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("TubeQueue.App")
        except Exception:
            pass
    lock = single_instance()
    if not lock:
        if not tell_running_copy("show"):
            tk.Tk().withdraw()
            messagebox.showinfo(APP, "TubeQueue is already open.")
        return
    root = tk.Tk()
    app = App(root)
    app.listen(lock)
    app.start_tray()
    root.after(400, app.name_taskbar_button)
    root.mainloop()


if __name__ == "__main__":
    main()
