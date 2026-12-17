#!/usr/bin/env python3
"""Build Ichos.exe: python3 desktop/build.py <ffmpeg.exe> <its LICENSE.txt> [--test]

The page is made from ../static, so the app follows the website's design.
--test builds a Linux program around the given (Linux) ffmpeg instead.
"""
import gzip
import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
WEB, STATIC = HERE / "build/web", HERE.parent / "static"
ffmpeg, licence, test = Path(sys.argv[1]), Path(sys.argv[2]), "--test" in sys.argv
shutil.rmtree(HERE / "build", ignore_errors=True)
WEB.mkdir(parents=True)


def swap(text, *pairs):
    for old, new in pairs:
        if text.count(old) != 1:
            sys.exit(f"build.py is out of step with the website: {old!r} found {text.count(old)} times")
        text = text.replace(old, new)
    return text


page = (STATIC / "index.html").read_text()
start, end = page.index('<link rel="preconnect"'), page.index("<style>")
page = page[:start] + page[end:]  # fonts are built in, not fetched
page = swap(page,
            ("<style>", "<style>\n@font-face{font-family:Caveat;font-weight:700;src:url(/static/caveat.woff2)}\n"
                        "@font-face{font-family:Rubik;font-weight:300 900;src:url(/static/rubik.woff2)}"),
            ("<title>Ichos · FFmpeg online tool</title>", "<title>Ichos</title>"),
            ("Up to {{MAX_FILES}} files at a time, {{MAX_MB}} MB each.", "Files stay on this computer."),
            ("Files are converted on the server and deleted within about an hour.",
             'Converted files are cleared when you close Ichos, so save the ones you need. <a href="/licences" target="_blank" style="color:inherit">Licences</a>'),
            ('<details id="cmd">', '<details id="cmd" hidden>'),
            ('src="/static/app.js"></script>', 'src="/static/app.js"></script>\n<script src="/static/desktop.js"></script>'),
            ).replace("{{MAX_MB}}", "2048").replace("{{MAX_FILES}}", "50")
code = swap((STATIC / "app.js").read_text(),
            (" Use the FFmpeg command on this page instead.", ""),
            ("The upload failed. Check your connection and try again.", "Ichos has stopped. Close this window and open it again."),
            ("The server restarted. Convert this file again.", "That file is gone. Convert it again."),
            ("The server is not answering.", "Ichos has stopped. Close this window and open it again."),
            ("Some results have expired on the server. Convert them again.", "Some results are gone. Convert them again."),
            ("Uploading…' + pct", "Reading…' + pct"), ("tick(r, 'Uploading…')", "tick(r, 'Reading…')"),
            ("fetch('/auth/me')", "Promise.reject()"))
(WEB / "index.html").write_text(page)
(WEB / "app.js").write_text(code)
(WEB / "desktop.js").write_text("new EventSource('/api/alive');  // tells Ichos its window is still open\n")
for font in (HERE / "fonts").glob("*.woff2"):
    shutil.copy(font, WEB)
(WEB / "licences.txt").write_text(
    "Ichos uses FFmpeg (https://ffmpeg.org), unmodified, under the GNU LGPL version 3 (below).\n"
    "Build: FFmpeg 9.1 win64 LGPL from https://github.com/FFmpeg-Builds/FFmpeg-Builds (formerly BtbN/FFmpeg-Builds),\n"
    "which also publishes the build scripts. FFmpeg source: https://github.com/FFmpeg/FFmpeg (branch release/9.1).\n"
    "FFmpeg runs as a separate program, in %LOCALAPPDATA%\\Ichos.\n\n"
    "Fonts: Rubik and Caveat, SIL Open Font License 1.1 (https://openfontlicense.org).\n\n" + licence.read_text())
data = ffmpeg.read_bytes()
(HERE / "build/ffmpeg.sha256").write_text(hashlib.sha256(data).hexdigest())
with open(HERE / "build/ffmpeg.gz", "wb") as f, gzip.GzipFile("", "wb", 9, f, 0) as z:
    z.write(data)
out = HERE / ("build/ichos-test" if test else "dist/Ichos.exe")
env = {**os.environ, "CGO_ENABLED": "0", **({} if test else {"GOOS": "windows", "GOARCH": "amd64"})}
subprocess.run([shutil.which("go") or "/usr/local/go/bin/go", "build", "-trimpath", "-ldflags",
                "-s -w" + ("" if test else " -H=windowsgui"), "-o", out, "."], cwd=HERE, env=env, check=True)
print(out, round(out.stat().st_size / 1e6, 1), "MB")
