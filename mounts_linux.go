package main

import (
	"fmt"
	"os/exec"
	"strings"
)

// homeOf returns the home folder of a user, by name or by number. getent knows all users, also those from LDAP and
// systemd-homed. Package os/user would trust $HOME for a user who is not in /etc/passwd.
func homeOf(who string) (string, error) {
	line, err := exec.Command("getent", "passwd", who).Output()
	fields := strings.Split(strings.TrimSpace(string(line)), ":")
	if err != nil || len(fields) != 7 || fields[5] == "" {
		return "", fmt.Errorf("getent names no home folder of the user %s", who)
	}
	return fields[5], nil
}

// hostFolders are refused with everything in them: /proc has the files and secrets of host processes, /run the sockets
// of services.
var hostFolders = []string{"/proc", "/sys", "/dev", "/run"}

// hostRoots are refused themselves, while folders in them can be mounted. /tmp has sockets too.
var hostRoots = []string{"/tmp"}
