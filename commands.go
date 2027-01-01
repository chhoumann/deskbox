package main

import (
	"bytes"
	"context"
	"encoding/json"
	"slices"
	"strings"
)

// kind is what an argument can be, as the JSON schema that an MCP client gets.
type kind struct {
	Type     string   `json:"type"`
	Items    *kind    `json:"items,omitempty"`
	MinItems int      `json:"minItems,omitempty"`
	MaxItems int      `json:"maxItems,omitempty"`
	Enum     []string `json:"enum,omitempty"`
}

var (
	text   = kind{Type: "string"}
	number = kind{Type: "integer"}
	flag   = kind{Type: "boolean"}
	point  = kind{Type: "array", Items: &number, MinItems: 2, MaxItems: 2}
	texts  = kind{Type: "array", Items: &text}
	points = kind{Type: "array", Items: &point}
)

func oneOf(values ...string) kind { return kind{Type: "string", Enum: values} }

// parameter is one argument of a command. On the command line the required ones are given by their place, and the
// others as options.
type parameter struct {
	name     string
	about    string
	kind     kind
	required bool
	verbatim bool // on the command line, everything from here on belongs to it, also what looks like an option
	onlyMCP  bool
}

// command is a command of the shell and a tool of MCP. This table is the interface of both. What has no `here` is done
// in the desktop, which also has the values of arguments that are left out.
type command struct {
	name       string
	about      string // its first sentence is the summary
	parameters []parameter
	here       func(*client, context.Context, arguments) (answer, error)
}

var desktopID = parameter{name: "desktop", about: "Desktop id from up", kind: text, required: true}
var at = parameter{name: "at", about: "x y", kind: point, required: true}

