package main

import "os/user"

// homeOf returns the home folder of a user, by name or by number, as the system knows it.
func homeOf(who string) (string, error) {
	found, err := user.LookupId(who)
	if err != nil {
		found, err = user.Lookup(who)
	}
	if err != nil {
		return "", err
	}
	return found.HomeDir, nil
}

// hostFolders are refused with everything in them: /var/run has the sockets of services, and /System also shows the
// disk with all homes, under /System/Volumes/Data.
var hostFolders = []string{"/dev", "/var/run", "/System"}

// hostRoots are refused themselves, while folders in them can be mounted. /tmp, /etc and /var are links to folders in
// /private, and /Volumes has all disks.
var hostRoots = []string{"/tmp", "/etc", "/var", "/private", "/Library", "/Volumes"}
