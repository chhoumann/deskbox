package main

import (
	"encoding/json"
	"errors"
	"slices"
	"strings"
	"testing"
)

func commandNamed(t *testing.T, name string) command {
	t.Helper()
	i := slices.IndexFunc(commands, func(c command) bool { return c.name == name })
	if i < 0 {
		t.Fatalf("no command %s", name)
	}
	return commands[i]
}

func TestTheCommandLineIsRead(t *testing.T) {
	const noValue = "--save needs a value. If that starts with a dash, write --save=VALUE"
	for line, want := range map[string]string{
		"see|x|--save|a.png|--still":              `{"desktop":"x","save":"a.png","still":true}`,
		"see|--save=a=b.png|x":                    `{"desktop":"x","save":"a=b.png"}`,
		"see|x|--wait-seconds|5|--wait=--all":     `{"desktop":"x","wait":"--all","wait_seconds":5}`,
		"see|x|--wait|- a list":                   `{"desktop":"x","wait":"- a list"}`,
		"see|x|--wait|":                           `{"desktop":"x","wait":""}`,
		"click|x|-5|7|--hold|ctrl|--hold=alt":     `{"at":[-5,7],"desktop":"x","hold":["ctrl","alt"]}`,
		"click|x|--button|right|1|2|--count|2":    `{"at":[1,2],"button":"right","count":2,"desktop":"x"}`,
		"scroll|x|1|2|--amount|-3":                `{"amount":-3,"at":[1,2],"desktop":"x"}`,
		"type|x|- a list":                         `{"desktop":"x","text":"- a list"}`,
		"type|x|--|-x":                            `{"desktop":"x","text":"-x"}`,
		"type|x|-":                                `{"desktop":"x","text":"-"}`,
		"type|x|-1.5":                             `{"desktop":"x","text":"-1.5"}`,
		"key|x|ctrl+a|Delete|--hold-ms|20|Return": `{"desktop":"x","hold_ms":20,"keys":["ctrl+a","Delete","Return"]}`,
		"drag|x|1|2|3|4|5|6":                      `{"desktop":"x","points":[[1,2],[3,4],[5,6]]}`,
		"exec|x|ls|--all|--|-h":                   `{"command":["ls","--all","--","-h"],"desktop":"x"}`,
		"exec|x|--|--help":                        `{"command":["--help"],"desktop":"x"}`,
		"exec|x|--help":                           `{"command":["--help"],"desktop":"x"}`,
		"exec|--|x|ls|-l":                         `{"command":["ls","-l"],"desktop":"x"}`,
		"up|--mount|/a:rw|--network|--mount|/b":   `{"mount":["/a:rw","/b"],"network":true}`,
		"list":                                    `{}`,
		"see|x|--help":                            `null`,
		"exec|-h":                                 `null`,
		"see|x|--full":                            "No option --full",
		"see|x|--sav=a":                           "No option --sav",
		"see|x|--still=yes":                       "--still takes no value",
		"see|x|--save|--still":                    noValue,
		"see|x|--save":                            noValue,
		"see|x|--window|w":                        "--window must be a whole number, not 'w'",
		"type|x|-x":                               "No option -x",
		"type|x|a|b":                              "Unexpected argument b",
		"type|x|a\xff":                            "TEXT is not UTF-8 text",
		"click|x|5":                               "Missing X Y",
		"click|x|5|y":                             "X Y must be a whole number, not 'y'",
		"click|x|5|5|--button|up":                 "--button must be left or right or middle, not 'up'",
		"drag|x|1|2|3":                            "Each point needs an x and a y. Nothing was sent",
		"key|x":                                   "Missing KEYS",
		"exec|x":                                  "Missing COMMAND",
		"down":                                    "Missing DESKTOP",
	} {
		words := strings.Split(line, "|")
		given, err := commandNamed(t, words[0]).parse(words[1:])
		got, broken := json.Marshal(given)
		if err != nil {
			got = []byte(err.Error())
		}
		if broken != nil || string(got) != want {
			t.Errorf("%s\n got %s\nwant %s", line, got, want)
		}
	}
}

func TestWrongUsageHasACodeOfItsOwn(t *testing.T) {
	for _, args := range [][]string{{}, {"nosuch"}, {"see"}, {"mcp", "x"}, {"bridge"}} {
		if _, usage := errors.AsType[usageError](run(args)); !usage {
			t.Errorf("%v is taken", args)
		}
	}
}

func TestTheHelpHasEveryArgumentThatTheShellTakes(t *testing.T) {
	for _, command := range commands {
		if !strings.Contains(help(), "\n  "+command.name+" ") {
			t.Errorf("no %s in the overview", command.name)
		}
		for _, parameter := range command.parameters {
			line := "\n  " + parameter.placeholder() + " "
			if strings.Contains(command.help(), line) == parameter.onlyMCP {
				t.Errorf("%s: %s", command.name, parameter.placeholder())
			}
		}
	}
}
