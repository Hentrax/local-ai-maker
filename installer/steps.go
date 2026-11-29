package main

import (
	"bufio"
	"context"
	"fmt"
	"io"
	"os"
	"os/exec"
	"strings"
)

// Step is one visible stage. It is skipped when the state file records it
// as done for the same Key AND Verify still passes (an interrupted or damaged
// install is redone, an intact one is not).
type Step struct {
	ID     string
	Title  string
	Key    string // identity of what is installed (a sha256, a version)
	Verify func() error
	Run    func(ctx context.Context) error

	Version string // pinned version, shown by `status --json`
	Size    int64  // bytes to download, shown by `status --json`

	// System: something Windows may already have (the Visual C++ runtime): done as soon as
	// Verify passes, whether or not this installer put it there.
	System bool
}

// Done tells whether the step is in place: recorded with its key and verified, or for a
// System step, verified alone.
func (s Step) Done(recorded string) bool {
	if s.Verify == nil || (!s.System && recorded != s.Key) {
		return false
	}
	return s.Verify() == nil
}

type stepState struct {
	Steps map[string]string `json:"steps"`
}

// RunSteps runs the steps in order and records each one when done.
func RunSteps(ctx context.Context, stateFile string, steps []Step, force bool) error {
	var st stepState
	_ = readJSON(stateFile, &st)
	if st.Steps == nil {
		st.Steps = map[string]string{}
	}
	for i, s := range steps {
		head := fmt.Sprintf("[%d/%d] %s", i+1, len(steps), s.Title)
		ui.StepStart(s.ID, s.Title, i+1, len(steps))
		if !force && s.Done(st.Steps[s.ID]) {
			ui.Say("%s: already done, skipped", head)
			ui.StepSkipped(s.ID)
			continue
		}
		ui.Say("%s", head)
		if err := s.Run(ctx); err != nil {
			return fmt.Errorf("%s: %w", s.Title, err)
		}
		if s.Verify != nil {
			if err := s.Verify(); err != nil {
				return fmt.Errorf("%s: check after install failed: %w", s.Title, err)
			}
		}
		st.Steps[s.ID] = s.Key
		if err := writeJSONAtomic(stateFile, st); err != nil {
			return err
		}
		ui.Say("      done")
		ui.StepDone(s.ID)
	}
	return nil
}

// runCmd runs a tool, streaming its output to the journal and, as a single
// updating line, to the console. On failure the error carries the last lines.
func runCmd(ctx context.Context, dir string, env []string, name string, args ...string) (string, error) {
	cmd := exec.CommandContext(ctx, name, args...)
	cmd.Dir = dir
	cmd.Env = append(os.Environ(), env...)
	hideWindow(cmd)
	pr, pw := io.Pipe()
	cmd.Stdout, cmd.Stderr = pw, pw
	ui.Note("$ " + name + " " + strings.Join(args, " "))
	if err := cmd.Start(); err != nil {
		return "", err
	}
	var tail []string
	var all strings.Builder
	done := make(chan struct{})
	go func() {
		sc := bufio.NewScanner(pr)
		sc.Buffer(make([]byte, 1<<20), 1<<20)
		for sc.Scan() {
			line := strings.TrimRight(sc.Text(), "\r")
			if line == "" {
				continue
			}
			ui.Note("  " + line)
			ui.Transient(line)
			all.WriteString(line + "\n")
			tail = append(tail, line)
			if len(tail) > 12 {
				tail = tail[1:]
			}
		}
		close(done)
	}()
	err := cmd.Wait()
	pw.Close()
	<-done
	if err != nil {
		return all.String(), fmt.Errorf("%s failed: %v\n%s", name, err, strings.Join(tail, "\n"))
	}
	return all.String(), nil
}
