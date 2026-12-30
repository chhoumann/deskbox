package main

import (
	"bufio"
	"cmp"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net"
	"os"
	"os/exec"
	"strconv"
	"strings"
	"syscall"
	"time"
)

// viewerLost is how long the machine of a viewer may be silent, e.g. while it changes networks.
const viewerLost = 2 * time.Minute

func (c *client) view(ctx context.Context, given arguments) (answer, error) {
	desktop, control := get[string](given, "desktop"), get[bool](given, "control")
	request := arguments{"control": json.RawMessage(strconv.FormatBool(control))}
	viewer, err := c.ask(ctx, desktop, "view", request, "")
	if err != nil || viewer.Failed {
		return viewer, err
	}
	// An empty host would listen on every address.
	host := cmp.Or(os.Getenv("DESKBOX_VIEW_ADDRESS"), "127.0.0.1")
	port := strconv.Itoa(viewer.Port)
	if open, err := net.DialTimeout("tcp", net.JoinHostPort(host, port), 2*time.Second); err == nil {
		_ = open.Close() // the bridge of an earlier call still works
	} else {
		if port, err = startBridge(desktop, host, viewer.Web); err != nil {
			return answer{}, err
		}
		request["port"] = json.RawMessage(port)
		if told, err := c.ask(ctx, desktop, "view", request, ""); err != nil || told.Failed {
			return told, err
		}
	}
	// After the #, so the password reaches no log.
	link := fmt.Sprintf("http://%s/vnc.html#autoconnect=1&resize=scale&password=%s", net.JoinHostPort(host, port),
		viewer.Password)
	if !control {
		link += "&view_only=1"
	}
	return answer{Text: link}, nil
}

// startBridge runs `deskbox bridge` in a process of its own, which outlives this one, and returns its port.
func startBridge(desktop, host string, web int) (string, error) {
	self, err := program()
	if err != nil {
		return "", err
	}
	command := exec.Command(self, "bridge", desktop, host, strconv.Itoa(web))
	command.Args[0] = "deskbox" // as a list of processes shows it
	command.SysProcAttr = &syscall.SysProcAttr{Setsid: true}
	stdout, err := command.StdoutPipe()
	if err != nil {
		return "", err
	}
	if err := command.Start(); err != nil {
		return "", err
	}
	line, err := bufio.NewReader(stdout).ReadString('\n')
	go func() { _ = command.Wait() }()
	if err != nil {
		return "", fmt.Errorf("The viewer could not listen on %s. Is DESKBOX_VIEW_ADDRESS an address of this host?", host)
	}
	return strings.TrimSpace(line), nil
}

// bridge forwards a port on this host to the viewer inside the desktop, which has no network of its own, until the
// desktop ends.
func bridge(desktop, host, web string) error {
	address, err := net.ResolveTCPAddr("tcp", net.JoinHostPort(host, "0"))
	if err != nil {
		return err
	}
	listener, err := net.ListenTCP("tcp", address)
	if err != nil {
		return err
	}
	_, port, err := net.SplitHostPort(listener.Addr().String())
	if err != nil {
		return err
	}
	if err := show(port); err != nil {
		return err
	}
	ended := make(chan error, 2)
	go func() {
		for {
			viewer, err := listener.AcceptTCP()
			if err != nil {
				ended <- err // then nobody can use this port, and the next `view` opens another one
				return
			}
			go forward(viewer, desktop, web)
		}
	}()
	go func() { ended <- exec.Command("docker", "wait", container(desktop)).Run() }()
	return <-ended
}

// endWhenLost has the system end a connection when the other machine has been silent for viewerLost. Otherwise a viewer
// whose machine vanished would count as watching for ever.
func endWhenLost(viewer *net.TCPConn) error {
	// While nothing is sent, the system has to ask.
	if err := viewer.SetKeepAliveConfig(net.KeepAliveConfig{
		Enable: true, Idle: viewerLost / 2, Interval: viewerLost / 12, Count: 6}); err != nil {
		return err
	}
	// It does not ask while what we sent waits for a confirmation.
	raw, err := viewer.SyscallConn()
	if err != nil {
		return err
	}
	var refused error
	if err := raw.Control(func(socket uintptr) {
		refused = syscall.SetsockoptInt(int(socket), syscall.IPPROTO_TCP, unconfirmed, int(viewerLost/unconfirmedUnit))
	}); err != nil {
		return err
	}
	return refused
}

// forward connects a viewer with the desktop until either of them ends it.
func forward(viewer *net.TCPConn, desktop, web string) {
	defer func() { _ = viewer.Close() }()
	if endWhenLost(viewer) != nil {
		return
	}
	inside := exec.Command("docker", "exec", "-i", container(desktop), "socat", "-", "TCP:127.0.0.1:"+web)
	inside.Stdout = viewer
	stdin, err := inside.StdinPipe()
	if err != nil || inside.Start() != nil {
		return
	}
	go func() {
		_, _ = io.Copy(stdin, viewer) // until the viewer leaves, or is lost
		_ = stdin.Close()
	}()
	_ = inside.Wait()
}
