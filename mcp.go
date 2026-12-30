package main

import (
	"bufio"
	"bytes"
	"cmp"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"maps"
	"slices"
	"strings"
	"sync"
)

const instructions = "Private Linux desktops for testing GUI apps. Call up (mount the folder your app is in), launch " +
	"the app, then loop: see, act, see. Actions report only that input was sent. Desktops end when this connection " +
	"does. For web pages use a browser tool."

// server serves the commands as MCP tools. It is written out here because the order of calls matters: two clicks that a
// client sends ahead must arrive as they were sent. The official package starts each call by itself, in no fixed order.
type server struct {
	client *client

	writing sync.Mutex
	out     io.Writer

	mutex   sync.Mutex
	cancels map[string]context.CancelFunc // of the calls in progress, by the id of their request

	latest map[string]<-chan struct{} // closed when the last call for each desktop is over. Only serve uses it
}

type request struct {
	ID     json.RawMessage `json:"id"`
	Method string          `json:"method"`
	Params json.RawMessage `json:"params"`
}

type params struct {
	ProtocolVersion string          `json:"protocolVersion"`
	Name            string          `json:"name"`
	Arguments       json.RawMessage `json:"arguments"`
	RequestID       json.RawMessage `json:"requestId"`
}

type tool struct {
	Name        string          `json:"name"`
	Description string          `json:"description"`
	InputSchema inputSchema     `json:"inputSchema"`
	Annotations map[string]bool `json:"annotations"`
}

type inputSchema struct {
	Type                 string     `json:"type"`
	Properties           properties `json:"properties"`
	Required             []string   `json:"required"`
	AdditionalProperties bool       `json:"additionalProperties"`
}

// properties are the arguments of a tool, in the order of the table.
type properties []parameter

func (p properties) MarshalJSON() ([]byte, error) {
	var out bytes.Buffer
	for _, parameter := range p {
		about := parameter.about
		if parameter.name == desktopID.name { // a client's desktops are known, and an id in every call is a quarter of
			about = "Only needed when you have several desktops" // what it writes
		}
		schema, err := json.Marshal(struct {
			kind
			Description string `json:"description,omitempty"`
		}{parameter.kind, about})
		if err != nil {
			return nil, err
		}
		fmt.Fprintf(&out, ",%q:%s", parameter.name, schema)
	}
	return fmt.Appendf(nil, "{%s}", bytes.TrimPrefix(out.Bytes(), []byte(","))), nil
}

func (c command) tool() tool {
	required := []string{}
	for _, parameter := range c.parameters {
		if parameter.required && parameter.name != desktopID.name {
			required = append(required, parameter.name)
		}
	}
	return tool{c.name, c.about, inputSchema{"object", c.parameters, required, false}, map[string]bool{
		"readOnlyHint": c.name == "list", "destructiveHint": c.name == "down", "openWorldHint": false}}
}

func newServer(out io.Writer) *server {
	return &server{client: &client{mcp: true, lost: map[string]bool{}}, out: out,
		cancels: map[string]context.CancelFunc{}, latest: map[string]<-chan struct{}{}}
}

// serve answers the requests of a client until it goes away. The desktops that it started end with this process.
func (s *server) serve(in io.Reader) error {
	for lines := bufio.NewReader(in); ; {
		line, err := lines.ReadBytes('\n')
		if len(bytes.TrimSpace(line)) > 0 {
			s.handle(line)
		}
		if err == io.EOF {
			return nil
		} else if err != nil {
			return err
		}
	}
}

// The errors of JSON-RPC.
const (
	invalidRequest = -32600
	unknownMethod  = -32601
	invalidParams  = -32602
)

func (s *server) refuse(id json.RawMessage, code int, why string) {
	s.reply(id, "error", map[string]any{"code": code, "message": why})
}

// reply sends either a result or an error.
func (s *server) reply(id json.RawMessage, key string, value any) {
	line, err := json.Marshal(map[string]any{"jsonrpc": "2.0", "id": id, key: value})
	if err != nil {
		panic(err) // a type that has no JSON
	}
	s.writing.Lock()
	defer s.writing.Unlock()
	_, _ = s.out.Write(append(line, '\n')) // a client that is gone also closes our stdin, which ends serve
}

