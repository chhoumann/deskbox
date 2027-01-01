---
name: deskbox
description: Drive Linux desktop GUI apps (Electron, GTK, Qt, OpenGL), native file dialogs, or WebGL canvases with real mouse and keyboard input in a private X11 Docker container using the deskbox CLI or MCP server. Use when testing or automating desktop GUI apps; not for ordinary web pages (use a browser automation tool instead).
compatibility: Requires Docker (at least 4 CPUs) and the deskbox CLI on x86_64 or arm64 Linux, or on macOS (Apple Silicon with OrbStack).
---

# Deskbox

[`chhoumann/deskbox`](https://github.com/chhoumann/deskbox) runs a private 1280x800 X11 desktop in a Docker container with its own screen, mouse, keyboard, clipboard, and `/home/agent`. The default image is used locally or pulled from `ghcr.io/chhoumann/deskbox:<version>` (matching `deskbox --version`). After upgrading deskbox, start a new desktop and rebuild any custom image. Run `deskbox --help` and `deskbox COMMAND --help` for all commands and flags.

## Workflow

```sh
id=$(deskbox up --mount ~/app/dist)          # visible inside at the same path, read-only; add :rw to write
deskbox launch "$id" ~/app/dist/My.AppImage  # waits until the app opens a window
deskbox see "$id" --save shot.png            # windows, controls with "@ x y", and a screenshot
deskbox click "$id" 804 480
deskbox see "$id" --still                    # wait for reaction to rest (up to 10 s)
deskbox see "$id" --wait "Open folder"       # wait for known text or window (up to 30 s)
deskbox type "$id" "some text"               # text starting with "-": deskbox type "$id" -- "-x"
deskbox key "$id" ctrl+a Delete Return       # pressed in order
deskbox down "$id"                           # always clean up when done
```

- **Hidden controls and canvas text:** `see --find TEXT` also searches controls not in view and shows full canvas text (without `--find`, `see` trims long canvas text to its end after `...`); `see --all` lists hidden controls too.
- **Other input:** `scroll`, `drag` (two or more `x y` points in one stroke), `move` (hover), and `focus` (bring a window ID from `see` to the front). Hold a key for games or press-and-hold controls with `deskbox key "$id" w --hold-ms 1500` (max 10000). Other input waits until the key is up; to click meanwhile, use `key_down` in a script. In `key`, `ctrl+A` sends lowercase `a`; name `shift` explicitly (`ctrl+shift+a`).
- **Files and clipboard:** Mounted paths appear inside at their host path, while `$HOME` inside the container is an empty `/home/agent` that vanishes on `down`. Run commands inside with `deskbox exec "$id" cat /home/agent/.config/app/settings.json`, copy files out with `docker cp "deskbox-$id:/home/agent/drawing.svg" .`, and read the clipboard with `deskbox exec "$id" xclip -o -selection clipboard`.
- **Video:** `deskbox record "$id"` starts; `deskbox record "$id" --save run.mp4` stops and writes the MP4.
- **Live viewer:** `deskbox view "$id"` prints a read-only browser link listening on `127.0.0.1`, or on the host address in `DESKBOX_VIEW_ADDRESS` (`--control` gives mouse and keyboard). The URL fragment holds the password, so treat the link as a secret.
- **MCP (`deskbox mcp`):** Exposes the same commands as stdio tools; `see` (including `still`) and `script` return inline screenshots (only what changed after the first look). MCP desktops have no idle timeout and end when the client disconnects, so call `down` when finished.

## Waiting

Do not guess pauses of 1 s or more. Pick the first method that fits:

- **Known text/window, or a load that can pause:** `deskbox see "$id" --wait TEXT` (`--wait-seconds`, default 30) or script `wait_for(text, seconds=10)`. `--wait` polls and can miss brief notifications; wait for text that stays (e.g. a window title) or check the output file.
- **End of an unnamed reaction:** `deskbox see "$id" --still [--quiet-ms 800] [--wait-seconds 10]` (MCP: `still` on `see`) or script `still(quiet=0.8, seconds=10)`. Not with `--wait`; use `--wait`/`wait_for` after typing or a closing menu/dialog (those change the screen first, hiding late answers).
- **Under 1 s:** Plain `sleep` stays cheaper (a `still` wait takes a bit over 1 s).

The first line of `see --still` starts with `Settled`, `Unchanged`, `Busy`, or `Timeout`. Script `still()` returns `{"state", "text"}` (`settled`, `unchanged`, `busy`, `timeout`); every state except `settled` is also added to output as a note.

- **Settled** does not prove loading finished: waiting on a server with nothing moving looks done, and "apart from something small at X,Y" can be a slow progress bar (look there or raise `--quiet-ms`).
- **Unchanged** means input may have missed or its effect comes later: look before repeating it.
- **Render/export (`busy`/`timeout`):** Loop in a script with a long enough `--seconds`: `while still(seconds=60)["state"] in ("busy", "timeout"): pass`. Use that loop only after starting work that will end; steady CPU use (~8%+, e.g. video, animation, or your own recorder, not `deskbox record`) keeps returning `busy` until `--seconds`. Otherwise, if `busy` returns, look at the screen and move on, using `--wait`/`wait_for` instead of calling `still` again.

## Rules

- **Only touch desktops you started.** `deskbox list` shows every running desktop on the host, including other agents' sessions.
- **Look after you act.** Input commands confirm only that events were sent, not that the app reacted. Run `see` (or `see --still`) again, and verify the result in files where you can.
- **Trust the screenshot over the control list for state.** Some switches and boxes report the wrong state or none, and Electron and Chromium do not report the values of dropdowns, nor of editors with a block for each line, whose lines are listed below them.
- **Click by pixel when there are no controls.** Canvas and game surfaces and Electron's native file dialogs expose no controls; full-screen pixels are the coordinates for `click`.
- **Never browse untrusted sites with `--network` and a `:rw` mount.** Network is off by default; `--network` uses Docker's default bridge (internet, other networked desktops, and bridge-reachable host services). Electron runs with its sandbox disabled (`ELECTRON_DISABLE_SANDBOX=1`) and Chromium needs `--no-sandbox`, so the container is the only boundary.
- **Mount only the folder the app needs.** `up` refuses your home directory and its parents, `/tmp` itself, sockets, anything under `/proc`, `/sys`, `/dev`, or `/run`, macOS system folders, and system folders the desktop needs itself (`/bin`, `/etc`, `/lib`, `/lib64`, `/opt`, `/sbin`, `/usr`, though not paths inside them). Sensitive paths like `~/.ssh` or, on Linux, `/var` are still accepted, and any Unix socket inside a mounted directory can be used from inside even without `--network`.

## Scripts

Run a short Python script inside the desktop with `deskbox script "$id" "$(cat play.py)"` (`--seconds` 1 to 600, default 60). Run `deskbox script --help` for its functions.

- **When to use it:** Filling text fields (`fill_field`), loops of waiting, measuring, and correcting (games, moving targets, renders), and repeated input steps.
- **When not to use it:** Work where each step needs a look at the picture; use `see` and the individual input commands instead.
- **Keep helpers:** Define each reusable helper once with a top-level `def` and call it in later scripts on the same desktop instead of writing it again; it stays even on error/timeout, keeping its own plain constants (set once outside functions, never changed). Decorators, computed defaults, built-in names, and other variables do not stay. Newest definition counts.
- **Fill fields (`fill_field(point, text)`, scripts only):** Clicks `point`, replaces the content, and reads it back (use instead of filling by hand). `True` confirms it (length only for passwords; GTK 4 may not mark passwords, so `see` can show them). `False` is only for apps that do not describe themselves at all (e.g. Blender) and block editors, adding a note to check the screenshot. Wrong text, or no focused field there in an app that describes itself (types nothing), stops the script. Send `Tab`/`Return` with `key` if needed.

  ```sh
  deskbox script "$id" '
  SUBMIT = (350, 120)
  def apply_text(field, text):
      ok = fill_field(field, text)
      click(SUBMIT)
      return ok, wait_for(f"Saved: {text}")["text"]
  print(apply_text((350, 30), "Alice"))
  '
  deskbox script "$id" 'print(apply_text((350, 30), "Bob"))'
  ```

- **Reading the screen:** Check whether `see` lists the text in view (including canvas text) or as a window title; numbers or text drawn only as a picture (images, WebGL, 3D views, apps without accessibility) cannot be read as text, though `pixel`, `blobs`, and `grab` can read colors anywhere on screen.
- **Behavior and limits:** Scripts have no files, processes, or network; the container is the boundary. Stopping, failing, or timing out ends the script and releases held keys and mouse buttons. A runtime error or timeout normally reports the failing line, last inputs, and printed output (so `print` progress), but if killed for hanging in one step or running out of memory, all three are lost; look at the screen before acting again, as inputs may already have been sent. On the CLI, `script` prints text only (use `see` for a screenshot).

## File dialogs

- **Open (GTK3, Electron, Chromium):** Press `ctrl+l`, type the full path, then click Open. `Return` can be swallowed by path completion.
- **Save:** Press `ctrl+a` first (only the name without its extension is selected), type the full path, then click Save.
- **Open (GTK4):** Path completion garbles typed paths and the Open button ignores them. Focus the location bar, paste from the clipboard, then press `Return` and check with `see` until the dialog closes (often two presses):

  ```sh
  deskbox exec "$id" sh -c 'printf %s "$1" | xclip -selection clipboard' sh "$HOME/app/dist/file.txt"
  deskbox key "$id" ctrl+l
  deskbox key "$id" ctrl+v
  deskbox key "$id" Return && deskbox see "$id"
  ```

## WebGL and browser file dialogs

The image has no browser. Mount a Linux Chromium binary, such as Playwright's:

```sh
chrome=$(ls -d ~/.cache/ms-playwright/chromium-*/chrome-linux* | tail -1)
id=$(deskbox up --mount "$chrome" --mount ~/app/dist)
deskbox launch "$id" "$chrome/chrome" --no-sandbox --use-angle=gl --ignore-gpu-blocklist \
  --no-first-run --no-default-browser-check "file://$HOME/app/dist/index.html"
```

Without `--use-angle=gl --ignore-gpu-blocklist`, WebGL pages stay blank with no error.

## Extra packages

Extend the base image (matching `deskbox --version`) and pass it with `deskbox up --image NAME` (`up` refuses images built from another version):

```dockerfile
FROM ghcr.io/chhoumann/deskbox:<version>
RUN apt-get update && apt-get install -y --no-install-recommends inkscape
```

Use `FROM deskbox:<version>` if you built the base image locally.

## Limits

- **Lifetime:** A CLI desktop ends 30 minutes after its last `deskbox` command. A running `exec` or a connected viewer keeps it alive; a recording does not. Everything inside is lost on exit, so save what you need first.
- **Environment:** X11 only (Wayland-only apps will not run), one 1280x800 screen, software rendering, no GPU, no sound, 4 GB RAM and 4 CPUs per desktop. Runs on x86_64 or arm64 Linux, or on macOS (Apple Silicon with OrbStack; Docker Desktop, Colima, and Intel Macs are not tried). On macOS the desktop is Linux too, so apps must be arm64 Linux builds.
