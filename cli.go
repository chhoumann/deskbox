package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"os/signal"
	"slices"
	"strconv"
	"strings"
	"syscall"
	"unicode/utf8"
)

const overview = "Private Linux desktops for testing GUI apps. Each one is a Docker container with its own screen,\n" +
	"mouse, keyboard, clipboard and files. Nothing appears on the host.\n" +
	`
  id=$(deskbox up --mount ~/app/dist)       start a desktop; --mount makes a host path visible inside
  deskbox launch $id ~/app/dist/My.AppImage start an app and wait for its window
  deskbox see $id --save shot.png           windows, controls with their x,y, and a screenshot
  deskbox click $id 640 400                 then: type, key, scroll, drag, move, focus
  deskbox down $id                          remove the desktop and everything in it

` +
	"`up` desktops remove themselves after 30 minutes without a deskbox command. `deskbox mcp` serves the\n" +
	"same commands as MCP tools over stdio; its desktops end the moment the client goes away.\n" +
	"Actions report that input was sent, not that the app reacted: check with `see`."

// shellOnly are the commands that are no tools of MCP.
var shellOnly = []command{
	{name: "mcp",
		about: "Serve the commands as MCP tools over stdio. Desktops end when the client disconnects or dies."},
	{name: "build", about: "Build the image of this version on this host, which takes a few minutes."},
}

// usageError is about how a command was written.
type usageError struct{ error }

// show prints what a command says.
func show(text string) error {
	if _, err := fmt.Fprintln(os.Stdout, text); err != nil {
		return fmt.Errorf("could not write the output: %w", err)
	}
	return nil
}

// run carries out what the command line says, which comes without the name of the program.
func run(args []string) error {
	if len(args) == 0 {
		return usageError{fmt.Errorf("Name a command. See: deskbox --help")}
	}
	name, args := args[0], args[1:]
	switch {
	case name == "-h" || name == "--help":
		return show(help())
	case name == "--version":
		return show(version)
	case name == "bridge" && len(args) == 3: // started by view
		return bridge(args[0], args[1], args[2])
	}
	all := slices.Concat(commands, shellOnly)
	i := slices.IndexFunc(all, func(c command) bool { return c.name == name })
	if i < 0 {
		return usageError{fmt.Errorf("No command '%s'. See: deskbox --help", name)}
	}
	what := all[i]
	given, err := what.parse(args)
	if err != nil {
		return usageError{fmt.Errorf("%w. See: deskbox %s --help", err, name)}
	}
	switch {
	case given == nil:
		return show(what.help())
	case name == "mcp":
		// A client may close our stderr. A message there would then end this process, and with it all its desktops.
		signal.Notify(make(chan os.Signal, 1), syscall.SIGPIPE)
		return newServer(os.Stdout).serve(os.Stdin)
	case name == "build":
		return build()
	}
	said, err := (&client{}).perform(context.Background(), &what, given)
	if err != nil {
		return err
	}
	if said.Failed {
		return errors.New(said.Text)
	}
	return show(said.Text)
}

// option is how the shell writes the name of an argument that can be left out.
func (p parameter) option() string { return "--" + strings.ReplaceAll(p.name, "_", "-") }

// isOption tells whether a word is meant as an option. A negative number is not, and neither is a text with spaces that
// starts with a dash.
func isOption(word string) bool {
	_, err := strconv.ParseFloat(word, 64)
	return len(word) > 1 && word[0] == '-' && err != nil && !strings.Contains(word, " ")
}

// parse reads what follows the name of a command. It returns nil if that asks for help.
func (c command) parse(args []string) (arguments, error) {
	given := arguments{}
	var words []string // what is given by its place
	for len(args) > 0 {
		word := args[0]
		if len(words) == 1 && len(c.parameters) > 1 && c.parameters[1].verbatim {
			if word == "--" {
				args = args[1:]
			}
			words = append(words, args...)
			break
		}
		args = args[1:]
		if word == "--" {
			words = append(words, args...)
			break
		}
		if word == "-h" || word == "--help" {
			return nil, nil
		}
		name, value, inline := strings.Cut(word, "=")
		i := slices.IndexFunc(c.parameters, func(p parameter) bool {
			return !p.required && !p.onlyMCP && p.option() == name
		})
		switch {
		case i < 0 && isOption(word):
			return nil, fmt.Errorf("No option %s", name)
		case i < 0:
			words = append(words, word)
			continue
		case c.parameters[i].kind.Type == "boolean":
			if inline {
				return nil, fmt.Errorf("%s takes no value", name)
			}
			given[c.parameters[i].name] = json.RawMessage("true")
			continue
		case !inline && (len(args) == 0 || args[0] == "--" || isOption(args[0])):
			return nil, fmt.Errorf("%s needs a value. If that starts with a dash, write %s=VALUE", name, name)
		case !inline:
			value, args = args[0], args[1:]
		}
		parameter := c.parameters[i]
		values := []string{value}
		if parameter.kind.Type == "array" { // given once for each item
			values = append(get[[]string](given, parameter.name), value)
		}
		read, err := parameter.read(values)
		if err != nil {
			return nil, err
		}
		given[parameter.name] = read
	}
	for _, parameter := range c.parameters {
		if !parameter.required {
			continue
		}
		count := 1
		if parameter.kind.Type == "array" {
			count = max(1, parameter.kind.MaxItems)
			if parameter.kind.MaxItems == 0 {
				count = max(1, len(words)) // all that are left
			}
		}
		if len(words) < count {
			return nil, fmt.Errorf("Missing %s", parameter.label())
		}
		read, err := parameter.read(words[:count])
		if err != nil {
			return nil, err
		}
		given[parameter.name], words = read, words[count:]
	}
	if len(words) > 0 {
		return nil, fmt.Errorf("Unexpected argument %s", words[0])
	}
	return given, nil
}

