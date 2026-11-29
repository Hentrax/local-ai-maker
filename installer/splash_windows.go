//go:build windows

package main

import (
	"os"
	"runtime"
	"syscall"
	"time"
	"unsafe"
)

// The opening window, drawn with plain Win32 calls (no dependency): title, the three things
// installed before the application can open, a progress bar and a status line. Colours follow
// the application's light theme.

var (
	user32 = syscall.NewLazyDLL("user32.dll")
	gdi32  = syscall.NewLazyDLL("gdi32.dll")

	pRegisterClassEx    = user32.NewProc("RegisterClassExW")
	pCreateWindowEx     = user32.NewProc("CreateWindowExW")
	pDefWindowProc      = user32.NewProc("DefWindowProcW")
	pGetMessage         = user32.NewProc("GetMessageW")
	pTranslateMessage   = user32.NewProc("TranslateMessage")
	pDispatchMessage    = user32.NewProc("DispatchMessageW")
	pPostQuitMessage    = user32.NewProc("PostQuitMessage")
	pDestroyWindow      = user32.NewProc("DestroyWindow")
	pShowWindow         = user32.NewProc("ShowWindow")
	pUpdateWindow       = user32.NewProc("UpdateWindow")
	pSetTimer           = user32.NewProc("SetTimer")
	pInvalidateRect     = user32.NewProc("InvalidateRect")
	pBeginPaint         = user32.NewProc("BeginPaint")
	pEndPaint           = user32.NewProc("EndPaint")
	pGetClientRect      = user32.NewProc("GetClientRect")
	pFillRect           = user32.NewProc("FillRect")
	pDrawText           = user32.NewProc("DrawTextW")
	pLoadCursor         = user32.NewProc("LoadCursorW")
	pLoadIcon           = user32.NewProc("LoadIconW")
	pGetSystemMetrics   = user32.NewProc("GetSystemMetrics")
	pAdjustWindowRect   = user32.NewProc("AdjustWindowRect")
	pSetProcessDPIAware = user32.NewProc("SetProcessDPIAware")
	pGetDpiForSystem    = user32.NewProc("GetDpiForSystem")

	pCreateFont             = gdi32.NewProc("CreateFontW")
	pCreateSolidBrush       = gdi32.NewProc("CreateSolidBrush")
	pSelectObject           = gdi32.NewProc("SelectObject")
	pDeleteObject           = gdi32.NewProc("DeleteObject")
	pSetTextColor           = gdi32.NewProc("SetTextColor")
	pSetBkMode              = gdi32.NewProc("SetBkMode")
	pCreateCompatibleDC     = gdi32.NewProc("CreateCompatibleDC")
	pCreateCompatibleBitmap = gdi32.NewProc("CreateCompatibleBitmap")
	pBitBlt                 = gdi32.NewProc("BitBlt")
	pDeleteDC               = gdi32.NewProc("DeleteDC")
	pRoundRect              = gdi32.NewProc("RoundRect")
	pGetStockObject         = gdi32.NewProc("GetStockObject")
)

const (
	wmDestroy    = 0x0002
	wmPaint      = 0x000F
	wmClose      = 0x0010
	wmEraseBkgnd = 0x0014
	wmTimer      = 0x0113

	wsSplash = 0x00C00000 | 0x00080000 | 0x00020000 // caption, system menu, minimize box

	dtSingleLine  = 0x20
	dtVCenter     = 0x04
	dtWordBreak   = 0x10
	dtEndEllipsis = 0x8000
	dtNoPrefix    = 0x800
)

type wndClassEx struct {
	Size       uint32
	Style      uint32
	WndProc    uintptr
	ClsExtra   int32
	WndExtra   int32
	Instance   uintptr
	Icon       uintptr
	Cursor     uintptr
	Background uintptr
	MenuName   *uint16
	ClassName  *uint16
	IconSm     uintptr
}

type rect struct{ Left, Top, Right, Bottom int32 }

type msg struct {
	Hwnd    uintptr
	Message uint32
	WParam  uintptr
	LParam  uintptr
	Time    uint32
	X, Y    int32
	Private uint32
}

type paintStruct struct {
	Hdc       uintptr
	Erase     int32
	Paint     rect
	Restore   int32
	IncUpdate int32
	Reserved  [32]byte
}

func rgb(r, g, b uint32) uintptr { return uintptr(r | g<<8 | b<<16) }

var (
	cBg     = rgb(0xff, 0xff, 0xff)
	cText   = rgb(0x1a, 0x1d, 0x29)
	cMuted  = rgb(0x5d, 0x65, 0x78)
	cFaint  = rgb(0xa0, 0xa6, 0xb5)
	cAccent = rgb(0x3b, 0x5b, 0xdb)
	cTrack  = rgb(0xe6, 0xe9, 0xf0)
	cBad    = rgb(0xc9, 0x2a, 0x2a)
)

// The window's state, read by the window procedure (one opening window per process).
var sw struct {
	sp         *splash
	cancel     func()
	scale      float64
	fTitle     uintptr
	fBody      uintptr
	fBold      uintptr
	fSmall     uintptr
	fSymbol    uintptr
	finishedAt time.Time
}

