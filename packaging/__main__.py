"""Starts TubeQueue. On the first run it sets up the download engine in %LOCALAPPDATA%\\TubeQueue."""
import os
import socket
import subprocess
import sys
import threading
import time
import tkinter as tk
import zipfile
from pathlib import Path
from tkinter import messagebox, ttk

WINDOWS = os.name == "nt"
HOME = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local/share") / "TubeQueue"
ENV = HOME / "env"
PYTHON = ENV / ("Scripts/python.exe" if WINDOWS else "bin/python")
READY = ENV / "ready.txt"
SCRIPT = HOME / "TubeQueue.pyw"
LOG = HOME / "setup.log"
PARTS = "2"                              # raise this when the list of packages below changes
PACKAGES = ["yt-dlp[default]", "deno", "imageio-ffmpeg", "pillow", "pystray"]
HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def base_python():
    path = Path(sys.executable)
    return str(path.with_name("python.exe")) if path.name.lower() == "pythonw.exe" else str(path)


def installed():
    """The version of the parts that are set up, or None on the first run."""
    try:
        return READY.read_text().strip() if PYTHON.exists() else None
    except OSError:
        return None


def set_up():
    HOME.mkdir(parents=True, exist_ok=True)
    commands = [[str(PYTHON), "-m", "pip", "install", "--disable-pip-version-check", *PACKAGES]]
    if not installed():
        commands.insert(0, [base_python(), "-m", "venv", "--clear", str(ENV)])
    with open(LOG, "w", encoding="utf-8") as log:
        for command in commands:
            subprocess.run(command, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                           creationflags=HIDDEN, check=True)
    READY.write_text(PARTS)


def make_way():
    """Ask an older copy that is still running to save and close. It resumes in the new one."""
    try:
        with socket.create_connection(("127.0.0.1", 47653), timeout=3) as link:
            link.sendall(b"quit")
            link.recv(16)
    except OSError:
        return
    for _ in range(40):
        time.sleep(0.25)
        try:
            socket.create_connection(("127.0.0.1", 47653), timeout=1).close()
        except OSError:
            return


def set_up_with_window():
    old = installed()
    root = tk.Tk()
    root.title("TubeQueue")
    root.resizable(False, False)
    ttk.Label(root, text="Adding new parts to TubeQueue. This only happens once." if old else
              "Setting up TubeQueue. This happens once and takes a few minutes.",
              padding=(24, 20, 24, 10)).pack()
    bar = ttk.Progressbar(root, mode="indeterminate", length=380)
    bar.pack(padx=24, pady=(0, 24))
    bar.start(15)
    result = []

    def work():
        try:
            set_up()
            result.append(None)
        except Exception as exc:
            result.append(exc)

    def check():
        if result:
            root.destroy()
        else:
            root.after(200, check)

    root.protocol("WM_DELETE_WINDOW", lambda: None)
    threading.Thread(target=work, daemon=True).start()
    check()
    root.mainloop()
    if result[0] is not None and old:
        return                           # the new parts are extras, so carry on without them
    if result[0] is not None:
        tk.Tk().withdraw()
        messagebox.showerror("TubeQueue", "Setup could not finish. Check your internet connection and open "
                             f"TubeQueue again.\n\nDetails are in {LOG}\n\n{result[0]}")
        sys.exit(1)


def main():
    if sys.version_info < (3, 10):
        tk.Tk().withdraw()
        messagebox.showerror("TubeQueue", "TubeQueue needs Python 3.10 or newer. Get it from python.org, "
                             "then open TubeQueue again.")
        sys.exit(1)
    if installed() != PARTS:
        set_up_with_window()
    with zipfile.ZipFile(sys.argv[0]) as bundle:
        code = bundle.read("TubeQueue.pyw")
    if not SCRIPT.exists() or SCRIPT.read_bytes() != code:
        make_way()
        SCRIPT.write_bytes(code)
    where = dict(os.environ, TUBEQUEUE_EXE=os.path.abspath(sys.argv[0]))
    subprocess.Popen([str(PYTHON), str(SCRIPT)], cwd=str(HOME), env=where, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=HIDDEN)


if __name__ == "__main__":
    main()
