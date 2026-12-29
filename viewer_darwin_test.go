package main

import "syscall"

const (
	keepAliveIdle     = syscall.TCP_KEEPALIVE
	keepAliveInterval = 0x101 // TCP_KEEPINTVL and TCP_KEEPCNT, which package syscall does not have here
	keepAliveCount    = 0x102
)
