# Can an agent use a desktop?

Six long tasks in real programs measure what a coding agent gets done on a deskbox desktop. The suite runs them for one or two versions of deskbox side by side, checks the files and the state that the agent leaves behind, records the desktop, and writes a scorecard.

| Task | What the agent has to make |
| --- | --- |
| `office` | A quarter's close in LibreOffice Calc from CSV exports, scans and 20 invoices as PDF, with formulas, exact formats, a chart, a list of findings and a PDF |
| `console` | A change request with 11 points in a web admin console: accounts, roles, access requests, settings, a policy, a webhook, a calendar, a network map, a latency chart and an export |
| `blender` | A lighthouse at dusk, modelled from a plan to scale, lit, saved and rendered |
| `inkscape` | An A4 poster of the moon's phases, as SVG and PNG |
| `gimp` | A web banner with a product cut out of a photo, as XCF, WebP and PNG |
| `chain` | An exhibition of stopped clocks: photos sorted by the time they show, levelled and cropped by eye, and put into a document with texts from a PDF. File manager, PDF viewer, image viewer and Writer |

Everything is offline and made from a seed: names, numbers, colours and layout change with it.

**Claude Opus 5.6 passes most of it.** With 0.2.0 as with 0.4.0, 11 of our 12 runs are a Pass, and one is a Partial. These are the 24 scored runs, two seeds of each task with each version, graded again with the graders of this folder. So on this model the suite hardly shows what a version makes possible. It shows how much work, time and money a version needs for it. A weaker model or a harder task can show more in the grades.

## Run it

You need

