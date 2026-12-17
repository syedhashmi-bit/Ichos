import io
import json
import os
import subprocess
import tempfile
import time
import zipfile

os.environ["ICHOS_JOBS_DIR"] = tempfile.mkdtemp(prefix="ichos-test-") + "/jobs"
os.environ["ICHOS_MAX_JOBS"] = "500"  # the suite never clears its jobs
import pytest
from fastapi.testclient import TestClient

import app as ichos


@pytest.fixture(scope="module")
def client():
    with TestClient(ichos.app) as c:
        yield c


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("media")

    def make(name, *args):
        subprocess.run(["ffmpeg", "-v", "error", "-y", *args, str(d / name)], check=True)
        return (d / name).read_bytes()

    def tone(rate, seconds=4):
        return ["-f", "lavfi", "-i", f"sine=440:d={seconds}:r={rate}"]
    return {
        "stereo.wav": make("stereo.wav", *tone(44100), "-ac", "2"),
        "mono8k.wav": make("mono8k.wav", *tone(8000)),
        "video.mp4": make("video.mp4", "-f", "lavfi", "-i", "testsrc=d=4:s=160x120", *tone(48000),
                          "-af", "aformat=channel_layouts=5.1(side)", "-c:a", "ac3"),
        "silent.mp4": make("silent.mp4", "-f", "lavfi", "-i", "testsrc=d=1:s=160x120"),
    }


def send(client, data, **params):
    return client.post("/api/jobs", params=params, content=data)


def wait(client, r):
    assert r.status_code == 201, r.text
    for _ in range(300):
        job = client.get(f"/api/jobs/{r.json()['id']}").json()
        if job["status"] in ("done", "failed"):
            return job
        time.sleep(.05)
    raise AssertionError("never finished")


def info(client, job, tmp_path):
    (tmp_path / "x").write_bytes(client.get(f"/api/jobs/{job['id']}/download").content)
    out = subprocess.check_output(["ffprobe", "-v", "error", "-of", "json", "-show_streams",
                                   "-show_format", str(tmp_path / "x")])
    d = json.loads(out)
    assert len(d["streams"]) == 1
    return {**d["streams"][0], "duration": float(d["format"]["duration"])}


@pytest.mark.parametrize("fmt,codec", [("mp3", "mp3"), ("m4a", "aac"), ("wav", "pcm_s16le"),
                                       ("flac", "flac"), ("ogg", "vorbis"), ("opus", "opus")])
@pytest.mark.parametrize("source", ["stereo.wav", "mono8k.wav", "video.mp4"])
@pytest.mark.parametrize("bitrate", ["96", "320"])
def test_every_format(client, media, tmp_path, fmt, codec, source, bitrate):
    job = wait(client, send(client, media[source], name=source, format=fmt, bitrate=bitrate))
    assert job["status"] == "done", job
    got = info(client, job, tmp_path)
    assert got["codec_name"] == codec
    assert abs(got["duration"] - 4) < .2


def test_trim_rate_channels(client, media, tmp_path):
    job = wait(client, send(client, media["stereo.wav"], name="a.wav", format="wav", start="0:01",
                            end="0:02.5", sample_rate="22050", channels="1"))
    got = info(client, job, tmp_path)
    assert (got["sample_rate"], got["channels"]) == ("22050", 1)
    assert abs(got["duration"] - 1.5) < .02
    assert job["name"] == "a-converted.wav"


@pytest.mark.parametrize("params", [
    {"format": "exe"}, {"format": "../x"}, {"bitrate": "999"}, {"sample_rate": "1"}, {"channels": "9"},
    {"start": "abc"}, {"start": "1\n"}, {"start": "0:05", "end": "0:03"}])
def test_bad_settings(client, media, params):
    assert send(client, media["stereo.wav"], **params).status_code == 400


HLS = b"#EXTM3U\n#EXT-X-TARGETDURATION:1\n#EXTINF:1,\nfile:///etc/passwd\n#EXT-X-ENDLIST\n"
CONCAT = b"ffconcat version 1.0\nfile /etc/passwd\n"


