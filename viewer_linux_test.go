package main

import "syscall"

const (
	keepAliveIdle     = syscall.TCP_KEEPIDLE
	keepAliveInterval = syscall.TCP_KEEPINTVL
	keepAliveCount    = syscall.TCP_KEEPCNT
)
