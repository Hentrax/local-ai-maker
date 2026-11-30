//go:build windows

package main

import (
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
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
func createShortcut(lnk, target, args, workdir, icon string) error {
	script := `$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:LAM_LNK);` +
		`$s.TargetPath=$env:LAM_TARGET;$s.Arguments=$env:LAM_ARGS;$s.WorkingDirectory=$env:LAM_DIR;` +
		`if($env:LAM_ICON){$s.IconLocation=$env:LAM_ICON};` +
		`$s.Description='Local AI Maker';$s.Save()`
	if err := os.MkdirAll(filepath.Dir(lnk), 0o755); err != nil {
		return err
	}
	c := exec.Command("powershell", "-NoProfile", "-NonInteractive", "-Command", script)
	c.Env = append(os.Environ(), "LAM_LNK="+lnk, "LAM_TARGET="+target, "LAM_ARGS="+args, "LAM_DIR="+workdir,
		"LAM_ICON="+icon)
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

var (
	advapi32             = syscall.NewLazyDLL("advapi32.dll")
	procRegGetValue      = advapi32.NewProc("RegGetValueW")
	shell32              = syscall.NewLazyDLL("shell32.dll")
	procShellExecEx      = shell32.NewProc("ShellExecuteExW")
	procWaitForSingle    = kernel32.NewProc("WaitForSingleObject")
	procExitCode         = kernel32.NewProc("GetExitCodeProcess")
	procIsUserAnAdmin    = shell32.NewProc("IsUserAnAdmin")
	ole32                = syscall.NewLazyDLL("ole32.dll")
	procCoInitializeEx   = ole32.NewProc("CoInitializeEx")
	procCoUninitialize   = ole32.NewProc("CoUninitialize")
	procForegroundWindow = syscall.NewLazyDLL("user32.dll").NewProc("GetForegroundWindow")
	procRegCreateKeyEx   = advapi32.NewProc("RegCreateKeyExW")
	procRegSetValueEx    = advapi32.NewProc("RegSetValueExW")
	procRegCloseKey      = advapi32.NewProc("RegCloseKey")
	procSHChangeNotify   = shell32.NewProc("SHChangeNotify")
)

// setRegValues writes string values under HKEY_CURRENT_USER, then tells Explorer that file
// associations changed (so a .laim file shows its new type without a restart).
func setRegValues(values []regValue) error {
	const hkcu, keyWrite, regSZ = 0x80000001, 0x20006, 1
	for _, v := range values {
		key, _ := syscall.UTF16PtrFromString(v.Key)
		var h syscall.Handle
		if r, _, _ := procRegCreateKeyEx.Call(hkcu, uintptr(unsafe.Pointer(key)), 0, 0, 0, keyWrite, 0,
			uintptr(unsafe.Pointer(&h)), 0); r != 0 {
			return fmt.Errorf(`HKCU\%s: error %d`, v.Key, r)
		}
		data, _ := syscall.UTF16FromString(v.Value)
		var name *uint16
		if v.Name != "" {
			name, _ = syscall.UTF16PtrFromString(v.Name)
		}
		r, _, _ := procRegSetValueEx.Call(uintptr(h), uintptr(unsafe.Pointer(name)), 0, regSZ,
			uintptr(unsafe.Pointer(&data[0])), uintptr(len(data)*2))
		procRegCloseKey.Call(uintptr(h))
		if r != 0 {
			return fmt.Errorf(`HKCU\%s %q: error %d`, v.Key, v.Name, r)
		}
	}
	const shcneAssocChanged = 0x08000000
	procSHChangeNotify.Call(shcneAssocChanged, 0, 0, 0)
	return nil
}

// regDWORD reads a DWORD under HKEY_LOCAL_MACHINE, in the 64-bit view of the registry.
func regDWORD(key, value string) (uint32, bool) {
	k, _ := syscall.UTF16PtrFromString(key)
	v, _ := syscall.UTF16PtrFromString(value)
	var data, size uint32 = 0, 4
	const hklm, rtDWORD, view64 = 0x80000002, 0x10, 0x10000
	r, _, _ := procRegGetValue.Call(hklm, uintptr(unsafe.Pointer(k)), uintptr(unsafe.Pointer(v)), rtDWORD|view64,
		0, uintptr(unsafe.Pointer(&data)), uintptr(unsafe.Pointer(&size)))
	return data, r == 0
}

// pagingFiles returns the paging file settings of Windows ("C:\pagefile.sys 0 0", "?:\pagefile.sys"…);
// ok is false when they could not be read.
func pagingFiles() ([]string, bool) {
	k, _ := syscall.UTF16PtrFromString(`SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management`)
	v, _ := syscall.UTF16PtrFromString("PagingFiles")
	const hklm, rtMultiSZ, view64 = 0x80000002, 0x20, 0x10000
	var size uint32
	if r, _, _ := procRegGetValue.Call(hklm, uintptr(unsafe.Pointer(k)), uintptr(unsafe.Pointer(v)), rtMultiSZ|view64,
		0, 0, uintptr(unsafe.Pointer(&size))); r != 0 {
		return nil, r == 2 // ERROR_FILE_NOT_FOUND: no value at all, that is no paging file
	}
	if size < 2 {
		return nil, true
	}
	buf := make([]uint16, size/2)
	if r, _, _ := procRegGetValue.Call(hklm, uintptr(unsafe.Pointer(k)), uintptr(unsafe.Pointer(v)), rtMultiSZ|view64,
		0, uintptr(unsafe.Pointer(&buf[0])), uintptr(unsafe.Pointer(&size))); r != 0 {
		return nil, false
	}
	var out []string
	for start, i := 0, 0; i < len(buf); i++ {
		if buf[i] == 0 {
			if i > start {
				out = append(out, syscall.UTF16ToString(buf[start:i]))
			}
			start = i + 1
		}
	}
	return out, true
}

// vcRuntimeOK checks the Microsoft Visual C++ runtime (x64) torch and llama.cpp load: registered
// as installed, version 14.minMinor or newer, and its DLLs in System32.
func vcRuntimeOK(minMinor int) error {
	const key = `SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64`
	inst, ok1 := regDWORD(key, "Installed")
	major, ok2 := regDWORD(key, "Major")
	minor, ok3 := regDWORD(key, "Minor")
	if !ok1 || !ok2 || !ok3 || inst != 1 {
		return fmt.Errorf("the Microsoft Visual C++ runtime is not installed")
	}
	if major < 14 || (major == 14 && int(minor) < minMinor) {
		return fmt.Errorf("the Microsoft Visual C++ runtime is too old (14.%d, 14.%d or newer needed)", minor, minMinor)
	}
	for _, dll := range []string{"vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll"} {
		if _, err := os.Stat(filepath.Join(os.Getenv("WINDIR"), "System32", dll)); err != nil {
			return fmt.Errorf("the Microsoft Visual C++ runtime is incomplete (%s missing)", dll)
		}
	}
	return nil
}

type shellExecuteInfo struct {
	Size         uint32
	Mask         uint32
	Hwnd         uintptr
	Verb         *uint16
	File         *uint16
	Parameters   *uint16
	Directory    *uint16
	Show         int32
	InstApp      uintptr
	IDList       uintptr
	Class        *uint16
	KeyClass     uintptr
	HotKey       uint32
	IconOrSystem uintptr
	Process      uintptr
}

// runElevated runs file with administrator rights and waits for its exit code. Already
// elevated (an administrator session without UAC, Windows Sandbox): started directly.
// Otherwise through Windows' permission prompt (ShellExecuteEx "runas"), on a COM-initialised
// thread as Microsoft asks, owned by the foreground window so the prompt comes to the front
// instead of only flashing in the taskbar.
func runElevated(file, params string) (uint32, error) {
	if r, _, _ := procIsUserAnAdmin.Call(); r != 0 {
		c := exec.Command(file)
		c.SysProcAttr = &syscall.SysProcAttr{CmdLine: syscall.EscapeArg(file) + " " + params}
		err := c.Run()
		if ee, ok := err.(*exec.ExitError); ok {
			return uint32(ee.ExitCode()), nil
		}
		return 0, err
	}
	runtime.LockOSThread()
	defer runtime.UnlockOSThread()
	procCoInitializeEx.Call(0, 0x2|0x4) // COINIT_APARTMENTTHREADED | COINIT_DISABLE_OLE1DDE
	defer procCoUninitialize.Call()
	verb, _ := syscall.UTF16PtrFromString("runas")
	f, _ := syscall.UTF16PtrFromString(file)
	p, _ := syscall.UTF16PtrFromString(params)
	owner, _, _ := procForegroundWindow.Call()
	info := shellExecuteInfo{Mask: 0x40 | 0x100, Hwnd: owner, Verb: verb, File: f, Parameters: p, Show: 1} // NOCLOSEPROCESS | NOASYNC
	info.Size = uint32(unsafe.Sizeof(info))
	if r, _, err := procShellExecEx.Call(uintptr(unsafe.Pointer(&info))); r == 0 {
		if errno, ok := err.(syscall.Errno); ok && errno == 1223 { // ERROR_CANCELLED
			return 0, fmt.Errorf("Windows did not get permission to install the Microsoft Visual C++ runtime: " +
				"run the installation again and answer Yes to Windows' prompt")
		}
		return 0, fmt.Errorf("could not start the Microsoft Visual C++ installer: %v", err)
	}
	defer syscall.CloseHandle(syscall.Handle(info.Process))
	procWaitForSingle.Call(info.Process, 0xFFFFFFFF)
	var code uint32
	procExitCode.Call(info.Process, uintptr(unsafe.Pointer(&code)))
	return code, nil
}

// lowPriority puts the installer below normal priority: the processes it starts (uv, the Visual
// C++ installer) inherit it, and its own disk work (unpacking) gets background I/O priority, so
// Windows and the application stay responsive while thousands of files are written.
func lowPriority() {
	set := kernel32.NewProc("SetPriorityClass")
	self, _ := syscall.GetCurrentProcess()
	set.Call(uintptr(self), 0x00004000) // BELOW_NORMAL_PRIORITY_CLASS: inherited by child processes
	set.Call(uintptr(self), 0x00100000) // PROCESS_MODE_BACKGROUND_BEGIN: low disk and memory priority
}
