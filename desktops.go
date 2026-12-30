package main

import (
	"bytes"
	"cmp"
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"os"
	"os/exec"
	"slices"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"time"
)

const (
	// An agent can be silent for one long foreground command (10 minutes in Claude Code) plus its own thinking. An idle
	// desktop costs little, a desktop lost in the middle of a task costs the task.
	leaseSeconds = 30 * 60
	memory       = "4g" // two to three times what Obsidian or Blender used in our tests
	cpus         = 4    // software rendering would otherwise take every core of a shared host
	startSeconds = 30
)

// client is whoever calls: one command of the shell, or an MCP connection. The connection has desktops of its own.
type client struct {
	mcp bool

	mutex sync.Mutex
	held  []*heldDesktop
	lost  map[string]bool // the desktops whose last answer the client never got
}

// clientName is the name under which a desktop keeps the last screen that this MCP client saw.
var clientName = randomName(4)

// heldDesktop ends when its stdin closes. The kernel closes it when this process dies, however it dies.
type heldDesktop struct {
	id    string
	stdin io.Closer
	said  string        // by Docker, to read once it has ended
	ended chan struct{} // closed then
}

func container(desktop string) string { return "deskbox-" + desktop }

func randomName(bytes int) string {
	name := make([]byte, bytes)
	_, _ = rand.Read(name) // never fails
	return hex.EncodeToString(name)
}

// explained says what to do if there is no docker command, and leaves other errors as they are.
func explained(err error) error {
	if errors.Is(err, exec.ErrNotFound) {
		return fmt.Errorf("docker is not installed or not on PATH. deskbox runs each desktop as a container.")
	}
	return err
}

// docker runs a docker command and returns what it prints.
func docker(ctx context.Context, args ...string) (string, error) {
	var stdout, stderr bytes.Buffer
	command := exec.CommandContext(ctx, "docker", args...)
	command.Stdout, command.Stderr = &stdout, &stderr
	err := command.Run()
	if _, failed := errors.AsType[*exec.ExitError](err); failed {
		if said := strings.TrimSpace(stderr.String() + stdout.String()); said != "" {
			return "", errors.New(said)
		}
		return "", fmt.Errorf("docker %s failed", args[0])
	}
	return stdout.String(), explained(err)
}

// starting is the docker command that starts a desktop, and what reads its errors once it has ended. It creates the
// container first and then starts it, and one that was only created stays forever, although it has --rm. So the end of
// this process must not stop it in between. It has a session of its own, because Ctrl+C reaches all processes of the
// terminal, and its errors go to a file, because a warning to a pipe that nobody reads any more would end it. From the
// start on, the desktop ends as any other whose owner is gone.
func starting(run []string) (command *exec.Cmd, said func() string, err error) {
	file, err := os.CreateTemp("", "deskbox-")
	if err != nil {
		return nil, nil, err
	}
	if err := os.Remove(file.Name()); err != nil { // it stays as long as it is open
		return nil, nil, err
	}
	command = exec.Command("docker", run...)
	command.Stderr = file
	command.SysProcAttr = &syscall.SysProcAttr{Setsid: true}
	return command, func() string {
		defer func() { _ = file.Close() }()
		text, _ := io.ReadAll(io.NewSectionReader(file, 0, math.MaxInt64))
		return strings.TrimSpace(string(text))
	}, nil
}

// running returns the desktops on this host, each with the version of its image, and their order.
func running(ctx context.Context) (versions map[string]string, order []string, err error) {
	lines, err := docker(ctx, "ps", "--filter", "label=deskbox", "--format", `{{.Names}} {{.Label "deskbox.version"}}`)
	if err != nil {
		return nil, nil, err
	}
	versions = map[string]string{}
	for line := range strings.Lines(lines) {
		name, its, _ := strings.Cut(strings.TrimSpace(line), " ")
		id := strings.TrimPrefix(name, "deskbox-")
		versions[id] = its
		order = append(order, id)
	}
	return versions, order, nil
}

func gone(desktop string) error {
	return fmt.Errorf("No desktop '%s'. It may have ended. Start one with: deskbox up", desktop)
}

// oldVersion names a version for a message. Before 0.2.1 images did not name theirs.
func oldVersion(version string) string {
	if version == "" {
		return "before 0.2.1"
	}
	return version
}

