// Ichos for Windows: the Ichos page and FFmpeg in one .exe. Everything stays on this computer.
//
// It serves the page on 127.0.0.1 only, opens it in an app window, and exits when the window closes.
package main

import (
	"archive/zip"
	"compress/gzip"
	"context"
	"crypto/rand"
	"crypto/sha256"
	"embed"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"mime"
	"net"
	"net/http"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"time"
	"unicode"
)

//go:embed build/web build/ffmpeg.gz build/ffmpeg.sha256
var files embed.FS

const (
	maxUpload = 2 << 30
	maxFiles  = 50
	timeout   = time.Hour
	parallel  = 2
	demuxers  = "mp3,wav,w64,aiff,flac,ogg,aac,ac3,eac3,dts,amr,au,caf,ape,wv,tta,asf,mov,mp4,matroska,webm,avi,flv,mpeg,mpegts"
)

type format struct {
	codec, muxer, mime string
	lossy              bool
}

var formats = map[string]format{
	"mp3":  {"libmp3lame", "mp3", "audio/mpeg", true},
	"m4a":  {"aac", "ipod", "audio/mp4", true},
	"wav":  {"pcm_s16le", "wav", "audio/wav", false},
	"flac": {"flac", "flac", "audio/flac", false},
	"ogg":  {"libvorbis", "ogg", "audio/ogg", true},
	"opus": {"libopus", "opus", "audio/ogg", true},
}
var vorbisQuality = map[string]string{"96": "2", "128": "4", "192": "6", "256": "8", "320": "9"}
var rates = map[string]bool{"": true, "8000": true, "22050": true, "44100": true, "48000": true}
var channelSet = map[string]bool{"": true, "1": true, "2": true}

// job is what the page sees; the unexported fields are ours.
type job struct {
	ID      string `json:"id"`
	Name    string `json:"name"`
	Status  string `json:"status"`
	Percent *int   `json:"percent"`
	Error   string `json:"error"`
	Note    string `json:"note"`
	Size    int64  `json:"size"`

	format, bitrate, rate, channels, dir string
	cancel                               context.CancelFunc
	done                                 chan struct{}
}

type app struct {
	mu                    sync.Mutex
	jobs                  map[string]*job
	slots                 chan struct{}
	ffmpeg, work          string
	token, host, saved    string
	asking                sync.Mutex // held while the save window is open
	windows, everAttached atomic.Int64
	lastSeen              atomic.Int64
}

func token() string {
	b := make([]byte, 18)
	rand.Read(b)
	return hex.EncodeToString(b)
}

// ---------- ffmpeg ----------

// unpack writes ffmpeg next to our data once, and replaces it if it isn't exactly the one we shipped.
func unpack(dir string) (string, error) {
	want, _ := files.ReadFile("build/ffmpeg.sha256")
	path := filepath.Join(dir, "ffmpeg-"+string(want[:12])+exeSuffix)
	if f, err := os.Open(path); err == nil {
		h := sha256.New()
		io.Copy(h, f)
		f.Close()
		if hex.EncodeToString(h.Sum(nil)) == string(want) {
			return path, nil
		}
	}
	src, err := files.Open("build/ffmpeg.gz")
	if err != nil {
		return "", err
	}
	defer src.Close()
	z, err := gzip.NewReader(src)
	if err != nil {
		return "", err
	}
	tmp, err := os.CreateTemp(dir, "unpack-*"+exeSuffix)
	if err != nil {
		return "", err
	}
	_, err = io.Copy(tmp, z)
	if e := tmp.Close(); err == nil {
		err = e
	}
	if err == nil {
		err = os.Chmod(tmp.Name(), 0o700)
	}
	if err == nil {
		err = os.Rename(tmp.Name(), path)
	}
	if err != nil {
		os.Remove(tmp.Name())
	}
	return path, err
}

type userError string

func (e userError) Error() string { return string(e) }

var (
	durationRe = regexp.MustCompile(`(?m)^  Duration: (\d+):(\d\d):(\d\d\.\d+)`)
	audioRe    = regexp.MustCompile(`(?m)^  Stream #0:\d+.*?: Audio: (.*)$`)
)

