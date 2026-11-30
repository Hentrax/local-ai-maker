package main

import (
	_ "embed"
	"os"
	"path/filepath"
)

// appIcon is the Local AI Maker icon (drawn by assets/make_icon.py): the Start menu shortcut and the
// .laim files show it.
//
//go:embed icon.ico
var appIcon []byte

// IconPath is where the icon is written, next to the reader.
func (l Layout) IconPath() string { return filepath.Join(l.Root, "local-ai-maker.ico") }

// writeIcon puts the icon on disk and returns its path ("" when it could not be written).
func writeIcon(l Layout) string {
	p := l.IconPath()
	if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
		return ""
	}
	if err := os.WriteFile(p, appIcon, 0o644); err != nil {
		return ""
	}
	return p
}
