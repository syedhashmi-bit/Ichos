//go:build !windows

// Only for testing on the server: prints the link instead of opening a window.
package main

import (
	"fmt"
	"os"
	"os/exec"
)

const exeSuffix = ""

func hide(*exec.Cmd)             {}
func openWindow(link, _ string)  { fmt.Println(link) }
func openBrowser(link string)    { fmt.Println("browser", link) }
func showFile(path string)       { fmt.Println("show", path) }
func downloads() (string, error) { return os.Getenv("ICHOS_TEST_DOWNLOADS"), nil }
func alert(text string)          { fmt.Println(text) }