func input(path string) []string {
	// Local files only, and no playlist formats, so a crafted file can't pull in others or URLs.
	return []string{"-protocol_whitelist", "file", "-format_whitelist", demuxers, "-i", path}
}

func (a *app) command(ctx context.Context, args ...string) *exec.Cmd {
	c := exec.CommandContext(ctx, a.ffmpeg, args...)
	c.Dir = a.work
	hide(c)
	return c
}

func channelCount(desc string) int {
	for _, p := range strings.Split(desc, ", ") {
		p = strings.TrimSpace(p)
		switch {
		case p == "mono":
			return 1
		case p == "stereo" || p == "downmix":
			return 2
		case strings.HasPrefix(p, "quad"), strings.HasPrefix(p, "4.0"), strings.HasPrefix(p, "3.1"):
			return 4
		case strings.HasPrefix(p, "2.1"), strings.HasPrefix(p, "3.0"):
			return 3
		case strings.HasPrefix(p, "5.0"), strings.HasPrefix(p, "4.1"):
			return 5
		case strings.HasPrefix(p, "5.1"), strings.HasPrefix(p, "6.0"), strings.HasPrefix(p, "hexagonal"):
			return 6
		case strings.HasPrefix(p, "6.1"), strings.HasPrefix(p, "7.0"):
			return 7
		case strings.HasPrefix(p, "7.1"), strings.HasPrefix(p, "octagonal"):
			return 8
		case strings.HasSuffix(p, " channels"):
			n, _ := strconv.Atoi(strings.Fields(p)[0])
			return n
		}
	}
	return 2
}

func (a *app) probe(ctx context.Context, path string) (seconds float64, channels int, err error) {
	// With no output file ffmpeg always exits with an error; the description is what we want.
	out, _ := a.command(ctx, append([]string{"-hide_banner", "-nostdin"}, input(path)...)...).CombinedOutput()
	if ctx.Err() != nil {
		return 0, 0, ctx.Err()
	}
	text := strings.ReplaceAll(string(out), "\r\n", "\n")
	if !strings.Contains(text, "\nInput #0") && !strings.HasPrefix(text, "Input #0") {
		return 0, 0, userError("This doesn't look like an audio or video file FFmpeg can read.")
	}
	streams := audioRe.FindAllStringSubmatch(text, -1)
	if streams == nil {
		return 0, 0, userError("This file has no sound in it.")
	}
	for _, s := range streams {
		channels = max(channels, channelCount(s[1]))
	}
	if d := durationRe.FindStringSubmatch(text); d != nil {
		h, _ := strconv.ParseFloat(d[1], 64)
		m, _ := strconv.ParseFloat(d[2], 64)
		s, _ := strconv.ParseFloat(d[3], 64)
		seconds = h*3600 + m*60 + s
	}
	return seconds, channels, nil
}

func (j *job) args(source int, quality bool) (args []string, note string) {
	f, ch, br := formats[j.format], j.channels, j.bitrate
	if j.format == "opus" {
		if ch == "" && source > 2 {
			ch = strconv.Itoa(min(source, 8)) // libopus refuses 5.1(side), common in video
		}
		if br == "320" && (ch == "1" || ch == "" && source == 1) {
			br, note = "256", "Mono Opus goes up to 256 kbps, so that was used."
		}
	}
	args = []string{"-vn", "-sn", "-dn", "-c:a", f.codec}
	if quality {
		args = append(args, "-q:a", vorbisQuality[br])
	} else if f.lossy {
		args = append(args, "-b:a", br+"k")
	}
	rate := j.rate
	if j.format == "opus" {
		rate = "48000"
	}
	if rate != "" {
		args = append(args, "-ar", rate)
	}
	if ch != "" {
		args = append(args, "-ac", ch)
	}
	return append(args, "-f", f.muxer, j.output()), note
}

func (j *job) input() string  { return filepath.Join(j.dir, "input") }
func (j *job) output() string { return filepath.Join(j.dir, "output."+j.format) }

// tail keeps the last few KB written to it.
type tail struct{ b []byte }

