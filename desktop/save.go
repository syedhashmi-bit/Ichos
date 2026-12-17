// Saving, showing the saved file, and the update check (only when asked).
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

// free returns path, or "a (2).mp3" and so on if it is taken.
func free(path string) string {
	ext := filepath.Ext(path)
	stem := strings.TrimSuffix(path, ext)
	for n := 2; ; n++ {
		if _, err := os.Lstat(path); errors.Is(err, os.ErrNotExist) || n > 999 {
			return path
		}
		path = fmt.Sprintf("%s (%d)%s", stem, n, ext)
	}
}

// choose asks where to save. If the window can't be shown, it picks a free name in Downloads.
func choose(name, ext string) (string, error) {
	dir, err := downloads()
	if err != nil {
		return "", err
	}
	path, err := askPath(dir, filepath.Base(free(filepath.Join(dir, name))), ext)
	if err != nil {
		return free(filepath.Join(dir, name)), nil
	}
	if path != "" && !strings.EqualFold(filepath.Ext(path), "."+ext) {
		path = free(path + "." + ext) // Windows hasn't asked about replacing this one
	}
	return path, nil
}

// write fills a temporary file first, so a failed save never damages a file being replaced.
func write(path string, fill func(io.Writer) error) error {
	f, err := os.CreateTemp(filepath.Dir(path), "ichos-*.tmp")
	if err != nil {
		return err
	}
	err = fill(f)
	if e := f.Close(); err == nil {
		err = e
	}
	if err == nil {
		err = os.Rename(f.Name(), path)
	}
	if err != nil {
		os.Remove(f.Name()) // ours: CreateTemp made it
	}
	return err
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
	if !a.asking.TryLock() {
		fail(w, 409, "A save window is already open.")
		return
	}
	defer a.asking.Unlock()
	path, err := choose(name, strings.TrimPrefix(filepath.Ext(name), "."))
	w.Header().Set("Content-Type", "application/json")
	if err == nil && path == "" {
		io.WriteString(w, `{"cancelled":true}`)
		return
	}
	if err == nil {
		err = write(path, func(f io.Writer) error {
			if isZip {
				return writeZip(f, list)
			}
			return copyFile(f, list[0].output())
		})
	}
	if err != nil {
		fail(w, 500, "Couldn't save there. The folder may be protected, the disk may be full, or the file may be open in another program.")
		return
	}
	a.mu.Lock()
	a.saved = path
	a.mu.Unlock()
	folder := filepath.Dir(path)
	if b := filepath.Base(folder); b != string(filepath.Separator) {
		folder = b // "Downloads", but "D:\\" for the top of a drive
	}
	json.NewEncoder(w).Encode(map[string]string{"name": filepath.Base(path), "folder": folder})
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
