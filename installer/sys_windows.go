//go:build windows

package main

import (
	"os"
	"os/exec"
	"path/filepath"
	"syscall"
	"unsafe"
)

var (
	kernel32         = syscall.NewLazyDLL("kernel32.dll")
	procMemStatus    = kernel32.NewProc("GlobalMemoryStatusEx")
	procDiskFreeSpcE = kernel32.NewProc("GetDiskFreeSpaceExW")
)

type memoryStatusEx struct {
	Length               uint32
	MemoryLoad           uint32
	TotalPhys            uint64
	AvailPhys            uint64
	TotalPageFile        uint64
	AvailPageFile        uint64
	TotalVirtual         uint64
	AvailVirtual         uint64
	AvailExtendedVirtual uint64
}

func totalRAMGB() float64 {
	var m memoryStatusEx
	m.Length = uint32(unsafe.Sizeof(m))
	r, _, _ := procMemStatus.Call(uintptr(unsafe.Pointer(&m)))
	if r == 0 {
		return 0
	}
	return float64(m.TotalPhys) / (1 << 30)
}

// freeDiskGB returns the free space of the volume holding path (or its nearest existing parent).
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
	ptr, err := syscall.UTF16PtrFromString(p)
	if err != nil {
		return 0
	}
	var free, total, totalFree uint64
	r, _, _ := procDiskFreeSpcE.Call(uintptr(unsafe.Pointer(ptr)),
		uintptr(unsafe.Pointer(&free)), uintptr(unsafe.Pointer(&total)), uintptr(unsafe.Pointer(&totalFree)))
	if r == 0 {
		return 0
	}
	return float64(free) / (1 << 30)
}

// hideWindow keeps a child console from flashing up.
func hideWindow(c *exec.Cmd) {
	c.SysProcAttr = &syscall.SysProcAttr{HideWindow: true}
}

// createShortcut writes a .lnk in the user's Start menu folder (no registry).
func createShortcut(lnk, target, args, workdir string) error {
	script := `$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:LAM_LNK);` +
		`$s.TargetPath=$env:LAM_TARGET;$s.Arguments=$env:LAM_ARGS;$s.WorkingDirectory=$env:LAM_DIR;` +
		`$s.Description='Local AI Maker';$s.Save()`
	if err := os.MkdirAll(filepath.Dir(lnk), 0o755); err != nil {
		return err
	}
	c := exec.Command("powershell", "-NoProfile", "-NonInteractive", "-Command", script)
	c.Env = append(os.Environ(), "LAM_LNK="+lnk, "LAM_TARGET="+target, "LAM_ARGS="+args, "LAM_DIR="+workdir)
	hideWindow(c)
	if out, err := c.CombinedOutput(); err != nil {
		return &shortcutError{string(out), err}
	}
	return nil
}

type shortcutError struct {
	out string
	err error
}

func (e *shortcutError) Error() string { return e.err.Error() + ": " + e.out }

func startMenuDir() string {
	return filepath.Join(os.Getenv("APPDATA"), "Microsoft", "Windows", "Start Menu", "Programs")
}

const isWindows = true