func px(v int) int32 { return int32(float64(v)*sw.scale + 0.5) }

func font(size int, weight int, face string) uintptr {
	f, _ := syscall.UTF16PtrFromString(face)
	h, _, _ := pCreateFont.Call(uintptr(-px(size)), 0, 0, 0, uintptr(weight), 0, 0, 0, 1, 0, 0, 5, 0, uintptr(unsafe.Pointer(f)))
	return h
}

func text(dc uintptr, s string, f uintptr, color uintptr, r rect, flags uintptr) {
	p, _ := syscall.UTF16FromString(s)
	pSelectObject.Call(dc, f)
	pSetTextColor.Call(dc, color)
	pDrawText.Call(dc, uintptr(unsafe.Pointer(&p[0])), uintptr(len(p)-1), uintptr(unsafe.Pointer(&r)), flags|dtNoPrefix)
}

func fill(dc uintptr, r rect, color uintptr) {
	b, _, _ := pCreateSolidBrush.Call(color)
	pFillRect.Call(dc, uintptr(unsafe.Pointer(&r)), b)
	pDeleteObject.Call(b)
}

func roundFill(dc uintptr, r rect, radius int32, color uintptr) {
	b, _, _ := pCreateSolidBrush.Call(color)
	nullPen, _, _ := pGetStockObject.Call(8)
	oldB, _, _ := pSelectObject.Call(dc, b)
	oldP, _, _ := pSelectObject.Call(dc, nullPen)
	pRoundRect.Call(dc, uintptr(r.Left), uintptr(r.Top), uintptr(r.Right+1), uintptr(r.Bottom+1), uintptr(radius), uintptr(radius))
	pSelectObject.Call(dc, oldB)
	pSelectObject.Call(dc, oldP)
	pDeleteObject.Call(b)
}

func paint(dc uintptr, w, h int32) {
	sp := sw.sp
	lines, failed, hint, finished := sp.snapshot()
	fill(dc, rect{0, 0, w, h}, cBg)
	pSetBkMode.Call(dc, 1) // transparent

	left, right := px(28), w-px(28)
	roundFill(dc, rect{left, px(28), left + px(22), px(50)}, px(7), cAccent)
	text(dc, "Local AI Maker", sw.fTitle, cText, rect{left + px(34), px(22), right, px(56)}, dtSingleLine|dtVCenter)
	sub := "Preparing the application. This takes about a minute, and only the first time."
	if failed != "" {
		sub = "The installation stopped."
	} else if finished {
		sub = "Ready. The application is opening."
	}
	text(dc, sub, sw.fBody, cMuted, rect{left, px(64), right, px(88)}, dtSingleLine|dtEndEllipsis)

	y := px(104)
	for _, l := range lines {
		mark, mc, tc := "○", cFaint, cMuted // to do
		switch l.State {
		case 1:
			mark, mc, tc = "●", cAccent, cText
		case 2:
			mark, mc, tc = "✓", cAccent, cText
		}
		text(dc, mark, sw.fSymbol, mc, rect{left, y, left + px(24), y + px(26)}, dtSingleLine|dtVCenter)
		f := sw.fBody
		if l.State == 1 {
			f = sw.fBold
		}
		text(dc, l.Title, f, tc, rect{left + px(28), y, right, y + px(26)}, dtSingleLine|dtVCenter|dtEndEllipsis)
		y += px(30)
	}

	if failed != "" {
		msg := failed
		if hint != "" {
			msg += "\n" + hint
		}
		text(dc, msg+"\nClose this window, then run the installer again: it resumes where it stopped.",
			sw.fSmall, cBad, rect{left, px(204), right, px(276)}, dtWordBreak|dtEndEllipsis)
	} else {
		bar := rect{left, px(210), right, px(218)}
		roundFill(dc, bar, px(8), cTrack)
		fr := sp.fraction()
		if fr > 0 {
			done := bar
			done.Right = bar.Left + int32(float64(bar.Right-bar.Left)*fr)
			if done.Right-done.Left < px(8) {
				done.Right = done.Left + px(8)
			}
			roundFill(dc, done, px(8), cAccent)
		}
		text(dc, sp.statusLine(), sw.fSmall, cMuted, rect{left, px(226), right, px(246)}, dtSingleLine|dtEndEllipsis)
	}
	text(dc, "by Hentrax  ·  github.com/Hentrax/local-ai-maker", sw.fSmall, cFaint,
		rect{left, h - px(36), right, h - px(14)}, dtSingleLine|dtVCenter)
}

