package main

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

// jsonUI switches the console to machine mode and returns what it prints.
func jsonUI(t *testing.T) *bytes.Buffer {
	t.Helper()
	var buf bytes.Buffer
	ui = &UI{out: &buf, log: devNull(), json: true}
	t.Cleanup(func() { ui = &UI{out: devNull(), log: devNull()} })
	return &buf
}

func events(t *testing.T, buf *bytes.Buffer) []map[string]any {
	t.Helper()
	var out []map[string]any
	for _, line := range strings.Split(strings.TrimSpace(buf.String()), "\n") {
		if line == "" {
			continue
		}
		var ev map[string]any
		if err := json.Unmarshal([]byte(line), &ev); err != nil {
			t.Fatalf("stdout line is not JSON: %q (%v)", line, err)
		}
		out = append(out, ev)
	}
	return out
}

func kinds(evs []map[string]any) []string {
	var out []string
	for _, e := range evs {
		if e["event"] == "log" {
			continue
		}
		k := fmt.Sprint(e["event"])
		if e["id"] != nil {
			k += ":" + fmt.Sprint(e["id"])
		}
		out = append(out, k)
	}
	return out
}

func TestJSONStepsEmitStartDoneAndSkipped(t *testing.T) {
	buf := jsonUI(t)
	state := filepath.Join(t.TempDir(), "state.json")
	ok := map[string]bool{}
	mk := func(id string) Step {
		return Step{ID: id, Title: "Title " + id, Key: "k",
			Verify: func() error {
				if ok[id] {
					return nil
				}
				return fmt.Errorf("no")
			},
			Run: func(context.Context) error { ok[id] = true; return nil }}
	}
	steps := []Step{mk("a"), mk("b")}
	if err := RunSteps(context.Background(), state, steps, false); err != nil {
		t.Fatal(err)
	}
	evs := events(t, buf)
	want := []string{"step_start:a", "step_done:a", "step_start:b", "step_done:b"}
	if got := kinds(evs); strings.Join(got, ",") != strings.Join(want, ",") {
		t.Fatalf("got %v want %v", got, want)
	}
	first := evs[0]
	if first["title"] != "Title a" || first["index"] != float64(1) || first["total"] != float64(2) {
		t.Fatalf("step_start fields: %v", first)
	}
	logs := 0
	for _, e := range evs {
		if e["event"] == "log" {
			logs++
			if e["message"] == nil || e["level"] == nil {
				t.Fatalf("log event: %v", e)
			}
		}
	}
	if logs == 0 {
		t.Fatal("expected readable log lines")
	}
	buf.Reset()
	if err := RunSteps(context.Background(), state, steps, false); err != nil {
		t.Fatal(err)
	}
	if got := kinds(events(t, buf)); strings.Join(got, ",") != "step_start:a,step_skipped:a,step_start:b,step_skipped:b" {
		t.Fatalf("second run: %v", got)
	}
}

func TestJSONErrorEventNamesTheStep(t *testing.T) {
	buf := jsonUI(t)
	bad := Step{ID: "x", Title: "x", Key: "k", Run: func(context.Context) error { return fmt.Errorf("boom") }}
	err := RunSteps(context.Background(), filepath.Join(t.TempDir(), "s.json"), []Step{bad}, false)
	if err == nil {
		t.Fatal("expected an error")
	}
	ui.Error(err.Error(), "see the log")
	evs := events(t, buf)
	last := evs[len(evs)-1]
	if last["event"] != "error" || last["id"] != "x" || !strings.Contains(fmt.Sprint(last["message"]), "boom") || last["hint"] != "see the log" {
		t.Fatalf("error event: %v", last)
	}
}

func TestJSONDownloadProgressCarriesBytesAndSpeed(t *testing.T) {
	buf := jsonUI(t)
	data := randomBytes(t, 2<<20)
	slow := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Length", fmt.Sprint(len(data)))
		step := 256 << 10
		for off := 0; off < len(data); off += step {
			w.Write(data[off : off+step])
			w.(http.Flusher).Flush()
			time.Sleep(120 * time.Millisecond)
		}
	}))
	defer slow.Close()
	ui.StepStart("dl", "Download", 1, 1)
	dest := filepath.Join(t.TempDir(), "f.bin")
	if err := Download(context.Background(), DownloadOpts{URL: slow.URL, Dest: dest, SHA256: sha256Hex(data), Size: int64(len(data)), Label: "f.bin"}); err != nil {
		t.Fatal(err)
	}
	var progress []map[string]any
	for _, e := range events(t, buf) {
		if e["event"] == "progress" {
			progress = append(progress, e)
		}
	}
	if len(progress) < 3 {
		t.Fatalf("expected several progress events, got %d", len(progress))
	}
	last := progress[len(progress)-1]
	if last["id"] != "dl" || last["total"] != float64(len(data)) || last["done"] != float64(len(data)) || last["label"] != "f.bin" {
		t.Fatalf("last progress: %v", last)
	}
	if sp, _ := last["speed"].(float64); sp <= 0 {
		t.Fatalf("speed should be positive: %v", last)
	}
}

