"""Builds download/TubeQueue.zip.

Compile the launcher first, from the main folder, with MinGW-w64:
    x86_64-w64-mingw32-gcc -municode -mwindows -Os -s packaging/launcher.c -o packaging/launcher.exe
Then run:
    python packaging/build.py
"""
import io
import zipfile
from pathlib import Path

MAIN = Path(__file__).resolve().parent.parent
PARTS = MAIN / "packaging"

# The .exe is the launcher with the app attached to its end as a zip, which Python can run directly.
app = io.BytesIO()
with zipfile.ZipFile(app, "w", zipfile.ZIP_DEFLATED) as bundle:
    bundle.write(PARTS / "__main__.py", "__main__.py")
    bundle.write(MAIN / "src" / "TubeQueue.pyw", "TubeQueue.pyw")
exe = (PARTS / "launcher.exe").read_bytes() + app.getvalue()

target = MAIN / "download" / "TubeQueue.zip"
target.parent.mkdir(exist_ok=True)
with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as bundle:
    bundle.writestr("TubeQueue/TubeQueue.exe", exe)
    bundle.write(PARTS / "Read me first.txt", "TubeQueue/Read me first.txt")
print("Built", target)
