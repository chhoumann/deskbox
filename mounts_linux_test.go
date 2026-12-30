package main

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestAUserWithoutAHomeFolderIsToldWhatToDo(t *testing.T) {
	folder := t.TempDir()
	t.Setenv("PATH", folder)
	if _, err := homeOf("4321"); err == nil || err.Error() != "getent is not installed or not on PATH" {
		t.Errorf("without getent: %v", err)
	}
	if err := os.WriteFile(filepath.Join(folder, "getent"), []byte("#!/bin/sh\nexit 2\n"), 0o755); err != nil {
		t.Fatal(err)
	}
	if _, err := homeOf("4321"); err == nil || !strings.Contains(err.Error(), "add this one to /etc/passwd") {
		t.Errorf("without an entry: %v", err)
	}
}

// exposing are paths of this system that a desktop must not get.
var exposing = []string{"/proc", "/proc/1", "/sys", "/sys/kernel", "/dev/shm", "/run", "/var/run",
	"/var/run/docker.sock"}