func (t *tail) Write(p []byte) (int, error) {
	t.b = append(t.b, p...)
	if len(t.b) > 4000 {
		t.b = append([]byte(nil), t.b[len(t.b)-4000:]...)
	}
	return len(p), nil
}

// progress reads ffmpeg's -progress lines.
type progress struct {
	line []byte
	on   func(us int64)
}

func (p *progress) Write(b []byte) (int, error) {
	for _, c := range b {
		if c != '\n' {
			p.line = append(p.line, c)
			continue
		}
		if v, ok := strings.CutPrefix(strings.TrimSpace(string(p.line)), "out_time_us="); ok {
			if us, err := strconv.ParseInt(v, 10, 64); err == nil {
				p.on(us)
			}
		}
		p.line = p.line[:0]
	}
	return len(b), nil
}

func (a *app) convert(ctx context.Context, j *job) error {
	seconds, source, err := a.probe(ctx, j.input())
	if err != nil {
		return err
	}
	var reached int64
	set := func(p *int) { a.mu.Lock(); j.Percent = p; a.mu.Unlock() }
	if seconds == 0 {
		set(nil)
	}
	run := func(quality bool) (string, error) {
		args, note := j.args(source, quality)
		if note != "" {
			a.mu.Lock()
			j.Note = note
			a.mu.Unlock()
		}
		head := append([]string{"-hide_banner", "-nostdin", "-y", "-v", "error", "-nostats", "-progress", "pipe:1"}, input(j.input())...)
		c, e := a.command(ctx, append(head, args...)...), &tail{}
		c.Stderr = e
		c.Stdout = &progress{on: func(us int64) {
			reached = us
			if seconds > 0 {
				p := max(0, min(99, int(float64(us)/1e4/seconds)))
				set(&p)
			}
		}}
		err := c.Run()
		return string(e.b), err
	}
	stderr, err := run(false)
	if err != nil && ctx.Err() == nil && j.format == "ogg" && strings.Contains(stderr, "encoder setup failed") {
		// Vorbis lacks some bitrates at some sample rates; its quality scale always works.
		if _, err = run(true); err == nil {
			a.mu.Lock()
			j.Note = "Vorbis can't do " + j.bitrate + " kbps for this sound, so the nearest quality level was used."
			a.mu.Unlock()
		}
	}
	if ctx.Err() != nil {
		return ctx.Err()
	}
	if err != nil {
		return userError("FFmpeg couldn't convert this file. It may be damaged, or the disk may be full.")
	}
	if reached <= 0 {
		return userError("The result was empty.")
	}
	st, err := os.Stat(j.output())
	if err == nil {
		a.mu.Lock()
		j.Size = st.Size()
		a.mu.Unlock()
	}
	return err
}

func (a *app) run(ctx context.Context, j *job) {
	defer close(j.done)
	defer j.cancel()
	var err error
	select {
	case a.slots <- struct{}{}:
		a.mu.Lock()
		j.Status = "converting"
		a.mu.Unlock()
		c, stop := context.WithTimeout(ctx, timeout)
		err = a.convert(c, j)
		stop()
		<-a.slots
	case <-ctx.Done():
		err = ctx.Err()
	}
	os.Remove(j.input())
	a.mu.Lock()
	defer a.mu.Unlock()
	var u userError
	switch {
	case err == nil:
		p := 100
		j.Status, j.Percent = "done", &p
	case errors.As(err, &u):
		j.Status, j.Error = "failed", string(u)
	case errors.Is(err, context.DeadlineExceeded):
		j.Status, j.Error = "failed", "This took too long and was stopped."
	default:
		j.Status, j.Error = "failed", "Something went wrong: "+err.Error()
	}
}

// ---------- web ----------

func fail(w http.ResponseWriter, code int, msg string) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(code)
	json.NewEncoder(w).Encode(map[string]string{"detail": msg})
}

func (a *app) reply(w http.ResponseWriter, code int, j *job) {
	a.mu.Lock()
	b, _ := json.Marshal(j)
	a.mu.Unlock()
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(code)
	w.Write(b)
}

