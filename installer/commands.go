package main

import (
	"context"
	"encoding/json"
	"fmt"
	"os"
	"os/exec"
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
	for _, w := range s.Warnings(m) {
		ui.Warn("%s", w)
	}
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
	if _, err := os.Stat(l.InstallerCopy()); err == nil {
		raw["installer"] = l.InstallerCopy() // the reader runs it to install what is missing
	}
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

// readerCommand is how the reader is started: the program, its arguments, its working folder.
func readerCommand(l Layout, p StackPaths, readerSrc string) (string, []string, string) {
	if readerSrc != "" {
		if abs, err := filepath.Abs(readerSrc); err == nil {
			if _, err := os.Stat(filepath.Join(abs, "run.py")); err == nil {
				return p.ReaderPythonW(), []string{filepath.Join(abs, "run.py")}, abs
			}
		}
	}
	return p.ReaderPythonW(), []string{"-m", "local_ai_maker"}, l.Root
}

func makeShortcut(l Layout, in *Installer) {
	if in.Opt.NoShortcut || !isWindows {
		return
	}
	target, args, wd := readerCommand(l, in.P, in.Opt.ReaderSrc)
	for i, a := range args {
		if strings.ContainsAny(a, " \\") {
			args[i] = `"` + a + `"`
		}
	}
	icon := writeIcon(l)
	lnk := filepath.Join(startMenuDir(), "Local AI Maker.lnk")
	if err := createShortcut(lnk, target, strings.Join(args, " "), wd, icon); err != nil {
		ui.Warn("could not create the Start menu shortcut: %v", err)
	} else {
		ui.Say("Start menu shortcut: %s", lnk)
	}
	if err := setRegValues(laimAssociation(target, args, icon)); err != nil {
		ui.Warn("could not associate .laim files with Local AI Maker: %v", err)
		return
	}
	ui.Say("Double-clicking a .laim template now opens it in Local AI Maker.")
}

// LaimProgID names the kind of file a .laim is, for Windows.
const LaimProgID = "LocalAIMaker.Template"

// regValue is one string value under HKEY_CURRENT_USER (Name "" is the key's default value).
type regValue struct{ Key, Name, Value string }

// laimAssociation is what makes a double-click on a .laim file open it in Local AI Maker: written
// for the current user only (HKCU\Software\Classes), so no administrator rights are needed.
// `args` are already quoted where needed, as for the shortcut; `icon` ("" = none) is what the files show.
func laimAssociation(target string, args []string, icon string) []regValue {
	command := `"` + target + `" ` + strings.Join(append(append([]string{}, args...), `"%1"`), " ")
	classes := `Software\Classes\`
	values := []regValue{
		{classes + ".laim", "", LaimProgID},
		{classes + ".laim", "Content Type", "application/json"},
		{classes + LaimProgID, "", "Local AI Maker template"},
		{classes + LaimProgID + `\shell\open\command`, "", command},
	}
	if icon != "" {
		values = append(values, regValue{classes + LaimProgID + `\DefaultIcon`, "", `"` + icon + `"`})
	}
	return values
}

// copySelf puts this installer next to the reader (<root>\installer.exe) so the application
// can run it later to install what is missing, and records it in the reader's settings.
func copySelf(l Layout) {
	self, err := os.Executable()
	if err != nil {
		return
	}
	dst := l.InstallerCopy()
	if a, _ := filepath.Abs(self); strings.EqualFold(a, dst) {
		return
	}
	data, err := os.ReadFile(self)
	if err != nil {
		ui.Warn("could not copy the installer next to the reader: %v", err)
		return
	}
	tmp := dst + ".tmp"
	if os.WriteFile(tmp, data, 0o755) == nil {
		os.Remove(dst)
		_ = os.Rename(tmp, dst)
	}
	if _, err := os.Stat(dst); err != nil {
		ui.Warn("could not copy the installer next to the reader: %v", err)
	}
}

// launchReader starts the application detached and returns at once.
func launchReader(l Layout, p StackPaths, readerSrc string) error {
	target, args, wd := readerCommand(l, p, readerSrc)
	cmd := exec.Command(target, args...)
	cmd.Dir = wd
	if err := cmd.Start(); err != nil {
		return err
	}
	return cmd.Process.Release()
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
	if !opt.NoMachineCheck {
		if err := checkMachine(ctx, l, s, opt.Force); err != nil {
			return err
		}
	}
	lowPriority() // unpacking thousands of files must not freeze the computer or the application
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
	if opt.CopySelf {
		copySelf(l)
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
	if len(opt.Only) == 0 || contains(opt.Only, "reader") {
		makeShortcut(l, in)
	}
	if allStepsDone(in) {
		cleanCache(l, opt.KeepCache)
	}
	if len(opt.Only) == 0 {
		l.Prune()
	}
	ui.Say("")
	if len(opt.Only) == 0 {
		ui.Say("Done. Open Local AI Maker from the Start menu.")
	} else {
		ui.Say("Done: %s.", strings.Join(opt.Only, ", "))
	}
	return nil
}

func contains(list []string, id string) bool {
	for _, v := range list {
		if v == id {
			return true
		}
	}
	return false
}

// allStepsDone: every step of the stack is recorded as done (no verification: cheap).
func allStepsDone(in *Installer) bool {
	var st stepState
	_ = readJSON(in.P.StateFile(), &st)
	for _, step := range in.Steps() {
		if st.Steps[step.ID] != step.Key {
			return false
		}
	}
	return true
}

// Bootstrap installs only what the application needs to open (private Python, uv, the reader),
// copies the installer next to it and starts it. The application installs the rest itself.
func Bootstrap(ctx context.Context, l Layout, s *Stack, opt Options, launch bool) error {
	opt.Only = []string{"python", "uv", "reader"}
	opt.NoMachineCheck, opt.CopySelf = true, true
	if err := Install(ctx, l, s, opt); err != nil {
		return err
	}
	if !launch {
		return nil
	}
	ui.Say("Starting Local AI Maker...")
	return launchReader(l, l.Paths(s.Stack), opt.ReaderSrc)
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

// StatusJSON is what `status --json` prints: the machine and every component of the stack.
type StatusJSON struct {
	Event      string      `json:"event"`
	Root       string      `json:"root"`
	Stack      int         `json:"stack"`
	Installed  bool        `json:"installed"`
	Machine    MachineJSON `json:"machine"`
	Components []Component `json:"components"`
}

type MachineJSON struct {
	GPUs     []GPUJSON `json:"gpus"`
	RAMGB    float64   `json:"ram_gb"`
	FreeGB   float64   `json:"free_gb"`
	Problems []string  `json:"problems"`
	Warnings []string  `json:"warnings"`
	Need     struct {
		VRAMGB int    `json:"vram_gb"`
		RAMGB  int    `json:"ram_gb"`
		DiskGB int    `json:"disk_gb"`
		Driver string `json:"driver"`
	} `json:"need"`
}

type GPUJSON struct {
	Name    string  `json:"name"`
	VRAMGB  float64 `json:"vram_gb"`
	Driver  string  `json:"driver"`
	Compute string  `json:"compute"`
}

type Component struct {
	ID      string `json:"id"`
	Title   string `json:"title"`
	Version string `json:"version"`
	Size    int64  `json:"size"`
	State   string `json:"state"` // "ok" or "missing"
}

// BuildStatus gathers the machine check and the state of each step. The stack is the one in use,
// or the embedded one when nothing is installed yet.
func BuildStatus(ctx context.Context, l Layout) (*StatusJSON, error) {
	cur, installed := l.ReadCurrent()
	var s *Stack
	var err error
	if installed {
		s, err = StackFor(ctx, cur.Stack)
	} else {
		s, err = LoadEmbedded()
	}
	if err != nil {
		return nil, err
	}
	m := detectMachine(ctx, l.Root)
	out := &StatusJSON{Event: "status", Root: l.Root, Stack: s.Stack, Installed: installed}
	out.Machine.GPUs = []GPUJSON{}
	for _, g := range m.GPUs {
		out.Machine.GPUs = append(out.Machine.GPUs, GPUJSON{g.Name, float64(g.VRAMMB) / 1024, g.Driver, g.Compute})
	}
	out.Machine.RAMGB, out.Machine.FreeGB = m.RAMGB, m.FreeGB
	out.Machine.Problems = append([]string{}, s.Problems(m)...)
	out.Machine.Warnings = append([]string{}, s.Warnings(m)...)
	out.Machine.Need.VRAMGB, out.Machine.Need.RAMGB = s.MinVRAMGB, s.MinRAMGB
	out.Machine.Need.DiskGB, out.Machine.Need.Driver = s.MinDiskGB, s.MinDriver
	in := newInstaller(l, s, Options{})
	var st stepState
	_ = readJSON(in.P.StateFile(), &st)
	out.Components = []Component{}
	for _, step := range in.Steps() {
		state := "missing"
		if step.Done(st.Steps[step.ID]) {
			state = "ok"
		}
		out.Components = append(out.Components, Component{step.ID, step.Title, step.Version, step.Size, state})
	}
	return out, nil
}

// Status prints what is installed.
func Status(ctx context.Context, l Layout) error {
	if ui.json {
		st, err := BuildStatus(ctx, l)
		if err != nil {
			return err
		}
		data, _ := json.Marshal(st)
		ui.mu.Lock()
		fmt.Fprintf(ui.out, "%s\n", data)
		ui.mu.Unlock()
		return nil
	}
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
		if step.Done(st.Steps[step.ID]) {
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
