package main

import (
	"encoding/json"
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

	// Machine mode (--json): one JSON object per line on stdout instead of the console text.
	json bool
	step string // id of the step in progress, carried by its progress and error events

	splash *splash // the opening window of a double-click, nil otherwise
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
	u.journal(level, msg)
	if u.json {
		u.emitLocked(map[string]any{"event": "log", "level": level, "message": msg})
		return
	}
	u.clear()
	fmt.Fprintln(u.out, msg)
}

// emitLocked writes one event line (machine mode only). The caller holds u.mu.
func (u *UI) emitLocked(ev map[string]any) {
	if !u.json {
		return
	}
	data, err := json.Marshal(ev)
	if err != nil {
		return
	}
	fmt.Fprintf(u.out, "%s\n", data)
}

// Emit sends one event (a no-op outside machine mode).
func (u *UI) Emit(ev map[string]any) {
	u.mu.Lock()
	defer u.mu.Unlock()
	u.emitLocked(ev)
}

// StepStart announces step `index` of `total` (1-based) and makes it the current one.
func (u *UI) StepStart(id, title string, index, total int) {
	u.mu.Lock()
	defer u.mu.Unlock()
	u.step = id
	if u.splash != nil {
		u.splash.set(id, 1)
	}
	u.emitLocked(map[string]any{"event": "step_start", "id": id, "title": title, "index": index, "total": total})
}

func (u *UI) StepDone(id string) {
	u.mu.Lock()
	defer u.mu.Unlock()
	if u.splash != nil {
		u.splash.set(id, 2)
	}
	u.emitLocked(map[string]any{"event": "step_done", "id": id})
	u.step = ""
}

func (u *UI) StepSkipped(id string) {
	u.mu.Lock()
	defer u.mu.Unlock()
	if u.splash != nil {
		u.splash.set(id, 2)
	}
	u.emitLocked(map[string]any{"event": "step_skipped", "id": id})
}

// Error reports the failure that ends the command.
func (u *UI) Error(msg, hint string) {
	u.mu.Lock()
	id := u.step
	u.mu.Unlock()
	u.print("FAIL", "Error: %s", msg)
	if u.splash != nil {
		u.splash.fail(msg, hint)
	}
	u.mu.Lock()
	defer u.mu.Unlock()
	ev := map[string]any{"event": "error", "message": msg, "id": id}
	if hint != "" {
		ev["hint"] = hint
	}
	u.emitLocked(ev)
}

func (u *UI) Done() { u.Emit(map[string]any{"event": "done"}) }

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
	if u.json || !u.tty {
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
	base        int64 // bytes already there when the transfer started (resume)
	started     bool
}

func newProgress(label string, total int64) *Progress {
	return &Progress{label: label, total: total, start: time.Now(), lastPct: -10}
}

// Set records the number of bytes done and refreshes the display now and then.
func (p *Progress) Set(done int64) {
	p.done = done
	if !p.started {
		p.started, p.base, p.start = true, done, time.Now()
	}
	if time.Since(p.last) < 250*time.Millisecond && done < p.total {
		return
	}
	p.last = time.Now()
	if ui.splash != nil {
		ui.splash.progress(done, p.total)
	}
	if ui.json {
		speed := int64(0)
		if el := time.Since(p.start).Seconds(); el > 0.5 {
			speed = int64(float64(done-p.base) / el)
		}
		ui.mu.Lock()
		ui.emitLocked(map[string]any{"event": "progress", "id": ui.step, "label": p.label,
			"done": done, "total": p.total, "speed": speed})
		ui.mu.Unlock()
		return
	}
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
