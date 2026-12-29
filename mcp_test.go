package main

import (
	"bufio"
	"encoding/json"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

// session is an MCP client of a server in this process, in front of a stand-in for docker.
type session struct {
	t       *testing.T
	folder  string
	in      io.WriteCloser
	replies *bufio.Reader
	last    int
}

type reply struct {
	ID     int `json:"id"`
	Result struct {
		Content []struct{ Text string }
		IsError bool
	}
	Error struct{ Code int }
}

func startSession(t *testing.T) *session {
	t.Helper()
	folder := standIn(t, desktopStandIn)
	t.Setenv("VERSION", version)
	t.Setenv("CPUS", "8")
	fromClient, in := io.Pipe()
	out, toClient := io.Pipe()
	over := make(chan error)
	go func() { over <- serveMCP(fromClient, toClient) }()
	t.Cleanup(func() {
		_ = in.Close()
		if err := <-over; err != nil {
			t.Error(err)
		}
	})
	return &session{t: t, folder: folder, in: in, replies: bufio.NewReader(out)}
}

func (s *session) line(line string) {
	s.t.Helper()
	if _, err := io.WriteString(s.in, line+"\n"); err != nil {
		s.t.Fatal(err)
	}
}

func (s *session) start(tool, arguments string) int {
	s.t.Helper()
	s.last++
	s.line(fmt.Sprintf(`{"jsonrpc": "2.0", "id": %d, "method": "tools/call", "params": {"name": %q, "arguments": %s}}`,
		s.last, tool, arguments))
	return s.last
}

func (s *session) reply() reply {
	s.t.Helper()
	line, err := s.replies.ReadBytes('\n')
	if err != nil {
		s.t.Fatal(err)
	}
	var got reply
	if err := json.Unmarshal(line, &got); err != nil {
		s.t.Fatal(err)
	}
	return got
}

func (s *session) call(tool, arguments string) string {
	s.t.Helper()
	id := s.start(tool, arguments)
	got := s.reply()
	if got.ID != id {
		s.t.Fatalf("a reply to %d instead of %d", got.ID, id)
	}
	return got.Result.Content[0].Text
}

func (s *session) cancel(id int) {
	s.t.Helper()
	s.line(fmt.Sprintf(`{"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": %d}}`, id))
}

// eventually waits until a file of the stand-in has this text.
func (s *session) eventually(file, text string) {
	s.t.Helper()
	deadline := time.Now().Add(10 * time.Second)
	for !strings.Contains(contents(s.t, filepath.Join(s.folder, file)), text) {
		if time.Now().After(deadline) {
			s.t.Fatalf("%s never had %q", file, text)
		}
		time.Sleep(5 * time.Millisecond)
	}
}

func TestCallsForADesktopArriveInTheOrderTheyWereSent(t *testing.T) {
	s := startSession(t)
	s.call("up", `{}`)
	const count = 40
	for i := range count {
		s.start("move", fmt.Sprintf(`{"at": [%d, 5]}`, i))
	}
	for i := range count {
		if got := s.reply(); got.ID != 2+i {
			t.Fatalf("reply %d is to request %d", i, got.ID)
		}
	}
	requests := strings.Split(strings.TrimSpace(contents(t, filepath.Join(s.folder, "requests"))), "\n")
	if len(requests) != count {
		t.Fatalf("%d requests", len(requests))
	}
	for i, line := range requests {
		if !strings.Contains(line, fmt.Sprintf(`"at":[%d,5]`, i)) {
			t.Errorf("request %d is %s", i, line)
		}
	}
}

func TestACancelledCallEndsAndGetsNoReply(t *testing.T) {
	s := startSession(t)
	first, second := s.call("up", `{}`), s.call("up", `{}`)
	stuck := s.start("see", `{"desktop": "`+first+`", "wait": "never"}`)
	s.eventually("requests", "never")
	behind := s.start("click", `{"desktop": "`+first+`", "at": [6, 6]}`)
	if said := s.call("move", `{"desktop": "`+second+`", "at": [5, 5]}`); said != "done" {
		t.Errorf("a stuck call held up another desktop: %s", said)
	}
	s.cancel(behind) // before it has started
	s.cancel(stuck)
	s.eventually("requests", "stopped")
	if said := s.call("move", `{"desktop": "`+first+`", "at": [7, 7]}`); said != "done" {
		t.Error(said)
	}
	requests := contents(t, filepath.Join(s.folder, "requests"))
	if strings.Contains(requests, "[6,6]") {
		t.Error("a call was carried out that had been cancelled before")
	}
	// A new name, because the client never got the last picture.
	var names []string
	for line := range strings.Lines(requests) {
		if _, name, named := strings.Cut(line, `"client":`); named {
			names = append(names, name)
		}
	}
	if len(names) != 3 || names[0] == names[2] {
		t.Errorf("names %q", names)
	}
}

func TestADesktopWhoseStartWasCancelledEnds(t *testing.T) {
	s := startSession(t)
	t.Setenv("SLOW", "yes")
	s.start("up", `{}`)
	s.eventually("calls", "/tmp/ready")
	s.cancel(s.last)
	deadline := time.Now().Add(10 * time.Second)
	for !strings.HasPrefix(s.call("see", `{}`), "You have no desktop") {
		if time.Now().After(deadline) {
			t.Fatal("it is still there")
		}
	}
}

func TestArgumentsAreChecked(t *testing.T) {
	s := startSession(t)
	for _, test := range []struct{ tool, arguments, want string }{
		{"nosuchtool", `{}`, "Unknown tool 'nosuchtool'"},
		{"up", `[1]`, "The arguments must be an object"},
		{"see", `null`, "You have no desktop. Start one with up."},
		{"click", `{"b": 1, "a": 1}`, "Unknown argument a, b. click takes: desktop, at, button, count, hold"},
		{"script", `{"desktop": "x"}`, "Missing argument code"},
		{"click", `{"desktop": "x", "at": [5, true]}`, "at must be [x, y], not [5, true]. Nothing was sent."},
		{"click", `{"desktop": "x", "at": [5, 5.0]}`, "at must be [x, y], not [5, 5.0]. Nothing was sent."},
		{"click", `{"desktop": "x", "at": [5]}`, "at must be [x, y], not [5]. Nothing was sent."},
		{"drag", `{"desktop": "x", "points": [5, 5]}`,
			"points must be a list of [x, y], not [5, 5]. Nothing was sent."},
		{"key", `{"desktop": "x", "keys": "a"}`, `keys must be a list of strings, not "a". Nothing was sent.`},
		{"type", `{"desktop": "x", "text": null}`, "text must be of type string, not null. Nothing was sent."},
		{"click", `{"desktop": "x", "at": [5, 5], "button": "up"}`,
			`button must be left or right or middle, not "up". Nothing was sent.`},
		{"focus", `{"desktop": 7, "window": 1}`, "desktop must be of type string, not 7. Nothing was sent."},
		{"focus", `{"desktop": "x", "window": 1}`, "No desktop 'x'. It may have ended. Start one with: deskbox up"},
	} {
		if said := s.call(test.tool, test.arguments); said != test.want {
			t.Errorf("%s %s: %s", test.tool, test.arguments, said)
		}
	}
}

func TestEachRequestGetsWhatItAsksFor(t *testing.T) {
	s := startSession(t)
	for _, line := range []string{`{not json`, `[]`, `"text"`, `{"id": 1, "method": "tools/call", "params": "x"}`} {
		s.line(line)
		if got := s.reply(); got.Error.Code != -32600 {
			t.Errorf("%s: %+v", line, got)
		}
	}
	s.line("")
	s.line(`{"jsonrpc": "2.0", "method": "notifications/initialized"}`)
	s.line(`{"jsonrpc": "2.0", "id": 5, "result": {}}`)
	s.line(`{"jsonrpc": "2.0", "id": 6, "method": "resources/list"}`)
	if got := s.reply(); got.ID != 6 || got.Error.Code != -32601 {
		t.Errorf("%+v", got)
	}
	s.line(`{"jsonrpc": "2.0", "id": 7, "method": "ping"}`)
	if got := s.reply(); got.ID != 7 || got.Error.Code != 0 {
		t.Errorf("%+v", got)
	}
}

func TestATextOfUnpairedSurrogatesReachesTheDesktopAsItIs(t *testing.T) {
	s := startSession(t)
	s.call("up", `{}`)
	s.call("exec", `{"command": ["\ud800", "a\u0000b", "<&>"]}`)
	if sent := contents(t, filepath.Join(s.folder, "requests")); !strings.Contains(sent, `\ud800`) ||
		!strings.Contains(sent, `a\u0000b`) {
		t.Error(sent)
	}
}

func TestMain(m *testing.M) {
	_ = os.Unsetenv("DESKBOX_VIEW_ADDRESS")
	os.Exit(m.Run())
}
