package main

import (
	"context"
	"embed"
	"encoding/json"
	"fmt"
	"os"
	"regexp"
	"strings"
)

//go:embed stack.json comfyui-lock.txt
var embedded embed.FS

// StackURLBase is where `update --stack N` looks for stacks newer than the
// one embedded in this installer (a release asset named stack-N.json).
const StackURLBase = "https://github.com/Hentrax/local-ai-maker/releases/latest/download/"

// File is one pinned download.
type File struct {
	URL    string `json:"url"`
	SHA256 string `json:"sha256"`
	Size   int64  `json:"size"`
}

// Stack is a set of versions tested together ("pile"). The reader and
// `update --stack N` read this same format.
type Stack struct {
	Stack     int    `json:"stack"`
	MinDriver string `json:"min_driver"`
	MinVRAMGB int    `json:"min_vram_gb"`
	MinRAMGB  int    `json:"min_ram_gb"`
	MinDiskGB int    `json:"min_disk_gb"`
	Python    struct {
		Version string `json:"version"`
		File
	} `json:"python"`
	UV struct {
		Version string `json:"version"`
		File
	} `json:"uv"`
	// Reader: an empty URL means "unreleased"; `install` then needs --reader-src.
	Reader struct {
		Version string `json:"version"`
		File
	} `json:"reader"`
	ComfyUI struct {
		Commit string `json:"commit"`
		Date   string `json:"date"`
		File
		Lock       string `json:"lock"`        // embedded file name, or
		LockURL    string `json:"lock_url"`    // a downloadable lock (stacks fetched later)
		LockSHA256 string `json:"lock_sha256"` // checked when LockURL is used
		Torch      struct {
			Version string `json:"version"`
			File
		} `json:"torch"`
		Torchvision struct {
			Version string `json:"version"`
			File
		} `json:"torchvision"`
		// Wheels outside PyPI's hashed lock (sage-attention, triton): downloaded like torch
		// (resumable, sha256) and installed with --no-deps. ComfyUI needs them for the launch
		// arguments the templates were tested with (--use-sage-attention).
		ExtraWheels []struct {
			Name    string `json:"name"`
			Version string `json:"version"`
			File
		} `json:"extra_wheels"`
	} `json:"comfyui"`
	LlamaCpp struct {
		Build string `json:"build"`
		File
		Cudart File `json:"cudart"`
	} `json:"llamacpp"`
	FFmpeg struct {
		Version string `json:"version"`
		File
	} `json:"ffmpeg"`
	// The Microsoft Visual C++ runtime torch and llama.cpp load. Installed (system-wide, with
	// Windows' permission prompt) only when Windows lacks it or has a version older than 14.MinMinor.
	VCRedist struct {
		Version  string `json:"version"`
		MinMinor int    `json:"min_minor"`
		File
	} `json:"vcredist"`
}

var hex64 = regexp.MustCompile(`^[0-9a-f]{64}$`)

// Validate refuses a stack that cannot be installed safely (missing url / sha256).
func (s *Stack) Validate() error {
	need := map[string]File{
		"python": s.Python.File, "uv": s.UV.File, "comfyui": s.ComfyUI.File,
		"torch": s.ComfyUI.Torch.File, "torchvision": s.ComfyUI.Torchvision.File,
		"llamacpp": s.LlamaCpp.File, "llamacpp.cudart": s.LlamaCpp.Cudart, "ffmpeg": s.FFmpeg.File,
		"vcredist": s.VCRedist.File,
	}
	for _, w := range s.ComfyUI.ExtraWheels {
		need["wheel "+w.Name] = w.File
	}
	for name, f := range need {
		if !strings.HasPrefix(f.URL, "https://") {
			return fmt.Errorf("stack %d: %s has no https url", s.Stack, name)
		}
		if !hex64.MatchString(strings.ToLower(f.SHA256)) {
			return fmt.Errorf("stack %d: %s has no valid sha256", s.Stack, name)
		}
	}
	if s.Stack < 1 {
		return fmt.Errorf("stack number missing")
	}
	return nil
}

func parseStack(data []byte) (*Stack, error) {
	var s Stack
	if err := json.Unmarshal(data, &s); err != nil {
		return nil, fmt.Errorf("stack file is not valid JSON: %w", err)
	}
	return &s, s.Validate()
}

// LoadEmbedded returns the stack shipped with this installer.
func LoadEmbedded() (*Stack, error) {
	data, err := embedded.ReadFile("stack.json")
	if err != nil {
		return nil, err
	}
	return parseStack(data)
}

// LoadStackFile reads a stack from a local file (--stack-file).
func LoadStackFile(path string) (*Stack, error) {
	data, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	return parseStack(data)
}

// StackFor returns stack n: the embedded one, else stack-n.json from the releases.
func StackFor(ctx context.Context, n int) (*Stack, error) {
	if e, err := LoadEmbedded(); err == nil && e.Stack == n {
		return e, nil
	}
	data, err := httpGetSmall(ctx, fmt.Sprintf("%sstack-%d.json", StackURLBase, n))
	if err != nil {
		return nil, fmt.Errorf("stack %d is not published (%v)", n, err)
	}
	s, err := parseStack(data)
	if err != nil {
		return nil, err
	}
	if s.Stack != n {
		return nil, fmt.Errorf("stack-%d.json describes stack %d", n, s.Stack)
	}
	return s, nil
}

// LockText returns the ComfyUI dependency lock of the stack.
func (s *Stack) LockText(ctx context.Context) (string, error) {
	if s.ComfyUI.LockURL != "" {
		data, err := httpGetSmall(ctx, s.ComfyUI.LockURL)
		if err != nil {
			return "", err
		}
		if got := sha256Hex(data); s.ComfyUI.LockSHA256 == "" || got != strings.ToLower(s.ComfyUI.LockSHA256) {
			return "", fmt.Errorf("dependency lock: sha256 mismatch")
		}
		return string(data), nil
	}
	name := s.ComfyUI.Lock
	if name == "" {
		name = "comfyui-lock.txt"
	}
	data, err := embedded.ReadFile(name)
	return string(data), err
}

// WithoutPackages drops the requirement blocks (a line plus its indented
// continuation lines) of the named packages from a pip lock file.
func WithoutPackages(lock string, names ...string) string {
	drop := map[string]bool{}
	for _, n := range names {
		drop[strings.ToLower(n)] = true
	}
	var out []string
	skipping := false
	for _, line := range strings.Split(lock, "\n") {
		line = strings.TrimRight(line, "\r")
		if line == "" || strings.HasPrefix(line, "#") {
			skipping = false
			out = append(out, line)
			continue
		}
		if !strings.HasPrefix(line, " ") && !strings.HasPrefix(line, "\t") {
			name := line
			if i := strings.IndexAny(line, "=<>!~ ;["); i >= 0 {
				name = line[:i]
			}
			skipping = drop[strings.ToLower(name)]
		}
		if !skipping {
			out = append(out, line)
		}
	}
	return strings.Join(out, "\n")
}
