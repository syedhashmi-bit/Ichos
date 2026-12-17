package main

import (
	"fmt"
	"runtime"
	"strings"
	"syscall"
	"unsafe"

	"golang.org/x/sys/windows"
)

// openFileName is OPENFILENAMEW.
type openFileName struct {
	size                   uint32
	owner, instance        uintptr
	filter, customFilter   *uint16
	maxCustom, filterIndex uint32
	file                   *uint16
	maxFile                uint32
	fileTitle              *uint16
	maxFileTitle           uint32
	initialDir, title      *uint16
	flags                  uint32
	fileOffset, extOffset  uint16
	defExt                 *uint16
	custData, hook         uintptr
	template               *uint16
	reserved               uintptr
	reserved2, flagsEx     uint32
}

var _ [152]byte = [unsafe.Sizeof(openFileName{})]byte{} // the size Windows expects on x64

// askPath shows the Windows "Save As" window. An empty path means the user cancelled.
func askPath(dir, name, ext string) (string, error) {
	runtime.LockOSThread()
	defer runtime.UnlockOSThread()
	if windows.CoInitializeEx(0, windows.COINIT_APARTMENTTHREADED) == nil {
		defer windows.CoUninitialize()
	}
	const overwritePrompt, hideReadOnly, noChangeDir, pathMustExist, noReadOnly, explorer, sizing = 0x2, 0x4, 0x8, 0x800, 0x8000, 0x80000, 0x800000
	buf := make([]uint16, 32768)
	copy(buf, syscall.StringToUTF16(name))
	filter := windows.StringToUTF16(strings.ToUpper(ext) + " file (*." + ext + ")|*." + ext + "|")
	for i, c := range filter {
		if c == '|' {
			filter[i] = 0
		}
	}
	// The window the user just clicked in is ours; owning the dialog to it keeps the dialog in front.
	user32, comdlg := windows.NewLazySystemDLL("user32.dll"), windows.NewLazySystemDLL("comdlg32.dll")
	owner, _, _ := user32.NewProc("GetForegroundWindow").Call()
	o := openFileName{owner: owner, filter: &filter[0], filterIndex: 1, file: &buf[0], maxFile: uint32(len(buf)),
		// Always passing Downloads makes Windows reopen the folder used last time.
		initialDir: windows.StringToUTF16Ptr(dir), title: windows.StringToUTF16Ptr("Save As"),
		flags: overwritePrompt | hideReadOnly | noChangeDir | pathMustExist | noReadOnly | explorer | sizing}
	if len(ext) == 3 { // Windows documents only three letters here; save() adds .flac and .opus
		o.defExt = windows.StringToUTF16Ptr(ext)
	}
	o.size = uint32(unsafe.Sizeof(o))
	if ok, _, _ := comdlg.NewProc("GetSaveFileNameW").Call(uintptr(unsafe.Pointer(&o))); ok != 0 {
		return windows.UTF16ToString(buf), nil
	}
	if code, _, _ := comdlg.NewProc("CommDlgExtendedError").Call(); code != 0 {
		return "", fmt.Errorf("save window error %#x", code)
	}
	return "", nil
}
