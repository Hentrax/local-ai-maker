package main

import (
	"archive/zip"
	"context"
	"crypto/rand"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

func randomBytes(t *testing.T, n int) []byte {
	t.Helper()
	b := make([]byte, n)
	if _, err := rand.Read(b); err != nil {
		t.Fatal(err)
	}
	return b
}

// server serves data with Range support and records the Range headers it saw.
func server(t *testing.T, data []byte, ranges *[]string) *httptest.Server {
	t.Helper()
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if ranges != nil {
			*ranges = append(*ranges, r.Header.Get("Range"))
		}
		http.ServeContent(w, r, "f.bin", time.Time{}, strings.NewReader(string(data)))
	}))
	t.Cleanup(srv.Close)
	return srv
}

func TestDownloadResumesAndVerifies(t *testing.T) {
	data := randomBytes(t, 3<<20)
	var ranges []string
	srv := server(t, data, &ranges)
	dest := filepath.Join(t.TempDir(), "a.bin")
	want := sha256Hex(data)

	ui = &UI{out: devNull(), log: devNull()}

	// simulate an interrupted transfer: keep only the first MB as .part
	os.Remove(dest)
	if err := os.WriteFile(dest+".part", data[:1<<20], 0o644); err != nil {
		t.Fatal(err)
	}
	ranges = nil
	if err := Download(context.Background(), DownloadOpts{URL: srv.URL, Dest: dest, SHA256: want, Size: int64(len(data))}); err != nil {
		t.Fatal(err)
	}
	if len(ranges) != 1 || ranges[0] != fmt.Sprintf("bytes=%d-", 1<<20) {
		t.Fatalf("expected one Range request from 1 MiB, got %v", ranges)
	}
	got, _ := os.ReadFile(dest)
	if sha256Hex(got) != want {
		t.Fatal("resumed file differs")
	}
	if _, err := os.Stat(dest + ".part"); !os.IsNotExist(err) {
		t.Fatal(".part should be gone")
	}
	// a second call finds the verified file and does not download again
	ranges = nil
	if err := Download(context.Background(), DownloadOpts{URL: srv.URL, Dest: dest, SHA256: want, Size: int64(len(data))}); err != nil {
		t.Fatal(err)
	}
	if len(ranges) != 0 {
		t.Fatalf("a verified file must not be downloaded again, saw %v", ranges)
	}
}

func TestDownloadRefusesWrongSHA(t *testing.T) {
	ui = &UI{out: devNull(), log: devNull()}
	data := randomBytes(t, 1<<20)
	srv := server(t, data, nil)
	dest := filepath.Join(t.TempDir(), "b.bin")
	err := Download(context.Background(), DownloadOpts{URL: srv.URL, Dest: dest, SHA256: strings.Repeat("0", 64), Size: int64(len(data))})
	if _, ok := err.(*ChecksumError); !ok {
		t.Fatalf("expected a ChecksumError, got %v", err)
	}
	for _, p := range []string{dest, dest + ".part"} {
		if _, e := os.Stat(p); !os.IsNotExist(e) {
			t.Fatalf("%s must not exist after a refused download", p)
		}
	}
}

func TestDownloadRetriesAfterCutConnection(t *testing.T) {
	ui = &UI{out: devNull(), log: devNull()}
	data := randomBytes(t, 2<<20)
	var calls atomic.Int32
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if calls.Add(1) == 1 {
			// first request: promise everything, send half, drop the connection
			w.Header().Set("Content-Length", fmt.Sprint(len(data)))
			w.Write(data[:len(data)/2])
			w.(http.Flusher).Flush()
			hj := w.(http.Hijacker)
			c, _, _ := hj.Hijack()
			c.Close()
			return
		}
		http.ServeContent(w, r, "f", time.Time{}, strings.NewReader(string(data)))
	}))
	defer srv.Close()
	dest := filepath.Join(t.TempDir(), "c.bin")
	err := Download(context.Background(), DownloadOpts{URL: srv.URL, Dest: dest, SHA256: sha256Hex(data), Size: int64(len(data)), Backoff: time.Millisecond})
	if err != nil {
		t.Fatal(err)
	}
	if calls.Load() < 2 {
		t.Fatal("expected a second request")
	}
}

