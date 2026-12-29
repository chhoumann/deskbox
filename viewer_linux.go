package main

import "time"

// unconfirmed is the socket option for how long sent data may stay without a confirmation. It is TCP_USER_TIMEOUT,
// which package syscall does not have on every processor.
const (
	unconfirmed     = 0x12
	unconfirmedUnit = time.Millisecond
)
