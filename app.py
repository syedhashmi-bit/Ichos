"""Ichos - self-hosted audio converter. One process, in-memory jobs, real FFmpeg."""
import asyncio
import io
import json
import logging
import os
import re
import secrets
import shutil
import time
import zipfile
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.requests import ClientDisconnect

log = logging.getLogger("uvicorn.error")
HERE = Path(__file__).parent
MB = 1024 * 1024


def env(name, default):
    return int(os.environ.get(name, default))


JOBS_DIR = Path(os.environ.get("ICHOS_JOBS_DIR", "/var/lib/ichos/jobs"))
MAX_UPLOAD = env("ICHOS_MAX_UPLOAD_MB", 50) * MB
MAX_OUTPUT = env("ICHOS_MAX_OUTPUT_MB", 1024) * MB
MAX_STORED = env("ICHOS_MAX_STORED_MB", 3072) * MB  # all jobs together
MAX_ACTIVE = env("ICHOS_MAX_ACTIVE", 5)  # uploading, waiting or converting
MAX_JOBS = env("ICHOS_MAX_JOBS", 50)  # including finished ones not yet deleted
TIMEOUT = env("ICHOS_TIMEOUT", 900)  # seconds per conversion
KEEP = env("ICHOS_KEEP", 3600)  # seconds a finished job is kept
PARALLEL = env("ICHOS_PARALLEL", 2)

# format -> (codec, muxer, has bitrate, media type)
FORMATS = {
    "mp3": ("libmp3lame", "mp3", True, "audio/mpeg"),
    "m4a": ("aac", "ipod", True, "audio/mp4"),
    "wav": ("pcm_s16le", "wav", False, "audio/wav"),
    "flac": ("flac", "flac", False, "audio/flac"),
    "ogg": ("libvorbis", "ogg", True, "audio/ogg"),
    "opus": ("libopus", "opus", True, "audio/ogg"),
}
BITRATES = {"96", "128", "192", "256", "320"}
RATES = {"", "8000", "22050", "44100", "48000"}
CHANNELS = {"", "1", "2"}
VORBIS_QUALITY = {"96": "2", "128": "4", "192": "6", "256": "8", "320": "9"}
TIME = re.compile(r"\d{1,7}(:\d{1,2}){0,2}(\.\d{1,6})?", re.ASCII)

# The input is handed over as an already-open descriptor and "fd" is the only protocol allowed,
# so a crafted file (HLS playlist, MP4 data reference...) cannot open other files or URLs.
DEMUXERS = ("mp3,wav,w64,aiff,flac,ogg,aac,ac3,eac3,dts,amr,au,caf,ape,wv,tta,asf,"
            "mov,mp4,matroska,webm,avi,flv,mpeg,mpegts")
SAFE_INPUT = ["-protocol_whitelist", "fd", "-format_whitelist", DEMUXERS, "-i", "fd:"]


class ConvertError(Exception):
    """Message is safe to show to the user."""


@dataclass
class Job:
    id: str
    name: str  # download name
    fmt: str
    bitrate: str
    rate: str
    channels: str
    start: float | None
    end: float | None
    reserved: int  # bytes counted against MAX_STORED
    status: str = "uploading"
    percent: int | None = 0
    error: str | None = None
    note: str | None = None
    size: int | None = None
    finished: float | None = None
    task: asyncio.Task | None = field(default=None, repr=False)

    @property
    def dir(self):
        return JOBS_DIR / self.id

    @property
    def input(self):
        return self.dir / "input"

    @property
    def output(self):
        return self.dir / f"output.{self.fmt}"

    def public(self):
        return {k: getattr(self, k) for k in
                ("id", "name", "status", "percent", "error", "note", "size")}


jobs: dict[str, Job] = {}
slots: asyncio.Semaphore


# ---------- settings ----------

def seconds(text):
    """'90', '1:30' or '0:01:30.5' -> seconds; '' -> None."""
    if not text:
        return None
    if not TIME.fullmatch(text):
        raise HTTPException(400, "Trim times must look like 0:30 or 2:15.")
    total = 0.0
    for part in text.split(":"):
        total = total * 60 + float(part)
    return total


def output_name(original, fmt):
    name = "".join(c for c in re.split(r"[\\/]", original)[-1] if c.isprintable())
    stem, dot, ext = name.rpartition(".")
    if not dot or not stem:
        stem, ext = name, ""
    stem = stem.strip(" .")[:120] or "audio"
    return f"{stem}{'-converted' if ext.lower() == fmt else ''}.{fmt}"


# ---------- ffmpeg ----------

