package main

import (
	"fmt"
	"sync"
)

// The opening window: what a double-click shows while the installer lays down what the
// application needs before it can open itself (private Python, uv, the reader). This file is
// the state the window draws; the Win32 window lives in splash_windows.go.

type splashLine struct {
	ID, Title string
	State     int // 0 to do, 1 in progress, 2 done
}

type splash struct {
	mu          sync.Mutex
	lines       []splashLine
	done, total int64 // bytes of the current download, 0 when none
	status      string
	failed      string // error message: the window shows it and stays open
	hint        string
	finished    bool // the application has been started
}

// Titles of the bootstrap steps, as the window names them.
var splashTitles = map[string]string{
	"python": "Python (private copy, nothing installed on your system)",
	"uv":     "Package installer (uv)",
	"reader": "The Local AI Maker application",
}

func newSplash() *splash {
	sp := &splash{status: "Getting ready..."}
	for _, id := range []string{"python", "uv", "reader"} {
		sp.lines = append(sp.lines, splashLine{ID: id, Title: splashTitles[id]})
	}
	return sp
}

func (sp *splash) set(id string, state int) {
	sp.mu.Lock()
	defer sp.mu.Unlock()
	for i := range sp.lines {
		if sp.lines[i].ID == id {
			sp.lines[i].State = state
			if state == 1 {
				sp.status = "Installing: " + sp.lines[i].Title + "..."
			}
		}
	}
	sp.done, sp.total = 0, 0
}

func (sp *splash) progress(done, total int64) {
	sp.mu.Lock()
	defer sp.mu.Unlock()
	sp.done, sp.total = done, total
}

func (sp *splash) fail(msg, hint string) {
	sp.mu.Lock()
	defer sp.mu.Unlock()
	sp.failed, sp.hint = msg, hint
}

func (sp *splash) finish() {
	sp.mu.Lock()
	defer sp.mu.Unlock()
	for i := range sp.lines {
		sp.lines[i].State = 2
	}
	sp.finished, sp.done, sp.total = true, 0, 0
	sp.status = "Opening Local AI Maker..."
}

// fraction is the bar: each step counts for an equal share, the current download fills its share.
func (sp *splash) fraction() float64 {
	sp.mu.Lock()
	defer sp.mu.Unlock()
	if sp.finished {
		return 1
	}
	n := float64(len(sp.lines))
	f := 0.0
	for _, l := range sp.lines {
		switch l.State {
		case 2:
			f += 1
		case 1:
			if sp.total > 0 {
				f += float64(sp.done) / float64(sp.total)
			}
		}
	}
	return f / n
}

// statusLine is the small line under the bar.
func (sp *splash) statusLine() string {
	sp.mu.Lock()
	defer sp.mu.Unlock()
	if sp.total > 0 {
		return fmt.Sprintf("%s  %s / %s", sp.status, human(sp.done), human(sp.total))
	}
	return sp.status
}

func (sp *splash) snapshot() (lines []splashLine, failed, hint string, finished bool) {
	sp.mu.Lock()
	defer sp.mu.Unlock()
	return append([]splashLine(nil), sp.lines...), sp.failed, sp.hint, sp.finished
}
