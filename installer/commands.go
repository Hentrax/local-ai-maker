package main

import (
	"context"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"strings"
)

// checkMachine prints the machine and refuses (unless --force) when it does not meet the stack.
func checkMachine(ctx context.Context, l Layout, s *Stack, force bool) error {
	m := detectMachine(ctx, l.Root)
	for _, g := range m.GPUs {
		ui.Say("GPU: %s, %.1f GB VRAM, driver %s", g.Name, float64(g.VRAMMB)/1024, g.Driver)
	}
	ui.Say("RAM: %.0f GB, free disk: %.0f GB", m.RAMGB, m.FreeGB)
	problems := s.Problems(m)
	if len(problems) == 0 {
		return nil
	}
	for _, p := range problems {
		if force {
			ui.Warn("%s (continuing because of --force)", p)
		} else {
			ui.Fail("%s", p)
		}
	}
	if !force {
		return fmt.Errorf("this machine does not meet the requirements (use --force to try anyway)")
	}
	return nil
}

// mergeSettings writes the reader's settings.json: the keys of local_ai_maker/settings.py.
// Paths that belong to the stack are always set; the shared folders only when empty;
// any other key already in the file is kept.
func mergeSettings(l Layout, n int) error {
	p := l.Paths(n)
	var raw map[string]any
	if data, err := os.ReadFile(l.Settings()); err == nil {
		_ = json.Unmarshal(data, &raw)
	}
	if raw == nil {
		raw = map[string]any{}
	}
	raw["comfyui_dir"] = p.ComfyDir()
	raw["comfyui_python"] = p.ComfyPython()
	raw["llama_server"] = p.LlamaServer()
	raw["ffmpeg"] = p.FFmpeg()
	setIfEmpty := func(key string, value any) {
		if v, ok := raw[key]; !ok || v == "" || v == nil || v == float64(0) {
			raw[key] = value
		}
	}
	setIfEmpty("comfy_models_dir", l.ModelsDir())
	setIfEmpty("gguf_dir", l.LLMDir())
	setIfEmpty("output_dir", l.OutputDir())
	setIfEmpty("comfy_port", 8188)
	if _, ok := raw["reuse_comfy"]; !ok {
		raw["reuse_comfy"] = false
	}
	for _, d := range []string{raw["comfy_models_dir"].(string), raw["gguf_dir"].(string), raw["output_dir"].(string)} {
		if err := os.MkdirAll(d, 0o755); err != nil {
			return err
		}
	}
	return writeJSONAtomic(l.Settings(), raw)
}

func makeShortcut(l Layout, in *Installer) {
	if in.Opt.NoShortcut || !isWindows {
		return
	}
	p := in.P
	target, args, wd := p.ReaderPythonW(), "-m local_ai_maker", l.Root
	if in.Opt.ReaderSrc != "" {
		if abs, err := filepath.Abs(in.Opt.ReaderSrc); err == nil {
			if _, err := os.Stat(filepath.Join(abs, "run.py")); err == nil {
				args, wd = `"`+filepath.Join(abs, "run.py")+`"`, abs
			}
		}
	}
	lnk := filepath.Join(startMenuDir(), "Local AI Maker.lnk")
	if err := createShortcut(lnk, target, args, wd); err != nil {
		ui.Warn("could not create the Start menu shortcut: %v", err)
		return
	}
	ui.Say("Start menu shortcut: %s", lnk)
}

// cleanCache removes downloads once everything is installed.
func cleanCache(l Layout, keep bool) {
	if keep {
		return
	}
	if err := os.RemoveAll(l.Cache()); err != nil {
		ui.Warn("could not remove the download cache: %v", err)
	}
}

