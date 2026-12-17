<p align="center"><img src="desktop/winres/icon.png" width="96" alt=""></p>
<h1 align="center">Ichos</h1>
<p align="center">Convert audio and video to MP3, WAV and more, on your own PC.</p>
<p align="center"><a href="https://github.com/syedhashmi-bit/Ichos/releases/latest/download/Ichos.exe"><img src="https://img.shields.io/badge/Download_for_Windows-ff4a3d?style=for-the-badge" alt="Download for Windows" height="44"></a></p>

![Ichos with one recording converted for a phone system](docs/ichos.png)

- **Nothing to set up.** FFmpeg is built in. Download it and double-click.
- **Private.** Files are converted on your PC and never uploaded.
- **Phone system button.** One click for 8 kHz mono WAV, for voicemail greetings and hold messages.
- **Six formats:** MP3, M4A, WAV, FLAC, OGG and Opus. It also takes the sound out of videos.

Needs 64-bit Windows 10 or 11. Ichos isn't code-signed, so Windows may say "Windows protected your PC".
If you trust the download, choose **More info**, then **Run anyway**. Other downloads are on the
[releases page](https://github.com/syedhashmi-bit/Ichos/releases).

---

# For developers

There are two versions with one design: a Windows app (`desktop/`, Go) and a self-hosted web app (everything else, FastAPI).
Both run the real FFmpeg.

## Build the Windows app

    python3 desktop/build.py <ffmpeg.exe> <its LICENSE.txt>

This makes `desktop/dist/Ichos.exe`, plus `Ichos-Setup.exe` if NSIS is available. It needs Go and
[go-winres](https://github.com/tc-hib/go-winres). Use the win64 **LGPL** build of FFmpeg. The page comes from `static/`, so
rebuild after changing the design. The version number is in `build.py`.

Add `--test` with a Linux FFmpeg to build a program you can run on Linux. Start it with `ICHOS_TEST_DOWNLOADS` set to an
empty folder, then run `desktop/check_desktop.py <printed link>` with the same setting.

# Web app

One process, no database. Runs on `127.0.0.1:8091` (`ichos.service`).

## Sign-in

The site is open only to the Google accounts in `ICHOS_ALLOWED_EMAILS`.
nginx asks `ichos-auth.service` (`auth.py`, `127.0.0.1:8092`) before every request. The converter itself
has no login, so never expose port 8091 another way.

- Set or change the Google details and who may sign in: `python3 deploy/setup-google.py`
- Sessions last 7 days; removing an email locks it out at once.
- Sign everyone out: delete `/var/lib/private/ichos-auth/session.key`, then `systemctl restart ichos-auth`
- `ichos.example.com` in `deploy/` is a placeholder: put your own domain in before installing those files.
- nginx site: `deploy/nginx.conf` (the live copy also has certbot's HTTPS lines).

## Commands

```bash
systemctl restart ichos                  # after editing app.py (drops current jobs)
journalctl -u ichos -n 50 --no-pager
venv/bin/python -m pytest -q             # real conversions; needs ffmpeg
```

The unit's source is `deploy/ichos.service`; copy it to `/etc/systemd/system/` after editing.
Set up from scratch: `uv venv --python /usr/bin/python3 venv && uv pip install -p venv -r requirements.txt -r requirements-dev.txt`.

## API

The request body is the file itself (not a multipart form); settings are query parameters.

```bash
curl --data-binary @song.wav -H 'Content-Type: application/octet-stream' \
  'http://127.0.0.1:8091/api/jobs?name=song.wav&format=mp3&bitrate=192&start=0:30&end=2:15'
```

| | |
|---|---|
| `POST /api/jobs` | `name`, `format`, `bitrate`, `sample_rate`, `channels`, `start`, `end` |
| `GET /api/jobs/{id}` | status, percent, error |
| `GET /api/jobs/{id}/download` | the result (`?inline=1` to play it) |
| `GET /api/jobs/zip?ids=a,b` | several results as one .zip |
| `DELETE /api/jobs/{id}` | remove now, stopping FFmpeg if it is running |

## Limits (environment variables)

`ICHOS_MAX_UPLOAD_MB` 50 · `ICHOS_MAX_ACTIVE` 5 files at a time · `ICHOS_MAX_OUTPUT_MB` 1024 ·
`ICHOS_MAX_STORED_MB` 3072 (all jobs) · `ICHOS_MAX_JOBS` 50 (including finished) · `ICHOS_TIMEOUT` 900 s · `ICHOS_PARALLEL` 2 · `ICHOS_KEEP` 3600 s

Uploads are deleted as soon as they are converted, results after an hour, and everything on restart.

## Safety

- FFmpeg gets an argument list, server-made paths and allowlisted settings only.
- Input is passed as an open file descriptor with `-protocol_whitelist fd` and a container allowlist,
  so a crafted file can't make FFmpeg open other files or URLs.
- The service runs as a throwaway user that can't see other apps or reach beyond localhost,
  with CPU and memory limits so the rest of the server stays responsive.

# Licence

Ichos is under the [MIT licence](LICENSE). The bundled fonts (SIL Open Font License) and FFmpeg in the Windows app (LGPL v3)
keep their own licences.