// ask has the desktop do something and returns its answer, as image/PROTOCOL.md describes. A file that comes with it is
// written to save. The desktop stops at once when the client cancels the call or when this process dies, however it
// dies: both close the pipe.
func (c *client) ask(ctx context.Context, desktop, tool string, given arguments, save string) (answer, error) {
	message := struct {
		Tool      string    `json:"tool"`
		Arguments arguments `json:"arguments"`
		Client    string    `json:"client,omitempty"` // a command of the shell needs none, as it never looks twice
		Lost      bool      `json:"lost,omitempty"`
	}{Tool: tool, Arguments: given}
	if c.mcp {
		message.Client = clientName
		c.mutex.Lock()
		message.Lost = c.lost[desktop]
		delete(c.lost, desktop)
		c.mutex.Unlock()
	}
	request, err := json.Marshal(message)
	if err != nil {
		return answer{}, err
	}
	var stdout, stderr bytes.Buffer
	inside := exec.CommandContext(ctx, "docker", "exec", "-i", container(desktop), "inside", version)
	inside.Stdout, inside.Stderr = &stdout, &stderr
	stdin, err := inside.StdinPipe()
	if err != nil {
		return answer{}, err
	}
	inside.Cancel = stdin.Close
	if err := inside.Start(); err != nil {
		return answer{}, explained(err)
	}
	_, _ = stdin.Write(append(request, '\n')) // if this fails the desktop is gone, which the exit code says too
	if err := inside.Wait(); err != nil {
		if ctx.Err() != nil {
			return answer{}, ctx.Err()
		}
		versions, _, listing := running(ctx)
		if listing != nil {
			return answer{}, listing
		}
		its, runs := versions[desktop]
		if !runs {
			return answer{}, gone(desktop)
		}
		if its != version {
			return answer{}, fmt.Errorf("Desktop %s runs deskbox %s, and this is %s. Start a new one with: deskbox up",
				desktop, oldVersion(its), version)
		}
		if said := strings.TrimSpace(stderr.String()); said != "" {
			return answer{}, errors.New(said)
		}
		return answer{}, fmt.Errorf("%s failed", tool)
	}
	line, file, _ := bytes.Cut(stdout.Bytes(), []byte("\n"))
	if save != "" && len(file) > 0 {
		if err := os.WriteFile(save, file, 0o666); err != nil {
			if c.mcp {
				c.lose(desktop) // the client gets this error in place of the picture
			}
			return answer{}, err
		}
	}
	var reply answer
	err = json.Unmarshal(line, &reply)
	return reply, err
}

// lose notes that the client never got the last answer of a desktop, and with it perhaps a picture.
func (c *client) lose(desktop string) {
	c.mutex.Lock()
	defer c.mutex.Unlock()
	c.lost[desktop] = true
}

// mine returns the desktops that this connection started and that still run.
func (c *client) mine() []string {
	c.mutex.Lock()
	defer c.mutex.Unlock()
	c.held = slices.DeleteFunc(c.held, func(d *heldDesktop) bool {
		select {
		case <-d.ended:
			return true
		default:
			return false
		}
	})
	ids := []string{}
	for _, desktop := range c.held {
		ids = append(ids, desktop.id)
	}
	return ids
}

// hold starts a desktop that ends with this process.
func (c *client) hold(id string, run []string) (*heldDesktop, error) {
	desktop := &heldDesktop{id: id, ended: make(chan struct{})}
	command, said, err := starting(run)
	if err != nil {
		return nil, err
	}
	stdin, err := command.StdinPipe()
	if err != nil {
		return nil, err
	}
	desktop.stdin = stdin
	if err := command.Start(); err != nil {
		return nil, explained(err)
	}
	go func() {
		_ = command.Wait() // what it said tells why it ended
		desktop.said = said()
		close(desktop.ended)
	}()
	c.mutex.Lock()
	defer c.mutex.Unlock()
	c.held = append(c.held, desktop)
	return desktop, nil
}

