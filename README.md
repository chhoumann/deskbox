<p>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/hero-dark.png">
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/hero-light.png">
  <img alt="deskbox - Private Linux desktops for coding agents to test any GUI app. A terminal session with deskbox commands beside the Inkscape window they control. The x y in the commands match the marked points in the window." src="docs/assets/hero-light.png" width="100%">
</picture>
</p>

deskbox gives a coding agent a Linux desktop of its own to test GUI apps in. The agent launches an app, reads the screen, clicks, types, drags and records a video, and a person can watch. Each desktop is a Docker container with its own screen, mouse, keyboard, clipboard and files. Nothing appears on the host, and nothing is left behind.

It works with Electron, GTK, Qt and OpenGL apps, native file dialogs and WebGL games, from the shell or as an MCP server. For ordinary web pages, a browser automation tool is the better choice.

## Demo

<!-- To use GitHub's video player, drop the MP4 into a comment or the README editor on github.com and put the user-attachments link it gives you on a line of its own, in place of this picture. -->
<p>
<picture>
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/assets/demo-still.png">
  <img alt="A scripted deskbox session. It draws a logo in Inkscape, saves it through the file dialog, opens the file in Blender and turns it into a 3D object." src="docs/assets/demo.webp" width="100%">
</picture>
</p>

A script runs these commands, not a live agent. Every command and result is real. Waits and some setup steps are cut.

- **Inkscape** lists its controls, so the rectangle tool and the Save button are clicked at the `x y` that `see` prints for them. The file goes through the app's own GTK dialog.
- **Blender** lists none, so everything there is done by pixel and keyboard shortcut.

## Quickstart