func TestDownloadNoRetryOn404(t *testing.T) {
	ui = &UI{out: devNull(), log: devNull()}
	var calls atomic.Int32
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls.Add(1)
		http.NotFound(w, r)
	}))
	defer srv.Close()
	err := Download(context.Background(), DownloadOpts{URL: srv.URL, Dest: filepath.Join(t.TempDir(), "x"), Backoff: time.Millisecond})
	if err == nil || calls.Load() != 1 {
		t.Fatalf("a 404 must fail at once, err=%v calls=%d", err, calls.Load())
	}
}

func TestParseNvidiaSmi(t *testing.T) {
	g := ParseNvidiaSmi("NVIDIA GeForce RTX 4090, 24564, 581.15\nNVIDIA RTX A2000, 12282, 551.61\n\nnoise\n")
	if len(g) != 2 || g[0].Name != "NVIDIA GeForce RTX 4090" || g[0].VRAMMB != 24564 || g[0].Driver != "581.15" {
		t.Fatalf("bad parse: %+v", g)
	}
	if g[1].VRAMMB != 12282 {
		t.Fatalf("bad parse: %+v", g)
	}
}

func TestDriverAtLeast(t *testing.T) {
	for _, c := range []struct {
		have, min string
		want      bool
	}{{"581.15", "580.0", true}, {"580.0", "580.0", true}, {"576.88", "580.0", false}, {"600", "580.1", true}, {"580.0", "580.65", false}} {
		if DriverAtLeast(c.have, c.min) != c.want {
			t.Errorf("DriverAtLeast(%s,%s) != %v", c.have, c.min, c.want)
		}
	}
}

func TestProblems(t *testing.T) {
	s, err := LoadEmbedded()
	if err != nil {
		t.Fatal(err)
	}
	ok := Machine{GPUs: []GPU{{"RTX 4090", 24564, "581.15", "8.9"}}, RAMGB: 64, FreeGB: 200}
	if p := s.Problems(ok); len(p) != 0 {
		t.Fatalf("a good machine has no problem: %v", p)
	}
	if p := s.Problems(Machine{RAMGB: 64, FreeGB: 200}); len(p) != 1 || !strings.Contains(p[0], "No Nvidia GPU") {
		t.Fatalf("no GPU: %v", p)
	}
	small := Machine{GPUs: []GPU{{"RTX 3060", 8192, "581.15", "8.9"}}, RAMGB: 16, FreeGB: 5}
	p := strings.Join(s.Problems(small), "|")
	for _, want := range []string{"Not enough VRAM", "Not enough RAM", "Not enough free disk"} {
		if !strings.Contains(p, want) {
			t.Errorf("missing %q in %s", want, p)
		}
	}
	old := Machine{GPUs: []GPU{{"RTX 4090", 24564, "552.00", "8.9"}}, RAMGB: 64, FreeGB: 200}
	if p := s.Problems(old); len(p) != 1 || !strings.Contains(p[0], "driver") {
		t.Fatalf("old driver: %v", p)
	}
	// a 12 GB card (12 288 MiB reported as 12282) passes
	twelve := Machine{GPUs: []GPU{{"RTX 3060", 12282, "581.15", "8.9"}}, RAMGB: 32, FreeGB: 200}
	if p := s.Problems(twelve); len(p) != 0 {
		t.Fatalf("12 GB / 32 GB must pass: %v", p)
	}
}

