package main

import (
	"context"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
)

// Options of install / update.
type Options struct {
	ReaderSrc  string // local reader folder (development): installed editable
	Force      bool   // ignore the hardware checks and redo every step
	KeepCache  bool
	NoShortcut bool
	Only       []string // run only these step ids (the bootstrap, the application, development)

	NoMachineCheck bool // the bootstrap opens the application whatever the machine: it shows the verdict
	CopySelf       bool // put this installer next to the reader
}

// Installer installs one stack under the layout.
type Installer struct {
	L    Layout
	S    *Stack
	Opt  Options
	P    StackPaths
	envs []string
}

func newInstaller(l Layout, s *Stack, opt Options) *Installer {
	in := &Installer{L: l, S: s, Opt: opt, P: l.Paths(s.Stack)}
	in.envs = []string{
		"UV_CACHE_DIR=" + filepath.Join(l.Cache(), "uv"),
		"UV_NO_CONFIG=1", "UV_PYTHON_DOWNLOADS=never", "UV_LINK_MODE=copy", "UV_NO_PROGRESS=1",
	}
	return in
}

// ensureDisk refuses a download that would not fit (plus a margin for what it unpacks to).
func (in *Installer) ensureDisk(need int64) error {
	free := freeDiskGB(in.L.Root)
	if free > 0 && free*(1<<30) < float64(need)+(1<<30) {
		return fmt.Errorf("not enough free disk space: %.1f GB free, about %s needed", free, human(need))
	}
	return nil
}

// fetch downloads one pinned file into the cache (resumable, sha256 verified).
func (in *Installer) fetch(ctx context.Context, f File, label string) (string, error) {
	dest := filepath.Join(in.L.Cache(), fileNameOf(f.URL))
	if !fileMatches(dest, f.Size, f.SHA256) {
		if err := in.ensureDisk(f.Size * 2); err != nil {
			return "", err
		}
	}
	return dest, Download(ctx, DownloadOpts{URL: f.URL, Dest: dest, SHA256: f.SHA256, Size: f.Size, Label: label})
}

func (in *Installer) uv(ctx context.Context, args ...string) error {
	_, err := runCmd(ctx, in.P.Dir, in.envs, in.P.UV(), args...)
	return err
}

// outputOf runs a tool and returns its output for a check.
func outputOf(ctx context.Context, exe string, args ...string) (string, error) {
	if _, err := os.Stat(exe); err != nil {
		return "", fmt.Errorf("%s is missing", filepath.Base(exe))
	}
	cmd := exec.CommandContext(ctx, exe, args...)
	hideWindow(cmd)
	out, err := cmd.CombinedOutput()
	if err != nil {
		return string(out), fmt.Errorf("%s failed: %v", filepath.Base(exe), err)
	}
	return string(out), nil
}

func verifyOutput(exe, want string, args ...string) func() error {
	return func() error {
		out, err := outputOf(context.Background(), exe, args...)
		if err != nil {
			return err
		}
		if !strings.Contains(out, want) {
			return fmt.Errorf("%s reports %q, expected %q", filepath.Base(exe), strings.TrimSpace(out), want)
		}
		return nil
	}
}

func fileExists(path string) func() error {
	return func() error {
		if st, err := os.Stat(path); err != nil || st.IsDir() {
			return fmt.Errorf("%s is missing", path)
		}
		return nil
	}
}