// read makes JSON of the words that are given for an argument.
func (p parameter) read(words []string) (json.RawMessage, error) {
	var value any = words
	switch {
	case slices.ContainsFunc(words, func(word string) bool { return !utf8.ValidString(word) }):
		return nil, fmt.Errorf("%s is not UTF-8 text", p.label())
	case p.kind.Type == "integer" || p.kind.Type == "array" && p.kind.Items.Type != "string":
		numbers := []int{}
		for _, word := range words {
			n, err := strconv.Atoi(word)
			if err != nil {
				return nil, fmt.Errorf("%s must be a whole number, not '%s'", p.label(), word)
			}
			numbers = append(numbers, n)
		}
		value = numbers
		if p.kind.Type == "integer" {
			value = numbers[0]
		} else if p.kind.Items.Type == "array" {
			if len(numbers)%2 != 0 {
				return nil, fmt.Errorf("Each point needs an x and a y. Nothing was sent")
			}
			value = slices.Collect(slices.Chunk(numbers, 2))
		}
	case p.kind.Type == "string":
		value = words[0]
		if p.kind.Enum != nil && !slices.Contains(p.kind.Enum, words[0]) {
			return nil, fmt.Errorf("%s must be %s, not '%s'", p.label(), p.kind, words[0])
		}
	}
	return json.Marshal(value)
}

// label is how an error names an argument.
func (p parameter) label() string {
	if p.required {
		return strings.TrimSuffix(p.placeholder(), " ...")
	}
	return p.option()
}

// placeholder is how the help shows an argument.
func (p parameter) placeholder() string {
	switch {
	case !p.required && p.kind.Type == "boolean":
		return p.option()
	case !p.required && p.kind.Enum != nil:
		return p.option() + " " + strings.Join(p.kind.Enum, "|")
	case !p.required && p.kind.Type == "integer":
		return p.option() + " N"
	case !p.required:
		return p.option() + " " + strings.ToUpper(p.name)
	case p.kind.Type != "array":
		return strings.ToUpper(p.name)
	case p.kind.Items.Type == "integer":
		return "X Y"
	case p.kind.Items.Type == "array":
		return "X Y X Y ..."
	}
	return strings.ToUpper(p.name) + " ..."
}

func help() string {
	var out strings.Builder
	fmt.Fprintf(&out, "Usage: deskbox COMMAND ...\n\n%s\n\nCommands:\n", overview)
	for _, command := range slices.Concat(commands, shellOnly) {
		summary, _, _ := strings.Cut(strings.ReplaceAll(command.about, "\n", " ")+" ", ". ")
		fmt.Fprintf(&out, "  %-8s %s\n", command.name, summary)
	}
	fmt.Fprint(&out, "\ndeskbox COMMAND --help has the options of a command. deskbox --version prints the version.")
	return out.String()
}

func (c command) help() string {
	var out, places, options strings.Builder
	fmt.Fprintf(&out, "Usage: deskbox %s", c.name)
	for _, parameter := range c.parameters {
		line := strings.TrimRight(fmt.Sprintf("  %-26s %s", parameter.placeholder(), parameter.about), " ") + "\n"
		switch {
		case parameter.required:
			fmt.Fprint(&out, " ", parameter.placeholder())
			fmt.Fprint(&places, line)
		case !parameter.onlyMCP:
			fmt.Fprint(&options, line)
		}
	}
	if options.Len() > 0 {
		fmt.Fprint(&out, " [OPTIONS]")
	}
	fmt.Fprintf(&out, "\n\n%s\n", c.about)
	if places.Len() > 0 {
		fmt.Fprintf(&out, "\nArguments:\n%s", places.String())
	}
	if options.Len() > 0 {
		fmt.Fprintf(&out, "\nOptions:\n%s", options.String())
	}
	return strings.TrimSuffix(out.String(), "\n")
}
