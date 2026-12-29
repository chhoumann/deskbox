package main

// hostFolders are refused with everything in them: /proc has the files and secrets of host processes, /run the sockets
// of services.
var hostFolders = []string{"/proc", "/sys", "/dev", "/run"}

// hostRoots are refused themselves, while folders in them can be mounted. /tmp has sockets too.
var hostRoots = []string{"/tmp"}
