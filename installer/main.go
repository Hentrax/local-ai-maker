// installer.exe: installs and updates the stack Local AI Maker runs on (private
// Python, the reader, ComfyUI, llama.cpp, ffmpeg) under %LOCALAPPDATA%\local-ai-maker,
// and downloads the models of an exported template.
//
// Usage:
//
//	installer.exe                      double-click: installs Python, uv and the reader, starts the application
//	installer.exe [install]            install everything (--only a,b installs just those steps)
//	installer.exe fetch --manifest <template.json>
//	installer.exe update --stack N
//	installer.exe rollback
//	installer.exe status
//
// Add --json to install, fetch and status for machine mode: one JSON object per line on stdout
// (step_start, progress, log, step_done, step_skipped, error, done; status prints one "status" object).
package main

import (
	"bufio"
	"context"
	"flag"
	"fmt"
	"io"
	"os"
	"os/signal"
	"path/filepath"
	"strings"
)

// Credits is shown at the top of the console and in the application's footer.
const Credits = "Local AI Maker, by Hentrax - https://github.com/Hentrax/local-ai-maker"

func defaultRoot() string {
	if v := os.Getenv("LOCAL_AI_MAKER_HOME"); v != "" {
		return v
	}
	base := os.Getenv("LOCALAPPDATA")
	if base == "" {
		home, _ := os.UserHomeDir()
		base = filepath.Join(home, ".local", "share")
	}
	return filepath.Join(base, "local-ai-maker")
}

func usage() {
	fmt.Fprint(os.Stderr, `Local AI Maker installer

  installer.exe [install] [--reader-src DIR] [--force] [--keep-cache] [--no-shortcut]
  installer.exe fetch --manifest TEMPLATE.json
  installer.exe update --stack N
  installer.exe rollback
  installer.exe status [--json]
  installer.exe bootstrap [--reader-src DIR] [--no-launch]

Common: --root DIR (default %LOCALAPPDATA%\local-ai-maker), --stack-file FILE, --no-pause,
        --json (machine mode: one JSON event per line)
`)
}

func main() { os.Exit(run(os.Args[1:])) }

func run(args []string) int {
	cmd := "install"
	doubleClick := len(args) == 0 && isWindows
	if doubleClick {
		cmd = "bootstrap"
	}
	if len(args) > 0 && !strings.HasPrefix(args[0], "-") {
		cmd, args = args[0], args[1:]
	}
	if cmd == "help" {
		usage()
		return 0
	}
	fs := flag.NewFlagSet(cmd, flag.ContinueOnError)
	root := fs.String("root", defaultRoot(), "install folder")
	stackFile := fs.String("stack-file", "", "use this stack file instead of the embedded stack")
	noPause := fs.Bool("no-pause", false, "do not wait for Enter at the end")
	readerSrc := fs.String("reader-src", "", "install the reader from this local folder (development)")
	force := fs.Bool("force", false, "ignore the hardware checks")
	keep := fs.Bool("keep-cache", false, "keep downloaded archives")
	noShortcut := fs.Bool("no-shortcut", false, "do not create the Start menu shortcut")
	only := fs.String("only", "", "comma-separated step ids to run (development: python,uv,reader,comfyui,comfyui-env,llamacpp,ffmpeg)")
	asJSON := fs.Bool("json", false, "machine mode: one JSON event per line on stdout")
	noLaunch := fs.Bool("no-launch", false, "bootstrap: do not start the application")
	manifest := fs.String("manifest", "", "template JSON listing the models (fetch)")
	stackN := fs.Int("stack", 0, "stack number (update)")
	if err := fs.Parse(args); err != nil {
		usage()
		return 2
	}

	l := Layout{Root: *root}
	_ = os.MkdirAll(l.Root, 0o755)
	var logw io.Writer = io.Discard
	if f, err := os.OpenFile(l.Log(), os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0o644); err == nil {
		defer f.Close()
		logw = f
	}
	ui = newUI(os.Stdout, logw)
	ui.json = *asJSON
	if !*asJSON {
		ui.Say("%s", Credits)
	}
	ui.Note("---- installer " + cmd + " " + strings.Join(os.Args[1:], " "))

	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt)
	defer stop()

	err := dispatch(ctx, cmd, l, *stackFile, *readerSrc, *manifest, *stackN, !*noLaunch, Options{
		ReaderSrc: *readerSrc, Force: *force, KeepCache: *keep, NoShortcut: *noShortcut,
		Only: splitList(*only),
	})
	code := 0
	if err != nil {
		if ctx.Err() != nil {
			ui.Error("interrupted", "Run the same command again: it resumes where it stopped.")
		} else {
			ui.Error(err.Error(), "Details are in "+l.Log())
		}
		code = 1
	} else {
		ui.Done()
	}
	if doubleClick && !*noPause && code != 0 {
		fmt.Print("\nPress Enter to close this window.")
		bufio.NewReader(os.Stdin).ReadString('\n')
	}
	return code
}

func dispatch(ctx context.Context, cmd string, l Layout, stackFile, readerSrc, manifest string, n int, launch bool, opt Options) error {
	switch cmd {
	case "bootstrap":
		s, err := LoadEmbedded()
		if stackFile != "" {
			s, err = LoadStackFile(stackFile)
		}
		if err != nil {
			return err
		}
		return Bootstrap(ctx, l, s, opt, launch)
	case "install":
		s, err := LoadEmbedded()
		if stackFile != "" {
			s, err = LoadStackFile(stackFile)
		}
		if err != nil {
			return err
		}
		return Install(ctx, l, s, opt)
	case "update":
		if n < 1 {
			return fmt.Errorf("update needs --stack N")
		}
		var s *Stack
		var err error
		if stackFile != "" {
			s, err = LoadStackFile(stackFile)
		} else {
			s, err = StackFor(ctx, n)
		}
		if err != nil {
			return err
		}
		if s.Stack != n {
			return fmt.Errorf("that file describes stack %d, not %d", s.Stack, n)
		}
		if cur, ok := l.ReadCurrent(); ok && cur.Stack == n {
			ui.Say("Stack %d is already the one in use.", n)
			return nil
		}
		return Install(ctx, l, s, opt)
	case "fetch":
		if manifest == "" {
			return fmt.Errorf("fetch needs --manifest <template.json>")
		}
		return Fetch(ctx, l, manifest, os.Getenv("HF_TOKEN"))
	case "rollback":
		return Rollback(l)
	case "status":
		return Status(ctx, l)
	}
	usage()
	return fmt.Errorf("unknown command %q", cmd)
}

func splitList(s string) []string {
	var out []string
	for _, p := range strings.Split(s, ",") {
		if p = strings.TrimSpace(p); p != "" {
			out = append(out, p)
		}
	}
	return out
}
