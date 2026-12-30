package main

import (
	"archive/tar"
	"context"
	"errors"
	"io"
	"io/fs"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"strings"
	"syscall"
	"testing"
	"time"
)

// standIn puts a shell script in the place of docker. It returns a folder of its own, which the script has as $HERE.
func standIn(t *testing.T, script string) string {
	t.Helper()
	folder := t.TempDir()
	if err := os.WriteFile(filepath.Join(folder, "docker"), []byte("#!/bin/sh\n"+script), 0o755); err != nil {
		t.Fatal(err)
	}
	t.Setenv("PATH", folder+":"+os.Getenv("PATH"))
	t.Setenv("HERE", folder)
	return folder
}

func contents(t *testing.T, path string) string {
	t.Helper()
	read, err := os.ReadFile(path)
	if err != nil && !errors.Is(err, fs.ErrNotExist) {
		t.Fatal(err)
	}
	return string(read)
}

func TestTheVersionIsThatOfTheDockerfile(t *testing.T) {
	if !regexp.MustCompile(`^\d+\.\d+\.\d+$`).MatchString(version) {
		t.Errorf("the version is %q", version)
	}
}

func TestALocallyBuiltImageIsUsedBeforeThePublishedOne(t *testing.T) {
	folder := standIn(t, `case "$1" in
images) case " $PRESENT " in *" $4 "*) echo id ;; esac ;;
pull) echo "$3" >>"$HERE/pulled"; [ "$ONLINE" ] || { echo denied >&2; exit 1; } ;;
esac`)
	for _, test := range []struct{ present, online, image, pulled string }{
		{builtImage() + " " + publishedImage(), "", builtImage(), ""},
		{publishedImage(), "", publishedImage(), ""},
		{"", "yes", publishedImage(), publishedImage() + "\n"},
	} {
		t.Setenv("PRESENT", test.present)
		t.Setenv("ONLINE", test.online)
		image, err := defaultImage(context.Background())
		pulled := contents(t, filepath.Join(folder, "pulled"))
		if err != nil || image != test.image || pulled != test.pulled {
			t.Errorf("with %q: %q, pulled %q, %v", test.present, image, pulled, err)
		}
	}
	t.Setenv("ONLINE", "")
	if _, err := defaultImage(context.Background()); err == nil ||
		!strings.Contains(err.Error(), "denied\nBuild it on this host instead") {
		t.Errorf("offline: %v", err)
	}
}

func TestTheProgramHasAllFilesOfTheImage(t *testing.T) {
	folder := standIn(t, `echo "$*" >"$HERE/arguments"; cat >"$HERE/context"`)
	if err := build(); err != nil {
		t.Fatal(err)
	}
	if said := contents(t, filepath.Join(folder, "arguments")); said != "build --tag "+builtImage()+" -\n" {
		t.Errorf("docker %s", said)
	}
	sent := map[string]string{}
	for archive := tar.NewReader(strings.NewReader(contents(t, filepath.Join(folder, "context")))); ; {
		file, err := archive.Next()
		if errors.Is(err, io.EOF) {
			break
		} else if err != nil {
			t.Fatal(err)
		}
		text, err := io.ReadAll(archive)
		if err != nil {
			t.Fatal(err)
		}
		if file.Typeflag == tar.TypeReg {
			sent[file.Name] = string(text)
		}
	}
	err := filepath.WalkDir("image", func(path string, entry fs.DirEntry, err error) error {
		if err != nil || entry.IsDir() || filepath.Ext(path) == ".pyc" {
			return err
		}
		name := strings.TrimPrefix(path, "image/")
		if sent[name] != contents(t, path) {
			t.Errorf("%s is missing or differs", name)
		}
		delete(sent, name)
		return nil
	})
	if err != nil || len(sent) > 0 {
		t.Errorf("%v, and too much: %v", err, sent)
	}
}

// A desktop of a stand-in for docker. It is ready at once, and says what it was asked for.
const desktopStandIn = `
echo "$*" >>"$HERE/calls"
case "$1 $2" in
"images "*) echo id ;;
"image inspect") echo '{"deskbox.version":"'$VERSION'"}' ;;
"info "*) echo "$CPUS" ;;
"ps "*) ls "$HERE" | sed -n 's/^\(deskbox-.*\)/\1 '$VERSION'/p' ;;
"run --rm")
	[ "$CPUS" -ge 4 ] || { echo "range of CPUs is from 0.01 to $CPUS.00" >&2; exit 125; }
	touch "$HERE/$5"; cat >/dev/null; rm -f "$HERE/$5" ;;
"rm --force") rm "$HERE/$3" ;;
"exec -i") [ -e "$HERE/$3" ] || exit 1
	read -r line; echo "$line" >>"$HERE/requests"
	case "$line" in
	*wait*) cat >/dev/null; echo stopped >>"$HERE/requests"; exit 1 ;;
	esac
	echo '{"text": "done", "failed": false, "pictures": []}'
	case "$line" in *'"save":true'*) echo file ;; esac ;;
"exec deskbox-"*) [ -e "$HERE/$2" ] && [ ! "$SLOW" ] ;;
esac`

func TestTooFewProcessorsAreExplained(t *testing.T) {
	standIn(t, desktopStandIn)
	t.Setenv("VERSION", version)
	t.Setenv("CPUS", "2") // as in the virtual machine that Colima makes
	for _, mcp := range []bool{true, false} {
		c := client{mcp: mcp, lost: map[string]bool{}}
		if _, err := c.up(context.Background(), arguments{}); err == nil ||
			!strings.HasPrefix(err.Error(), "Docker has 2 CPUs, and each desktop needs 4. ") ||
			!strings.Contains(err.Error(), "colima start --cpu 4") {
			t.Errorf("mcp %v: %v", mcp, err)
		}
	}
}

