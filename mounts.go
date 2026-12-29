package main

import (
	"errors"
	"io/fs"
	"os"
	"os/user"
	"path/filepath"
	"slices"
	"strings"
	"syscall"
)

// expanded replaces ~ and ~user, which a shell does not do after --mount= and an MCP client never does.
func expanded(path string) (string, error) {
	if !strings.HasPrefix(path, "~") {
		return path, nil
	}
	name, rest, _ := strings.Cut(path[1:], "/")
	if name == "" {
		home, err := os.UserHomeDir()
		return filepath.Join(home, rest), err
	}
	owner, err := user.Lookup(name)
	if err != nil {
		return "", err
	}
	return filepath.Join(owner.HomeDir, rest), nil
}

// mountOption checks a --mount and returns it as Docker wants it.
func mountOption(item string) (string, error) {
	path, writable := strings.CutSuffix(item, ":rw")
	expandedPath, err := expanded(path)
	if err != nil || path == "" { // an empty path would be the current folder
		return "", problem("--mount '%s': no such file or directory", path)
	}
	shown, err := filepath.Abs(expandedPath)
	if err != nil {
		return "", err
	}
	source, err := filepath.EvalSymlinks(shown)
	if err != nil {
		if cause, is := errors.AsType[*fs.PathError](err); is {
			err = cause.Err
		}
		return "", problem("--mount '%s': %w", path, err)
	}
	// The desktop is Linux on every host.
	if slices.Contains([]string{"/bin", "/etc", "/lib", "/lib64", "/opt", "/sbin", "/usr"}, shown) {
		return "", problem("--mount %s: refused. It would hide the desktop's own %s, which it needs to run. "+
			"Name the folder in it that the app needs.", path, shown)
	}
	exposes, err := exposesHost(source)
	if err != nil {
		return "", err
	}
	if exposes {
		return "", problem("--mount %s: refused. It would expose the host itself: a home directory, a system "+
			"folder or a socket. Name the folder the app needs.", path)
	}
	// Docker reads this as one line of CSV.
	quoted := func(field string) string { return `"` + strings.ReplaceAll(field, `"`, `""`) + `"` }
	option := "type=bind," + quoted("source="+source) + "," + quoted("target="+shown)
	if !writable {
		option += ",readonly"
	}
	return option, nil
}

// exposesHost tells whether a mount of this path would give a desktop the host itself. hostFolders and hostRoots are
// those of the system that this is built for.
func exposesHost(path string) (bool, error) {
	me, err := user.Current() // not $HOME, which the caller can change
	if err != nil {
		return false, err
	}
	home := me.HomeDir
	if resolved, err := filepath.EvalSymlinks(home); err == nil { // else it does not exist
		home = resolved
	}
	at, err := os.Stat(path)
	if err != nil {
		return false, err
	}
	return at.Mode()&fs.ModeSocket != 0 || within(home, path) ||
		slices.ContainsFunc(hostRoots, func(root string) bool { return same(path, root) }) ||
		slices.ContainsFunc(hostFolders, func(folder string) bool { return within(path, folder) }), nil
}

// within tells whether a path is this folder or something in it.
func within(path, folder string) bool {
	for !same(path, folder) {
		if path == filepath.Dir(path) {
			return false
		}
		path = filepath.Dir(path)
	}
	return true
}

// same compares files and not their names, of which one file can have several: links, bind mounts, and on macOS also
// upper and lower case.
func same(path, other string) bool {
	one, err := os.Stat(path)
	if err != nil {
		return false
	}
	two, err := os.Stat(other)
	return err == nil && os.SameFile(one, two)
}

// outputFile checks a destination on the host before any work is done for it.
func outputFile(save string) (string, error) {
	const writable = 2 // W_OK
	path, err := expanded(save)
	if err == nil {
		if at, missing := os.Stat(path); missing == nil && at.IsDir() {
			err = syscall.EISDIR
		} else {
			err = syscall.Access(filepath.Dir(path)+"/", writable)
		}
	}
	if err != nil {
		return "", problem("Cannot write %s: name a file in an existing folder that you can write to.", save)
	}
	return path, nil
}
