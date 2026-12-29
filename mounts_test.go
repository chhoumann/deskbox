package main

import (
	"os"
	"os/user"
	"path/filepath"
	"strings"
	"testing"
)

func TestMountsThatWouldExposeTheHostAreRefused(t *testing.T) {
	me, err := user.Current()
	if err != nil {
		t.Fatal(err)
	}
	folder := t.TempDir()
	t.Setenv("HOME", folder)
	for name, target := range map[string]string{"dev": "/dev", "home": me.HomeDir} {
		if err := os.Symlink(target, filepath.Join(folder, name)); err != nil {
			t.Fatal(err)
		}
	}
	paths := []string{"", ":rw", "/", "/dev", "//dev", "/dev/fd", "/tmp", "/tmp/", me.HomeDir, filepath.Dir(me.HomeDir),
		me.HomeDir + "/../" + filepath.Base(me.HomeDir), folder + "/dev", folder + "/dev/fd", folder + "/home",
		folder + "/nothing", "~nosuchuser/x", "~" + me.Username}
	for _, path := range append(paths, exposing...) {
		if option, err := mountOption(path); err == nil ||
			!strings.Contains(err.Error(), "refused. It would expose") && !strings.Contains(err.Error(), "no such file") {
			t.Errorf("%q: %q, %v", path, option, err)
		}
	}
	for _, path := range []string{"/etc", "//etc", "/usr/"} {
		if _, err := mountOption(path); err == nil || !strings.Contains(err.Error(), "would hide the desktop's own /") {
			t.Errorf("%q: %v", path, err)
		}
	}
}

func TestAMountHasThePathThatWasGiven(t *testing.T) {
	folder := t.TempDir()
	t.Setenv("HOME", folder)
	source, err := filepath.EvalSymlinks(folder)
	if err != nil {
		t.Fatal(err)
	}
	odd := `a,readonly=false "b"`
	if err := os.Mkdir(filepath.Join(folder, odd), 0o700); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(odd, filepath.Join(folder, "link")); err != nil {
		t.Fatal(err)
	}
	quoted := source + `/a,readonly=false ""b""`
	for given, want := range map[string]string{
		"~":                 `type=bind,"source=` + source + `","target=` + folder + `",readonly`,
		folder + "/link:rw": `type=bind,"source=` + quoted + `","target=` + folder + `/link"`,
		"~/x/../link":       `type=bind,"source=` + quoted + `","target=` + folder + `/link",readonly`,
		"/etc/hosts":        "",
		folder + "/" + odd + "/": `type=bind,"source=` + quoted + `","target=` + folder +
			`/a,readonly=false ""b""",readonly`,
	} {
		option, err := mountOption(given)
		if err != nil || want != "" && option != want {
			t.Errorf("%q: %v\n got %s\nwant %s", given, err, option, want)
		}
	}
}
