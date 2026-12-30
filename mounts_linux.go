package main

import (
	"errors"
	"fmt"
	"os/exec"
	"strings"
)

// homeOf returns the home folder of a user, by name or by number. getent knows all users, also those from LDAP and
// systemd-homed. Package os/user would trust $HOME for a user who is not in /etc/passwd.
func homeOf(who string) (string, error) {
	line, err := exec.Command("getent", "passwd", who).Output()
	if errors.Is(err, exec.ErrNotFound) {
		return "", errors.New("getent is not installed or not on PATH")
	}
	fields := strings.Split(strings.TrimSpace(string(line)), ":")
	if err != nil || len(fields) != 7 || fields[5] == "" {
		return "", fmt.Errorf("getent has no home folder for the user %s. Run deskbox as a user that the system "+
			"knows, or add this one to /etc/passwd", who)
	}
	return fields[5], nil
}

// hostFolders are refused with everything in them: /proc has the files and secrets of host processes, /run the sockets
// of services.
var hostFolders = []string{"/proc", "/sys", "/dev", "/run"}

// hostRoots are refused themselves, while folders in them can be mounted. /tmp has sockets too.
var hostRoots = []string{"/tmp"}