func (c *client) up(ctx context.Context, given arguments) (answer, error) {
	id := randomName(3)
	network := "none"
	if get[bool](given, "network") {
		network = "bridge"
	}
	run := []string{
		"run", "--rm", "--init", "--name", container(id), "--label", "deskbox",
		"--network", network, "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
		// Shared memory counts towards --memory, so it needs no smaller limit of its own.
		"--memory", memory, "--memory-swap", memory, "--shm-size", memory, "--cpus", strconv.Itoa(cpus),
		"--user", fmt.Sprintf("%d:%d", os.Getuid(), os.Getgid()),
	}
	for _, item := range get[[]string](given, "mount") {
		option, err := mountOption(item)
		if err != nil {
			return answer{}, err
		}
		run = append(run, "--mount", option)
	}
	image, err := chosenImage(ctx, get[string](given, "image"))
	if err != nil {
		return answer{}, err
	}

	ended := func() (bool, error) {
		versions, _, err := running(ctx)
		_, runs := versions[id]
		return !runs, err
	}
	if c.mcp {
		desktop, err := c.hold(id, append(run, "-i", image, "held"))
		if err != nil {
			return answer{}, err
		}
		// Nobody would learn its id. A call can be cancelled until its answer is sent.
		context.AfterFunc(ctx, func() { _ = desktop.stdin.Close() })
		ended = func() (bool, error) {
			select {
			case <-desktop.ended:
				if desktop.said != "" {
					return true, notStarted(ctx, desktop.said)
				}
				return true, nil
			default:
				return false, nil
			}
		}
	} else {
		command, said, err := starting(append(run, "-d", image, "lease", strconv.Itoa(leaseSeconds)))
		if err != nil {
			return answer{}, err
		}
		err = command.Run()
		if why := said(); err != nil {
			return answer{}, notStarted(ctx, cmp.Or(why, fmt.Sprintf("docker run failed: %v", explained(err))))
		}
	}

	for deadline := time.Now().Add(startSeconds * time.Second); ; time.Sleep(50 * time.Millisecond) {
		if _, err := docker(ctx, "exec", container(id), "test", "-f", "/tmp/ready"); err == nil {
			return answer{Text: id}, nil
		}
		if over, err := ended(); err != nil {
			return answer{}, err
		} else if over {
			return answer{}, fmt.Errorf("The desktop ended while starting. Was %s built from this version of deskbox? "+
				"Does a --mount hide a folder it needs, such as /usr/bin?", image)
		}
		if time.Now().After(deadline) {
			if _, err := c.remove(ctx, id); err != nil {
				return answer{}, err
			}
			return answer{}, fmt.Errorf("The desktop did not start within %d seconds. Is the host overloaded?",
				startSeconds)
		}
	}
}

// notStarted returns what Docker said about a desktop that it did not start, or what to do about too few CPUs.
func notStarted(ctx context.Context, said string) error {
	has, err := docker(ctx, "info", "--format", "{{.NCPU}}")
	if n, unknown := strconv.Atoi(strings.TrimSpace(has)); err == nil && unknown == nil && n < cpus {
		return fmt.Errorf("Docker has %d CPUs, and each desktop needs %d. If Docker runs in a virtual machine, as on "+
			"macOS, give that more: with Colima `colima stop` and then `colima start --cpu %d --memory 8`, in Docker "+
			"Desktop under Settings, Resources. Otherwise this machine is too small for deskbox.", n, cpus, cpus)
	}
	return errors.New(said)
}

func (c *client) list(ctx context.Context, _ arguments) (answer, error) {
	_, ids, err := running(ctx)
	if len(ids) == 0 {
		ids = []string{"(none)"}
	}
	return answer{Text: strings.Join(ids, "\n")}, err
}

func (c *client) down(ctx context.Context, given arguments) (answer, error) {
	return c.remove(ctx, get[string](given, "desktop"))
}

func (c *client) remove(ctx context.Context, id string) (answer, error) {
	versions, _, err := running(ctx)
	if err != nil {
		return answer{}, err
	}
	if _, runs := versions[id]; !runs {
		return answer{}, gone(id)
	}
	if _, err := docker(ctx, "rm", "--force", container(id)); err != nil {
		return answer{}, err
	}
	c.mutex.Lock()
	delete(c.lost, id)
	held := slices.Clone(c.held)
	c.mutex.Unlock()
	for _, desktop := range held {
		if desktop.id == id {
			<-desktop.ended // so that it no longer counts as one of the client's
		}
	}
	return answer{Text: "Removed " + id}, nil
}

func (c *client) record(ctx context.Context, given arguments) (answer, error) {
	desktop, save := get[string](given, "desktop"), get[string](given, "save")
	if save == "" {
		return c.ask(ctx, desktop, "record", arguments{}, "")
	}
	path, err := outputFile(save)
	if err != nil {
		return answer{}, err
	}
	yes := json.RawMessage("true")
	stopped, err := c.ask(ctx, desktop, "record", arguments{"save": yes}, path)
	if err != nil || stopped.Failed {
		return stopped, err
	}
	// Only now, so that a failed write can be repeated.
	if told, err := c.ask(ctx, desktop, "record", arguments{"saved": yes}, ""); err != nil || told.Failed {
		return told, err
	}
	file, err := os.Stat(path)
	if err != nil {
		return answer{}, err
	}
	return answer{Text: fmt.Sprintf("Saved %s (%d bytes)", save, file.Size())}, nil
}
