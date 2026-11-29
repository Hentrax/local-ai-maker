# Local AI Maker

> **Work in progress.** The reader opens templates and prepares your machine; the installer and
> generation itself are not finished yet.

Local AI Maker is a free, open-source (MIT) Windows program that opens a **template exported from the
author's production pipeline**, installs everything the template needs, downloads its models, and
generates **one publication** on your own computer: text with llama.cpp, image / video / music with
ComfyUI, montage with ffmpeg. You get the files and the caption.

## What it does

- **Installs the whole stack for you**: a private Python, ComfyUI, llama.cpp (CUDA build) and ffmpeg,
  at the exact versions the templates were tested with. Every step is shown with its progress and log,
  an interrupted download resumes, every file is checked by sha256. Nothing is installed system-wide, except Microsoft's Visual C++ libraries when
  Windows lacks them.
- Opens an exported template (`.json`) and shows its name and format.
- Checks the GPU, VRAM, RAM and free disk against what the template requires.
- Lists the models with size, state and licence link; downloads the missing ones (resumable, sha256 verified).
- Compares your ComfyUI / llama.cpp versions with the ones the template was tested with (informational only).
- Generates one publication into your output folder.

## What it does not do

- **It never posts to any social network.** It only writes files.
- It never updates anything without you asking: when a template needs a newer stack, it tells you and
  updates only when you click (the previous stack is kept until the new one has generated once).
- Already have ComfyUI or llama.cpp? You can point Settings to your own installation instead.

## Install

1. Download `installer.exe` from the [releases](../../releases) page.
2. Double-click it. A small window installs only what the application needs to open (a private Python,
   `uv` and the reader, about a minute), then starts **Local AI Maker** and closes; no console opens. The journal is written to
   `%LOCALAPPDATA%\local-ai-maker\install.log`.
3. The application's setup assistant installs the engines (ComfyUI, its environment, llama.cpp, ffmpeg),
   explaining what each one is for, with progress, Retry and a hardware check. Later, open **Local AI Maker**
   from the Start menu.

Machine mode: `installer.exe install|fetch|status --json` prints one JSON event per line on stdout
(`step_start`, `progress`, `log`, `step_done`, `step_skipped`, `error`, `done`; `status` prints one `status` object).
This is what the application reads.

The installer checks your machine first (Nvidia RTX 30 series or newer with 12 GB VRAM or more, a driver recent enough for
CUDA 13, 32 GB RAM, 200 GB free disk; an RTX 30 card gets a warning, see Requirements) and stops with a readable message if it is not enough (`--force` is for development only; the application never uses it).

**What it installs, and where.** Everything goes under `%LOCALAPPDATA%\local-ai-maker\`, without administrator
rights: a private Python 3.11 and `uv`, the reader in its own environment, ComfyUI at a
pinned commit with its own environment (torch 2.11 for CUDA 13 and dependencies pinned by hash), the official
llama.cpp CUDA build and a static ffmpeg. The only things outside that folder are the Start menu shortcut and, when Windows lacks it, Microsoft's Visual C++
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
| `fetch --manifest template.json` | downloads the models of an exported template (resumable, sha256 verified; set `HF_TOKEN` for gated models) |
| `update --stack N` | installs stack N next to the current one and switches to it |
| `rollback` | goes back to the previous stack |
| `status` | shows what is installed and whether each part is intact (`--json` for the application) |
| `bootstrap` | what a double-click does: Python, uv and the reader, then starts the application |

A *stack* is a set of versions tested together (`stack.json`). On `update`, the previous stack is kept until the
reader writes `validated.json` (`{"stack": N}`) after the new one has produced a generation; the installer then
removes the old one.

**Uninstall:** delete `%LOCALAPPDATA%\local-ai-maker\` and the Start menu shortcut.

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

Settings and the journal live in `%LOCALAPPDATA%\local-ai-maker\`.

## Layout

`local_ai_maker/` holds the reader. `shared/` is copied in from the author's pipeline (generated, never
edited here) and provides the code that runs a template; until it is present, **Generate** says so.

## License

MIT