// Steps builds the ordered list of stages for the stack.
func (in *Installer) Steps() []Step {
	s, p := in.S, in.P
	torchKey := s.ComfyUI.Torch.SHA256 + s.ComfyUI.Torchvision.SHA256 + sha256Hex([]byte(s.ComfyUI.LockSHA256+s.ComfyUI.Lock+s.ComfyUI.LockURL))
	steps := []Step{
		{
			ID: "python", Title: "Private Python " + s.Python.Version, Key: s.Python.SHA256,
			Verify: verifyOutput(p.Python(), "Python "+majorMinor(s.Python.Version), "--version"),
			Run: func(ctx context.Context) error {
				a, err := in.fetch(ctx, s.Python.File, "Python")
				if err != nil {
					return err
				}
				ui.Say("      unpacking")
				return extractAtomic(a, filepath.Join(p.Dir, "python"))
			},
		},
		{
			ID: "uv", Title: "uv " + s.UV.Version, Key: s.UV.SHA256,
			Verify: verifyOutput(p.UV(), "uv "+s.UV.Version, "--version"),
			Run: func(ctx context.Context) error {
				a, err := in.fetch(ctx, s.UV.File, "uv")
				if err != nil {
					return err
				}
				return extractAtomic(a, filepath.Join(p.Dir, "uv"))
			},
		},
		in.readerStep(),
		{
			ID: "vcredist", Title: "Microsoft Visual C++ runtime " + s.VCRedist.Version, Key: s.VCRedist.SHA256, System: true,
			Verify: func() error { return vcRuntimeOK(s.VCRedist.MinMinor) },
			Run: func(ctx context.Context) error {
				if vcRuntimeOK(s.VCRedist.MinMinor) == nil {
					return nil // already on this computer (games and drivers often bring it)
				}
				a, err := in.fetch(ctx, s.VCRedist.File, "Visual C++ runtime")
				if err != nil {
					return err
				}
				ui.Say("      Windows asks for your permission: this is Microsoft's own installer")
				code, err := runElevated(a, `/install /quiet /norestart /log "`+filepath.Join(in.L.Root, "vcredist.log")+`"`)
				if err != nil {
					return err
				}
				switch code {
				case 0, 1638: // installed, or a newer version is already there
				case 3010:
					ui.Warn("the Visual C++ runtime asks for a restart of Windows; Local AI Maker works without it in most cases")
				default:
					return fmt.Errorf("the Microsoft Visual C++ installer stopped with code %d", code)
				}
				return nil
			},
		},
		{
			ID: "llamacpp", Title: "llama.cpp " + s.LlamaCpp.Build + " (CUDA)", Key: s.LlamaCpp.SHA256 + s.LlamaCpp.Cudart.SHA256,
			Verify: fileExists(p.LlamaServer()),
			Run: func(ctx context.Context) error {
				a, err := in.fetch(ctx, s.LlamaCpp.File, "llama.cpp")
				if err != nil {
					return err
				}
				c, err := in.fetch(ctx, s.LlamaCpp.Cudart, "CUDA runtime")
				if err != nil {
					return err
				}
				ui.Say("      unpacking")
				if err := extractAtomic(a, p.LlamaDir()); err != nil {
					return err
				}
				return extractArchive(c, p.LlamaDir())
			},
		},
		{
			ID: "comfyui", Title: "ComfyUI " + short(s.ComfyUI.Commit) + " (" + s.ComfyUI.Date + ")", Key: s.ComfyUI.SHA256,
			Verify: fileExists(filepath.Join(p.ComfyDir(), "main.py")),
			Run: func(ctx context.Context) error {
				a, err := in.fetch(ctx, s.ComfyUI.File, "ComfyUI")
				if err != nil {
					return err
				}
				ui.Say("      unpacking")
				if err := extractAtomic(a, p.ComfyDir()); err != nil {
					return err
				}
				return os.WriteFile(filepath.Join(p.ComfyDir(), "extra_model_paths.yaml"),
					[]byte(extraModelPaths(in.L.ModelsDir())), 0o644)
			},
		},
		{
			ID: "comfyui-env", Title: "ComfyUI environment (torch " + s.ComfyUI.Torch.Version + " and pinned dependencies)", Key: torchKey,
			Verify: verifyOutput(p.ComfyPython(), s.ComfyUI.Torch.Version,
				"-c", "import torch; print(torch.__version__)"),
			Run: in.comfyEnv,
		},
		{
			ID: "ffmpeg", Title: "ffmpeg " + s.FFmpeg.Version, Key: s.FFmpeg.SHA256,
			Verify: verifyOutput(p.FFmpeg(), "ffmpeg version", "-version"),
			Run: func(ctx context.Context) error {
				a, err := in.fetch(ctx, s.FFmpeg.File, "ffmpeg")
				if err != nil {
					return err
				}
				ui.Say("      unpacking")
				return extractAtomic(a, p.FFmpegDir())
			},
		},
	}
	meta := map[string]struct {
		version string
		size    int64
	}{
		"python":      {s.Python.Version, s.Python.Size},
		"uv":          {s.UV.Version, s.UV.Size},
		"reader":      {s.Reader.Version, s.Reader.Size},
		"comfyui":     {short(s.ComfyUI.Commit), s.ComfyUI.Size},
		"comfyui-env": {s.ComfyUI.Torch.Version, comfyEnvSize(s)},
		"llamacpp":    {s.LlamaCpp.Build, s.LlamaCpp.Size + s.LlamaCpp.Cudart.Size},
		"ffmpeg":      {s.FFmpeg.Version, s.FFmpeg.Size},
		"vcredist":    {s.VCRedist.Version, s.VCRedist.Size},
	}
	for i := range steps {
		steps[i].Version, steps[i].Size = meta[steps[i].ID].version, meta[steps[i].ID].size
	}
	return steps
}