func (s *server) handle(line []byte) {
	var asked request
	if json.Unmarshal(line, &asked) != nil { // it has read the id if there is one
		s.refuse(asked.ID, invalidRequest, "Not a valid request")
		return
	}
	var with params
	fits := len(asked.Params) == 0 || json.Unmarshal(asked.Params, &with) == nil
	if asked.Method == "notifications/cancelled" {
		s.mutex.Lock()
		defer s.mutex.Unlock()
		if cancel, runs := s.cancels[string(with.RequestID)]; runs {
			cancel()
		}
		return
	}
	if len(asked.ID) == 0 || string(asked.ID) == "null" || asked.Method == "" {
		return // another notification, or a reply to a request that we never send
	}
	switch asked.Method {
	case "initialize":
		s.reply(asked.ID, "result", map[string]any{
			"protocolVersion": cmp.Or(with.ProtocolVersion, "2025-06-18"),
			"capabilities":    map[string]any{"tools": map[string]any{}},
			"serverInfo":      map[string]any{"name": "deskbox", "version": version}, "instructions": instructions})
	case "tools/list":
		tools := []tool{}
		for _, command := range commands {
			tools = append(tools, command.tool())
		}
		s.reply(asked.ID, "result", map[string]any{"tools": tools})
	case "tools/call":
		if !fits {
			s.refuse(asked.ID, invalidParams, "The params must be an object with the name of a tool and its arguments")
			return
		}
		s.start(asked.ID, with)
	case "ping":
		s.reply(asked.ID, "result", map[string]any{})
	default:
		s.refuse(asked.ID, unknownMethod, "No method "+asked.Method)
	}
}

// start carries out a call beside the others, but those for one desktop in the order they came. Only down does not
// wait: it ends the desktop, and with it a call that is stuck.
func (s *server) start(request json.RawMessage, call params) {
	what, given, wrong := s.checked(call.Name, call.Arguments)
	desktop := get[string](given, desktopID.name)

	ctx, cancel := context.WithCancel(context.Background()) // which only the client does
	id := string(request)
	s.mutex.Lock()
	s.cancels[id] = cancel
	s.mutex.Unlock()

	var previous <-chan struct{}
	over := make(chan struct{})
	if desktop != "" && call.Name != "down" {
		previous = s.latest[desktop]
		s.latest[desktop] = over
	}
	go func() {
		defer close(over)
		if previous != nil {
			<-previous
		}
		reply, err := answer{}, wrong
		if err == nil && ctx.Err() == nil {
			reply, err = s.client.perform(ctx, what, given)
		}
		s.mutex.Lock()
		delete(s.cancels, id) // from here on it can no longer be cancelled
		s.mutex.Unlock()
		if ctx.Err() != nil {
			s.client.lose(desktop)
			return
		}
		if err != nil {
			reply = answer{Text: err.Error(), Failed: true}
		}
		s.reply(request, "result", reply.asToolResult())
	}()
}

func (a answer) asToolResult() map[string]any {
	content := []map[string]string{{"type": "text", "text": a.Text}}
	for _, picture := range a.Pictures {
		content = append(content, map[string]string{"type": "image", "data": picture, "mimeType": "image/png"})
	}
	result := map[string]any{"content": content}
	if a.Failed {
		result["isError"] = true
	}
	return result
}

// checked refuses arguments that do not match the table, before anything is sent to a desktop. It names the desktop if
// the client left it out and has only one.
func (s *server) checked(name string, raw json.RawMessage) (*command, arguments, error) {
	i := slices.IndexFunc(commands, func(c command) bool { return c.name == name })
	if i < 0 {
		return nil, nil, fmt.Errorf("Unknown tool '%s'", name)
	}
	what := &commands[i]
	given := arguments{}
	if raw != nil {
		if json.Unmarshal(raw, &given) != nil {
			return nil, nil, fmt.Errorf("The arguments must be an object")
		}
		if given == nil { // null
			given = arguments{}
		}
	}
	var names, missing []string
	for _, parameter := range what.parameters {
		names = append(names, parameter.name)
		if _, is := given[parameter.name]; !is && parameter.required && parameter.name != desktopID.name {
			missing = append(missing, parameter.name)
		}
	}
	unknown := slices.DeleteFunc(slices.Sorted(maps.Keys(given)), func(name string) bool {
		return slices.Contains(names, name)
	})
	if len(unknown) > 0 {
		return nil, nil, fmt.Errorf("Unknown argument %s. %s takes: %s",
			strings.Join(unknown, ", "), name, strings.Join(names, ", "))
	}
	if len(missing) > 0 {
		return nil, nil, fmt.Errorf("Missing argument %s", strings.Join(missing, ", "))
	}
	if _, is := given[desktopID.name]; !is && slices.Contains(names, desktopID.name) {
		mine := s.client.mine()
		switch len(mine) {
		case 0:
			return nil, nil, fmt.Errorf("You have no desktop. Start one with up.")
		case 1:
			given[desktopID.name] = json.RawMessage(`"` + mine[0] + `"`)
		default:
			return nil, nil, fmt.Errorf("You have %d desktops: %s. Say which one with desktop.",
				len(mine), strings.Join(mine, ", "))
		}
	}
	for _, parameter := range what.parameters {
		if value, is := given[parameter.name]; is && !parameter.matches(value) {
			return nil, nil, fmt.Errorf("%s must be %s, not %s. Nothing was sent.", parameter.name, parameter.kind, value)
		}
	}
	return what, given, nil
}