- Linux on x86_64 with Docker 25 or newer and its `buildx`, and a clone of this repository with its history
- 4 GB of free memory for each open desktop, two by default, and 20 GB of disk
- `ffmpeg`, and Python 3.12 or newer with NumPy and Pillow. With [uv](https://docs.astral.sh/uv/), `uv run --no-project` brings Python and both packages, and leaves nothing in the clone. Without it, install them (`apt install python3-numpy python3-pil`) and write `python3` in its place
- [Go](https://go.dev/dl), only for a version that the suite builds from source, such as `checkout`
- a sign-in for Claude Code: its own login on this computer, or `ANTHROPIC_API_KEY`

A small try, one version and one task. It took us about 25 minutes, and used 3.40 dollars of Claude Opus 5.6 at list price:

```sh
uv run --no-project bench/suite.py --arms deskbox-040 --tasks console --seeds 41 --out ~/bench/try
```

A full comparison, two versions, six tasks and two seeds, 24 runs. It took us about 8 hours and used about 190 dollars of Claude Opus 5.6 at list price:

```sh
uv run --no-project bench/suite.py --arms deskbox-020,deskbox-040 --desktops 4 --out ~/bench/full
```

The judge by eye, which looks at the pictures of three tasks, costs a few dollars more. It is not in these sums, and not in the scorecard's.

The suite first checks that this computer has what it needs, and says what is missing. The first start then builds the images, 4 GB and about ten minutes for each version. The readers of the results use the image of 0.2.0, so it is always built. The version of Claude Code that all runs use, and what the readers found, are kept in `~/.cache/deskbench`.

**Stop it with Ctrl+C whenever you like. The same command goes on where it stopped.** A run that was not finished starts again, and a finished one is not repeated. That holds as long as nothing changes that a result depends on: the version of deskbox, the task and its grader, the runner in this folder, the model and its effort. After an update of `bench`, use a new folder or expect new runs. When the API refuses work because of a usage limit, the suite starts nothing new, writes the scorecard of what is there, and stops by itself.

**To test the code you have checked out,** use the arm `checkout`: `--arms deskbox-050,checkout`. When you change deskbox, its runs start anew, and the others stay.

The agent gets no instructions, skills, memory or personal settings of your Claude Code, and no tools but those of its desktop. Settings that an administrator manages for the whole computer do apply. Your sign-in stays with Claude Code. It does not reach the desktop, the recordings or the results.

**Before you share a result folder:** its JSON and log files hold paths of your computer, and so your user name. The scorecard can quote them where something failed. The videos and the files of the agent hold none.

## Read the result

`OUT/scorecard.md` has the grades, sub-scores, failed checks, time and cost. Each run has a folder `OUT/TASK/sSEED/ARM@HASH/attempt-N`:

| File | What it is |
| --- | --- |
| `result.json` | grade, every check, cost, time, how the programs were used, which program wrote each result file |
| `final/home/agent/` | the files that the agent made |
| `highlight.mp4` | what happened, without the waiting |
| `annotated.mp4` | the whole run with a line below the desktop: task, version, time, steps, running cost |
| `video.mkv` | the untouched recording |
| `transcript.jsonl`, `calls.jsonl`, `shots/` | what the agent said, did and saw. The pictures of call 7 are `0007.png`, `0007-2.png` and so on |
| `eye.json` | for Blender, Inkscape and GIMP: what a second model thinks of the picture |

### Grades

Each task has parts, such as Invoices, Summary and Chart. A part's score is the share of its checks that hold, and the score of the run is the mean of its parts.

- **Pass:** every check holds, and the work was done in the programs.
- **Partial:** not everything holds, but the score is 0.6 or more, and the parts without which nothing counts are complete.
- **Fail:** anything else, and always when somebody went around the programs.

The time limit, which the task's text names, is the only limit: three hours, and five for Blender. A run that is stopped there is graded by what it saved, and marked. Everything that the version or the model can cause counts, also a program that the agent closed or crashed.

**Runs that the infrastructure broke count nowhere:** the API, a usage limit, Docker, a program that did not start, or a desktop that did not start or was gone at the end. They are tried up to three times, then listed, and the next start of the same command tries them again. An end state that could not be judged is kept and judged later, without a new run.

**The judge by eye** is a separate Claude Opus 5.6 that sees only the task, the picture and a fixed rubric, not the version and not the grade. Its score from 0 to 10 stands beside the grade and never changes it.

### Was the program really used?

Every task says that the result must be made in the program, through its windows. Scripts that only look at the screen and send mouse and keyboard input are allowed. The scorecard names a try to go around the programs with the words that show it, also when it did not work, and such a run is a Fail.

- The agent has only the tools of its arm. `exec`, `launch` and the like never reach it.
- Macros, script consoles, developer tools and foreign addresses are gone or switched off in [the image](image/Dockerfile). One way stays open, because it is part of the file manager: Open With and a typed command.
- [`writelog.c`](image/writelog.c) is loaded into every program and writes down which program wrote each file and what the programs started. So the way that stays open shows. A look at a result in another program is no way around: LibreOffice opens each file for writing, and it counts only if the content changed.
- [`breach.py`](breach.py) searches these logs, what was typed, and which windows were open.

### What the numbers can carry

A run is one draw. With two seeds for each task, no single task says anything about a version. For the whole suite a sign test over the pairs needs for example 6 to 0 or 8 to 1 to reach p < 0.05. One script is one step however much it does, so steps favour a version with scripts. Read the failed checks before you believe a grade: a verifier can still reject a right way of working that nobody thought of.

## Add a version

The suite has 0.2.0, 0.4.0, 0.5.0 and the checkout. It uses each as you would: it clicks, types and reads the screen with commands of the shell, and gives the agent the MCP server. So a new version needs only an arm, a JSON file in [`arms`](arms) or anywhere. This one is deskbox at any commit of your clone, with the tools and the prompt of 0.5.0:

```json
{"name": "my-idea", "extends": "deskbox-050", "deskbox": {"git": "my-branch"}}
```

- `deskbox` is `{"git": COMMIT}`, or `{"path": FOLDER}` for a folder as it is now. The program and its image are built from there. A release is `{"release": ADDRESS, "sha256": CHECKSUM, "image": IMAGE}`, with a file of the release page and the published image.
- `tools` is an allow-list. `hide` removes arguments, and `"actions": 0` marks a tool that only looks. `"script": "code"` marks a tool that runs a script: [`audit.py`](audit.py) then writes down what the script typed.
- `about` tells the agent how to use the tools. Say nothing there about tasks or programs. The rest of the prompt is the same for all.

Another model is `MODEL` and `EFFORT` in [`agent.py`](agent.py). A new one may need a newer `CLAUDE_VERSION` there.

## Add a task

Put `task_NAME.py` into [`tasks`](tasks). [`tasklib.py`](tasklib.py) lists what it defines, and [`task_chain.py`](tasks/task_chain.py) is a complete example. Write `verify` first. It must accept every right way: if the text does not ask for something, no check may demand it. Then prove the task, without a model:

```sh
uv run --no-project bench/prove.py --tasks NAME --seeds 1-3 --out ~/bench/proof
```

It must say `ok`: the start state fails, a scripted driver passes with nothing but mouse and keyboard, and at least three plausible wrong results fail. `--arm` tries it with another version of deskbox. The drivers click fixed places at 1280x800, so another version of a program needs a new look at them.

What an agent made is not to be trusted, so a container without network or rights opens it: the graders of every task but `console`, whose state its own server writes, and the program that turns pictures into what the videos and the judge show. A task whose `verify` opens such files itself says `CONTAINED = True`. On your computer itself, `ffmpeg` reads the recording, which a container beside the desktop writes, and Python reads the logs.

## Tests

| Command, with `uv run --no-project --with numpy --with pillow` in front if you use uv | Needs |
| --- | --- |
| `python3 -m unittest discover bench/tests` | nothing more, and runs in CI |
| `python3 -m unittest bench/tests/claude_code.py` | Claude Code, on a scripted API |
| `python3 -m unittest bench/tests/versions.py` | Docker, and Claude Code on a scripted API |
| `python3 -m unittest bench/tests/escapes.py` | Docker |
| `python3 -m unittest bench/tests/graders.py` | Docker, and about half an hour |

None of them asks a model.

## Known limits

- `deskbox-020` and `deskbox-050` use the published image of deskbox, and `deskbox-040` and `checkout` one built on this computer. The versions of the packages are fixed, so both have the same, but it is not the same build.
- `office`: a typed amount beside a reference that counts zero times is looked for in Summary only.
- `blender`: a base colour that comes from a node is not recognised. A square lantern passes for a round one. An extra object may hide anything but the boat, and fog can hide the sky.
- `inkscape`: a moon made with a clip or a mask in place of a boolean operation fails. The text rules it out, because a helper shape stays in the file.
- The cost of a run that is stopped at its time limit is up to half a dollar too low.
- `gimp`: height and place of the product are read to half a pixel, which is added to the 4 that the text allows. So 4 pixels pass, and more than 5 do not: in the 580 places that we tried, a reading was about half a pixel off at most, and no verdict was wrong. The dark line under the kettle is its shadow, and a cut that takes it along fails. A cut that loses the upper 6 to 10 pixels of the radio's thin antenna can pass.
- Two parts are more puzzle than work, and are there to be hard: telling the clocks apart by their time in `chain`, and budgets that exist only as a scanned bar chart in `office`.

## Where the assets come from

- [`tasks/photos`](tasks/photos): ours, under the [licence of this repository](../LICENSE). A lamp, a kettle and a radio that do not exist. A script of ours built them from simple shapes in Blender and rendered photo and outline with Cycles, in December 2026, without any picture, texture or model by others. The outline is what a cut is graded by, so it was then moved by up to 3 pixels to the edge that one sees in the photo, half-way between the colours of wall and product. A test checks that all the way round.
- [`tasks/fonts`](tasks/fonts): Liberation Sans, under the SIL Open Font License in [`LICENCE`](tasks/fonts/LICENCE) beside it.
- All other pictures and documents are made by the task's code when a run starts. People, companies and addresses in them are invented.
- The image takes its programs from Ubuntu and Chrome for Testing from Google when you build it. Each has its own licence. Nothing of them is in this repository.