// comfyEnvSize is what the environment step downloads: torch, torchvision and the extra wheels.
func comfyEnvSize(s *Stack) int64 {
	n := s.ComfyUI.Torch.Size + s.ComfyUI.Torchvision.Size
	for _, w := range s.ComfyUI.ExtraWheels {
		n += w.Size
	}
	return n
}

func (in *Installer) readerStep() Step {
	s, p := in.S, in.P
	key := s.Reader.SHA256
	if in.Opt.ReaderSrc != "" {
		abs, _ := filepath.Abs(in.Opt.ReaderSrc)
		key = "dev:" + abs
	}
	return Step{
		ID: "reader", Title: "Local AI Maker reader " + s.Reader.Version, Key: key,
		Verify: func() error {
			_, err := outputOf(context.Background(), p.ReaderPython(), "-c", "import local_ai_maker")
			return err
		},
		Run: func(ctx context.Context) error {
			target := ""
			editable := false
			switch {
			case in.Opt.ReaderSrc != "":
				abs, err := filepath.Abs(in.Opt.ReaderSrc)
				if err != nil {
					return err
				}
				target, editable = abs, true
			case s.Reader.URL != "" && s.Reader.SHA256 != "":
				a, err := in.fetch(ctx, s.Reader.File, "reader")
				if err != nil {
					return err
				}
				target = a
			default:
				return fmt.Errorf("this stack pins no released reader yet: run again with --reader-src <folder of the reader>")
			}
			if err := in.uv(ctx, "venv", "--clear", "--python", p.Python(), p.ReaderVenv()); err != nil {
				return err
			}
			args := []string{"pip", "install", "--python", p.ReaderPython()}
			if editable {
				args = append(args, "-e")
			}
			return in.uv(ctx, append(args, target)...)
		},
	}
}

// comfyEnv: venv, the two big torch wheels (downloaded here: resumable, sha256 from
// the PyTorch index), then every other dependency from the hashed lock.
func (in *Installer) comfyEnv(ctx context.Context) error {
	s, p := in.S, in.P
	lock, err := s.LockText(ctx)
	if err != nil {
		return err
	}
	torch, err := in.fetch(ctx, s.ComfyUI.Torch.File, "torch")
	if err != nil {
		return err
	}
	tv, err := in.fetch(ctx, s.ComfyUI.Torchvision.File, "torchvision")
	if err != nil {
		return err
	}
	wheels := []string{torch, tv}
	for _, w := range s.ComfyUI.ExtraWheels {
		path, err := in.fetch(ctx, w.File, w.Name)
		if err != nil {
			return err
		}
		wheels = append(wheels, path)
	}
	if err := in.uv(ctx, "venv", "--clear", "--python", p.Python(), p.ComfyVenv()); err != nil {
		return err
	}
	ui.Say("      installing torch and the pinned extra wheels")
	args := append([]string{"pip", "install", "--python", p.ComfyPython(), "--no-deps"}, wheels...)
	if err := in.uv(ctx, args...); err != nil {
		return err
	}
	lockFile := filepath.Join(p.Dir, "comfyui-lock.txt")
	if err := os.WriteFile(lockFile, []byte(WithoutPackages(lock, "torch", "torchvision")), 0o644); err != nil {
		return err
	}
	ui.Say("      installing the other dependencies (hashes checked)")
	return in.uv(ctx, "pip", "install", "--python", p.ComfyPython(), "--no-deps", "--require-hashes",
		"--index-url", "https://pypi.org/simple", "-r", lockFile)
}

func majorMinor(v string) string {
	parts := strings.Split(v, ".")
	if len(parts) >= 2 {
		return parts[0] + "." + parts[1]
	}
	return v
}

func short(commit string) string {
	if len(commit) > 7 {
		return commit[:7]
	}
	return commit
}

// extraModelPaths makes ComfyUI read its weights from the shared models folder, so a
// new stack never has to move them.
func extraModelPaths(modelsDir string) string {
	base := strings.ReplaceAll(modelsDir, `\`, "/")
	folders := []string{"checkpoints", "clip", "clip_vision", "configs", "controlnet", "diffusion_models",
		"embeddings", "loras", "text_encoders", "unet", "upscale_models", "vae", "vae_approx",
		"audio_encoders", "model_patches", "latent_upscale_models"}
	var b strings.Builder
	b.WriteString("local_ai_maker:\n")
	fmt.Fprintf(&b, "    base_path: \"%s\"\n", base)
	for _, f := range folders {
		fmt.Fprintf(&b, "    %s: %s/\n", f, f)
	}
	return b.String()
}