func TestPagingMaxGB(t *testing.T) {
	cases := []struct {
		entries []string
		gb      float64
		managed bool
	}{
		{[]string{`?:\pagefile.sys`}, 0, true},
		{[]string{`C:\pagefile.sys 0 0`}, 0, true},
		{[]string{`C:\pagefile.sys`}, 0, true},
		{[]string{`C:\pagefile.sys 4096 8192`}, 8, false},
		{[]string{`C:\pagefile.sys 1024 2048`, `D:\pagefile.sys 2048 4096`}, 6, false},
		{nil, 0, false}, // no paging file at all
	}
	for _, c := range cases {
		gb, managed := PagingMaxGB(c.entries)
		if gb != c.gb || managed != c.managed {
			t.Errorf("%q: got %.0f GB managed=%v, want %.0f GB managed=%v", c.entries, gb, managed, c.gb, c.managed)
		}
	}
}

func TestVirtualMemoryWarning(t *testing.T) {
	s, err := LoadEmbedded()
	if err != nil {
		t.Fatal(err)
	}
	gpu := []GPU{{"RTX 4090", 24564, "581.15", "8.9"}}
	small := Machine{GPUs: gpu, RAMGB: 30, FreeGB: 200, PagingKnown: true, PagingFiles: []string{`C:\pagefile.sys 1024 4096`}}
	w := strings.Join(s.Warnings(small), "|")
	if !strings.Contains(w, "limited to 34 GB") || !strings.Contains(w, "at least 34 GB") {
		t.Fatalf("a 4 GB paging file next to 30 GB of RAM must be named: %q", w)
	}
	if w := s.Warnings(Machine{GPUs: gpu, RAMGB: 28, PagingKnown: true}); len(w) != 1 {
		t.Fatalf("no paging file at all must be named: %v", w)
	}
	for _, ok := range []Machine{
		{GPUs: gpu, RAMGB: 32, PagingKnown: true, PagingFiles: []string{`?:\pagefile.sys`}},         // Windows manages it
		{GPUs: gpu, RAMGB: 32, PagingKnown: true, PagingFiles: []string{`C:\pagefile.sys 0 32768`}}, // 32 + 32
		{GPUs: gpu, RAMGB: 32},                                                                      // could not be read
	} {
		if w := s.Warnings(ok); len(w) != 0 {
			t.Errorf("%+v: no warning expected, got %v", ok, w)
		}
	}
	// a warning never stops the install
	if p := s.Problems(small); len(p) != 0 {
		t.Fatalf("the paging file is a warning, not a problem: %v", p)
	}
}

