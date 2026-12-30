package main

import "time"

// unconfirmed is the socket option for how long sent data may stay without a confirmation. It is TCP_USER_TIMEOUT,
// which package syscall does not have on every processor.
const (
	unconfirmed     = 0x12
	unconfirmedUnit = time.Millisecond
)

// program is what to start for another process of this program. This one works even if an update has removed the file.
func program() (string, error) { return "/proc/self/exe", nil }