func wndProc(hwnd, m, wp, lp uintptr) uintptr {
	switch m {
	case wmEraseBkgnd:
		return 1
	case wmPaint:
		var ps paintStruct
		hdc, _, _ := pBeginPaint.Call(hwnd, uintptr(unsafe.Pointer(&ps)))
		var r rect
		pGetClientRect.Call(hwnd, uintptr(unsafe.Pointer(&r)))
		mem, _, _ := pCreateCompatibleDC.Call(hdc)
		bmp, _, _ := pCreateCompatibleBitmap.Call(hdc, uintptr(r.Right), uintptr(r.Bottom))
		old, _, _ := pSelectObject.Call(mem, bmp)
		paint(mem, r.Right, r.Bottom)
		pBitBlt.Call(hdc, 0, 0, uintptr(r.Right), uintptr(r.Bottom), mem, 0, 0, 0x00CC0020)
		pSelectObject.Call(mem, old)
		pDeleteObject.Call(bmp)
		pDeleteDC.Call(mem)
		pEndPaint.Call(hwnd, uintptr(unsafe.Pointer(&ps)))
		return 0
	case wmTimer:
		pInvalidateRect.Call(hwnd, 0, 0)
		if _, failed, _, finished := sw.sp.snapshot(); finished && failed == "" {
			if sw.finishedAt.IsZero() {
				sw.finishedAt = time.Now()
			} else if time.Since(sw.finishedAt) > 4*time.Second { // the application window is up by then
				pDestroyWindow.Call(hwnd)
			}
		}
		return 0
	case wmClose:
		if _, failed, _, finished := sw.sp.snapshot(); !finished && failed == "" && sw.cancel != nil {
			sw.cancel() // closed while installing: stop, the next run resumes
		}
		pDestroyWindow.Call(hwnd)
		return 0
	case wmDestroy:
		pPostQuitMessage.Call(0)
		return 0
	}
	r, _, _ := pDefWindowProc.Call(hwnd, m, wp, lp)
	return r
}

// runSplash shows the opening window and returns when it is closed. It runs on the main thread.
func runSplash(sp *splash, cancel func()) {
	runtime.LockOSThread()
	defer runtime.UnlockOSThread()
	sw.sp, sw.cancel = sp, cancel
	pSetProcessDPIAware.Call()
	sw.scale = 1
	if pGetDpiForSystem.Find() == nil {
		if dpi, _, _ := pGetDpiForSystem.Call(); dpi > 0 {
			sw.scale = float64(dpi) / 96
		}
	}
	sw.fTitle = font(20, 650, "Segoe UI")
	sw.fBody = font(14, 400, "Segoe UI")
	sw.fBold = font(14, 600, "Segoe UI")
	sw.fSmall = font(12, 400, "Segoe UI")
	sw.fSymbol = font(15, 400, "Segoe UI Symbol")

	class, _ := syscall.UTF16PtrFromString("LocalAIMakerSplash")
	title, _ := syscall.UTF16PtrFromString("Local AI Maker")
	cursor, _, _ := pLoadCursor.Call(0, 32512)
	icon, _, _ := pLoadIcon.Call(0, 32512)
	wc := wndClassEx{Style: 3, WndProc: syscall.NewCallback(wndProc), Cursor: cursor, Icon: icon, IconSm: icon, ClassName: class}
	wc.Size = uint32(unsafe.Sizeof(wc))
	pRegisterClassEx.Call(uintptr(unsafe.Pointer(&wc)))

	r := rect{0, 0, px(540), px(300)}
	pAdjustWindowRect.Call(uintptr(unsafe.Pointer(&r)), wsSplash, 0)
	w, h := r.Right-r.Left, r.Bottom-r.Top
	sx, _, _ := pGetSystemMetrics.Call(0)
	sy, _, _ := pGetSystemMetrics.Call(1)
	hwnd, _, _ := pCreateWindowEx.Call(0, uintptr(unsafe.Pointer(class)), uintptr(unsafe.Pointer(title)), wsSplash,
		uintptr((int32(sx)-w)/2), uintptr((int32(sy)-h)/2), uintptr(w), uintptr(h), 0, 0, 0, 0)
	if hwnd == 0 {
		return
	}
	pShowWindow.Call(hwnd, 5)
	pUpdateWindow.Call(hwnd)
	pSetTimer.Call(hwnd, 1, 100, 0)
	var m msg
	for {
		r, _, _ := pGetMessage.Call(uintptr(unsafe.Pointer(&m)), 0, 0, 0)
		if int32(r) <= 0 {
			break
		}
		pTranslateMessage.Call(uintptr(unsafe.Pointer(&m)))
		pDispatchMessage.Call(uintptr(unsafe.Pointer(&m)))
	}
}

// attachParentConsole gives the command line its output back: the installer is a windowed
// program (no console on a double-click), so when it is run from a terminal it attaches to the
// terminal's console. Output that is already redirected (a pipe, a file) is left alone.
func attachParentConsole() {
	h, err := syscall.GetStdHandle(syscall.STD_OUTPUT_HANDLE)
	if err == nil && h != 0 && h != syscall.InvalidHandle {
		return
	}
	attach := kernel32.NewProc("AttachConsole")
	if r, _, _ := attach.Call(uintptr(^uint32(0))); r == 0 {
		return
	}
	if f, err := os.OpenFile("CONOUT$", os.O_RDWR, 0); err == nil {
		os.Stdout, os.Stderr = f, f
		f.WriteString("\r\n")
	}
	if f, err := os.OpenFile("CONIN$", os.O_RDWR, 0); err == nil {
		os.Stdin = f
	}
}
