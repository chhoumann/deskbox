package main

import (
	"io"
	"net"
	"syscall"
	"testing"
	"time"
)

// connected returns both ends of a connection to a viewer.
func connected(t *testing.T) (viewer net.Conn, ours *net.TCPConn) {
	t.Helper()
	listener, err := net.ListenTCP("tcp", &net.TCPAddr{IP: net.IPv4(127, 0, 0, 1)})
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = listener.Close() }()
	if viewer, err = net.Dial("tcp", listener.Addr().String()); err != nil {
		t.Fatal(err)
	}
	if ours, err = listener.AcceptTCP(); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _, _ = viewer.Close(), ours.Close() })
	return viewer, ours
}

// What the system does with these is seen in tests/test_deskbox.py, on Linux only.
func TestTheSystemTakesTheLimitsForALostViewer(t *testing.T) {
	_, ours := connected(t)
	if err := endWhenLost(ours); err != nil {
		t.Fatal(err)
	}
	raw, err := ours.SyscallConn()
	if err != nil {
		t.Fatal(err)
	}
	seconds := func(option int, unit time.Duration) (total time.Duration) {
		if err := raw.Control(func(socket uintptr) {
			value, err := syscall.GetsockoptInt(int(socket), syscall.IPPROTO_TCP, option)
			if err != nil {
				t.Fatal(err)
			}
			total = time.Duration(value) * unit
		}); err != nil {
			t.Fatal(err)
		}
		return total
	}
	silent := seconds(keepAliveIdle, time.Second) + seconds(keepAliveInterval, time.Second)*seconds(keepAliveCount, 1)
	if silent != viewerLost {
		t.Errorf("a silent connection ends after %v", silent)
	}
	if sent := seconds(unconfirmed, unconfirmedUnit); sent != viewerLost {
		t.Errorf("a connection that confirms nothing ends after %v", sent)
	}
}

func TestAViewerIsConnectedUntilOneSideEndsIt(t *testing.T) {
	standIn(t, `case "$*" in "exec -i deskbox-x socat - TCP:127.0.0.1:5901") cat ;; *) echo hello ;; esac`)
	viewer, ours := connected(t)
	over := make(chan struct{})
	go func() { forward(ours, "x", "5901"); close(over) }()
	echoed := make([]byte, 5)
	if _, err := io.WriteString(viewer, "to it"); err != nil {
		t.Fatal(err)
	}
	if _, err := io.ReadFull(viewer, echoed); err != nil || string(echoed) != "to it" {
		t.Fatalf("%q, %v", echoed, err)
	}
	_ = viewer.Close()
	<-over

	viewer, ours = connected(t)
	go forward(ours, "x", "0") // here the desktop ends it
	if said, err := io.ReadAll(viewer); err != nil || string(said) != "hello\n" {
		t.Errorf("%q, %v", said, err)
	}
}