You need Docker 25 or newer that your user can run, and 1.5 GB of disk, on Linux (x86_64 or arm64) or on a Mac with Apple Silicon and OrbStack. Rootless Docker works in part. For it and for other systems, see [Platforms](#platforms).

If you have 0.4.3 or earlier, first run `uv tool uninstall deskbox` or `pipx uninstall deskbox`, and start the MCP server with `deskbox mcp` where you used `uvx`.

Install the `deskbox` command with [Homebrew](https://brew.sh):

```sh
brew install chhoumann/tap/deskbox
```

Or put it in a folder on your `PATH`, here `~/.local/bin`. It is one file that needs nothing else:

```sh
mkdir -p ~/.local/bin
curl -fL "https://github.com/chhoumann/deskbox/releases/latest/download/deskbox-$(uname -s)-$(uname -m).tar.gz" |
  tar xz -C ~/.local/bin deskbox
```

To check a file from the [releases](https://github.com/chhoumann/deskbox/releases): `gh attestation verify FILE --repo chhoumann/deskbox`.

### From the shell

```sh
id=$(deskbox up --mount ~/app/dist)          # the app's folder: same path inside, read-only
deskbox launch "$id" ~/app/dist/My.AppImage  # waits for the window
deskbox see "$id" --save shot.png            # windows, controls with x y, a screenshot
deskbox click "$id" 804 480
deskbox see "$id" --wait "Open folder"       # waits until that text is on screen
deskbox type "$id" "some text"
deskbox key "$id" Return
deskbox down "$id"
```

The first `up` downloads the [image](#the-image), about 330 MB. `deskbox --help` lists every command, and `deskbox COMMAND --help` its options.

### As an MCP server

The same commands as tools, over stdio. `see` returns the screenshot as an image. After the first it shows only the parts that changed, with their place on the screen, or the whole again when most of it changed. `full` always shows the whole. Run `deskbox up` once in a shell first, so that the download does not run into your client's time limit for a tool call.

```sh
claude mcp add --scope user deskbox -- deskbox mcp     # Claude Code
codex mcp add deskbox -- deskbox mcp                   # Codex
```

Other clients take the command `deskbox` with the argument `mcp`. A client with one desktop can leave out its id, and gives points as `[x, y]`. For agents that use the shell instead, [skills/deskbox](skills/deskbox/SKILL.md) is a skill that explains the commands.

## When to use it

| | deskbox | Browser automation, such as Playwright | `xdotool` on your own X11 screen |
|:---|:---|:---|:---|
| **Drives** | X11 desktop apps | Web pages | X11 desktop apps |
| **Finds controls by** | Accessibility tree, with the `x y` to click | DOM and accessibility tree | Window name or class, not controls |
| **Native file dialogs** | Yes, with real input | Sets the file without the dialog | Yes, with real input |
| **Your mouse and keyboard** | Stay yours | Stay yours | Are the ones it moves |
| **Keeps the app from your files** | Container, only mounted folders | Depends on the browser's sandbox | No |
| **Screenshots and video** | Built in | Built in | Need other tools |
| **Runs on** | Linux on x86_64 and arm64, macOS on Apple Silicon | Linux, macOS, Windows | Any X11 session |

## Good to know

**Only touch desktops you started.** Several agents can share a host, and `deskbox list` shows all of their desktops.

### Read the screen

- **`see` prints `@ x y` for each control in view.** Pass those numbers to `click`. They are also pixels of the 1280x800 screenshot, so you can click things that have no control: canvases, games, and the native file dialogs of Electron apps. `--find TEXT` also searches controls that are not in view, and `--all` lists them.
- **Look after you act.** An action reports that input was sent, not that the app reacted. Run `see` again, and check the result in the app's files where you can. While an app starts it can show one screen briefly and then another, so wait for text that only the screen you want has.
- **Trust the screenshot for state.** Some apps report switches and boxes wrongly or not at all: Obsidian's own toggles say `checked=false` while they are on. Chromium and Electron apps do not report the values of dropdowns, nor of editors that keep each line in a block of its own. The lines of these are listed below the editor.
- **To let something load or settle,** use `see "$id" --still`. It returns soon after the screen has reacted to your last input and come to rest, instead of after a guessed time. More in [Wait](#wait).
- **The text of a canvas** can be long, so `see` shows only its end, after "...". `--find` shows all of it.
- **`--wait` can miss short messages.** It reads the screen about once a second in a large app. Wait for what stays, such as the new window title, or check the saved file.

### Wait

Three ways, and the first that fits is the best:

| Wait for | With | In a script |
|:---|:---|:---|
| A text or a window that you know will come | `see "$id" --wait "Export done"` | `wait_for("Export done")` |
| The end of whatever your last input started | `see "$id" --still` | `still()` |
| A fixed time | `see "$id" --wait-seconds 5` | `sleep(5)` |

`--still` compares the screen with the one just before your last input. Its first line, and the `state` that `still()` returns, say what it saw:

- **Settled:** the screen has changed since your last input, has been still for 0.8 s, and the apps are idle. Something small can go on moving in one place, and the line then says where.
- **Unchanged:** 2 s after your last input nothing has changed, or only something small or the row under the pointer, such as a button that lit up. The input may have missed, or its effect comes later.
- **Busy:** nothing has moved for 4 s, but an app is still computing. After starting a render or an export, repeat the wait until it says something else: `while still(seconds=60)["state"] in ("busy", "timeout"): pass`. Use this loop only for something that ends: any program that steadily uses about 0.08 of a CPU or more, such as a video, an animation or a recorder that you started yourself, keeps the answer at busy even if nothing moves. With one of those running, wait for a text or a window instead. `deskbox record` does not count.
- **Timeout:** it did not settle within 10 s. Set another limit with `--wait-seconds`, or `still(seconds=60)`.

It takes about a second even if the app reacts at once, so it replaces guessed pauses of a second or more, not shorter ones. A text cursor, a clock or a small spinner does not hold it up, and does not count as the effect of your input. A progress bar holds it up while it grows by at least 25 pixels a second. A slower one looks like a clock, so look at the place that the line names, or raise `--quiet-ms`. A bar that starts over in the same place, such as one for each file, is waited for only the first time, and an animated bar wider than about 400 pixels always runs into the timeout. Something small that moves along makes the wait about a second longer. A page on which many numbers change at different places, such as a monitor, can hold it up until the timeout.

**A still screen does not prove that a load is finished.** An app that waits for a server or a timer, with nothing moving and nothing to compute, looks the same as one that is done. In tests, answers that started up to 1.9 s late and pauses up to 0.7 s were waited out, and longer pauses often not. A late answer is missed if anything larger than a button changes first: a menu or a dialog that closes, or text that you typed. After those, and if a load can pause, wait for a text or a window that only the result has. `--quiet-ms 2500`, or `still(quiet=2.5)`, waits out pauses that are shorter than that.

### Control the app

- **Hold a key** with `deskbox key "$id" w --hold-ms 1500`, for games and press-and-hold controls. Other input waits until the key is up. To click while it is down, use `key_down` in a script.
- **Draw a curve** by giving `drag` more points: `deskbox drag "$id" 100 300 140 260 200 250 260 290` is one stroke through all four.
- **Fast or repetitive work:** `deskbox script "$id" "$(cat play.py)"` runs a small Python script in the desktop, for games, moving targets and long forms. It has only the functions that `deskbox script --help` lists, and no files, processes or network. It ends when you stop the command.
- **Helpers:** a function that a script defines can be used by all later scripts in the same desktop, together with the constants it uses, such as `FOLDER = "/tmp/out"`: what the script sets once, outside functions, to a plain value. Each function keeps its own. It stays even if its script fails or is stopped. Defining it again replaces it. Other variables do not stay. A function with a decorator, computed default values or the name of a built-in one does not either, and a note in the output says so.
- **Fill a text field** with `fill_field(point, text)` in a script. It clicks the field, replaces what it holds, and reads it back.
  - It returns `True` if the app confirms the text. If the field holds something else, the script stops.
  - It returns `False` if the app does not describe itself to assistive programs, such as Blender and GIMP, or if the field is a web editor with a block for each line. The script's output then names the field for you to check.
  - It types nothing, and the script stops, if the click did not put the keyboard in a text field at that point, if the text has a tab, or if it has a line break and the field is not known to take several lines. A tab would go to the next field, and Return can send off a form.
  - A few fields are refused although they have the keyboard, such as the name in the native file dialogs of Electron apps, which do not describe their fields. Use `click`, `key` and `type` there.
  - Many apps take over a value only after Tab or Return, which you send yourself.
  - Of a password field it checks the length only, and no error quotes a line of a script that uses `fill_field`. GTK 4 apps do not always tell that a field is for passwords. `see` lists the text of such a field, and `fill_field` names it if it is not the one you gave.
  - It takes about a quarter of a second. A refusal takes 2 seconds, and longer in a page with thousands of elements.
- **Restart an app** by closing it and running `launch` again. Its settings stay until the desktop ends.
- **Record a video** with `deskbox record "$id"`, then `deskbox record "$id" --save run.mp4` to stop.

### Files, clipboard and network

- **Files:** only the paths given to `--mount` are visible, read-only unless you add `:rw`. The home directory inside is empty and disappears with the desktop. `exec` runs a command inside for as long as you wait for it, for example `deskbox exec "$id" cat /home/agent/.config/app/settings.json`. To copy a file out: `docker cp "deskbox-$id:/home/agent/drawing.svg" .`
- **Clipboard:** `deskbox exec "$id" xclip -o -selection clipboard` reads it. Use `ctrl+c` and `ctrl+v` in the app to fill and paste it.
- **Network:** none by default. `up --network` gives internet access, and more: see [Isolation and security](#isolation-and-security).

### File dialogs

<p>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/save-dialog-dark.png">
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/save-dialog-light.png">
  <img alt="Inkscape's native GTK save dialog in a desktop. Four controls are marked with the x y that see prints: the name at 667 47, a file at 521 525, the file type at 558 711 and the Save button at 1230 772." src="docs/assets/save-dialog-light.png" width="100%">
</picture>
</p>

The numbers are what `see` prints for this dialog, for example `push button "Save"  @ 1230 772`.

- **Open, in GTK 3 and Electron apps:** press `ctrl+l`, type the full path, then click the Open button. `Return` can be swallowed by the path completion.
- **Save:** press `ctrl+a` first, because only the name without its extension is selected. Type the full path, then click the Save button.
- **Open, in GTK 4 apps:** paste the path, then press `Return`. The completion garbles a path that is typed, and the Open button ignores the path. If the dialog is still open, press `Return` again.

  ```sh
  deskbox exec "$id" sh -c 'printf %s "$1" | xclip -selection clipboard' \
    sh "$HOME/app/dist/file.txt"
  deskbox key "$id" ctrl+l ctrl+v
  deskbox key "$id" Return
  ```

### Let a person watch

`deskbox view "$id"` prints a link to watch the desktop live in a browser. It is read-only. `--control` gives the viewer the mouse and keyboard.

The link opens only on the host itself, because the viewer listens on 127.0.0.1. To open links from other devices, set `DESKBOX_VIEW_ADDRESS` to an address of the host that they can reach, such as its Tailscale address:

```sh
export DESKBOX_VIEW_ADDRESS=$(tailscale ip -4)
```

An MCP server gets it from its client's configuration, for example with `claude mcp add --env` or `codex mcp add --env`. The link is plain HTTP and works for anyone who has it and reaches the address, so choose a private network. Each link has a port of its own, which the host's firewall must let through.

### A browser in a desktop

This is for things browser automation cannot reach, such as native file dialogs or a WebGL game played with real keys. The image has no browser. Mount one, for example the one Playwright installs:

```sh
chrome=$(ls -d ~/.cache/ms-playwright/chromium-*/chrome-linux64 | tail -1)
id=$(deskbox up --mount "$chrome" --mount ~/app/dist)
deskbox launch "$id" "$chrome/chrome" --no-sandbox --use-angle=gl --ignore-gpu-blocklist \
  --no-first-run --no-default-browser-check "file://$HOME/app/dist/index.html"
```

`--use-angle=gl --ignore-gpu-blocklist` turn on WebGL. Without them such pages stay blank and show no error. The last two flags skip the first-run screens. Add `--network` to `up` for a page on the internet.

### When a desktop ends

- **Shell:** after `down`, or 30 minutes after the last deskbox command for it. A running `exec` and a person watching through `view` count as use. A viewer whose machine vanishes stops counting after about two minutes. A recording does not count.
- **MCP:** as soon as the client disconnects or dies, even by SIGKILL.

The container is the only thing that holds the desktop. When its main process ends, the kernel ends everything inside, so there is no cleanup job that could kill the wrong process.

## How it works

<p>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/architecture-dark.png">
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/architecture-light.png">
  <img alt="On your machine, a coding agent calls deskbox, which runs Docker. Each desktop is one container. Inside it, Cua Driver sends input to your app on an Xvfb screen of 1280x800 and reads the app's controls through AT-SPI. Openbox manages the windows, ffmpeg records, and x11vnc with noVNC shows the screen on 127.0.0.1. Only mounted folders are visible inside." src="docs/assets/architecture-light.png" width="100%">
</picture>
</p>

`deskbox` has two halves. The command on your machine is one Go program without dependencies. It runs `docker`, never the Docker socket, and serves the shell and MCP. Everything that reads or changes a desktop is done by a program in the image, with one `docker exec` for each action. That program calls [Cua Driver](https://github.com/trycua/cua), which reads the accessibility tree and sends real pointer and keyboard events. [PROTOCOL.md](image/PROTOCOL.md) describes what the two halves say to each other. The rest are Ubuntu packages, among them Xvfb, Openbox, D-Bus, AT-SPI, ffmpeg and x11vnc, plus noVNC and websockify for the viewer.

Every download of the image is pinned: the base image by digest, Ubuntu packages by snapshot date, the others by SHA-256.

## The image

Each version of deskbox uses the image with the same version. `up` takes `deskbox:VERSION` if this host has it, and otherwise downloads `ghcr.io/chhoumann/deskbox:VERSION`.

The image has the usual libraries for GTK, Qt, Electron and OpenGL apps, and git. For an app that needs more, build an image from these two lines and pass it with `up --image NAME`:

```dockerfile
FROM ghcr.io/chhoumann/deskbox:0.5.1
RUN apt-get update && apt-get install -y --no-install-recommends inkscape
```

To build the deskbox image yourself, run `deskbox build`, which takes a few minutes. The program has all files that this needs, so it needs no checkout. Then use `FROM deskbox:0.5.1` in your own.

After each update of deskbox, build your own images again from the new version. `up` refuses an image of another version.

## Platforms

- **Linux on x86_64 and arm64.** The tests run on both for every change, on Ubuntu. The image has the same name on both, and Docker downloads the one for your processor. Your app has to be built for that processor too.
- **At least 4 CPUs.** Docker refuses to start a desktop with fewer. On macOS its virtual machine needs them, and Colima starts with 2: `colima start --cpu 4 --memory 8`.
- **Rootless Docker** starts desktops, but there the user in the desktop is not you on the host: apps cannot write to `:rw` mounts, and cannot read folders that only you may read.
- **macOS works on Apple Silicon with OrbStack.** That was tried by hand, on macOS 27. For every change the program is installed on macOS and its unit tests run, but no desktop is opened. Docker Desktop, Colima, Intel Macs and older versions of macOS are not tried. The desktop is Linux there too, so your app has to be a Linux build for arm64. `--mount` can show only folders that Docker's virtual machine shares, which is your home directory by default in Colima.
- **Windows** is not supported. deskbox needs a Unix system, so only WSL 2 is an option, and it is not tested.

## Isolation and security

deskbox keeps an app you are testing away from your files, your screen and other desktops. It is not made to contain hostile software: containers share the host's kernel.

- **Container:** no capabilities, `no-new-privileges`, Docker's default seccomp profile, its AppArmor profile where the host uses AppArmor, your own user id, 4 GB of memory, 4 CPUs.
- **Scripts:** a script is checked before it runs and gets only the functions listed in its help. That limits what a mistaken script can do. The container is the boundary, for scripts as for apps, and a script can do what a person at the keyboard can.
- **Mounts:** the container has no Docker socket and nothing of your home directory. `up` refuses to mount your home directory and its parents, `/tmp`, a socket, anything under `/proc`, `/sys`, `/dev` and `/run`, the system folders of macOS, and folders that the desktop needs itself, such as `/etc` and `/usr`. It accepts everything else, including folders with secrets such as `~/.ssh`, so mount only what the app needs. A socket inside a folder that you do mount can be used from inside, even without network.
- **The mount check has a gap.** If another process replaces the folder with a link between the check and the start of the container, Docker mounts what the link points to. Do not mount a folder whose parent can be written to by something you do not trust, such as an app in a desktop with a `:rw` mount.
- **`--network`** uses Docker's default bridge. Besides the internet it reaches other desktops with network, and services on the host that its firewall lets containers reach.
- **The sandbox of Chromium and Electron is off** (`ELECTRON_DISABLE_SANDBOX=1`; pass `--no-sandbox` to Chrome or Chromium yourself). It needs user namespaces, which the container does not allow. The container is the boundary instead: a page that takes over the renderer gets what the app could already reach, meaning the mounted folders and, with `--network`, the internet. That is fine for testing your own apps. Do not browse untrusted sites with `--network` and a writable mount.
- **Viewer:** it listens on 127.0.0.1 unless you [choose another address](#let-a-person-watch). The link holds a random password, which gives access to anyone who has the link. Read-only is enforced by the VNC server, not by the page.
- **Telemetry:** deskbox sends none. Cua Driver reports usage by default, and the image turns that and its update check off.

## Limits

**Display**

- X11 only. Apps that support only Wayland do not run.
- Software rendering, no GPU and no sound.
- One screen of 1280x800.

**Speed**

- `up` takes about 0.6 s once the image is on the host, measured on a 16-thread machine.
- `still()` took 1.3 s on average and 1.2 s in the median, measured from the input in 121 waits in 10 desktop apps and a browser. The times in [Wait](#wait) come from 164 other recorded reactions of such apps.
- `see` takes about 0.3 to 0.4 s in most apps, also in those that expose no controls, and 0.6 to 1 s in large ones such as Inkscape or a long web form.

**Edge cases**

- A window with more than about 5000 controls, such as a spreadsheet, is not listed completely. `see` says so.
- The context menus of Qt and GTK 4 apps expose no entries. Click them by pixel.
- It is not always clear which window of an app the controls belong to. `see` can then list those of another window or of both. This concerns windows in nearly the same place while a menu is open, or if one has no title or no controls of its own, and an app that is busy or scales itself. A window that moves at that moment can miss its controls. Use the screenshot there, or look again when the app is at rest.
- `exec` output and saved recordings are read into memory, in the desktop and on the host, without a size limit. `exec` returns text only and exits with 1 when the command fails.
- If Cua Driver crashes inside a desktop, start a new one with `down` and `up`.
- If the Docker client is killed in the first moments of `up`, a container in state "Created" can stay behind. It uses no CPU or memory, `list` does not show it, and `docker rm` with its name removes it.

## Contributing

Issues and pull requests are welcome. Please open an issue before a large change. The aim is to stay small, on both sides of [the boundary](image/PROTOCOL.md), and without dependencies.

```sh
git clone https://github.com/chhoumann/deskbox && cd deskbox
CGO_ENABLED=0 go build && ./deskbox build
golangci-lint run && go test -race ./...    # the program
uvx ruff check && uvx mypy && uvx vulture   # the Python in the image
python3 -m tests.side_by_side               # about three minutes, with real desktops
```

You need Go, [golangci-lint](https://golangci-lint.run) and, for the Python, uv. The tests with real desktops use `./deskbox` as a user does, and remove only the desktops they start. To run one class, use `python3 -m unittest -v tests.test_deskbox.Screen`. A change to anything in [the image](image), which has most of the code, needs both builds again.

[bench](bench/README.md) measures what an agent gets done on a desktop, with six long tasks in real programs, and compares versions of deskbox.

Each command is defined once, in [commands.go](commands.go). The command line and the MCP tools both come from there.

To update the software in the image, change its pinned lines in [the Dockerfile](image/Dockerfile) and the [third-party notices](image/THIRD_PARTY_NOTICES.md). For Cua Driver, run [scripts/cua-notices](scripts/cua-notices) again.

To release:

1. Raise `DESKBOX_VERSION` in [the Dockerfile](image/Dockerfile), where the program has its version from too, and the version in this file.
2. When CI has passed on main, push a tag whose message is `deskbox VERSION`, an empty line and the release notes. [A workflow](.github/workflows/release.yml) tests the image and publishes it, and then the program.

   ```sh
   git fetch origin && git tag -a vVERSION --cleanup=whitespace -F notes.md origin/main && git push origin vVERSION
   ```
3. In a branch of [the tap](https://github.com/chhoumann/homebrew-tap), take over the formula, which has the new checksums, and open a pull request:

   ```sh
   gh release download --repo chhoumann/deskbox --pattern deskbox.rb --dir Formula --clobber
   ```
4. When that is merged, raise the version at the foot of [the website](website/src/index.html) and deploy it: `cd website && pnpm check && pnpm dlx wrangler deploy`.

## License

[MIT](LICENSE). The software in the image has [its own licenses](image/THIRD_PARTY_NOTICES.md).
