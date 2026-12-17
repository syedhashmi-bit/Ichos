//go:build !windows

// Only for testing on the server: prints the link instead of opening a window.
package main

import (
	"fmt"
	"os/exec"
)

const exeSuffix = ""

func hide(*exec.Cmd)            {}
func openWindow(link, _ string) { fmt.Println(link) }
func openBrowser(string)        {}
func alert(text string)         { fmt.Println(text) }