var reserved = regexp.MustCompile(`(?i)^(con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³])\s*(\.|$)`)

func outputName(original, format string) string {
	name := original[strings.LastIndexAny(original, `\/`)+1:]
	name = strings.Map(func(r rune) rune {
		if !unicode.IsPrint(r) || strings.ContainsRune(`<>:"|?*`, r) {
			return -1
		}
		return r
	}, name)
	stem, ext := name, ""
	if i := strings.LastIndex(name, "."); i > 0 {
		stem, ext = name[:i], name[i+1:]
	}
	stem = strings.Trim(stem, " .")
	if r := []rune(stem); len(r) > 120 {
		stem = string(r[:120])
	}
	if stem == "" {
		stem = "audio"
	}
	if reserved.MatchString(stem) {
		stem = "_" + stem // Windows treats CON.mp3 as a device, not a file
	}
	if strings.EqualFold(ext, format) {
		stem += "-converted"
	}
	return stem + "." + format
}

func (a *app) create(w http.ResponseWriter, r *http.Request) {
	q := r.URL.Query()
	j := &job{ID: token(), Status: "queued", format: q.Get("format"), bitrate: q.Get("bitrate"),
		rate: q.Get("sample_rate"), channels: q.Get("channels"), done: make(chan struct{})}
	if _, ok := formats[j.format]; !ok || vorbisQuality[j.bitrate] == "" || !rates[j.rate] || !channelSet[j.channels] {
		fail(w, 400, "Unknown setting.")
		return
	}
	if r.ContentLength > maxUpload {
		fail(w, 413, "That file is too big.")
		return
	}
	zero := 0
	j.Percent, j.Name, j.dir = &zero, outputName(q.Get("name"), j.format), filepath.Join(a.work, j.ID)
	err := os.Mkdir(j.dir, 0o700)
	var n int64
	if err == nil {
		var f *os.File
		if f, err = os.Create(j.input()); err == nil {
			n, err = io.Copy(f, http.MaxBytesReader(w, r.Body, maxUpload))
			if e := f.Close(); err == nil {
				err = e
			}
		}
	}
	if err != nil || n == 0 {
		os.RemoveAll(j.dir)
		if err != nil {
			fail(w, 500, "Couldn't read that file. The disk may be full.")
		} else {
			fail(w, 400, "That file is empty.")
		}
		return
	}
	ctx, cancel := context.WithCancel(context.Background())
	j.cancel = cancel
	a.mu.Lock()
	a.jobs[j.ID] = j
	a.mu.Unlock()
	a.reply(w, 201, j)
	go a.run(ctx, j)
}

func (a *app) find(w http.ResponseWriter, id string, finished bool) *job {
	a.mu.Lock()
	defer a.mu.Unlock()
	j := a.jobs[id]
	if j == nil {
		fail(w, 404, "That file is no longer here. Convert it again.")
		return nil
	}
	if finished && j.Status != "done" {
		fail(w, 409, "That file isn't ready.")
		return nil
	}
	return j
}

func disposition(kind, name string) string {
	return mime.FormatMediaType(kind, map[string]string{"filename": name})
}

func (a *app) download(w http.ResponseWriter, r *http.Request) {
	j := a.find(w, r.PathValue("id"), true)
	if j == nil {
		return
	}
	f, err := os.Open(j.output())
	if err != nil {
		fail(w, 404, "That file is no longer here. Convert it again.")
		return
	}
	defer f.Close()
	kind := "attachment"
	if r.URL.Query().Has("inline") {
		kind = "inline"
	}
	w.Header().Set("Content-Type", formats[j.format].mime)
	w.Header().Set("Content-Disposition", disposition(kind, j.Name))
	http.ServeContent(w, r, "", time.Time{}, f)
}

func (a *app) findAll(w http.ResponseWriter, ids string) (list []*job) {
	for _, id := range strings.Split(ids, ",") {
		j := a.find(w, id, true)
		if j == nil {
			return nil
		}
		list = append(list, j)
	}
	return list
}