@pytest.mark.parametrize("data", [b"not audio" * 500, os.urandom(50000), HLS, CONCAT])
def test_bad_files_fail_cleanly(client, data):
    job = wait(client, send(client, data, name="x.mp3"))
    assert job["status"] == "failed" and "FFmpeg can read" in job["error"]
    assert client.get(f"/api/jobs/{job['id']}/download").status_code == 409
    assert not list((ichos.JOBS_DIR / job["id"]).iterdir())


def test_no_sound_empty_and_late_start(client, media):
    assert "no sound" in wait(client, send(client, media["silent.mp4"]))["error"]
    assert send(client, b"").status_code == 400
    assert "after the end" in wait(client, send(client, media["stereo.wav"], start="99"))["error"]


def test_too_big(client, monkeypatch):
    monkeypatch.setattr(ichos, "MAX_UPLOAD", 1000)
    before = set(ichos.jobs)
    assert send(client, b"x" * 1001).status_code == 413
    assert send(client, iter([b"x" * 600] * 2)).status_code == 413  # no Content-Length
    assert set(ichos.jobs) == before


def test_output_cap_full_and_timeout(client, media, monkeypatch):
    with monkeypatch.context() as m:
        m.setattr(ichos, "MAX_OUTPUT", 50_000)
        assert "over" in wait(client, send(client, media["stereo.wav"], format="wav"))["error"]
    with monkeypatch.context() as m:
        m.setattr(ichos, "MAX_STORED", 10)
        assert send(client, media["stereo.wav"]).status_code == 503
    with monkeypatch.context() as m:
        m.setattr(ichos, "TIMEOUT", 0.001)
        assert "too long" in wait(client, send(client, media["stereo.wav"]))["error"]


def test_zip_range_delete(client, media):
    made = [wait(client, send(client, media["stereo.wav"], name="dir/söng.wav")) for _ in range(2)]
    ids = [j["id"] for j in made]
    z = zipfile.ZipFile(io.BytesIO(client.get("/api/jobs/zip", params={"ids": ",".join(ids)}).content))
    assert z.testzip() is None and z.namelist() == ["söng.mp3", "söng (2).mp3"]
    url = f"/api/jobs/{ids[0]}"
    assert client.get(url + "/download?inline=1", headers={"Range": "bytes=0-9"}).status_code == 206
    assert client.delete(url, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert client.delete(url).status_code == 204
    assert client.get(url).status_code == 404 and not (ichos.JOBS_DIR / ids[0]).exists()


def test_delete_while_converting_kills_ffmpeg(client, tmp_path):
    big = tmp_path / "big.flac"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=440:d=3000", str(big)], check=True)
    url = "/api/jobs/" + send(client, big.read_bytes(), format="opus").json()["id"]
    while client.get(url).json()["status"] == "queued":
        time.sleep(.02)
    time.sleep(.3)
    assert client.get(url).json()["status"] == "converting"
    assert client.delete(url).status_code == 204
    assert not subprocess.run(["pgrep", "-P", str(os.getpid()), "ffmpeg"], capture_output=True).stdout


@pytest.mark.parametrize("name,out", [("../../etc/passwd", "passwd.mp3"), ("a\\b\r\n.wav", "b.mp3"),
                                      ("", "audio.mp3"), (".mp3", "mp3.mp3"), ("x.MP3", "x-converted.mp3")])
def test_names(name, out):
    assert ichos.output_name(name, "mp3") == out


@pytest.mark.parametrize("fmt", ["mp3", "m4a", "wav", "flac", "ogg"])
@pytest.mark.parametrize("bitrate", ["96", "320"])
def test_voip_8khz_mono(client, media, tmp_path, fmt, bitrate):
    job = wait(client, send(client, media["stereo.wav"], name="a.mov", format=fmt, bitrate=bitrate,
                            sample_rate="8000", channels="1"))
    assert job["status"] == "done", job
    got = info(client, job, tmp_path)
    assert (got["sample_rate"], got["channels"]) == ("8000", 1)


def test_only_so_many_at_a_time(client, media, monkeypatch):
    monkeypatch.setattr(ichos, "MAX_ACTIVE", 0)
    assert send(client, media["stereo.wav"]).status_code == 429
