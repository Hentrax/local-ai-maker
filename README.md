# Local AI Maker

> **First release (v0.1.0).** Tested on the author's machine; report anything that goes wrong in the
> [issues](../../issues).

Local AI Maker is a free, open-source (MIT) Windows program that opens a **template exported from the
author's production pipeline**, installs everything the template needs, downloads its models, and
generates **one publication** on your own computer: text with llama.cpp, image / video / music with
ComfyUI, montage with ffmpeg. You get the files and the caption.

## What it does

- **Installs the whole stack for you**: a private Python, ComfyUI, llama.cpp (CUDA build) and ffmpeg,
  at the exact versions the templates were tested with. Every step is shown with its progress and log,
  an interrupted download resumes, every file is checked by sha256. Nothing is installed system-wide, except Microsoft's Visual C++ libraries when
  Windows lacks them.
- Opens an exported template (a `.laim` file, see below) and shows its name and format.
- Checks the GPU, VRAM, RAM and free disk against what the template requires.
- Lists the models with size, state and licence link; downloads the missing ones (resumable, sha256 verified).
- Compares your ComfyUI / llama.cpp versions with the ones the template was tested with (informational only).
- Generates one publication into your output folder.

## What it does not do

- **It never posts to any social network.** It only writes files.
- It never updates anything without you asking: when a template needs a newer stack, it tells you and
  updates only when you click (the previous stack is kept until the new one has generated once).
  It does **tell you** when something newer exists: at most once a day it reads the latest release of
  Local AI Maker on GitHub and the public template index (`hentrax.github.io/local_ai/templates/index.json`),
  and shows a banner when a newer application, or a newer version of a template you opened, is available,
  with a link. Nothing is downloaded or installed. Turn it off in **Settings** (the check box about updates);
  **Check for updates** there checks on demand. If the network is down, it stays silent.
- Already have ComfyUI or llama.cpp? You can point Settings to your own installation instead.

## The `.laim` template format

A template is **one file ending in `.laim`** (Local AI Maker). Inside, it is plain **JSON** (UTF-8): open it in any
text editor to read every instruction the model gets, every model it downloads and where from. The `.laim` extension
only tells a Local AI Maker template apart from any other JSON file; the reader opens `.laim` files and nothing else.
Once Local AI Maker is installed, **double-clicking a `.laim` file opens it** in the application.

**Open and readable by anyone.** The format is described here, the reader that runs it is MIT, and nothing in it is
hidden or encrypted: you can read it, edit your copy, or write your own program that runs it. It holds no secret,
no token, no account password and no path from the author's machine (the export refuses one).

| Key | What it holds |
|---|---|
| `format_version` | the version of this format (`1.x`); a reader refuses a newer major version |
| `name`, `description` | the template's name and what it makes |
| `content_type` | the kind of publication: `story` (image), `carousel` or `video` |
| `template` | the template itself: the texts the model fills in, the options (music, loop...) and the models it uses |
| `levels` | the instructions written once per kind of publication and per model, already resolved for this template |
| `account_text` | how the account that wrote it speaks: what it shows and its voice |
| `workflows` | the ComfyUI graphs that make the image, the video and the music |
| `models` | every weight file: its Hugging Face repository and path, download URL, sha256, size, licence link, and whether its licence must be accepted first |
| `llm` | the text model (GGUF file, same details as `models`), its llama-server arguments and context size |
| `custom_nodes` | the ComfyUI extensions the workflows need, each at a pinned commit |
| `requires` | what it needs to run: minimum reader version, the ComfyUI and llama.cpp versions it was tested with and their launch arguments, the hardware (GPU, VRAM, RAM, disk) |
| `exported_from` | where it comes from: the commit of the author's pipeline and the version of the template |

Every model file is checked against its sha256 after download, so a template always runs on the exact weights it
was tested with.

**Full reference:** [docs/laim-format.md](docs/laim-format.md) — every key of the template, texts with holes, the
levels of instructions, how the prompt and the schema are assembled, the markers a workflow carries, and the steps
from the answer to the files.

## Install

1. Download `installer.exe` from the [releases](../../releases) page.
2. Double-click it. A small window installs only what the application needs to open (a private Python,
   `uv` and the reader, about a minute), then starts **Local AI Maker** and closes; no console opens. The log is written to
   `%LOCALAPPDATA%\local-ai-maker\install.log`.
3. The application's setup assistant installs the engines (ComfyUI, its environment, llama.cpp, ffmpeg),
   explaining what each one is for, with progress, Retry and a hardware check. Later, open **Local AI Maker**
   from the Start menu.

Machine mode: `installer.exe install|fetch|status --json` prints one JSON event per line on stdout
(`step_start`, `progress`, `log`, `step_done`, `step_skipped`, `error`, `done`; `status` prints one `status` object).
This is what the application reads.

**Making a release.** `python scripts/build_wheel.py <folder>` (Python 3.11+) builds the reader wheel with `shared/`
copied inside the package and prints its sha256 and size; publish it as a release asset and write its URL, sha256 and
size into `installer/stack.json` → `reader`. The CI then builds `installer.exe`, which is attached to the same release.

