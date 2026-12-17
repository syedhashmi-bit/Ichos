// Saving to Downloads, showing the saved file, and the update check (only when asked).
package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"time"
)

var version = "dev" // set by build.py

const (
	latestAPI   = "https://api.github.com/repos/syedhashmi-bit/Ichos/releases/latest"
	releasePage = "https://github.com/syedhashmi-bit/Ichos/releases/latest"
)

// createNew never overwrites: "a.mp3", then "a (2).mp3" and so on.
func createNew(dir, name string) (*os.File, error) {
	ext := filepath.Ext(name)
	stem := strings.TrimSuffix(name, ext)
	for n := 2; ; n++ {
		f, err := os.OpenFile(filepath.Join(dir, name), os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0o644)
		if !errors.Is(err, os.ErrExist) || n > 999 {
			return f, err
		}
		name = fmt.Sprintf("%s (%d)%s", stem, n, ext)
	}
}

func (a *app) save(w http.ResponseWriter, r *http.Request) {
	var list []*job
	name, isZip := "converted-audio.zip", r.PathValue("id") == "zip"
	if isZip {
		if list = a.findAll(w, r.URL.Query().Get("ids")); list == nil {
			return
		}
	} else {
		j := a.find(w, r.PathValue("id"), true)
		if j == nil {
			return
		}
		list, name = []*job{j}, j.Name
	}
	path, err := func() (string, error) {
		dir, err := downloads()
		if err != nil {
			return "", err
		}
		f, err := createNew(dir, name)
		if err != nil {
			return "", err
		}
		if isZip {
			err = writeZip(f, list)
		} else {
			err = copyFile(f, list[0].output())
		}
		if e := f.Close(); err == nil {
			err = e
		}
		if err != nil {
			os.Remove(f.Name()) // ours: createNew made it
		}
		return f.Name(), err
	}()
	if err != nil {
		fail(w, 500, "Couldn't save to your Downloads folder. The disk may be full, or the folder may be protected.")
		return
	}
	a.mu.Lock()
	a.saved = path
	a.mu.Unlock()
	w.Header().Set("Content-Type", "application/json")
	json.NewEncoder(w).Encode(map[string]string{"name": filepath.Base(path), "folder": filepath.Base(filepath.Dir(path))})
}

func copyFile(to io.Writer, from string) error {
	f, err := os.Open(from)
	if err != nil {
		return err
	}
	defer f.Close()
	_, err = io.Copy(to, f)
	return err
}

// reveal takes no path from the page: it only ever shows the last file we saved.
func (a *app) reveal(w http.ResponseWriter, r *http.Request) {
	a.mu.Lock()
	path := a.saved
	a.mu.Unlock()
	if path == "" {
		fail(w, 404, "Nothing has been saved yet.")
		return
	}
	showFile(path)
	w.WriteHeader(204)
}

// newer compares plain versions like 1.0.10 and 1.0.9.
func newer(latest, current string) bool {
	a, b := strings.Split(latest, "."), strings.Split(current, ".")
	for i := range max(len(a), len(b)) {
		var x, y int
		if i < len(a) {
			x, _ = strconv.Atoi(a[i])
		}
		if i < len(b) {
			y, _ = strconv.Atoi(b[i])
		}
		if x != y {
			return x > y
		}
	}
	return false
}

func checkUpdate(w http.ResponseWriter, r *http.Request) {
	latest, err := func() (string, error) {
		ctx, stop := context.WithTimeout(r.Context(), 10*time.Second)
		defer stop()
		q, _ := http.NewRequestWithContext(ctx, "GET", latestAPI, nil)
		q.Header.Set("User-Agent", "Ichos")
		res, err := http.DefaultClient.Do(q)
		if err != nil {
			return "", err
		}
		defer res.Body.Close()
		var d struct {
			Tag string `json:"tag_name"`
		}
		err = json.NewDecoder(io.LimitReader(res.Body, 1<<20)).Decode(&d)
		if err != nil || res.StatusCode != 200 || d.Tag == "" {
			return "", errors.New("no answer")
		}
		return strings.TrimPrefix(d.Tag, "v"), nil
	}()
	if err != nil {
		fail(w, 502, "Couldn't check for updates. Are you online?")
		return
	}
	w.Header().Set("Content-Type", "application/json")
	json.NewEncoder(w).Encode(map[string]any{"latest": latest, "newer": newer(latest, version)})
}