var commands = []command{
	{"up", "Start a private desktop and print its id.", []parameter{
		{name: "mount", kind: texts,
			about: "Host path to show inside at the same path, read-only. PATH:rw to allow writes"},
		{name: "network", kind: flag, about: "Give the desktop internet access. Off by default"},
		{name: "image", kind: text,
			about: "Local image built FROM the deskbox image, for apps that need extra packages"},
	}, (*client).up},

	{"launch", `Start an app and wait until it opens a window. The app keeps running afterwards. Close it and launch it
again to restart it; its settings stay until the desktop ends.`, []parameter{
		desktopID,
		{name: "command", kind: texts, required: true, verbatim: true,
			about: "Program and arguments, e.g. an AppImage in a mounted folder"},
	}, nil},

	{"see", `Read the screen: windows, the front window's controls with the x y to click, and a screenshot.
Canvas and game surfaces have no controls; work from the screenshot, whose pixels are the x y you click.
The screenshot is taken just after the controls are read, so on a moving screen the two can differ.
Confirm whether a switch or box is on in the screenshot: some apps report it wrongly or not at all.
wait reads the screen again and again, about once a second in a large app, so it can miss a message that
shows only briefly. Check what the message announces instead, such as the saved file.`, []parameter{
		desktopID,
		{name: "find", kind: text,
			about: "Only show controls that contain this text (any case), including hidden ones"},
		{name: "wait", kind: text,
			about: "First wait until this text is in a window title or in view in the window"},
		{name: "wait_seconds", kind: number,
			about: "How long to wait at most, 30 if not given, 10 with still. Alone: just wait this long first"},
		{name: "still", kind: flag,
			about: "First wait until the screen has reacted to your last input and come to rest. Says what it " +
				"saw. After a menu, a dialog or typed text, and if a load can pause, use wait"},
		{name: "quiet_ms", kind: number, about: "With still: how long nothing may move, 800 if not given"},
		{name: "window", kind: number, about: "Read this window id instead of the front one"},
		{name: "all", kind: flag,
			about: "Also list controls that are not in view: closed menus, other tabs, scrolled away"},
		{name: "save", kind: text, about: "Write the screenshot to this PNG file on the host"},
		{name: "full", kind: flag, onlyMCP: true, // the shell gets no pictures, and save has the whole screen
			about: "Only when you no longer have the earlier screenshots: show the whole screen again. " +
				"Without it you get every change, and the whole screen when most of it changed"},
	}, nil},

	{"click", "Click a point on the screen.", []parameter{
		desktopID, at,
		{name: "button", kind: oneOf("left", "right", "middle")},
		{name: "count", kind: number, about: "2 for a double click"},
		{name: "hold", kind: texts, about: "Modifier key held during the click: ctrl, shift or alt"},
	}, nil},

	{"type", "Type text into whatever has keyboard focus.", []parameter{
		desktopID, {name: "text", kind: text, required: true},
	}, nil},

	{"key", "Press keys or hotkeys.", []parameter{
		desktopID,
		{name: "keys", kind: texts, required: true,
			about: "Keys or combinations, pressed in order, e.g. ctrl+a Delete Return"},
		{name: "hold_ms", kind: number,
			about: "Keep each one down this long, for games and press-and-hold. At most 10000. Other input " +
				"waits until then: to click meanwhile, use key_down in a script"},
	}, nil},

	{"scroll", "Turn the mouse wheel at a point.", []parameter{
		desktopID, at,
		{name: "direction", kind: oneOf("up", "down", "left", "right")},
		{name: "amount", kind: number, about: "Wheel steps"},
	}, nil},

	{"drag", "Drag with the left button in one stroke: from one point to another, or along a curve through many.",
		[]parameter{
			desktopID,
			{name: "points", kind: points, required: true,
				about: "x y of the start, of any points on the way, and of the end"},
		}, nil},

	{"move", "Move the pointer without clicking, for hover menus and tooltips.", []parameter{desktopID, at}, nil},

	{"focus", "Bring a window to the front and give it the keyboard.", []parameter{
		desktopID, {name: "window", kind: number, required: true, about: "Window id from see"},
	}, nil},

	{"script", `Run a small Python script in the desktop. Worth it when things move or must be answered within a second, or
when the same steps repeat many times. Otherwise use the other tools. Returns what it prints and, like see, the
screenshot of what changed.
Functions that you define stay for later scripts in this desktop, with the constants they use, so define each helper
once.
An error names the line, so you can go on from there. No imports, try or classes; math is there. The only
built-ins are print, abs, all, any, bool, dict, divmod, enumerate, filter, float, int, len, list, map, max, min,
range, reversed, round, set, sorted, str, sum, tuple and zip.
A point is (x, y) in pixels of the whole screen, or one of the things found. Colors "#rrggbb", regions
(x, y, width, height).
controls(text="") -> [{"text", "x", "y"}], the controls in view that contain text. Reads the whole window, which
can take seconds on a busy computer: then give the script more seconds
wait_for(text, seconds=10) -> the control or window with this text
still(quiet=0.8, seconds=10) waits until the screen has reacted to the last input and come to rest, in place of a
guessed sleep of a second or more. After a menu, a dialog or typed text, and if a load can pause, wait_for the
result instead. -> {"state", "text"}: settled, unchanged, busy (an app still computes) or timeout
blobs(color, region=screen, tolerance=16) -> [{"x", "y", "w", "h", "pixels"}], areas by size, x, y the center
pixel(point) -> color; grab(region) -> bytes to compare, for each pixel blue, green, red and 0
click(point, button="left", count=1); move(point); scroll(point, steps), down > 0
drag([point, ...], seconds=0.5) in one stroke; key("ctrl+a", "Return"); key_down(k); key_up(k)
type(text), which is refused while a key such as shift is held down
fill_field(point, text) replaces what a text field holds, without tabs -> True if the app confirms it, False if it
cannot tell
sleep(seconds); now()`, []parameter{
		desktopID,
		{name: "code", kind: text, required: true, about: "The script"},
		{name: "seconds", kind: number, about: "Stop the script after this long, at most 600"},
	}, nil},

	{"exec", "Run a command inside the desktop to completion and return its output. Use launch for apps.",
		[]parameter{
			desktopID,
			{name: "command", kind: texts, required: true, verbatim: true,
				about: "Command to run inside, e.g. cat FILE, or xclip -o -selection clipboard"},
		}, nil},

	{"record", `Record the screen. Call once to start, then again with save to stop and get the MP4. A recording does not
keep an unused desktop from ending.`, []parameter{
		desktopID,
		{name: "save", kind: text,
			about: "Stop the recording and write it to this MP4 file on the host. Without it, start one"},
	}, (*client).record},

	{"view", `Get a link for a person to watch the desktop live in a browser. It opens on this host only, unless
DESKBOX_VIEW_ADDRESS names an address of this host that other devices reach. It works until the desktop ends,
which it does not while somebody watches.`, []parameter{
		desktopID,
		{name: "control", kind: flag,
			about: "Let the viewer use the mouse and keyboard. Otherwise they can only watch"},
	}, (*client).view},

	{"list", "List the running desktops on this host. They may belong to other agents: only use ids that you started.",
		nil, (*client).list},

	{"down", "Remove a desktop of yours and everything in it. Works at any time and ends calls that are still running.",
		[]parameter{desktopID}, (*client).down},
}

