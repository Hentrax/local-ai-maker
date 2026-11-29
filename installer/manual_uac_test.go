//go:build windows

package main

import (
	"os"
	"testing"
)

// Manual check of Windows' permission prompt: LAM_MANUAL_UAC=<path of VC_redist.x64.exe>.
func TestManualRunElevated(t *testing.T) {
	exe := os.Getenv("LAM_MANUAL_UAC")
	if exe == "" {
		t.Skip("manual: set LAM_MANUAL_UAC to a VC_redist.x64.exe")
	}
	code, err := runElevated(exe, `/install /quiet /norestart /log "`+os.TempDir()+`\vcredist_manual.log"`)
	t.Logf("exit code %d, err %v", code, err)
	if err != nil || (code != 0 && code != 1638 && code != 3010) {
		t.Fatal("unexpected")
	}
}
