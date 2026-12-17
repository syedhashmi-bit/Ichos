#!/usr/bin/env python3
"""Build Ichos.exe: python3 desktop/build.py <ffmpeg.exe> <its LICENSE.txt> [--test]

The page is made from ../static, so the app follows the website's design.
--test builds a Linux program around the given (Linux) ffmpeg instead.
Needs go-winres (github.com/tc-hib/go-winres v0.3.3) for the icon; makensis, if found, also builds the installer.
Find them on PATH or through GO_WINRES and MAKENSIS.
"""
import gzip
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

VERSION = "1.0.1"
HERE = Path(__file__).resolve().parent
WEB, STATIC = HERE / "build/web", HERE.parent / "static"
ffmpeg, licence, test = Path(sys.argv[1]), Path(sys.argv[2]), "--test" in sys.argv
go = shutil.which("go") or "/usr/local/go/bin/go"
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
             'Converted files are cleared when you close Ichos, so save the ones you need. <a href="/licences" target="_blank" style="color:inherit">Licences</a></p>\n  <p class="note row" style="align-items:center">Ichos ' + VERSION + '<button id="upd" type="button">Check for updates</button><span id="updt" role="status"></span>'),
            ('<p id="toast" role="status"></p>', '<p id="toast" role="status"></p>\n  <div id="saved" class="row" style="align-items:center" hidden><span id="savedt" role="status" style="font-weight:500;overflow-wrap:anywhere"></span><button id="reveal" type="button">Open folder</button></div>'),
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
            ("fetch('/auth/me')", "Promise.reject()"),
            ("  const a = document.createElement('a');\n  a.href = url;\n  a.download = '';\n  a.click();",
             "  dispatchEvent(new CustomEvent('ichos-save', {detail: url}));  // desktop.js"))
(WEB / "index.html").write_text(page)
(WEB / "app.js").write_text(code)
shutil.copy(HERE / "desktop.js", WEB)
for font in (HERE / "fonts").glob("*.woff2"):
    shutil.copy(font, WEB)
(WEB / "licences.txt").write_text(
    "Ichos uses FFmpeg (https://ffmpeg.org), unmodified, under the GNU LGPL version 3 (below).\n"
    "Build: FFmpeg 9.1 win64 LGPL from https://github.com/FFmpeg-Builds/FFmpeg-Builds (formerly BtbN/FFmpeg-Builds),\n"
    "which also publishes the build scripts. FFmpeg source: https://github.com/FFmpeg/FFmpeg (branch release/9.1).\n"
    "FFmpeg runs as a separate program, in %LOCALAPPDATA%\\Ichos.\n\n"
    "Fonts: Rubik and Caveat, SIL Open Font License 1.1 (https://openfontlicense.org).\n\n" + licence.read_text()
    + "\n\nBuilt with Go and golang.org/x/sys, under this licence:\n\n" + (Path(go).resolve().parent.parent / "LICENSE").read_text())
data = ffmpeg.read_bytes()
(HERE / "build/ffmpeg.sha256").write_text(hashlib.sha256(data).hexdigest())
with open(HERE / "build/ffmpeg.gz", "wb") as f, gzip.GzipFile("", "wb", 9, f, 0) as z:
    z.write(data)
out = HERE / ("build/ichos-test" if test else "dist/Ichos.exe")
env = {**os.environ, "CGO_ENABLED": "0", **({} if test else {"GOOS": "windows", "GOARCH": "amd64"})}
if not test:
    v4 = VERSION + ".0"
    info = {"FileDescription": "Ichos audio converter", "ProductName": "Ichos", "FileVersion": VERSION,
            "ProductVersion": VERSION, "OriginalFilename": "Ichos.exe"}
    (HERE / "build/winres.json").write_text(json.dumps({
        "RT_GROUP_ICON": {"APP": {"0000": "../winres/icon.png"}},
        "RT_MANIFEST": {"#1": {"0409": {"identity": {"name": "Ichos", "version": v4}, "description": "Ichos audio converter",
                                        "minimum-os": "win10", "execution-level": "as invoker",
                                        "dpi-awareness": "per monitor v2", "long-path-aware": True}}},
        "RT_VERSION": {"#1": {"0000": {"fixed": {"file_version": v4, "product_version": v4}, "info": {"0409": info}}}}}))
    subprocess.run([os.environ.get("GO_WINRES", "go-winres"), "make", "--in", "build/winres.json", "--arch", "amd64",
                    "--out", "rsrc"], cwd=HERE, check=True)
subprocess.run([go, "build", "-trimpath", "-ldflags",
                f"-s -w -X main.version={VERSION}" + ("" if test else " -H=windowsgui"), "-o", out, "."], cwd=HERE, env=env, check=True)
print(out, round(out.stat().st_size / 1e6, 1), "MB")

png = (HERE / "winres/icon.png").read_bytes()  # an .ico can simply wrap a 256px PNG, for Windows
(HERE / "build/icon.ico").write_bytes(b"\0\0\1\0\1\0\0\0\0\0\1\0\x20\0" + len(png).to_bytes(4, "little") + (22).to_bytes(4, "little") + png)
makensis = os.environ.get("MAKENSIS") or shutil.which("makensis")
if not test and makensis:
    shutil.copy(HERE / "build/web/licences.txt", HERE / "build/licences.txt")
    subprocess.run([makensis, "-V2", f"-DVERSION={VERSION}", "installer.nsi"], cwd=HERE, check=True)
    out = HERE / "dist/Ichos-Setup.exe"
    print(out, round(out.stat().st_size / 1e6, 1), "MB")