// Install installs stack s (a fresh install, or the target of `update`).
func Install(ctx context.Context, l Layout, s *Stack, opt Options) error {
	if err := checkMachine(ctx, l, s, opt.Force); err != nil {
		return err
	}
	if err := os.MkdirAll(l.StackDir(s.Stack), 0o755); err != nil {
		return err
	}
	in := newInstaller(l, s, opt)
	ui.Say("Installing stack %d into %s", s.Stack, l.StackDir(s.Stack))
	steps := in.Steps()
	if len(opt.Only) > 0 {
		steps = filterSteps(steps, opt.Only)
	}
	if err := RunSteps(ctx, in.P.StateFile(), steps, false); err != nil {
		return err
	}
	if len(opt.Only) > 0 {
		ui.Say("Only the requested steps were run: no settings, shortcut or stack switch.")
		return nil
	}
	if err := mergeSettings(l, s.Stack); err != nil {
		return err
	}
	cur, had := l.ReadCurrent()
	switch {
	case !had:
		err := l.WriteCurrent(Current{Stack: s.Stack})
		if err != nil {
			return err
		}
	case cur.Stack != s.Stack:
		// keep the stack in use as the way back; the one before that is no longer needed
		if cur.Previous != 0 && cur.Previous != s.Stack {
			_ = os.RemoveAll(l.StackDir(cur.Previous))
		}
		if err := l.WriteCurrent(Current{Stack: s.Stack, Previous: cur.Stack}); err != nil {
			return err
		}
		ui.Say("Stack %d is kept until stack %d has generated successfully (installer rollback goes back to it).", cur.Stack, s.Stack)
	}
	makeShortcut(l, in)
	cleanCache(l, opt.KeepCache)
	l.Prune()
	ui.Say("")
	ui.Say("Done. Open Local AI Maker from the Start menu.")
	return nil
}

// Rollback goes back to the kept previous stack.
func Rollback(l Layout) error {
	cur, ok := l.ReadCurrent()
	if !ok {
		return fmt.Errorf("nothing is installed")
	}
	if cur.Previous == 0 {
		return fmt.Errorf("no previous stack is kept (the current stack already generated successfully, or there was no update)")
	}
	if _, err := os.Stat(l.StackDir(cur.Previous)); err != nil {
		return fmt.Errorf("the previous stack %d is gone from disk", cur.Previous)
	}
	if err := mergeSettings(l, cur.Previous); err != nil {
		return err
	}
	if err := l.WriteCurrent(Current{Stack: cur.Previous}); err != nil {
		return err
	}
	if err := os.RemoveAll(l.StackDir(cur.Stack)); err != nil {
		ui.Warn("could not remove stack %d: %v", cur.Stack, err)
	}
	ui.Say("Back on stack %d (stack %d removed).", cur.Previous, cur.Stack)
	return nil
}

// Status prints what is installed.
func Status(ctx context.Context, l Layout) error {
	ui.Say("Install folder: %s", l.Root)
	cur, ok := l.ReadCurrent()
	if !ok {
		ui.Say("Nothing is installed (run installer.exe install).")
		return nil
	}
	ui.Say("Stack in use: %d (validated by a generation: %v)", cur.Stack, l.ValidatedStack() == cur.Stack)
	if cur.Previous != 0 {
		ui.Say("Previous stack kept for rollback: %d", cur.Previous)
	}
	s, err := StackFor(ctx, cur.Stack)
	if err != nil {
		ui.Warn("%v", err)
		return nil
	}
	in := newInstaller(l, s, Options{})
	var st stepState
	_ = readJSON(in.P.StateFile(), &st)
	for _, step := range in.Steps() {
		state := "missing"
		if st.Steps[step.ID] == step.Key && step.Verify != nil && step.Verify() == nil {
			state = "ok"
		}
		ui.Say("  %-60s %s", step.Title, state)
	}
	var set map[string]any
	if data, err := os.ReadFile(l.Settings()); err == nil && json.Unmarshal(data, &set) == nil {
		var bad []string
		for _, k := range []string{"comfyui_python", "llama_server", "ffmpeg"} {
			if v, _ := set[k].(string); v == "" || !fileOK(v) {
				bad = append(bad, k)
			}
		}
		if len(bad) > 0 {
			ui.Warn("settings.json points to missing files: %s", strings.Join(bad, ", "))
		}
	}
	return nil
}

func fileOK(p string) bool {
	st, err := os.Stat(p)
	return err == nil && !st.IsDir()
}

// filterSteps keeps the steps whose id is listed (development and tests: --only python,uv).
func filterSteps(steps []Step, only []string) []Step {
	var out []Step
	for _, s := range steps {
		for _, id := range only {
			if s.ID == id {
				out = append(out, s)
			}
		}
	}
	return out
}