func TestLaimAssociation(t *testing.T) {
	icon := `C:\Users\a b\local-ai-maker\local-ai-maker.ico`
	values := laimAssociation(`C:\Users\a b\local-ai-maker\pythonw.exe`, []string{"-m", "local_ai_maker"}, icon)
	got := map[string]string{}
	for _, v := range values {
		if !strings.HasPrefix(v.Key, `Software\Classes\`) {
			t.Fatalf("only the current user's classes are written: %q", v.Key)
		}
		got[v.Key+"|"+v.Name] = v.Value
	}
	if got[`Software\Classes\.laim|`] != LaimProgID {
		t.Fatalf(".laim must point to %s: %v", LaimProgID, got)
	}
	want := `"C:\Users\a b\local-ai-maker\pythonw.exe" -m local_ai_maker "%1"`
	if cmd := got[`Software\Classes\`+LaimProgID+`\shell\open\command|`]; cmd != want {
		t.Fatalf("open command:\n got %s\nwant %s", cmd, want)
	}
	if got[`Software\Classes\`+LaimProgID+`\DefaultIcon|`] != `"`+icon+`"` {
		t.Fatalf(".laim files must show the app icon: %v", got)
	}
	if len(laimAssociation("x", nil, "")) != 4 {
		t.Fatalf("no icon on disk: no DefaultIcon")
	}
	if len(appIcon) == 0 {
		t.Fatalf("the icon must be embedded in the installer")
	}
}

func TestStepsAreSkippedWhenDone(t *testing.T) {
	ui = &UI{out: devNull(), log: devNull()}
	state := filepath.Join(t.TempDir(), "state.json")
	ran := map[string]int{}
	okFlag := map[string]bool{}
	mk := func(id string) Step {
		return Step{ID: id, Title: id, Key: "k1",
			Verify: func() error {
				if okFlag[id] {
					return nil
				}
				return fmt.Errorf("not installed")
			},
			Run: func(context.Context) error { ran[id]++; okFlag[id] = true; return nil }}
	}
	steps := []Step{mk("a"), mk("b")}
	if err := RunSteps(context.Background(), state, steps, false); err != nil {
		t.Fatal(err)
	}
	if err := RunSteps(context.Background(), state, steps, false); err != nil {
		t.Fatal(err)
	}
	if ran["a"] != 1 || ran["b"] != 1 {
		t.Fatalf("second run must skip every step: %v", ran)
	}
	// damaged install: verification fails, the step is redone
	okFlag["b"] = false
	if err := RunSteps(context.Background(), state, steps, false); err != nil {
		t.Fatal(err)
	}
	if ran["a"] != 1 || ran["b"] != 2 {
		t.Fatalf("only the damaged step is redone: %v", ran)
	}
	// a new pinned version is a different key
	steps[0].Key = "k2"
	if err := RunSteps(context.Background(), state, steps, false); err != nil {
		t.Fatal(err)
	}
	if ran["a"] != 2 {
		t.Fatalf("a changed key must reinstall: %v", ran)
	}
}

func TestStepFailureStopsAndIsNotRecorded(t *testing.T) {
	ui = &UI{out: devNull(), log: devNull()}
	state := filepath.Join(t.TempDir(), "state.json")
	bad := Step{ID: "x", Title: "x", Key: "k", Run: func(context.Context) error { return fmt.Errorf("boom") }}
	if err := RunSteps(context.Background(), state, []Step{bad}, false); err == nil {
		t.Fatal("expected an error")
	}
	var st stepState
	_ = readJSON(state, &st)
	if _, ok := st.Steps["x"]; ok {
		t.Fatal("a failed step must not be recorded")
	}
}

func TestEmbeddedStackIsValidAndPinned(t *testing.T) {
	s, err := LoadEmbedded()
	if err != nil {
		t.Fatal(err)
	}
	if s.Stack != 1 || s.LlamaCpp.Build != "b12418" || s.ComfyUI.Torch.Version != "2.11.0+cu130" {
		t.Fatalf("unexpected stack 1: %+v", s)
	}
	lock, err := s.LockText(context.Background())
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(lock, "torch==2.11.0+cu130") || !strings.Contains(lock, "--hash=sha256:") {
		t.Fatal("the lock must pin torch and carry hashes")
	}
	for _, bad := range []string{"file://", " @ ", `C:\`, "-e "} {
		if strings.Contains(lock, bad) {
			t.Fatalf("the lock must not contain %q", bad)
		}
	}
}

func TestStackValidateRefusesMissingSHA(t *testing.T) {
	s, _ := LoadEmbedded()
	s.UV.SHA256 = ""
	if err := s.Validate(); err == nil {
		t.Fatal("a stack without sha256 must be refused")
	}
}

func TestWithoutPackages(t *testing.T) {
	lock := "# header\nnumpy==2.4.3 \\\n    --hash=sha256:aa \\\n    --hash=sha256:bb\ntorch==2.11.0+cu130 \\\n    --hash=sha256:cc\ntorchsde==0.2.6 \\\n    --hash=sha256:dd\n"
	out := WithoutPackages(lock, "torch", "torchvision")
	if strings.Contains(out, "torch==") || strings.Contains(out, "sha256:cc") {
		t.Fatalf("torch must be gone: %s", out)
	}
	if !strings.Contains(out, "torchsde==0.2.6") || !strings.Contains(out, "sha256:dd") || !strings.Contains(out, "sha256:bb") {
		t.Fatalf("other packages must stay with their hashes: %s", out)
	}
}

func makeZip(t *testing.T, path string, files map[string]string) {
	t.Helper()
	f, err := os.Create(path)
	if err != nil {
		t.Fatal(err)
	}
	zw := zip.NewWriter(f)
	for name, body := range files {
		w, _ := zw.Create(name)
		w.Write([]byte(body))
	}
	zw.Close()
	f.Close()
}

func TestExtractAtomicStripsSingleTopFolder(t *testing.T) {
	dir := t.TempDir()
	a := filepath.Join(dir, "x.zip")
	makeZip(t, a, map[string]string{"ComfyUI-abc/main.py": "print(1)", "ComfyUI-abc/sub/a.txt": "a"})
	dest := filepath.Join(dir, "comfyui")
	if err := extractAtomic(a, dest); err != nil {
		t.Fatal(err)
	}
	if _, err := os.Stat(filepath.Join(dest, "main.py")); err != nil {
		t.Fatal("main.py should be at the top of the destination")
	}
	if _, err := os.Stat(dest + ".tmp"); !os.IsNotExist(err) {
		t.Fatal("tmp folder must be gone")
	}
}

func TestExtractRefusesPathTraversal(t *testing.T) {
	dir := t.TempDir()
	a := filepath.Join(dir, "evil.zip")
	makeZip(t, a, map[string]string{"../evil.txt": "x"})
	if err := extractArchive(a, filepath.Join(dir, "out")); err == nil {
		t.Fatal("an entry leaving the destination must be refused")
	}
	if _, err := os.Stat(filepath.Join(dir, "evil.txt")); err == nil {
		t.Fatal("nothing may be written outside the destination")
	}
}

func TestMergeSettingsUsesReaderKeys(t *testing.T) {
	ui = &UI{out: devNull(), log: devNull()}
	l := Layout{Root: t.TempDir()}
	// a user value already there is kept; a foreign key is kept
	os.WriteFile(l.Settings(), []byte(`{"output_dir": "`+strings.ReplaceAll(filepath.Join(l.Root, "mine"), `\`, `\\`)+`", "extra": 1}`), 0o644)
	if err := mergeSettings(l, 1); err != nil {
		t.Fatal(err)
	}
	var m map[string]any
	if err := readJSON(l.Settings(), &m); err != nil {
		t.Fatal(err)
	}
	for _, k := range []string{"comfyui_dir", "comfyui_python", "comfy_models_dir", "llama_server", "gguf_dir", "ffmpeg", "output_dir", "comfy_port", "reuse_comfy"} {
		if _, ok := m[k]; !ok {
			t.Errorf("settings.json lacks %q", k)
		}
	}
	if m["extra"] != float64(1) || !strings.HasSuffix(m["output_dir"].(string), "mine") {
		t.Fatalf("existing values must be kept: %v", m)
	}
	if m["comfyui_dir"] != l.Paths(1).ComfyDir() {
		t.Fatalf("comfyui_dir: %v", m["comfyui_dir"])
	}
}

func TestRollbackAndPrune(t *testing.T) {
	ui = &UI{out: devNull(), log: devNull()}
	l := Layout{Root: t.TempDir()}
	os.MkdirAll(l.StackDir(1), 0o755)
	os.MkdirAll(l.StackDir(2), 0o755)
	l.WriteCurrent(Current{Stack: 2, Previous: 1})

	// not validated yet: the previous stack stays
	l.Prune()
	if _, err := os.Stat(l.StackDir(1)); err != nil {
		t.Fatal("previous stack must be kept until the new one is validated")
	}
	// rollback goes back and removes the failed stack
	if err := Rollback(l); err != nil {
		t.Fatal(err)
	}
	if c, _ := l.ReadCurrent(); c.Stack != 1 || c.Previous != 0 {
		t.Fatalf("current after rollback: %+v", c)
	}
	if _, err := os.Stat(l.StackDir(2)); !os.IsNotExist(err) {
		t.Fatal("the rolled-back stack must be removed")
	}
	if err := Rollback(l); err == nil {
		t.Fatal("no previous stack: rollback must refuse")
	}

	// validated: the previous stack is pruned
	os.MkdirAll(l.StackDir(2), 0o755)
	l.WriteCurrent(Current{Stack: 2, Previous: 1})
	writeJSONAtomic(l.Validated(), map[string]int{"stack": 2})
	l.Prune()
	if _, err := os.Stat(l.StackDir(1)); !os.IsNotExist(err) {
		t.Fatal("a validated stack must prune the previous one")
	}
}

func TestFetchSyntheticManifest(t *testing.T) {
	ui = &UI{out: devNull(), log: devNull()}
	weights := randomBytes(t, 600<<10)
	gguf := randomBytes(t, 300<<10)
	snapA, snapB := randomBytes(t, 1000), randomBytes(t, 2000)
	mux := http.NewServeMux()
	serve := func(p string, b []byte) {
		mux.HandleFunc(p, func(w http.ResponseWriter, r *http.Request) {
			http.ServeContent(w, r, p, time.Time{}, strings.NewReader(string(b)))
		})
	}
	serve("/w.safetensors", weights)
	serve("/m.gguf", gguf)
	serve("/snap/a.bin", snapA)
	serve("/snap/b.bin", snapB)
	srv := httptest.NewServer(mux)
	defer srv.Close()

	manifest := map[string]any{
		"models": []any{
			map[string]any{"role": "image", "file": "w.safetensors", "comfy_folder": "diffusion_models",
				"url": srv.URL + "/w.safetensors", "sha256": sha256Hex(weights), "size": len(weights)},
			map[string]any{"role": "music", "file": "snapshot", "comfy_folder": "audio", "files": []any{
				map[string]any{"path": "a.bin", "url": srv.URL + "/snap/a.bin", "sha256": sha256Hex(snapA), "size": len(snapA)},
				map[string]any{"path": "b.bin", "url": srv.URL + "/snap/b.bin", "sha256": sha256Hex(snapB), "size": len(snapB)},
			}},
		},
		"llm": map[string]any{"gguf": map[string]any{"role": "llm", "file": "m.gguf",
			"url": srv.URL + "/m.gguf", "sha256": sha256Hex(gguf), "size": len(gguf)}},
	}
	dir := t.TempDir()
	mp := filepath.Join(dir, "template.json")
	data, _ := json.Marshal(manifest)
	os.WriteFile(mp, data, 0o644)

	l := Layout{Root: dir}
	writeJSONAtomic(l.Settings(), map[string]string{"comfy_models_dir": filepath.Join(dir, "cm"), "gguf_dir": filepath.Join(dir, "gg")})
	if err := Fetch(context.Background(), l, mp, "", nil); err != nil {
		t.Fatal(err)
	}
	for p, want := range map[string][]byte{
		filepath.Join(dir, "cm", "diffusion_models", "w.safetensors"): weights,
		filepath.Join(dir, "cm", "audio", "snapshot", "a.bin"):        snapA,
		filepath.Join(dir, "cm", "audio", "snapshot", "b.bin"):        snapB,
		filepath.Join(dir, "gg", "m.gguf"):                            gguf,
	} {
		got, err := os.ReadFile(p)
		if err != nil || sha256Hex(got) != sha256Hex(want) {
			t.Errorf("%s not downloaded correctly (%v)", p, err)
		}
	}
	// second run: everything is already there
	if err := Fetch(context.Background(), l, mp, "", nil); err != nil {
		t.Fatal(err)
	}
}

func TestAuthHeadersOnlyForGatedHuggingFace(t *testing.T) {
	g := ModelItem{Gated: true}
	if authHeaders(g, "https://huggingface.co/x", "tok") == nil {
		t.Fatal("gated + huggingface: token expected")
	}
	if authHeaders(g, "https://evil.example.com/x", "tok") != nil {
		t.Fatal("never send the token elsewhere")
	}
	if authHeaders(g, "http://huggingface.co/x", "tok") != nil {
		t.Fatal("never send the token over http")
	}
	if authHeaders(ModelItem{}, "https://huggingface.co/x", "tok") != nil {
		t.Fatal("an ungated model gets no token")
	}
}

func TestExtraModelPaths(t *testing.T) {
	y := extraModelPaths(`C:\Users\x y\models\comfy`)
	if !strings.Contains(y, `base_path: "C:/Users/x y/models/comfy"`) || !strings.Contains(y, "diffusion_models: diffusion_models/") {
		t.Fatalf("bad yaml:\n%s", y)
	}
}

func TestStackPinsTheSageAttentionWheels(t *testing.T) {
	s, err := LoadEmbedded()
	if err != nil {
		t.Fatal(err)
	}
	names := map[string]bool{}
	for _, w := range s.ComfyUI.ExtraWheels {
		names[w.Name] = true
	}
	if !names["sageattention"] || !names["triton-windows"] {
		t.Fatalf("ComfyUI runs with --use-sage-attention: both wheels must be pinned, got %v", names)
	}
	s.ComfyUI.ExtraWheels[0].SHA256 = ""
	if err := s.Validate(); err == nil {
		t.Fatal("an extra wheel without sha256 must be refused")
	}
}

func TestParseNvidiaSmiComputeCap(t *testing.T) {
	g := ParseNvidiaSmi("NVIDIA GeForce RTX 4070, 12282, 581.15, 8.9\nNVIDIA, odd name, 8192, 552.10, 7.5\n")
	if len(g) != 2 || g[0].Compute != "8.9" || g[0].Driver != "581.15" || g[0].VRAMMB != 12282 {
		t.Fatalf("bad parse: %+v", g)
	}
	if g[1].Name != "NVIDIA,odd name" || g[1].Compute != "7.5" || g[1].Driver != "552.10" {
		t.Fatalf("bad parse: %+v", g[1])
	}
}

func TestGenerations(t *testing.T) {
	s, err := LoadEmbedded()
	if err != nil {
		t.Fatal(err)
	}
	for cc, want := range map[string]string{"12.0": "ok", "10.0": "ok", "8.9": "ok", "8.6": "untested", "8.0": "untested", "7.5": "unsupported", "": "unknown"} {
		if got := Generation(cc); got != want {
			t.Errorf("Generation(%q) = %s, want %s", cc, got, want)
		}
	}
	m := func(cc string) Machine {
		return Machine{GPUs: []GPU{{"Card", 12282, "581.15", cc}}, RAMGB: 32, FreeGB: 200}
	}
	if len(s.Problems(m("8.9"))) != 0 || len(s.Warnings(m("8.9"))) != 0 {
		t.Fatal("RTX 40: no problem, no warning")
	}
	if len(s.Problems(m("8.6"))) != 0 || len(s.Warnings(m("8.6"))) != 1 {
		t.Fatal("RTX 30: a warning, the install goes on")
	}
	if p := s.Problems(m("7.5")); len(p) != 1 || !strings.Contains(p[0], "too old") {
		t.Fatalf("RTX 20 is refused: %v", p)
	}
	if len(s.Problems(m(""))) != 0 || len(s.Warnings(m(""))) != 1 {
		t.Fatal("unknown generation: a warning")
	}
}

func TestSplashFraction(t *testing.T) {
	sp := newSplash()
	if sp.fraction() != 0 {
		t.Fatal("nothing done yet")
	}
	sp.set("python", 2)
	sp.set("uv", 1)
	sp.progress(50, 100)
	if f := sp.fraction(); f < 0.49 || f > 0.51 {
		t.Fatalf("one step and a half out of three: %v", f)
	}
	if !strings.Contains(sp.statusLine(), "Package installer") {
		t.Fatal(sp.statusLine())
	}
	sp.fail("boom", "hint")
	if _, failed, _, _ := sp.snapshot(); failed != "boom" {
		t.Fatal("the error is kept for the window")
	}
	sp.finish()
	if sp.fraction() != 1 {
		t.Fatal("finished")
	}
}

func TestSystemStepIsDoneWhenVerifiedAlone(t *testing.T) {
	ok := func() error { return nil }
	if !(Step{Key: "k", Verify: ok, System: true}).Done("") {
		t.Fatal("a system step already on the machine is done")
	}
	if (Step{Key: "k", Verify: ok}).Done("") {
		t.Fatal("an ordinary step needs its recorded key")
	}
	if !(Step{Key: "k", Verify: ok}).Done("k") {
		t.Fatal("recorded and verified")
	}
}

func TestStepsFollowTheOrderOfTheSetupScreen(t *testing.T) {
	s, err := LoadEmbedded()
	if err != nil {
		t.Fatal(err)
	}
	var ids []string
	for _, st := range newInstaller(Layout{Root: t.TempDir()}, s, Options{}).Steps() {
		ids = append(ids, st.ID)
	}
	// the setup screen lists Windows libraries, Text, Images/video/music, Editing: install in that order
	want := "python uv reader vcredist llamacpp comfyui comfyui-env ffmpeg"
	if got := strings.Join(ids, " "); got != want {
		t.Fatalf("order %q, want %q", got, want)
	}
}

func TestFetchGoesOnPastAGatedFileAndCanTakeOneFile(t *testing.T) {
	ui = &UI{out: devNull(), log: devNull()}
	weights, gguf := []byte("weights-ok"), []byte("gguf-ok")
	mux := http.NewServeMux()
	mux.HandleFunc("/w.safetensors", func(w http.ResponseWriter, r *http.Request) {
		http.ServeContent(w, r, "w", time.Time{}, strings.NewReader(string(weights)))
	})
	mux.HandleFunc("/m.gguf", func(w http.ResponseWriter, r *http.Request) {
		http.ServeContent(w, r, "m", time.Time{}, strings.NewReader(string(gguf)))
	})
	mux.HandleFunc("/gated.bin", func(w http.ResponseWriter, r *http.Request) { w.WriteHeader(403) })
	srv := httptest.NewServer(mux)
	defer srv.Close()
	manifest := map[string]any{
		"models": []any{
			map[string]any{"role": "music", "file": "gated.bin", "comfy_folder": "checkpoints", "gated": true,
				"hf_repo": "org/gated", "url": srv.URL + "/gated.bin", "sha256": sha256Hex([]byte("x")), "size": 1},
			map[string]any{"role": "image", "file": "w.safetensors", "comfy_folder": "diffusion_models",
				"url": srv.URL + "/w.safetensors", "sha256": sha256Hex(weights), "size": len(weights)},
		},
		"llm": map[string]any{"gguf": map[string]any{"role": "llm", "file": "m.gguf",
			"url": srv.URL + "/m.gguf", "sha256": sha256Hex(gguf), "size": len(gguf)}},
	}
	dir := t.TempDir()
	mp := filepath.Join(dir, "template.json")
	data, _ := json.Marshal(manifest)
	os.WriteFile(mp, data, 0o644)
	l := Layout{Root: dir}
	writeJSONAtomic(l.Settings(), map[string]string{"comfy_models_dir": filepath.Join(dir, "cm"), "gguf_dir": filepath.Join(dir, "gg")})

	// one file only
	if err := Fetch(context.Background(), l, mp, "", []string{"m.gguf"}); err != nil {
		t.Fatal(err)
	}
	if _, err := os.Stat(filepath.Join(dir, "cm", "diffusion_models", "w.safetensors")); err == nil {
		t.Fatal("only the asked file is downloaded")
	}
	// everything: the gated file without a token is reported, the others still come
	err := Fetch(context.Background(), l, mp, "", nil)
	if err == nil || !strings.Contains(err.Error(), "gated.bin") {
		t.Fatalf("the gated file must be named in the error: %v", err)
	}
	if _, err := os.Stat(filepath.Join(dir, "cm", "diffusion_models", "w.safetensors")); err != nil {
		t.Fatal("a gated file does not stop the others")
	}
	// with a token but a refused licence (403): reported the same way
	err = Fetch(context.Background(), l, mp, "tok", nil)
	if err == nil || !strings.Contains(err.Error(), "gated.bin") {
		t.Fatalf("refused licence: %v", err)
	}
	if !licenceRefused(httpStatusError{403}) || licenceRefused(httpStatusError{404}) {
		t.Fatal("401/403 mean the licence")
	}
}
