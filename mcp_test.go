package main

import (
	"bufio"
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"slices"
	"strconv"
	"strings"
	"testing"
	"time"
)

// session is an MCP client of a server in this process, in front of a stand-in for docker.
type session struct {
	t       *testing.T
	folder  string
	server  *server
	in      io.WriteCloser
	replies chan []byte
	last    int
}

type reply struct {
	ID     int `json:"id"`
	Result struct {
		Content []struct{ Text string }
		IsError bool
	}
	Error struct {
		Code    int
		Message string
	}
}

func startSession(t *testing.T) *session {
	t.Helper()
	folder := standIn(t, desktopStandIn)
	t.Setenv("VERSION", version)
	t.Setenv("CPUS", "8")
	fromClient, in := io.Pipe()
	out, toClient := io.Pipe()
	over := make(chan error)
	server := newServer(toClient)
	go func() { over <- server.serve(fromClient) }()
	t.Cleanup(func() {
		_ = in.Close()
		if err := <-over; err != nil {
			t.Error(err)
		}
	})
	replies := make(chan []byte, 100) // more than any test leaves unread
	go func() {
		for lines := bufio.NewScanner(out); lines.Scan(); {
			replies <- bytes.Clone(lines.Bytes())
		}
	}()
	return &session{t: t, folder: folder, server: server, in: in, replies: replies}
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
	var got reply
	select {
	case line := <-s.replies:
		if err := json.Unmarshal(line, &got); err != nil {
			s.t.Fatal(err)
		}
	case <-time.After(10 * time.Second):
		s.t.Fatal("no reply")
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

// eventuallyNone waits until the client has no desktop.
func (s *session) eventuallyNone() {
	s.t.Helper()
	deadline := time.Now().Add(5 * time.Second)
	for !strings.HasPrefix(s.call("see", `{}`), "You have no desktop") {
		if time.Now().After(deadline) {
			s.t.Fatal("it is still there")
		}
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
	for range 2 {
		if said := s.call("move", `{"desktop": "`+first+`", "at": [7, 7]}`); said != "done" {
			t.Error(said)
		}
	}
	requests := contents(t, filepath.Join(s.folder, "requests"))
	if strings.Contains(requests, "[6,6]") {
		t.Error("a call was carried out that had been cancelled before")
	}
	s.lost(false, false, true, false) // the desktop learns once that the client never got the last picture
}

// lost checks what each request said about the answer before, and that all had the same client name.
func (s *session) lost(want ...bool) {
	s.t.Helper()
	var got []bool
	for line := range strings.Lines(contents(s.t, filepath.Join(s.folder, "requests"))) {
		if line == "stopped\n" {
			continue
		}
		var sent struct {
			Client string
			Lost   bool
		}
		if err := json.Unmarshal([]byte(line), &sent); err != nil || sent.Client != clientName {
			s.t.Errorf("%v: %s", err, line)
		}
		got = append(got, sent.Lost)
	}
	if !slices.Equal(got, want) {
		s.t.Errorf("lost: %v, want %v", got, want)
	}
}

func TestAPictureIsLostIfItsFileCannotBeWritten(t *testing.T) {
	s := startSession(t)
	s.call("up", `{}`)
	nowhere := filepath.Join(t.TempDir(), "link") // to a folder that does not exist, which only writing to it shows
	if err := os.Symlink("/nosuchfolder/file", nowhere); err != nil {
		t.Fatal(err)
	}
	if said := s.call("see", fmt.Sprintf(`{"save": %q}`, nowhere)); !strings.Contains(said, "no such file") {
		t.Error(said)
	}
	s.call("see", `{}`)
	s.call("see", `{}`)
	s.lost(false, true, false)
}

func TestADesktopWhoseStartWasCancelledEnds(t *testing.T) {
	s := startSession(t)
	t.Setenv("SLOW", "yes")
	s.start("up", `{}`)
	s.eventually("calls", "/tmp/ready")
	s.cancel(s.last)
	s.eventuallyNone()
}

func TestADesktopEndsIfItsStartIsCancelledJustBeforeTheReply(t *testing.T) {
	s := startSession(t)
	t.Setenv("SLOW", "yes")
	id := s.start("up", `{}`)
	s.eventually("calls", "/tmp/ready")
	s.server.mutex.Lock() // holds up the reply, but not the start
	t.Setenv("SLOW", "")
	time.Sleep(300 * time.Millisecond) // until it has started, which is a few times as long as it takes
	s.server.cancels[strconv.Itoa(id)]()
	s.server.mutex.Unlock()
	s.eventuallyNone()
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
	for _, test := range []struct {
		line     string
		id, code int
		said     string
	}{
		{`{not json`, 0, -32600, "Not a valid request"},
		{`[]`, 0, -32600, "Not a valid request"},
		{`"text"`, 0, -32600, "Not a valid request"},
		{`{"id": 1, "method": 5}`, 1, -32600, "Not a valid request"},
		{`{"id": 2, "method": "tools/call", "params": "x"}`, 2, -32602, "The params must be an object"},
		{`{"id": 3, "method": "tools/call", "params": {"name": 5}}`, 3, -32602, "The params must be an object"},
		{`{"id": 4, "method": "tools/call", "params": [1]}`, 4, -32602, "The params must be an object"},
	} {
		s.line(test.line)
		got := s.reply()
		if got.ID != test.id || got.Error.Code != test.code || !strings.HasPrefix(got.Error.Message, test.said) {
			t.Errorf("%s: %+v", test.line, got)
		}
	}
	// None of these is a request, so the next reply is for the one below.
	s.line(`{"jsonrpc": "2.0", "method": "notifications/progress", "params": {"name": 5}}`)
	s.line(`{"jsonrpc": "2.0", "method": "notifications/cancelled", "params": "x"}`)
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
	if os.Getenv("BE_DESKBOX") != "" {
		main()
		return
	}
	_ = os.Unsetenv("DESKBOX_VIEW_ADDRESS")
	os.Exit(m.Run())
}
