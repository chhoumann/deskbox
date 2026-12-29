package main

// exposing are paths of this system that a desktop must not get.
var exposing = []string{"/proc", "/proc/1", "/sys", "/sys/kernel", "/dev/shm", "/run", "/var/run",
	"/var/run/docker.sock"}
