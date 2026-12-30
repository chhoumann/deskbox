package main

import (
	"os"
	"syscall"
	"time"
)

// unconfirmed is the socket option for how long sent data may stay without a confirmation.
const (
	unconfirmed     = syscall.TCP_RXT_CONNDROPTIME
	unconfirmedUnit = time.Second
)

// program is what to start for another process of this program. After an update by Homebrew this is the new version,
// because macOS keeps the link by which it was started.
func program() (string, error) { return os.Executable() }