The installer checks your machine first (Nvidia RTX 30 series or newer with 12 GB VRAM or more, a driver recent enough for
CUDA 13, 32 GB RAM, 200 GB free disk; an RTX 30 card gets a warning, see Requirements) and stops with a readable message if it is not enough (`--force` is for development only; the application never uses it).

**What it installs, and where.** Everything goes under `%LOCALAPPDATA%\local-ai-maker\`, without administrator
rights: a private Python 3.11 and `uv`, the reader in its own environment, ComfyUI at a
pinned commit with its own environment (torch 2.11 for CUDA 13 and dependencies pinned by hash), the official
llama.cpp CUDA build and a static ffmpeg. The only things outside that folder are the Start menu shortcut, the
association of `.laim` files with Local AI Maker (for your user only, under `HKEY_CURRENT_USER\Software\Classes`)
and, when Windows lacks it, Microsoft's Visual C++
runtime (torch and llama.cpp need it): the official installer from Microsoft, pinned by sha256, which Windows asks
your permission to run. Most PCs already have it (games and drivers install it). Model
weights go to `models\`, generated publications to `output\`.

**Safe to interrupt.** Every download resumes where it stopped, every file is checked against a pinned sha256
before it is unpacked, and a step that is already done and intact is skipped when you run it again.

**Unsigned for now.** Windows SmartScreen will warn about an unknown publisher: click **More info**, then
**Run anyway**. The installer is open source (`installer/`) and its pinned versions are in `installer/stack.json`.

**Other commands** (`installer.exe <command>`):

| Command | What it does |
|---|---|
| `fetch --manifest template.laim` | downloads the models of an exported template (resumable, sha256 verified; set `HF_TOKEN` for gated models) |
| `update --stack N` | installs stack N next to the current one and switches to it |
| `rollback` | goes back to the previous stack |
| `status` | shows what is installed and whether each part is intact (`--json` for the application) |
| `bootstrap` | what a double-click does: Python, uv and the reader, then starts the application |

A *stack* is a set of versions tested together (`stack.json`). On `update`, the previous stack is kept until the
reader writes `validated.json` (`{"stack": N}`) after the new one has produced a generation; the installer then
removes the old one.

**Uninstall:** delete `%LOCALAPPDATA%\local-ai-maker\` and the Start menu shortcut, then remove the `.laim`
association:

```
reg delete HKCU\Software\Classes\.laim /f
reg delete HKCU\Software\Classes\LocalAIMaker.Template /f
```

## Requirements

**Recommended (tested):** Windows 11, an Nvidia **RTX 40 or 50 series** card with **12 GB VRAM** or more,
**32 GB RAM** and **200 GB** of free disk space. No Python needed: the installer brings its own.

- **RTX 30 series:** installs with a warning. Not tested; without fp8 acceleration the video takes noticeably longer.
- **Not supported:** RTX 20 series and older, AMD, Intel and Apple GPUs. The engines are built for CUDA
  (PyTorch CUDA, sage attention, llama.cpp CUDA, fp8 weights), so the installer stops on these machines.

## Licences

Every model has its own licence, shown next to it with a link to its Hugging Face page. **You are
responsible for reading and accepting them.** Gated models need a Hugging Face token (Settings); the
token is stored in your system keyring, only ever sent to `huggingface.co`, and never written to a file or the log.

## Run from source

```
python -m venv .venv
.venv\Scripts\pip install -e ".[dev]"
.venv\Scripts\python run.py
.venv\Scripts\python -m pytest -q
```

Settings and the log live in `%LOCALAPPDATA%\local-ai-maker\`.

## For developers: keeping old templates readable

A template that was published once must open for ever. The rule:

- **Every published version of the format keeps its fixture for ever** in `tests/fixtures/`
  (`format_1_0.laim`, `format_1_1.laim`, ...: minimal but complete, no real weight).
  `tests/test_format_compat.py` opens each one with the current reader, lists its models and prepares
  the launch of its LLM. Never edit a fixture to make a test pass: fix the reader. A new version of the
  format adds its own fixture in the same commit.
- **A format change is a minor version** (`1.0` -> `1.1`) when an older reader can ignore the new key;
  otherwise `requires.reader_min` goes up (and a change an older reader cannot ignore at all is a major
  version). A reader refuses a newer major, accepts any minor.
- **Never make a published template unreadable by a new reader.** Removing or renaming a key means
  keeping the old reading path next to the new one.

## Layout

`local_ai_maker/` holds the reader. `shared/` is copied in from the author's pipeline (generated, never
edited here) and provides the code that runs a template; until it is present, **Generate** says so.
`assets/make_icon.py` draws the icon once and writes it as SVG (the page) and `.ico` (the window, the Start
menu shortcut and `.laim` files): change the drawing there, never the generated files. `installer.exe` gets the
same icon from `installer/rsrc_windows_amd64.syso` (rebuilt with `go-winres`, see the script).

## License

MIT
