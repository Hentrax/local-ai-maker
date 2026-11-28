package main

import (
	"fmt"
	"io"
	"os"
	"strings"
	"sync"
	"time"
)

// UI is the console and the readable journal (install.log).
type UI struct {
	mu   sync.Mutex
	out  io.Writer
	log  io.Writer
	tty  bool
	line bool // a transient line is currently on screen
}

var ui = &UI{out: io.Discard, log: io.Discard}

func newUI(out io.Writer, log io.Writer) *UI {
	u := &UI{out: out, log: log}
	if f, ok := out.(*os.File); ok {
		if st, err := f.Stat(); err == nil && st.Mode()&os.ModeCharDevice != 0 {
			u.tty = true
		}
	}
	return u
}

func (u *UI) clear() {
	if u.line {
		fmt.Fprint(u.out, "\r"+strings.Repeat(" ", 110)+"\r")
		u.line = false
	}
}

func (u *UI) journal(level, msg string) {
	fmt.Fprintf(u.log, "[%s] [%s] %s\n", time.Now().Format("2006-01-02 15:04:05"), level, msg)
}

// Say prints a line on the console and in the journal.
func (u *UI) Say(format string, a ...any)  { u.print("INFO", format, a...) }
func (u *UI) Warn(format string, a ...any) { u.print("WARN", "Warning: "+format, a...) }
func (u *UI) Fail(format string, a ...any) { u.print("FAIL", "Error: "+format, a...) }

func (u *UI) print(level, format string, a ...any) {
	u.mu.Lock()
	defer u.mu.Unlock()
	msg := fmt.Sprintf(format, a...)
	u.clear()
	fmt.Fprintln(u.out, msg)
	u.journal(level, msg)
}

// Note writes to the journal only (tool output).
func (u *UI) Note(msg string) {
	u.mu.Lock()
	defer u.mu.Unlock()
	u.journal("LOG", msg)
}

// Transient shows a one-line status that the next line replaces.
func (u *UI) Transient(msg string) {
	u.mu.Lock()
	defer u.mu.Unlock()
	if !u.tty {
		return
	}
	if len(msg) > 100 {
		msg = msg[:100]
	}
	fmt.Fprintf(u.out, "\r%-108s", "  "+msg)
	u.line = true
}

// Progress reports bytes of a download.
type Progress struct {
	label       string
	total, done int64
	start       time.Time
	last        time.Time
	lastPct     int
}

func newProgress(label string, total int64) *Progress {
	return &Progress{label: label, total: total, start: time.Now(), lastPct: -10}
}

// Set records the number of bytes done and refreshes the display now and then.
func (p *Progress) Set(done int64) {
	p.done = done
	if time.Since(p.last) < 250*time.Millisecond && done < p.total {
		return
	}
	p.last = time.Now()
	pct := 0
	if p.total > 0 {
		pct = int(done * 100 / p.total)
	}
	if !ui.tty {
		if pct >= p.lastPct+10 {
			p.lastPct = pct
			ui.Say("  %s: %d%% (%s / %s)", p.label, pct, human(done), human(p.total))
		}
		return
	}
	speed := ""
	if el := time.Since(p.start).Seconds(); el > 1 {
		speed = fmt.Sprintf("  %s/s", human(int64(float64(done)/el)))
	}
	ui.Transient(fmt.Sprintf("%s  %3d%%  %s / %s%s", p.label, pct, human(done), human(p.total), speed))
}

func human(n int64) string {
	const unit = 1024
	if n < unit {
		return fmt.Sprintf("%d B", n)
	}
	div, exp := int64(unit), 0
	for m := n / unit; m >= unit; m /= unit {
		div *= unit
		exp++
	}
	return fmt.Sprintf("%.1f %ciB", float64(n)/float64(div), "KMGT"[exp])
}
