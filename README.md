# deskbox

Private Linux desktops in which coding agents test GUI apps. An agent opens one, launches an app, reads the screen, clicks, types, drags and records a video, and a person can watch. Each desktop is a Docker container with its own screen, mouse, keyboard, clipboard and files. Nothing appears on the host, and nothing is left behind.

It works with Electron, GTK, Qt and OpenGL apps, native file dialogs and WebGL games. For ordinary web pages, a browser automation tool is the better choice.

## Quickstart

You need Linux on x86_64, Docker 25 or newer that your user can run, Python 3.10 or newer, and 1.5 GB of disk. Rootless Docker works in part, and other systems are not supported yet: see [Platforms](#platforms).

Install the `deskbox` command with one of these:

```sh
uv tool install git+https://github.com/chhoumann/deskbox@v0.2.0
pipx install git+https://github.com/chhoumann/deskbox@v0.2.0
pip install git+https://github.com/chhoumann/deskbox@v0.2.0     # in a virtual environment
```

Or run it without installing: `uvx --from git+https://github.com/chhoumann/deskbox@v0.2.0 deskbox --help`.

### From the shell

```sh
id=$(deskbox up --mount ~/app/dist)            # the app's folder, visible inside at the same path, read-only
deskbox launch "$id" ~/app/dist/My.AppImage    # waits for the window
deskbox see "$id" --save shot.png              # windows, controls with their x y, and a screenshot
deskbox click "$id" 804 480
deskbox see "$id" --wait "Open folder"         # waits until that text is on screen
deskbox type "$id" "some text"
deskbox key "$id" Return
deskbox down "$id"
```

The first `up` downloads the [image](#the-image), about 330 MB. `deskbox --help` lists every command, and `deskbox COMMAND --help` its options.

### As an MCP server

The same commands as tools, over stdio. Run `deskbox up` once in a shell first, so that the download does not run into your client's time limit for a tool call.

```sh
claude mcp add --scope user deskbox -- deskbox mcp
codex mcp add deskbox -- deskbox mcp
```

Other clients take the command `deskbox` with the argument `mcp`. For agents that use the shell instead, [skills/deskbox](skills/deskbox/SKILL.md) is a skill that explains the commands.

## Good to know

- **Only touch desktops you started.** Several agents can share a host, and `deskbox list` shows all of their desktops.
- **Look after you act.** An action reports that input was sent, not that the app reacted. Run `see` again, and check the result in the app's files where you can. While an app starts it can show one screen briefly and then another, so wait for text that only the screen you want has.
- **`see` prints `@ x y` for each control in view.** Pass those numbers to `click`. They are also pixels of the 1280x800 screenshot, so you can click things that have no control: canvases, games, and the native file dialogs of Electron apps. `--find TEXT` also searches controls that are not in view, and `--all` lists them.
- **Trust the screenshot for state.** Some apps report switches and boxes wrongly or not at all: Obsidian's own toggles say `checked=false` while they are on. Chromium and Electron apps do not report the values of text fields and dropdowns.
- **`--wait` can miss short messages.** It reads the screen about once a second in a large app. Wait for what stays, such as the new window title, or check the saved file.
- **Restart an app** by closing it and running `launch` again. Its settings stay until the desktop ends.
- **Hold a key** with `deskbox key "$id" w --hold-ms 1500`, for games and press-and-hold controls.
- **Files:** only the paths given to `--mount` are visible, read-only unless you add `:rw`. The home directory inside is empty and disappears with the desktop. `exec` runs a command inside, for example `deskbox exec "$id" cat /home/agent/.config/app/settings.json`. To copy a file out: `docker cp "deskbox-$id:/home/agent/drawing.svg" .`
- **Clipboard:** `deskbox exec "$id" xclip -o -selection clipboard` reads it. Use `ctrl+c` and `ctrl+v` in the app to fill and paste it.
- **Network:** none by default. `up --network` gives internet access, and more: see [Isolation and security](#isolation-and-security).
- **Video:** `deskbox record "$id"`, then `deskbox record "$id" --save run.mp4` to stop.

### File dialogs

- **Open, in GTK 3 and Electron apps:** press `ctrl+l`, type the full path, then click the Open button. `Return` can be swallowed by the path completion.
- **Save:** press `ctrl+a` first, because only the name without its extension is selected. Type the full path, then click the Save button.
- **Open, in GTK 4 apps:** paste the path, then press `Return`. The completion garbles a path that is typed, and the Open button ignores the path. If the dialog is still open, press `Return` again.

  ```sh
  deskbox exec "$id" sh -c 'printf %s "$1" | xclip -selection clipboard' sh "$HOME/app/dist/file.txt"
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

## The image

Each version of deskbox uses the image with the same version. `up` takes `deskbox:VERSION` if this host has it, and otherwise downloads `ghcr.io/chhoumann/deskbox:VERSION`.

To build it yourself, which takes a few minutes:

```sh
git clone --branch v0.2.0 https://github.com/chhoumann/deskbox && cd deskbox
docker build -t "deskbox:$(./deskbox --version)" src/deskbox/image
```

An installed deskbox includes the build files too. If the download fails, `up` prints the command that builds from them.

The image has the usual libraries for GTK, Qt, Electron and OpenGL apps, and git. For an app that needs more, build an image from these two lines and pass it with `up --image NAME`:

```dockerfile
FROM ghcr.io/chhoumann/deskbox:0.2.0
RUN apt-get update && apt-get install -y --no-install-recommends inkscape
```

Use `FROM deskbox:0.2.0` if you built the image yourself.

## How it works

`deskbox` is one Python file without dependencies. It runs `docker`, and inside the container it calls [Cua Driver](https://github.com/trycua/cua), which reads the accessibility tree and sends real pointer and keyboard events. The rest are Ubuntu packages, among them Xvfb, Openbox, D-Bus, AT-SPI, ffmpeg and x11vnc, plus noVNC and websockify for the viewer.

Every download of the image is pinned: the base image by digest, Ubuntu packages by snapshot date, the others by SHA-256.

## Platforms

- **Linux on x86_64** is what deskbox is made for and tested on.
- **Rootless Docker** starts desktops, but there the user in the desktop is not you on the host: apps cannot write to `:rw` mounts, and cannot read folders that only you may read.
- **arm64 does not work yet.** The Dockerfile does not build there: apt's snapshot option fails with Ubuntu's arm64 mirror, and the Dockerfile names the x86_64 build of Cua Driver. Cua publishes an arm64 build too. With both changed, the image built, and a desktop opened a window and took input, but only under emulation. Nobody has tried it on arm64 hardware.
- **macOS and Windows are not tested.** On Apple Silicon, Docker would have to emulate x86_64. On macOS `view` cannot work as it is, because it uses socket options that only Linux has. deskbox itself needs a Unix system, so on Windows only WSL 2 is an option.

## Isolation and security

deskbox keeps an app you are testing away from your files, your screen and other desktops. It is not made to contain hostile software: containers share the host's kernel.

- **Container:** no capabilities, `no-new-privileges`, Docker's default seccomp profile, its AppArmor profile where the host uses AppArmor, your own user id, 4 GB of memory, 4 CPUs.
- **Mounts:** the container has no Docker socket and nothing of your home directory. `up` refuses to mount your home directory and its parents, `/tmp`, a socket, anything under `/proc`, `/sys`, `/dev` and `/run`, and system folders that the desktop needs itself, such as `/etc` and `/usr`. It accepts everything else, including folders with secrets such as `~/.ssh`, so mount only what the app needs. A socket inside a folder that you do mount can be used from inside, even without network.
- **The mount check has a gap.** If another process replaces the folder with a link between the check and the start of the container, Docker mounts what the link points to. Do not mount a folder whose parent can be written to by something you do not trust, such as an app in a desktop with a `:rw` mount.
- **`--network`** uses Docker's default bridge. Besides the internet it reaches other desktops with network, and services on the host that its firewall lets containers reach.
- **The sandbox of Chromium and Electron is off** (`ELECTRON_DISABLE_SANDBOX=1`; pass `--no-sandbox` to Chrome or Chromium yourself). It needs user namespaces, which the container does not allow. The container is the boundary instead: a page that takes over the renderer gets what the app could already reach, meaning the mounted folders and, with `--network`, the internet. That is fine for testing your own apps. Do not browse untrusted sites with `--network` and a writable mount.
- **Viewer:** it listens on 127.0.0.1 unless you [choose another address](#let-a-person-watch). The link holds a random password, which gives access to anyone who has the link. Read-only is enforced by the VNC server, not by the page.
- **Telemetry:** deskbox sends none. Cua Driver reports usage by default, and the image turns that and its update check off.

## Limits

- X11 only. Apps that support only Wayland do not run.
- Software rendering, no GPU and no sound.
- One screen of 1280x800.
- `see` takes about 0.2 s in a small app, 0.6 s in one that exposes no controls, and 1 to 2 s in a large one such as Inkscape.
- A window with more than about 5000 controls, such as a spreadsheet, is not listed completely. `see` says so.
- If an app returns only the controls of another window of nearly the same size (within 64 pixels), `see` can show those by mistake. Compare with the screenshot.
- `exec` output and saved recordings are read into host memory without a size limit. `exec` returns text only and exits with 1 when the command fails.
- If Cua Driver crashes inside a desktop, start a new one with `down` and `up`.
- If the Docker client is killed in the first moments of `up`, a container in state "Created" can stay behind. It uses no CPU or memory, `list` does not show it, and `docker rm` with its name removes it.

## Contributing

Issues and pull requests are welcome. Please open an issue before a large change. The aim is to stay one small file without Python dependencies.

```sh
git clone https://github.com/chhoumann/deskbox && cd deskbox
docker build -t "deskbox:$(./deskbox --version)" src/deskbox/image
uvx ruff check && uvx mypy
python3 -m unittest -v tests/test_deskbox.py    # about two minutes, with real desktops
```

`./deskbox` runs the checkout. The tests remove only the desktops they start, and their classes can run side by side. A change to the image needs a new build under the same tag.

To update the software in the image, change its pinned lines in [the Dockerfile](src/deskbox/image/Dockerfile) and the [third-party notices](src/deskbox/image/THIRD_PARTY_NOTICES.md). For Cua Driver, run [scripts/cua-notices](scripts/cua-notices) again.

To release, raise `VERSION` in [cli.py](src/deskbox/cli.py) and the version in this file, then push the tag `vVERSION`. A workflow tests the image and publishes it. GitHub keeps a new package private, so after the first release, make it public by hand in the package settings, or `up` cannot download it.

## License

[MIT](LICENSE). The software in the image has [its own licenses](src/deskbox/image/THIRD_PARTY_NOTICES.md).
