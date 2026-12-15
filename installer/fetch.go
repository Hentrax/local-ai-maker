package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/url"
	"os"
	"path/filepath"
	"strings"
)

// ModelItem is one file of a template to place on disk. It mirrors the reader's
// expand_items (models[] plus llm.gguf, snapshots with files[]).
type ModelItem struct {
	Role    string
	File    string // shown to the user
	RelDir  string // folder under the models (or GGUF) folder
	RelPath string
	URL     string
	SHA256  string
	Size    int64
	License string
	Gated   bool
	HFRepo  string
	IsLLM   bool
}

func (m ModelItem) licensePage() string {
	if m.Gated && m.HFRepo != "" {
		return "https://huggingface.co/" + m.HFRepo
	}
	return m.License
}

type rawEntry struct {
	Role       string `json:"role"`
	File       string `json:"file"`
	Folder     string `json:"comfy_folder"`
	HFRepo     string `json:"hf_repo"`
	HFPath     string `json:"hf_path"`
	URL        string `json:"url"`
	SHA256     string `json:"sha256"`
	Size       int64  `json:"size"`
	LicenseURL string `json:"license_url"`
	Gated      bool   `json:"gated"`
	// Parts (format 1.1): a GGUF split in several files, all in the same folder.
	Parts []struct {
		File   string `json:"file"`
		HFRepo string `json:"hf_repo"`
		HFPath string `json:"hf_path"`
		URL    string `json:"url"`
		SHA256 string `json:"sha256"`
		Size   int64  `json:"size"`
	} `json:"parts"`
	Files []struct {
		Path   string `json:"path"`
		File   string `json:"file"`
		URL    string `json:"url"`
		SHA256 string `json:"sha256"`
		Size   int64  `json:"size"`
	} `json:"files"`
}

func hfURL(repo, path string) string {
	if repo == "" {
		return ""
	}
	return "https://huggingface.co/" + repo + "/resolve/main/" + path
}

func itemsOf(e rawEntry, isLLM bool) []ModelItem {
	folder := e.Folder
	if isLLM {
		folder = ""
	}
	common := ModelItem{Role: e.Role, License: e.LicenseURL, Gated: e.Gated, HFRepo: e.HFRepo, IsLLM: isLLM, RelDir: folder}
	if len(e.Parts) > 0 {
		var out []ModelItem
		for _, p := range e.Parts {
			it := common
			if p.HFRepo != "" {
				it.HFRepo = p.HFRepo
			}
			u := p.URL
			if u == "" {
				hp := p.HFPath
				if hp == "" {
					hp = p.File
				}
				u = hfURL(it.HFRepo, hp)
			}
			it.File, it.RelPath, it.URL, it.SHA256, it.Size = p.File, p.File, u, p.SHA256, p.Size
			out = append(out, it)
		}
		return out
	}
	if len(e.Files) > 0 {
		base := strings.Trim(e.HFPath, "/")
		var out []ModelItem
		for _, f := range e.Files {
			p := f.Path
			if p == "" {
				p = f.File
			}
			rel := p
			if e.File != "" {
				rel = e.File + "/" + p
			}
			u := f.URL
			if u == "" {
				if base != "" {
					u = hfURL(e.HFRepo, base+"/"+p)
				} else {
					u = hfURL(e.HFRepo, p)
				}
			}
			it := common
			it.File, it.RelPath, it.URL, it.SHA256, it.Size = rel, rel, u, f.SHA256, f.Size
			out = append(out, it)
		}
		return out
	}
	u := e.URL
	if u == "" {
		hp := e.HFPath
		if hp == "" {
			hp = e.File
		}
		u = hfURL(e.HFRepo, hp)
	}
	it := common
	it.File, it.RelPath, it.URL, it.SHA256, it.Size = e.File, e.File, u, e.SHA256, e.Size
	return []ModelItem{it}
}

// ExpandItems lists every file of models[] plus the LLM gguf, in template order.
func ExpandItems(doc []byte) ([]ModelItem, error) {
	var d struct {
		Models []rawEntry `json:"models"`
		LLM    struct {
			GGUF *rawEntry `json:"gguf"`
		} `json:"llm"`
	}
	if err := json.Unmarshal(doc, &d); err != nil {
		return nil, fmt.Errorf("the manifest is not valid JSON: %w", err)
	}
	var out []ModelItem
	for _, e := range d.Models {
		out = append(out, itemsOf(e, false)...)
	}
	if d.LLM.GGUF != nil {
		out = append(out, itemsOf(*d.LLM.GGUF, true)...)
	}
	for _, it := range out {
		if it.File == "" || it.URL == "" {
			return nil, fmt.Errorf("a model entry has no file name or no source (%q)", it.Role)
		}
	}
	return out, nil
}