// A desktop that waits between its creation and its start, and then warns, as Docker does if the kernel cannot limit
// swap. With -d the client goes after the start, and otherwise it stays until its stdin is closed.
const slowStartStandIn = `
case "$1 $2" in
"images "*) echo id ;;
"image inspect") echo '{"deskbox.version":"'$VERSION'"}' ;;
"run --rm")
	echo created >"$HERE/state"
	until [ -e "$HERE/go" ]; do sleep 0.01; done
	echo "WARNING: Your kernel does not support swap limit capabilities" >&2
	echo running >"$HERE/state"
	case " $* " in *" -d "*) exit ;; esac
	cat >/dev/null
	echo removed >"$HERE/state" ;;
"exec deskbox-"*) exit 1 ;;
esac`

func TestCtrlCBetweenCreationAndStartLeavesNoDeadContainer(t *testing.T) {
	for _, test := range []struct{ command, request, want string }{
		{"up", "", "running\n"}, // until its lease is over
		{"mcp", `{"id": 1, "method": "tools/call", "params": {"name": "up"}}` + "\n", "removed\n"},
	} {
		t.Run(test.command, func(t *testing.T) {
			folder := standIn(t, slowStartStandIn)
			t.Setenv("VERSION", version)
			t.Setenv("BE_DESKBOX", "yes")
			state := filepath.Join(folder, "state")
			becomes := func(want string) bool {
				for deadline := time.Now().Add(10 * time.Second); time.Now().Before(deadline); time.Sleep(5 * time.Millisecond) {
					if contents(t, state) == want {
						return true
					}
				}
				return false
			}
			deskbox := exec.Command(os.Args[0], test.command)
			deskbox.SysProcAttr = &syscall.SysProcAttr{Setpgid: true} // as a shell starts it
			stdin, err := deskbox.StdinPipe()
			if err != nil {
				t.Fatal(err)
			}
			if err := deskbox.Start(); err != nil {
				t.Fatal(err)
			}
			if _, err := io.WriteString(stdin, test.request); err != nil {
				t.Fatal(err)
			}
			created := becomes("created\n")
			if err := syscall.Kill(-deskbox.Process.Pid, syscall.SIGINT); err != nil { // as Ctrl+C does
				t.Fatal(err)
			}
			if err := deskbox.Wait(); err == nil || err.Error() != "signal: interrupt" {
				t.Errorf("after Ctrl+C deskbox ended with: %v", err)
			}
			if err := os.WriteFile(filepath.Join(folder, "go"), nil, 0o600); err != nil {
				t.Fatal(err)
			}
			if !created {
				t.Fatal("no container was created")
			}
			if !becomes(test.want) {
				t.Errorf("Ctrl+C between creation and start left the container %q, want %q", contents(t, state), test.want)
			}
		})
	}
}

func TestAFailedStartSaysWhatDockerSaid(t *testing.T) {
	standIn(t, `case "$1" in
images) echo id ;;
image) echo '{"deskbox.version":"'$VERSION'"}' ;;
info) echo 8 ;;
run) echo "docker: no space left on device" >&2; exit 125 ;;
*) exit 1 ;;
esac`)
	t.Setenv("VERSION", version)
	for _, mcp := range []bool{true, false} {
		c := client{mcp: mcp, lost: map[string]bool{}}
		if _, err := c.up(context.Background(), arguments{}); err == nil ||
			err.Error() != "docker: no space left on device" {
			t.Errorf("mcp %v: %v", mcp, err)
		}
	}
}

func TestAMissingDockerIsExplained(t *testing.T) {
	t.Setenv("PATH", t.TempDir())
	for _, args := range [][]string{{"list"}, {"up"}, {"click", "x", "1", "2"}, {"down", "x"}, {"build"}} {
		if err := run(args); err == nil || !strings.Contains(err.Error(), "docker is not installed") {
			t.Errorf("%v: %v", args, err)
		}
	}
}

func TestAFileComesAfterTheAnswer(t *testing.T) {
	standIn(t, `read -r line; printf '{"text": "seen", "pictures": ["AA=="]}\na\nb\0'`)
	path := filepath.Join(t.TempDir(), "file")
	said, err := (&client{}).ask(context.Background(), "x", "see", arguments{}, path)
	if err != nil || said.Text != "seen" || len(said.Pictures) != 1 || contents(t, path) != "a\nb\x00" {
		t.Errorf("%+v, %v, %q", said, err, contents(t, path))
	}
	nowhere := filepath.Join(t.TempDir(), "no", "file")
	if _, err := (&client{}).ask(context.Background(), "x", "see", arguments{}, nowhere); err == nil {
		t.Error("a file that could not be written is not reported")
	}
}

func TestADestinationIsCheckedFirst(t *testing.T) {
	folder := t.TempDir()
	t.Setenv("HOME", folder)
	for path, good := range map[string]bool{
		folder + "/new.png": true, "~/new.png": true, folder: false, folder + "/no/new.png": false,
		"/proc/new.png": os.Getuid() == 0, "~nosuchuser/new.png": false,
	} {
		if _, err := outputFile(path); (err == nil) != good {
			t.Errorf("%s: %v", path, err)
		}
	}
}