// arguments are those of one call, as JSON. They go to the desktop as they came, which checks their values. Their types
// are right: the command line makes them, and the arguments of MCP are checked before.
type arguments map[string]json.RawMessage

// get returns an argument, or the zero value if it was left out.
func get[T any](given arguments, name string) T {
	var value T
	if raw, ok := given[name]; ok {
		_ = json.Unmarshal(raw, &value) // of the right type, see above
	}
	return value
}

// answer is what a call gives back. From a desktop it comes as image/PROTOCOL.md says.
type answer struct {
	Text     string   `json:"text"`
	Failed   bool     `json:"failed"`
	Pictures []string `json:"pictures"` // PNG files in base64

	// The viewer, only for view.
	Password string `json:"password"`
	Web      int    `json:"web"`
	Port     int    `json:"port"`
}

// perform carries out a command. An error says what the caller can do, as does the text of an answer that failed.
func (c *client) perform(ctx context.Context, what *command, given arguments) (answer, error) {
	if what.here != nil {
		return what.here(c, ctx, given)
	}
	request := arguments{}
	for name, value := range given {
		if name != "desktop" && name != "save" {
			request[name] = value
		}
	}
	save := get[string](given, "save")
	if save != "" {
		path, err := outputFile(save)
		if err != nil {
			return answer{}, err
		}
		save, request["save"] = path, json.RawMessage("true")
	}
	return c.ask(ctx, get[string](given, "desktop"), what.name, request, save)
}

// fits tells whether a value matches the kind. Numbers are json.Number.
func (k kind) fits(value any) bool {
	switch value := value.(type) {
	case string:
		return k.Type == "string" && (k.Enum == nil || slices.Contains(k.Enum, value))
	case json.Number:
		return k.Type == "integer" && !strings.ContainsAny(value.String(), ".eE")
	case bool:
		return k.Type == "boolean"
	case []any:
		return k.Type == "array" && len(value) >= k.MinItems && (k.MaxItems == 0 || len(value) <= k.MaxItems) &&
			!slices.ContainsFunc(value, func(item any) bool { return !k.Items.fits(item) })
	}
	return false
}

func (k kind) String() string {
	switch {
	case k.Enum != nil:
		return strings.Join(k.Enum, " or ")
	case k.Type != "array":
		return "of type " + k.Type
	case k.Items.Type == "string":
		return "a list of strings"
	case k.Items.Type == "integer":
		return "[x, y]"
	}
	return "a list of [x, y]"
}

// matches tells whether an argument is of the kind of the parameter.
func (p parameter) matches(raw json.RawMessage) bool {
	var value any
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.UseNumber() // tells 5 from 5.0
	return decoder.Decode(&value) == nil && p.kind.fits(value)
}