func TestJSONFetchEmitsOneStepPerFile(t *testing.T) {
	buf := jsonUI(t)
	a, b := randomBytes(t, 4000), randomBytes(t, 5000)
	mux := http.NewServeMux()
	for p, d := range map[string][]byte{"/a": a, "/b": b} {
		d := d
		mux.HandleFunc(p, func(w http.ResponseWriter, r *http.Request) {
			http.ServeContent(w, r, "x", time.Time{}, strings.NewReader(string(d)))
		})
	}
	srv := httptest.NewServer(mux)
	defer srv.Close()
	dir := t.TempDir()
	manifest, _ := json.Marshal(map[string]any{"models": []any{
		map[string]any{"role": "image", "file": "a.bin", "comfy_folder": "vae", "url": srv.URL + "/a", "sha256": sha256Hex(a), "size": len(a)},
		map[string]any{"role": "image", "file": "b.bin", "comfy_folder": "vae", "url": srv.URL + "/b", "sha256": sha256Hex(b), "size": len(b)},
	}})
	mp := filepath.Join(dir, "t.json")
	os.WriteFile(mp, manifest, 0o644)
	l := Layout{Root: dir}
	writeJSONAtomic(l.Settings(), map[string]string{"comfy_models_dir": filepath.Join(dir, "cm"), "gguf_dir": filepath.Join(dir, "gg")})
	if err := Fetch(context.Background(), l, mp, "", nil); err != nil {
		t.Fatal(err)
	}
	got := strings.Join(kinds(events(t, buf)), ",")
	for _, want := range []string{"step_start:a.bin", "step_done:a.bin", "step_start:b.bin", "step_done:b.bin"} {
		if !strings.Contains(got, want) {
			t.Fatalf("missing %s in %s", want, got)
		}
	}
	buf.Reset()
	if err := Fetch(context.Background(), l, mp, "", nil); err != nil {
		t.Fatal(err)
	}
	if s := strings.Join(kinds(events(t, buf)), ","); !strings.Contains(s, "step_skipped:a.bin") || !strings.Contains(s, "step_skipped:b.bin") {
		t.Fatalf("second run: %s", s)
	}
}

func TestStatusJSONListsEveryComponent(t *testing.T) {
	buf := jsonUI(t)
	l := Layout{Root: t.TempDir()}
	if err := Status(context.Background(), l); err != nil {
		t.Fatal(err)
	}
	if evs := events(t, buf); len(evs) != 1 || evs[0]["event"] != "status" {
		t.Fatalf("status must print one object: %v", evs)
	}
	var st StatusJSON
	if err := json.Unmarshal(bytes.TrimSpace(buf.Bytes()), &st); err != nil {
		t.Fatal(err)
	}
	if st.Installed {
		t.Fatal("nothing is installed in an empty root")
	}
	ids := map[string]Component{}
	for _, c := range st.Components {
		ids[c.ID] = c
		if c.State != "missing" && c.ID != "vcredist" { // the Visual C++ runtime depends on the machine
			t.Fatalf("%s should be missing: %v", c.ID, c)
		}
	}
	for _, id := range []string{"python", "uv", "reader", "vcredist", "comfyui", "comfyui-env", "llamacpp", "ffmpeg"} {
		if _, ok := ids[id]; !ok {
			t.Errorf("component %s absent", id)
		}
	}
	if ids["llamacpp"].Size < 200<<20 || ids["comfyui-env"].Size < 1<<30 || ids["comfyui"].Version == "" {
		t.Fatalf("sizes and versions come from the stack: %v", ids)
	}
	if st.Machine.Need.VRAMGB != 12 || st.Machine.Need.DiskGB != 200 || st.Machine.Problems == nil {
		t.Fatalf("machine block: %+v", st.Machine)
	}
}

func TestBootstrapStepsAndReaderCommand(t *testing.T) {
	ui = &UI{out: devNull(), log: devNull()}
	s, err := LoadEmbedded()
	if err != nil {
		t.Fatal(err)
	}
	l := Layout{Root: filepath.Join(t.TempDir(), "root")}
	var ids []string
	for _, st := range filterSteps(newInstaller(l, s, Options{}).Steps(), []string{"python", "uv", "reader"}) {
		ids = append(ids, st.ID)
	}
	if strings.Join(ids, ",") != "python,uv,reader" {
		t.Fatalf("bootstrap steps: %v", ids)
	}
	target, args, wd := readerCommand(l, l.Paths(1), "")
	if !strings.HasSuffix(target, "pythonw.exe") || strings.Join(args, " ") != "-m local_ai_maker" || wd != l.Root {
		t.Fatalf("%v %v %v", target, args, wd)
	}
	if filepath.Base(l.InstallerCopy()) != "installer.exe" || filepath.Dir(l.InstallerCopy()) != l.Root {
		t.Fatalf("installer copy: %s", l.InstallerCopy())
	}
}

func TestTheMachineNeeds200GBFree(t *testing.T) {
	s, err := LoadEmbedded()
	if err != nil {
		t.Fatal(err)
	}
	gpu := []GPU{{"RTX 4090", 24564, "581.15", "8.9"}}
	if p := s.Problems(Machine{GPUs: gpu, RAMGB: 64, FreeGB: 199}); len(p) != 1 || !strings.Contains(p[0], "200 GB") {
		t.Fatalf("199 GB free must be refused with the 200 GB figure: %v", p)
	}
	if p := s.Problems(Machine{GPUs: gpu, RAMGB: 64, FreeGB: 200}); len(p) != 0 {
		t.Fatalf("200 GB free passes: %v", p)
	}
}

func TestCreditsNameTheAuthorAndTheRepository(t *testing.T) {
	if !strings.Contains(Credits, "Hentrax") || !strings.Contains(Credits, "https://github.com/Hentrax/local-ai-maker") {
		t.Fatal(Credits)
	}
}