async def run(args, source, on_line=None):
    """Run an argument list (never a shell). Returns (exit code, stdout, end of stderr)."""
    with open(source, "rb") as stdin:
        proc = await asyncio.create_subprocess_exec(
            *args, stdin=stdin, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    out, err = bytearray(), bytearray()

    async def read_out():
        if on_line:
            async for line in proc.stdout:
                on_line(line.decode("ascii", "replace").strip())
        else:
            out.extend(await proc.stdout.read())

    async def read_err():
        while chunk := await proc.stderr.read(4096):
            err.extend(chunk)
            del err[:-4000]

    try:
        await asyncio.gather(read_out(), read_err())
        return await proc.wait(), bytes(out), err.decode("utf-8", "replace")
    finally:  # timeout, cancel or error: never leave ffmpeg behind
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


async def probe(job):
    code, out, _ = await run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type,channels",
         "-of", "json", *SAFE_INPUT], job.input)
    if code:
        raise ConvertError("This doesn't look like an audio or video file FFmpeg can read.")
    info = json.loads(out)
    audio = [s for s in info.get("streams", []) if s.get("codec_type") == "audio"]
    if not audio:
        raise ConvertError("This file has no sound in it.")
    try:
        duration = float(info["format"]["duration"])
    except (KeyError, ValueError):
        duration = None
    return duration, max(int(s.get("channels") or 0) for s in audio)


def encode_args(job, source_channels, vorbis_quality=False):
    codec, muxer, lossy, _ = FORMATS[job.fmt]
    channels, bitrate = job.channels, job.bitrate
    if job.fmt == "opus":
        if not channels and source_channels > 2:
            channels = str(min(source_channels, 8))  # libopus refuses 5.1(side), common in video
        if (channels or str(source_channels)) == "1" and bitrate == "320":
            bitrate = "256"
            job.note = "Mono Opus goes up to 256 kbps, so that was used."
    args = []
    if job.start is not None:
        args += ["-ss", f"{job.start:.6f}"]
    if job.end is not None:
        args += ["-to", f"{job.end:.6f}"]
    args += ["-vn", "-sn", "-dn", "-c:a", codec]
    if vorbis_quality:
        args += ["-q:a", VORBIS_QUALITY[bitrate]]
    elif lossy:
        args += ["-b:a", f"{bitrate}k"]
    rate = "48000" if job.fmt == "opus" else job.rate
    if rate:
        args += ["-ar", rate]
    if channels:
        args += ["-ac", channels]
    return args + ["-fs", str(MAX_OUTPUT), "-f", muxer, str(job.output)]


async def convert(job):
    duration, source_channels = await probe(job)
    start = job.start or 0
    if duration is not None and start >= duration:
        raise ConvertError("The start time is after the end of the file.")
    ends = [t for t in (job.end, duration) if t is not None]
    length = min(ends) - start if ends else None
    job.percent = 0 if length else None
    done_us = 0

    def progress(line):
        nonlocal done_us
        key, _, value = line.partition("=")
        if key == "out_time_us" and value.isdigit():
            done_us = int(value)
            if length:
                job.percent = min(99, int(done_us / 10_000 / length))

    async def attempt(**kw):
        return await run(["ffmpeg", "-hide_banner", "-nostdin", "-y", "-v", "error", "-nostats",
                          "-progress", "pipe:1", *SAFE_INPUT,
                          *encode_args(job, source_channels, **kw)], job.input, progress)

    code, _, err = await attempt()
    if code and job.fmt == "ogg" and "encoder setup failed" in err:
        # Vorbis has no such bitrate at this sample rate/channel count; its quality scale always works.
        job.note = f"Vorbis can't do {job.bitrate} kbps for this sound, so the nearest quality level was used."
        code, _, err = await attempt(vorbis_quality=True)
    if code:
        log.warning("job %s: ffmpeg exit %s: %s", job.id, code, err[-500:])
        raise ConvertError("FFmpeg couldn't convert this file. It may be damaged.")
    job.size = job.output.stat().st_size
    if job.size >= MAX_OUTPUT * 0.99:
        raise ConvertError(f"The result would be over {MAX_OUTPUT // MB} MB. Try a smaller format or trim it.")
    if not done_us:
        raise ConvertError("The result was empty. Check the trim times.")


async def work(job):
    try:
        async with slots:
            job.status = "converting"
            async with asyncio.timeout(TIMEOUT):
                await convert(job)
        job.status, job.percent = "done", 100
    except ConvertError as e:
        job.status, job.error = "failed", str(e)
    except TimeoutError:
        job.status, job.error = "failed", "This took too long and was stopped."
    except Exception:
        log.exception("job %s failed", job.id)
        job.status, job.error = "failed", "Something went wrong on the server."
    finally:
        job.finished = time.time()
        job.input.unlink(missing_ok=True)
        if job.status != "done":
            job.size = None
            job.output.unlink(missing_ok=True)
        job.reserved = job.size or 0


async def remove(job):
    jobs.pop(job.id, None)
    if job.task and not job.task.done():
        job.task.cancel()
        await asyncio.wait([job.task])
    shutil.rmtree(job.dir, ignore_errors=True)


async def sweep():
    while True:
        await asyncio.sleep(min(60, KEEP))
        for job in list(jobs.values()):
            if job.finished and time.time() - job.finished > KEEP:
                await remove(job)


# ---------- web ----------

@asynccontextmanager
async def lifespan(_):
    global slots
    slots = asyncio.Semaphore(PARALLEL)
    jobs.clear()
    shutil.rmtree(JOBS_DIR, ignore_errors=True)  # leftovers: jobs don't survive a restart
    JOBS_DIR.mkdir(parents=True)
    sweeper = asyncio.create_task(sweep())
    yield
    sweeper.cancel()
    for job in list(jobs.values()):
        await remove(job)


