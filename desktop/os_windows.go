package main

import (
	"os"
	"os/exec"
	"path/filepath"
	"syscall"
	"unsafe"

	"golang.org/x/sys/windows"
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

// downloads asks Windows, since the folder may have been moved (to OneDrive or another drive).
func downloads() (string, error) {
	return windows.KnownFolderPath(windows.FOLDERID_Downloads, windows.KF_FLAG_CREATE)
}

func showFile(path string) {
	c := exec.Command(filepath.Join(os.Getenv("SystemRoot"), "explorer.exe"))
	// Explorer wants the quotes around the path only. File names can't contain quotes.
	c.SysProcAttr = &syscall.SysProcAttr{CmdLine: `explorer.exe /select,"` + path + `"`}
	c.Start()
}

func alert(text string) {
	t, _ := syscall.UTF16PtrFromString(text)
	c, _ := syscall.UTF16PtrFromString("Ichos")
	syscall.NewLazyDLL("user32.dll").NewProc("MessageBoxW").Call(0, uintptr(unsafe.Pointer(t)), uintptr(unsafe.Pointer(c)), 0x10)
}