func (a *app) zip(w http.ResponseWriter, r *http.Request) {
	list := a.findAll(w, r.URL.Query().Get("ids"))
	if list == nil {
		return
	}
	w.Header().Set("Content-Type", "application/zip")
	w.Header().Set("Content-Disposition", disposition("attachment", "converted-audio.zip"))
	if writeZip(w, list) != nil {
		panic(http.ErrAbortHandler) // a cut-off download, not a zip that looks complete
	}
}

func writeZip(w io.Writer, list []*job) error {
	z, used := zip.NewWriter(w), map[string]bool{}
	for _, j := range list {
		name := j.Name
		for n := 2; used[strings.ToLower(name)]; n++ {
			name = fmt.Sprintf("%s (%d).%s", strings.TrimSuffix(j.Name, "."+j.format), n, j.format)
		}
		used[strings.ToLower(name)] = true
		e, err := z.CreateHeader(&zip.FileHeader{Name: name, Method: zip.Store, Modified: time.Now()})
		if err == nil {
			err = copyFile(e, j.output())
		}
		if err != nil {
			return err
		}
	}
	return z.Close()
}

func (a *app) remove(w http.ResponseWriter, r *http.Request) {
	j := a.find(w, r.PathValue("id"), false)
	if j == nil {
		return
	}
	a.mu.Lock()
	delete(a.jobs, j.ID)
	a.mu.Unlock()
	j.cancel()
	<-j.done
	os.RemoveAll(j.dir)
	w.WriteHeader(204)
}

// alive stays open as long as a window shows the page; when the last one goes, the app exits.
func (a *app) alive(w http.ResponseWriter, r *http.Request) {
	a.windows.Add(1)
	a.everAttached.Store(1)
	defer func() { a.lastSeen.Store(time.Now().UnixNano()); a.windows.Add(-1) }()
	w.Header().Set("Content-Type", "text/event-stream")
	for {
		if _, err := io.WriteString(w, ": here\n\n"); err != nil {
			return
		}
		w.(http.Flusher).Flush()
		select {
		case <-r.Context().Done():
			return
		case <-time.After(5 * time.Second):
		}
	}
}

// guard lets in only our own window: right address, our cookie, and no requests from other websites.
func (a *app) guard(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		h := w.Header()
		h.Set("Content-Security-Policy", "default-src 'none'; script-src 'self'; connect-src 'self'; media-src 'self'; img-src 'self' data:; style-src 'unsafe-inline'; font-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
		h.Set("X-Content-Type-Options", "nosniff")
		h.Set("Referrer-Policy", "no-referrer")
		h.Set("Cache-Control", "no-cache")
		if r.Host != a.host {
			fail(w, 403, "Wrong address.")
			return
		}
		if r.URL.Path == "/open" && r.URL.Query().Get("t") == a.token {
			http.SetCookie(w, &http.Cookie{Name: "ichos" + a.host[strings.Index(a.host, ":")+1:], Value: a.token, Path: "/", HttpOnly: true, SameSite: http.SameSiteStrictMode})
			// A page, not a redirect: a Strict cookie isn't sent on a redirect started outside the site.
			h.Set("Content-Type", "text/html")
			h.Set("Refresh", "0;url=/")
			io.WriteString(w, "<!DOCTYPE html><title>Ichos</title><style>html{background:#c7b5ff}</style>")
			return
		}
		c, err := r.Cookie("ichos" + a.host[strings.Index(a.host, ":")+1:])
		if err != nil || c.Value != a.token {
			fail(w, 403, "Open Ichos from its icon.")
			return
		}
		if s := r.Header.Get("Sec-Fetch-Site"); r.Method != "GET" && s != "" && s != "same-origin" && s != "none" {
			fail(w, 403, "Cross-site request refused.")
			return
		}
		next.ServeHTTP(w, r)
	})
}

