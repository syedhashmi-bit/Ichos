package main

import (
	"os"
	"os/exec"
	"path/filepath"
	"syscall"
	"unsafe"
)

const exeSuffix = ".exe"

func hide(c *exec.Cmd) {
	const noWindow, belowNormal = 0x08000000, 0x00004000
	c.SysProcAttr = &syscall.SysProcAttr{HideWindow: true, CreationFlags: noWindow | belowNormal}
}

// openWindow uses Edge (part of Windows) or Chrome as a plain app window, with its own profile.
func openWindow(link, dir string) {
	for _, root := range []string{"ProgramFiles(x86)", "ProgramFiles", "LocalAppData"} {
		for _, exe := range []string{`Microsoft\Edge\Application\msedge.exe`, `Google\Chrome\Application\chrome.exe`} {
			path := filepath.Join(os.Getenv(root), exe)
			if _, err := os.Stat(path); os.Getenv(root) == "" || err != nil {
				continue
			}
			c := exec.Command(path, "--app="+link, "--user-data-dir="+filepath.Join(dir, "window"), "--window-size=1280,960",
				"--no-first-run", "--no-default-browser-check", "--disable-background-mode", "--disable-sync")
			if c.Start() == nil {
				return
			}
		}
	}
	openBrowser(link)
}

func openBrowser(link string) {
	exec.Command(filepath.Join(os.Getenv("SystemRoot"), "System32", "rundll32.exe"), "url.dll,FileProtocolHandler", link).Start()
}

func alert(text string) {
	t, _ := syscall.UTF16PtrFromString(text)
	c, _ := syscall.UTF16PtrFromString("Ichos")
	syscall.NewLazyDLL("user32.dll").NewProc("MessageBoxW").Call(0, uintptr(unsafe.Pointer(t)), uintptr(unsafe.Pointer(c)), 0x10)
}
