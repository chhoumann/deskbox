package main

// hostFolders are refused with everything in them: /var/run has the sockets of services, and /System also shows the
// disk with all homes, under /System/Volumes/Data.
var hostFolders = []string{"/dev", "/var/run", "/System"}

// hostRoots are refused themselves, while folders in them can be mounted. /tmp, /etc and /var are links to folders in
// /private, and /Volumes has all disks.
var hostRoots = []string{"/tmp", "/etc", "/var", "/private", "/Library", "/Volumes"}
