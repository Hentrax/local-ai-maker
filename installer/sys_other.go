//go:build !windows

package main

import (
	"bufio"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"syscall"
	"time"
)

// These exist so the tests and the build run on Linux CI; the installer itself targets Windows 11.

func totalRAMGB() float64 {
	f, err := os.Open("/proc/meminfo")
	if err != nil {
		return 0
	}
	defer f.Close()
	sc := bufio.NewScanner(f)
	for sc.Scan() {
		if strings.HasPrefix(sc.Text(), "MemTotal:") {
			fields := strings.Fields(sc.Text())
			if len(fields) >= 2 {
				kb, _ := strconv.ParseFloat(fields[1], 64)
				return kb / (1 << 20)
			}
		}
	}
	return 0
}

func freeDiskGB(path string) float64 {
	p := path
	for {
		if _, err := os.Stat(p); err == nil {
			break
		}
		parent := filepath.Dir(p)
		if parent == p {
			break
		}
		p = parent
	}
	var st syscall.Statfs_t
	if err := syscall.Statfs(p, &st); err != nil {
		return 0
	}
	return float64(st.Bavail) * float64(st.Bsize) / (1 << 30)
}

func hideWindow(c *exec.Cmd) {}

func createShortcut(lnk, target, args, workdir, icon string) error {
	return fmt.Errorf("shortcuts are only created on Windows")
}

func startMenuDir() string { return filepath.Join(os.TempDir(), "start-menu") }

const isWindows = false

// The opening window exists on Windows only; elsewhere the work runs in the foreground.
func runSplash(sp *splash, cancel func()) {
	for {
		if _, failed, _, finished := sp.snapshot(); failed != "" || finished {
			return
		}
		time.Sleep(100 * time.Millisecond)
	}
}

func attachParentConsole() {}

// The Visual C++ runtime is a Windows matter.
func vcRuntimeOK(minMinor int) error { return nil }

func pagingFiles() ([]string, bool) { return nil, false }

func setRegValues(values []regValue) error { return nil }

func runElevated(file, params string) (uint32, error) { return 0, nil }

func lowPriority() {}
