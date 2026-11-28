package main

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"time"
)

// ChecksumError: the downloaded file is not the one that was pinned.
type ChecksumError struct{ Name, Want, Got string }

func (e *ChecksumError) Error() string {
	return fmt.Sprintf("sha256 mismatch for %s: expected %s, got %s", e.Name, e.Want, e.Got)
}

var httpClient = &http.Client{Timeout: 0}

func sha256Hex(data []byte) string {
	h := sha256.Sum256(data)
	return hex.EncodeToString(h[:])
}

func httpGetSmall(ctx context.Context, u string) ([]byte, error) {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, u, nil)
	if err != nil {
		return nil, err
	}
	c := &http.Client{Timeout: 60 * time.Second}
	resp, err := c.Do(req)
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return nil, fmt.Errorf("HTTP %d", resp.StatusCode)
	}
	return io.ReadAll(io.LimitReader(resp.Body, 16<<20))
}

// fileSHA256 hashes a file on disk.
func fileSHA256(path string) (string, error) {
	f, err := os.Open(path)
	if err != nil {
		return "", err
	}
	defer f.Close()
	h := sha256.New()
	if _, err := io.Copy(h, f); err != nil {
		return "", err
	}
	return hex.EncodeToString(h.Sum(nil)), nil
}

// fileMatches reports whether dest exists with the pinned size and sha256.
func fileMatches(dest string, size int64, sha string) bool {
	st, err := os.Stat(dest)
	if err != nil || !st.Mode().IsRegular() {
		return false
	}
	if size > 0 && st.Size() != size {
		return false
	}
	if sha == "" {
		return true
	}
	got, err := fileSHA256(dest)
	return err == nil && strings.EqualFold(got, sha)
}

// DownloadOpts describes one resumable, verified download.
type DownloadOpts struct {
	URL     string
	Dest    string
	SHA256  string // empty: not verified (a warning is logged)
	Size    int64  // 0: unknown
	Label   string
	Headers map[string]string
	Retries int // attempts after an interrupted transfer (default 5)
	Backoff time.Duration
}

// Download fetches URL into Dest. A partial Dest+".part" is continued with a
// Range request; the sha256 is verified before the file gets its final name.
func Download(ctx context.Context, o DownloadOpts) error {
	if o.Retries == 0 {
		o.Retries = 5
	}
	if o.Backoff == 0 {
		o.Backoff = 2 * time.Second
	}
	if o.Label == "" {
		o.Label = filepath.Base(o.Dest)
	}
	if fileMatches(o.Dest, o.Size, o.SHA256) {
		ui.Say("  %s: already downloaded and verified", o.Label)
		return nil
	}
	if o.SHA256 == "" {
		ui.Warn("%s has no pinned sha256, it will not be verified", o.Label)
	}
	if err := os.MkdirAll(filepath.Dir(o.Dest), 0o755); err != nil {
		return err
	}
	var err error
	for attempt := 0; attempt <= o.Retries; attempt++ {
		if attempt > 0 {
			ui.Warn("%s: %v; resuming (attempt %d of %d)", o.Label, err, attempt, o.Retries)
			select {
			case <-ctx.Done():
				return ctx.Err()
			case <-time.After(o.Backoff):
			}
		}
		err = downloadOnce(ctx, o)
		if err == nil {
			return nil
		}
		var cs *ChecksumError
		if errors.As(err, &cs) || ctx.Err() != nil || isFatalHTTP(err) {
			return err
		}
	}
	return fmt.Errorf("%s: giving up after %d attempts: %w", o.Label, o.Retries+1, err)
}

type httpStatusError struct{ code int }

func (e httpStatusError) Error() string { return fmt.Sprintf("HTTP %d", e.code) }

func isFatalHTTP(err error) bool {
	var h httpStatusError
	if errors.As(err, &h) {
		return h.code >= 400 && h.code < 500 && h.code != 408 && h.code != 429
	}
	return false
}

func downloadOnce(ctx context.Context, o DownloadOpts) error {
	part := o.Dest + ".part"
	have := int64(0)
	if st, err := os.Stat(part); err == nil {
		have = st.Size()
		if o.Size > 0 && have > o.Size {
			os.Remove(part)
			have = 0
		}
	}
	if o.Size > 0 && have == o.Size {
		return finish(o, part)
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, o.URL, nil)
	if err != nil {
		return err
	}
	for k, v := range o.Headers {
		req.Header.Set(k, v)
	}
	if have > 0 {
		req.Header.Set("Range", fmt.Sprintf("bytes=%d-", have))
	}
	resp, err := httpClient.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()

	flags := os.O_CREATE | os.O_WRONLY
	switch resp.StatusCode {
	case http.StatusPartialContent:
		flags |= os.O_APPEND
	case http.StatusOK:
		have = 0 // the server ignored the range: start over
		flags |= os.O_TRUNC
	case http.StatusRequestedRangeNotSatisfiable:
		os.Remove(part)
		return fmt.Errorf("partial file rejected by the server, restarting")
	default:
		return httpStatusError{resp.StatusCode}
	}
	total := o.Size
	if total == 0 && resp.ContentLength > 0 {
		total = have + resp.ContentLength
	}
	f, err := os.OpenFile(part, flags, 0o644)
	if err != nil {
		return err
	}
	prog := newProgress(o.Label, total)
	prog.Set(have)
	buf := make([]byte, 256<<10)
	done := have
	for {
		n, rerr := resp.Body.Read(buf)
		if n > 0 {
			if _, werr := f.Write(buf[:n]); werr != nil {
				f.Close()
				return werr
			}
			done += int64(n)
			prog.Set(done)
		}
		if rerr == io.EOF {
			break
		}
		if rerr != nil {
			f.Close()
			return rerr
		}
	}
	if err := f.Close(); err != nil {
		return err
	}
	if o.Size > 0 && done != o.Size {
		return fmt.Errorf("incomplete: %d of %d bytes", done, o.Size)
	}
	return finish(o, part)
}

func finish(o DownloadOpts, part string) error {
	if o.SHA256 != "" {
		got, err := fileSHA256(part)
		if err != nil {
			return err
		}
		if !strings.EqualFold(got, o.SHA256) {
			os.Remove(part)
			return &ChecksumError{Name: o.Label, Want: o.SHA256, Got: got}
		}
	}
	os.Remove(o.Dest)
	return os.Rename(part, o.Dest)
}

// fileNameOf returns the decoded last path segment of a URL (torch-2.11.0+cu130-...whl).
func fileNameOf(u string) string {
	p, err := url.Parse(u)
	if err != nil {
		return filepath.Base(u)
	}
	return filepath.Base(p.Path)
}
