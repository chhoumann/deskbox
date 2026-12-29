package main

import (
	"syscall"
	"time"
)

// unconfirmed is the socket option for how long sent data may stay without a confirmation.
const (
	unconfirmed     = syscall.TCP_RXT_CONNDROPTIME
	unconfirmedUnit = time.Second
)
