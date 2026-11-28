package main

import (
	"archive/tar"
	"archive/zip"
	"compress/gzip"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"strings"
)

// safeJoin refuses an archive entry that would land outside dest.
func safeJoin(dest, name string) (string, error) {
	clean := filepath.Join(dest, filepath.FromSlash(name))
	rel, err := filepath.Rel(dest, clean)
	if err != nil || rel == ".." || strings.HasPrefix(rel, ".."+string(filepath.Separator)) || filepath.IsAbs(filepath.FromSlash(name)) {
		return "", fmt.Errorf("unsafe path in archive: %s", name)
	}
	return clean, nil
}

func writeEntry(dest string, mode os.FileMode, r io.Reader) error {
	if err := os.MkdirAll(filepath.Dir(dest), 0o755); err != nil {
		return err
	}
	f, err := os.OpenFile(dest, os.O_CREATE|os.O_WRONLY|os.O_TRUNC, mode|0o200)
	if err != nil {
		return err
	}
	if _, err := io.Copy(f, r); err != nil {
		f.Close()
		return err
	}
	return f.Close()
}

// extractArchive unpacks a .zip or .tar.gz into dest (created if needed).
func extractArchive(archive, dest string) error {
	if err := os.MkdirAll(dest, 0o755); err != nil {
		return err
	}
	switch {
	case strings.HasSuffix(archive, ".zip"):
		return extractZip(archive, dest)
	case strings.HasSuffix(archive, ".tar.gz"), strings.HasSuffix(archive, ".tgz"):
		return extractTarGz(archive, dest)
	}
	return fmt.Errorf("unknown archive type: %s", filepath.Base(archive))
}

func extractZip(archive, dest string) error {
	zr, err := zip.OpenReader(archive)
	if err != nil {
		return err
	}
	defer zr.Close()
	for _, zf := range zr.File {
		target, err := safeJoin(dest, zf.Name)
		if err != nil {
			return err
		}
		if zf.FileInfo().IsDir() {
			if err := os.MkdirAll(target, 0o755); err != nil {
				return err
			}
			continue
		}
		rc, err := zf.Open()
		if err != nil {
			return err
		}
		err = writeEntry(target, zf.Mode(), rc)
		rc.Close()
		if err != nil {
			return err
		}
	}
	return nil
}

func extractTarGz(archive, dest string) error {
	f, err := os.Open(archive)
	if err != nil {
		return err
	}
	defer f.Close()
	gz, err := gzip.NewReader(f)
	if err != nil {
		return err
	}
	defer gz.Close()
	tr := tar.NewReader(gz)
	for {
		h, err := tr.Next()
		if err == io.EOF {
			return nil
		}
		if err != nil {
			return err
		}
		target, err := safeJoin(dest, h.Name)
		if err != nil {
			return err
		}
		switch h.Typeflag {
		case tar.TypeDir:
			if err := os.MkdirAll(target, 0o755); err != nil {
				return err
			}
		case tar.TypeReg:
			if err := writeEntry(target, os.FileMode(h.Mode), tr); err != nil {
				return err
			}
		}
		// links and special files are not needed by the pinned archives
	}
}

// extractAtomic unpacks into dest+".tmp" then renames it to dest, so a
// half-extracted folder never looks installed. A single top-level folder
// (ComfyUI-<commit>/, python/, ffmpeg-9.1-.../) is stripped.
func extractAtomic(archive, dest string) error {
	tmp := dest + ".tmp"
	os.RemoveAll(tmp)
	if err := extractArchive(archive, tmp); err != nil {
		os.RemoveAll(tmp)
		return err
	}
	root := tmp
	if entries, err := os.ReadDir(tmp); err == nil && len(entries) == 1 && entries[0].IsDir() {
		root = filepath.Join(tmp, entries[0].Name())
	}
	os.RemoveAll(dest)
	if err := os.Rename(root, dest); err != nil {
		return err
	}
	if root != tmp {
		os.RemoveAll(tmp)
	}
	return nil
}
