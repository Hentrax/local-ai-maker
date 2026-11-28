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
  an interrupted download resumes, every file is checked by sha256. Nothing is installed system-wide.
- Opens an exported template (`.json`) and shows its name, format and median views (when measured).
- Checks the GPU, VRAM, RAM and free disk against what the template requires.
- Lists the models with size, state and licence link; downloads the missing ones (resumable, sha256 verified).
- Compares your ComfyUI / llama.cpp versions with the ones the template was tested with (informational only).
- Generates one publication into your output folder.

## What it does not do

- **It never posts to any social network.** It only writes files.
- It never updates anything without you asking: when a template needs a newer stack, it tells you and
  updates only when you click (the previous stack is kept until the new one has generated once).
- Already have ComfyUI or llama.cpp? You can point Settings to your own installation instead.

## Requirements

- Windows 11 (no Python needed: the installer brings its own)
- Nvidia GPU with **12 GB VRAM** or more, **32 GB RAM**, and free disk space per template (shown on its sheet; tens of GB)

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