func (a *app) handler() http.Handler {
	m := http.NewServeMux()
	serve := func(route, file, kind string) {
		m.HandleFunc("GET "+route, func(w http.ResponseWriter, r *http.Request) {
			b, _ := files.ReadFile("build/web/" + file)
			w.Header().Set("Content-Type", kind)
			w.Write(b)
		})
	}
	serve("/{$}", "index.html", "text/html; charset=utf-8")
	serve("/static/app.js", "app.js", "text/javascript; charset=utf-8")
	serve("/static/desktop.js", "desktop.js", "text/javascript; charset=utf-8")
	serve("/static/caveat.woff2", "caveat.woff2", "font/woff2")
	serve("/static/rubik.woff2", "rubik.woff2", "font/woff2")
	serve("/licences", "licences.txt", "text/plain; charset=utf-8")
	m.HandleFunc("POST /api/jobs", a.create)
	m.HandleFunc("GET /api/jobs/zip", a.zip)
	m.HandleFunc("GET /api/jobs/{id}", func(w http.ResponseWriter, r *http.Request) {
		if j := a.find(w, r.PathValue("id"), false); j != nil {
			a.reply(w, 200, j)
		}
	})
	m.HandleFunc("GET /api/jobs/{id}/download", a.download)
	m.HandleFunc("DELETE /api/jobs/{id}", a.remove)
	m.HandleFunc("GET /api/alive", a.alive)
	m.HandleFunc("POST /api/jobs/{id}/save", a.save)
	m.HandleFunc("POST /api/reveal", a.reveal)
	m.HandleFunc("POST /api/update", checkUpdate)
	m.HandleFunc("POST /api/update/open", func(w http.ResponseWriter, r *http.Request) {
		openBrowser(releasePage)
		w.WriteHeader(204)
	})
	return a.guard(m)
}

// ---------- start and stop ----------

func start() (*app, net.Listener, string, error) {
	base, err := os.UserCacheDir() // %LOCALAPPDATA% on Windows
	if err != nil {
		return nil, nil, "", err
	}
	dir := filepath.Join(base, "Ichos")
	if err = os.MkdirAll(dir, 0o700); err != nil {
		return nil, nil, "", err
	}
	old, _ := filepath.Glob(filepath.Join(dir, "work-*")) // left by a crash
	for _, p := range old {
		if st, err := os.Stat(p); err == nil && time.Since(st.ModTime()) > 24*time.Hour {
			os.RemoveAll(p)
		}
	}
	a := &app{jobs: map[string]*job{}, slots: make(chan struct{}, parallel), token: token()}
	if a.ffmpeg, err = unpack(dir); err != nil {
		return nil, nil, "", fmt.Errorf("couldn't set up FFmpeg: %w", err)
	}
	if a.work, err = os.MkdirTemp(dir, "work-"); err != nil {
		return nil, nil, "", err
	}
	// A fixed port keeps the page's remembered settings; any free one will do if it's taken.
	ln, err := net.Listen("tcp4", "127.0.0.1:47823")
	if err != nil {
		ln, err = net.Listen("tcp4", "127.0.0.1:0")
	}
	if err != nil {
		os.RemoveAll(a.work)
		return nil, nil, "", err
	}
	a.host = ln.Addr().String()
	return a, ln, dir, nil
}

func (a *app) stop() {
	a.mu.Lock()
	list := make([]*job, 0, len(a.jobs))
	for _, j := range a.jobs {
		list = append(list, j)
	}
	a.mu.Unlock()
	for _, j := range list {
		j.cancel()
		<-j.done
	}
	os.RemoveAll(a.work)
}

func main() {
	a, ln, dir, err := start()
	if err != nil {
		alert("Ichos couldn't start: " + err.Error())
		os.Exit(1)
	}
	go http.Serve(ln, a.handler())
	link := "http://" + a.host + "/open?t=" + url.QueryEscape(a.token)
	openWindow(link, dir)
	began, retried := time.Now(), false
	for range time.Tick(time.Second) {
		if a.windows.Load() > 0 {
			continue
		}
		if a.everAttached.Load() == 0 {
			if !retried && time.Since(began) > 20*time.Second {
				retried = true
				openBrowser(link) // the app window never appeared
			}
			if time.Since(began) > 2*time.Minute {
				break
			}
		} else if time.Since(time.Unix(0, a.lastSeen.Load())) > 8*time.Second { // long enough for a reload
			break
		}
	}
	a.stop()
}