// authHeaders: the token goes only to a gated model, over https, to huggingface.co.
func authHeaders(it ModelItem, rawURL, token string) map[string]string {
	u, err := url.Parse(rawURL)
	if err != nil || token == "" || !it.Gated || u.Scheme != "https" {
		return nil
	}
	h := strings.ToLower(u.Hostname())
	if h == "huggingface.co" || strings.HasSuffix(h, ".huggingface.co") {
		return map[string]string{"Authorization": "Bearer " + token}
	}
	return nil
}

func (m ModelItem) dest(comfyModels, gguf string) string {
	base := comfyModels
	if m.IsLLM {
		base = gguf
	}
	if m.RelDir != "" {
		base = filepath.Join(base, m.RelDir)
	}
	return filepath.Join(base, filepath.FromSlash(m.RelPath))
}

// Fetch downloads the models a template exported with `models[]` needs, into the
// folders of the reader's settings.json. The same engine as the install steps.
// Fetch downloads the files of a template (only those named in `only`, when given). A file that
// cannot be downloaded does not stop the others: each failure is reported (event file_failed,
// reason "licence" for a gated model without a token or refused by Hugging Face) and the command
// ends with an error naming them.
func Fetch(ctx context.Context, l Layout, manifest, token string, only []string) error {
	doc, err := os.ReadFile(manifest)
	if err != nil {
		return err
	}
	items, err := ExpandItems(doc)
	if err != nil {
		return err
	}
	if len(only) > 0 {
		want := map[string]bool{}
		for _, f := range only {
			want[f] = true
		}
		var kept []ModelItem
		for _, it := range items {
			if want[it.File] {
				kept = append(kept, it)
			}
		}
		if len(kept) == 0 {
			return fmt.Errorf("none of the files asked for is in this template")
		}
		items = kept
	}
	var set struct {
		ComfyModels string `json:"comfy_models_dir"`
		GGUF        string `json:"gguf_dir"`
	}
	if err := readJSON(l.Settings(), &set); err != nil || set.ComfyModels == "" || set.GGUF == "" {
		return fmt.Errorf("the reader settings do not name the model folders yet (run the install first, or set them in %s)", l.Settings())
	}
	var need int64
	var todo []ModelItem
	for _, it := range items {
		d := it.dest(set.ComfyModels, set.GGUF)
		if fileMatches(d, it.Size, it.SHA256) {
			ui.Say("  %s: already present", it.File)
			ui.StepSkipped(it.File)
			continue
		}
		todo = append(todo, it)
		part := int64(0)
		if st, err := os.Stat(d + ".part"); err == nil {
			part = st.Size()
		}
		if it.Size > part {
			need += it.Size - part
		}
	}
	if len(todo) == 0 {
		ui.Say("All %d files are already in place.", len(items))
		return nil
	}
	if free := freeDiskGB(set.ComfyModels); free > 0 && free*(1<<30) < float64(need)+(1<<30) {
		return fmt.Errorf("not enough free disk space: %.1f GB free, %s still to download", free, human(need))
	}
	ui.Say("%d files to download (%s)", len(todo), human(need))
	var failed []string
	for i, it := range todo {
		if ctx.Err() != nil {
			return ctx.Err()
		}
		ui.Say("[%d/%d] %s", i+1, len(todo), it.File)
		ui.StepStart(it.File, it.File, i+1, len(todo))
		if it.Gated && token == "" {
			fileFailed(it, "licence", fmt.Sprintf("%s needs its licence accepted at %s and a Hugging Face token (Settings).",
				it.File, it.licensePage()))
			failed = append(failed, it.File)
			continue
		}
		err := Download(ctx, DownloadOpts{
			URL: it.URL, Dest: it.dest(set.ComfyModels, set.GGUF), SHA256: it.SHA256, Size: it.Size,
			Label: it.File, Headers: authHeaders(it, it.URL, token),
		})
		switch {
		case err == nil:
			ui.StepDone(it.File)
		case ctx.Err() != nil:
			return ctx.Err()
		case it.Gated && licenceRefused(err):
			fileFailed(it, "licence", fmt.Sprintf("Hugging Face refused %s: accept its licence at %s with the account of your token.",
				it.File, it.licensePage()))
			failed = append(failed, it.File)
		default:
			fileFailed(it, "error", fmt.Sprintf("%s: %v", it.File, err))
			failed = append(failed, it.File)
		}
	}
	if len(failed) > 0 {
		return fmt.Errorf("%d of %d files could not be downloaded: %s", len(failed), len(todo), strings.Join(failed, ", "))
	}
	ui.Say("Done.")
	return nil
}

// fileFailed reports one file that was not downloaded, without stopping the others.
func fileFailed(it ModelItem, reason, msg string) {
	ui.Warn("%s", msg)
	ui.Emit(map[string]any{"event": "file_failed", "id": it.File, "reason": reason, "message": msg, "page": it.licensePage()})
}

// licenceRefused: Hugging Face answers 401 or 403 to a gated file whose licence the token's account
// has not accepted (or to a wrong token).
func licenceRefused(err error) bool {
	var h httpStatusError
	return errors.As(err, &h) && (h.code == 401 || h.code == 403)
}
