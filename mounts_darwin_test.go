package main

import (
	"os"
	"strings"
)

// exposing are paths of this system that a desktop must not get. Its disk takes upper and lower case as the same.
var exposing = []string{"/private", "/private/tmp", "/private/etc", "/var", "/private/var", "/var/run",
	"/private/var/run",
	"/private/var/run/mDNSResponder", "/System", "/System/Library", "/Library", "/Volumes", "/Users", "/users",
	"/System/Volumes/Data" + os.Getenv("HOME"), strings.ToUpper(os.Getenv("HOME")), "/PRIVATE/TMP"}