app = FastAPI(title="Ichos", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
CSP = ("default-src 'none'; script-src 'self'; connect-src 'self'; media-src 'self'; img-src 'self' data:; "
       "style-src 'unsafe-inline' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; "
       "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


@app.middleware("http")
async def guard(request: Request, call_next):
    # Other websites must not be able to drive this one through a logged-in browser.
    if request.method not in ("GET", "HEAD") and \
            request.headers.get("sec-fetch-site", "none") not in ("same-origin", "none"):
        return JSONResponse({"detail": "Cross-site request refused."}, 403)
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = CSP
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers.setdefault("Cache-Control", "no-cache")
    return response


def find(job_id):
    if job := jobs.get(job_id):
        return job
    raise HTTPException(404, "That file is no longer here. Convert it again.")


def finished(job_id):
    job = find(job_id)
    if job.status != "done":
        raise HTTPException(409, "That file isn't ready.")
    return job


@app.get("/", response_class=HTMLResponse)
def index():
    return (HERE / "static/index.html").read_text().replace(
        "{{MAX_MB}}", str(MAX_UPLOAD // MB)).replace("{{MAX_FILES}}", str(MAX_ACTIVE))


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.post("/api/jobs", status_code=201)
async def create(request: Request, name: str = "audio", format: str = "mp3", bitrate: str = "192",
                 sample_rate: str = "", channels: str = "", start: str = "", end: str = ""):
    """The request body is the file itself, so it goes to disk once and is measured as it arrives."""
    if format not in FORMATS or bitrate not in BITRATES or sample_rate not in RATES or channels not in CHANNELS:
        raise HTTPException(400, "Unknown setting.")
    t0, t1 = seconds(start), seconds(end)
    if t1 is not None and t1 <= (t0 or 0):
        raise HTTPException(400, "The end time must be after the start time.")
    declared = request.headers.get("content-length", "")
    expect = int(declared) if declared.isdigit() else MAX_UPLOAD
    too_big = HTTPException(413, f"That file is too big. The limit is {MAX_UPLOAD // MB} MB.")
    if expect > MAX_UPLOAD:
        raise too_big
    if sum(j.finished is None for j in jobs.values()) >= MAX_ACTIVE:
        raise HTTPException(429, f"Only {MAX_ACTIVE} files at a time. Wait for one to finish.")
    if len(jobs) >= MAX_JOBS or sum(j.reserved for j in jobs.values()) + expect > MAX_STORED:
        raise HTTPException(503, "The converter is full. Clear some files or try again later.")

    job = Job(secrets.token_urlsafe(16), output_name(name, format), format, bitrate,
              sample_rate, channels, t0, t1, expect)
    jobs[job.id] = job
    try:
        job.dir.mkdir()
        size = 0
        with open(job.input, "wb") as f:
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_UPLOAD:
                    raise too_big
                f.write(chunk)
        if not size:
            raise HTTPException(400, "That file is empty.")
    except ClientDisconnect:
        await remove(job)
        raise HTTPException(400, "Upload cancelled.")
    except BaseException:
        await remove(job)
        raise
    job.status = "queued"
    job.task = asyncio.create_task(work(job))
    return job.public()


@app.get("/api/jobs/zip")
def download_zip(ids: str):
    picked = [finished(i) for i in dict.fromkeys(ids.split(","))]

    def stream():
        class Sink(io.RawIOBase):  # unseekable, so zipfile streams instead of building a temp file
            data = bytearray()

            def writable(self):
                return True

            def write(self, b):
                self.data += b
                return len(b)

            def take(self):
                chunk = bytes(self.data)
                self.data.clear()
                return chunk

        sink, used = Sink(), set()
        with zipfile.ZipFile(sink, "w", zipfile.ZIP_STORED) as z:
            for job in picked:
                name, n = job.name, 1
                while name.lower() in used:
                    n += 1
                    name = f"{job.name.rpartition('.')[0]} ({n}).{job.fmt}"
                used.add(name.lower())
                info = zipfile.ZipInfo(name, time.localtime(job.finished)[:6])
                with open(job.output, "rb") as src, z.open(info, "w", force_zip64=True) as dst:
                    while chunk := src.read(MB):
                        dst.write(chunk)
                        yield sink.take()
        yield sink.take()

    return StreamingResponse(stream(), media_type="application/zip", headers={
        "Content-Disposition": "attachment; filename=converted-audio.zip"})


@app.get("/api/jobs/{job_id}")
async def status(job_id: str):
    return find(job_id).public()


@app.get("/api/jobs/{job_id}/download")
async def download(job_id: str, inline: bool = False):
    job = finished(job_id)
    return FileResponse(job.output, media_type=FORMATS[job.fmt][3], filename=job.name,
                        content_disposition_type="inline" if inline else "attachment")


@app.delete("/api/jobs/{job_id}", status_code=204)
async def delete(job_id: str):
    await remove(find(job_id))
