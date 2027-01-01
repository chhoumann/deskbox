# Between deskbox and a desktop

`deskbox` on the host starts containers and offers the commands. Everything that reads or changes a desktop is done by one program in the image, `inside`. This page is all that the host has to know about it.

## A call

One call of a tool is one process:

```sh
docker exec -i deskbox-ID inside VERSION
```

1. The host writes the request to stdin, as one line of JSON, and leaves stdin open.
2. It reads stdout to its end. The first line is the answer, in JSON. Bytes after it are a file.
3. It waits for the process to exit with 0.

**To cancel,** close stdin before the answer is there. The work ends at once with everything that it started, keys and mouse buttons that it held down are released, and the process exits with 1 and no answer. The same happens when the host's process dies, because that closes the pipe too. Only what has a session of its own goes on: an app that `launch` started, or a program that a command of `exec` started with `setsid`. If such a program writes to the output of the command, its next write ends it, because nobody reads that any more. Start it with `>/dev/null 2>&1` to keep it.

**Another exit code than 0** means that there is no answer. Either the desktop has ended, or it is from another version: `inside` works only for the `VERSION` that built its image, and images before 0.5.0 do not have it. `docker ps` tells which, by the name `deskbox-ID` and the label `deskbox.version`. Otherwise stderr says what is wrong, for example that the screen has crashed, or that the request was not one line of JSON with a `tool` and `arguments`.

Calls for one desktop may overlap. Each `click`, `type`, `key`, `scroll`, `drag`, `move` and `focus` is done as a whole, and one of another call waits until it is over. For `key` that includes the time that the keys are held down. In a script each input is a whole of its own, also `fill_field`, and those of other calls can come between them. Time that a script waits for its turn counts towards its `seconds`. A call that is over or cancelled waits for nobody.

## Request

```json
{"tool": "click", "arguments": {"at": [640, 400], "count": 2}, "client": "5f3a9c01", "lost": false}
```

- `tool` and `arguments` are those of the MCP tool, for `launch`, `see`, `click`, `type`, `key`, `scroll`, `drag`, `move`, `focus`, `script` and `exec`. Leave out `desktop`, and every argument that the caller left out: `inside` has the defaults. The host checks the types, and `inside` the values. For an unknown tool or argument, or one that is missing, the answer has `failed`, and a text for whoever writes the host, such as `TypeError: click() got an unexpected keyword argument 'colour'`. A wrong type is not always noticed: `"keys": "abc"` presses three keys.
- `client` is optional, a name of letters and digits that the host makes up for whoever looks at the pictures, and keeps. With it, `see` and `script` return pictures of what changed since the last answer to the same name.
- `lost` is optional. It is true in the first request after an answer that did not reach this client, because the call was cancelled, for example. The next pictures then show the whole screen.

Three tools have other arguments than their MCP tool:

| Tool | Arguments | Answer |
|:---|:---|:---|
| `see` | `save`: true if the host wants the screenshot as a file | The file is a PNG of the whole screen, also if the call failed because `wait` ran out |
| `record` | None to start. `save`: true to stop | The file is the MP4 |
| | `saved`: true, once the host has written the file. Until then `save` can be repeated | |
| `view` | `control`: whether the viewer may use mouse and keyboard | `password`, `web` and `port` beside `text`, which is empty: see [below](#the-viewer) |
| | `port`: the port on the host that leads to the viewer | |

## Answer

```json
{"text": "Sent left click x2 at 640,400", "failed": false, "pictures": []}
```

- `text` is for the caller, as it is. If `failed` is true it says what went wrong, and what to do.
- `pictures` are PNG files in base64, to show in this order after the text. There can be some if the call failed too.

`exec` gives the command an empty stdin, and its output and errors come back as one text, in the order in which they were written, without the line breaks at the end. If its exit code is not 0, `failed` is true and the text ends with `(exit code N)`. That is the only place that has the code. The answer comes when the command has ended and its output is closed, or 2 seconds after its end at the latest, or once 64 MB were written after its end. Programs that still hold the output open go on, and what they write from then on is thrown away. One that is started with `>/dev/null 2>&1` does not delay the answer.

## The viewer

`view` starts it in the desktop, or finds it running. The desktop has no network, so the host listens on a port of its own and connects each visitor with `docker exec -i deskbox-ID socat - TCP:127.0.0.1:WEB`, where `WEB` is `web` from the answer. It then calls `view` again with that `port`. Later answers have it, so that the next `view` can use the same port, and 0 if there was none. It is kept in the desktop because both end together.

```json
{"text": "", "failed": false, "pictures": [], "password": "1f7f6c63", "web": 6080, "port": 0}
```

The link for the person is `http://HOST:PORT/vnc.html#autoconnect=1&resize=scale&password=PASSWORD`, and ends with `&view_only=1` if they may only watch. `PORT` is the one on the host. The password stands behind the `#`, so that it reaches no log.

## The container

- `docker run --init IMAGE lease SECONDS` starts a desktop that ends when nobody has used it for that long. Every call counts, for as long as it runs, and so does a person who watches.
- `docker run --init -i IMAGE held` starts one that ends when its stdin closes.
- It is ready for calls as soon as the file `/tmp/ready` exists.

A desktop relies on these options of `docker run`:

- `--init`, to clear away the programs that ended after the one that started them.
- `--shm-size`, larger than Docker's 64 MB: `/dev/shm` holds screens of 4 MB each, and browsers use it for their pages. `deskbox` gives it the same limit as the memory, which it counts towards.
- `--user UID:GID`, for mounts that the app writes to. Any user works.
- `--name deskbox-ID` and `--label deskbox`, by which the host finds it again.

It needs no network, no capabilities (`--cap-drop ALL`) and no new privileges.

## What is kept between calls

All of it is in the desktop, and gone with it: the last screen that each client saw, the screen before the last input, the functions that scripts defined, a running recording, and the viewer. The host keeps only the names of its desktops, its `client` name, and from which desktops an answer was `lost`.
