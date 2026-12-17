"""Run against a started Ichos: python3 check_desktop.py <link printed or logged by the program>"""
import io, json, os, subprocess, sys, tempfile, time, zipfile
import httpx

link = sys.argv[1]
base = link.split("/open")[0]
c = httpx.Client(base_url=base, timeout=120)
assert c.get("/").status_code == 403, "page must need the cookie"
assert c.get("/open?t=wrong").status_code == 403
assert c.get(link).status_code == 200
assert c.get("/", headers={"Host": "evil.test"}).status_code == 403
assert "Files stay on this computer" in c.get("/").text
d = tempfile.mkdtemp()


def make(name, *a):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *a, f"{d}/{name}"], check=True)
    return open(f"{d}/{name}", "rb").read()


tone = lambda r: ["-f", "lavfi", "-i", f"sine=440:d=4:r={r}"]
src = {"stereo.wav": make("stereo.wav", *tone(44100), "-ac", "2"), "mono8k.wav": make("mono8k.wav", *tone(8000)),
       "video.mp4": make("video.mp4", "-f", "lavfi", "-i", "testsrc=d=4:s=160x120", *tone(48000), "-af", "aformat=channel_layouts=5.1(side)", "-c:a", "ac3")}


def job(data, **p):
    r = c.post("/api/jobs", params={"name": "x", "format": "mp3", "bitrate": "192", **p}, content=data)
    if r.status_code != 201:
        return r
    while (j := c.get("/api/jobs/" + r.json()["id"]).json())["status"] not in ("done", "failed"):
        time.sleep(.05)
    return j


n = 0
for fmt, codec in dict(mp3="mp3", m4a="aac", wav="pcm_s16le", flac="flac", ogg="vorbis", opus="opus").items():
    for s in src:
        for br in ("96", "320"):
            for extra in ({}, {"sample_rate": "8000", "channels": "1"}):
                j = job(src[s], name=s, format=fmt, bitrate=br, **extra)
                assert j["status"] == "done", (fmt, s, br, extra, j)
                open(f"{d}/o", "wb").write(c.get(f"/api/jobs/{j['id']}/download").content)
                st = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-of", "json", "-show_streams", "-show_format", f"{d}/o"]))
                assert st["streams"][0]["codec_name"] == codec and abs(float(st["format"]["duration"]) - 4) < .2, st
                if extra:
                    assert st["streams"][0]["channels"] == 1 and st["streams"][0]["sample_rate"] == ("48000" if fmt == "opus" else "8000")
                n += 1
print(n, "conversions ok")
for bad in (b"junk" * 900, os.urandom(40000), b"#EXTM3U\n#EXTINF:1,\nfile:///etc/passwd\n#EXT-X-ENDLIST\n", b"ffconcat version 1.0\nfile /etc/passwd\n"):
    j = job(bad)
    assert j["status"] == "failed" and "FFmpeg can read" in j["error"], j
assert job(b"").status_code == 400
assert job(b"x", format="../x").status_code == 400
assert job(b"x", sample_rate="1").status_code == 400
a, b = job(src["stereo.wav"], name="C:\\dir\\sön:g.wav"), job(src["stereo.wav"], name="sön:g.wav")
assert a["name"] == "söng.mp3", a
z = zipfile.ZipFile(io.BytesIO(c.get("/api/jobs/zip", params={"ids": a["id"] + "," + b["id"]}).content))
assert z.testzip() is None and z.namelist() == ["söng.mp3", "söng (2).mp3"], z.namelist()
assert c.delete("/api/jobs/" + a["id"], headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
assert c.delete("/api/jobs/" + a["id"]).status_code == 204 and c.get("/api/jobs/" + a["id"]).status_code == 404
assert c.get(f"/api/jobs/{b['id']}/download?inline=1", headers={"Range": "bytes=0-9"}).status_code == 206
saved = os.environ["ICHOS_TEST_DOWNLOADS"]  # the same folder the program was started with
assert c.post("/api/reveal").status_code == 404
for want in ("söng.mp3", "söng (2).mp3"):
    assert c.post(f"/api/jobs/{b['id']}/save").json()["name"] == want
    assert open(f"{saved}/{want}", "rb").read() == c.get(f"/api/jobs/{b['id']}/download").content
assert c.post("/api/jobs/zip/save", params={"ids": b["id"]}).json()["name"] == "converted-audio.zip"
assert zipfile.ZipFile(f"{saved}/converted-audio.zip").testzip() is None
assert c.post("/api/jobs/nope/save").status_code == 404 and c.post("/api/jobs/zip/save?ids=nope").status_code == 404
assert c.post(f"/api/jobs/{b['id']}/save", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
assert c.post("/api/reveal").status_code == 204
assert job(src["stereo.wav"], name="CON.wav")["name"] == "_CON.mp3"
def answer(path):  # what the user picks in the save window
    open(f"{saved}/.answer", "w").write(path)
    return c.post(f"/api/jobs/{b['id']}/save")


whole = c.get(f"/api/jobs/{b['id']}/download").content
os.makedirs(f"{saved}/other")
assert answer("").json() == {"cancelled": True}
assert answer(f"{saved}/other/renamed.mp3").json() == {"name": "renamed.mp3", "folder": "other"}
open(f"{saved}/other/old.mp3", "w").write("old")
assert answer(f"{saved}/other/old.mp3").status_code == 200 and open(f"{saved}/other/old.mp3", "rb").read() == whole  # replaced
assert answer(f"{saved}/other/plain").json()["name"] == "plain.mp3"
assert answer(f"{saved}/other/plain").json()["name"] == "plain (2).mp3"  # never replaced without asking
assert answer(f"{saved}/missing/x.mp3").status_code == 500
assert sorted(os.listdir(f"{saved}/other")) == ["old.mp3", "plain (2).mp3", "plain.mp3", "renamed.mp3"]
os.remove(f"{saved}/.answer")
u = c.post("/api/update").json()
assert u["newer"] is False and u["latest"], u
print("all ok")
