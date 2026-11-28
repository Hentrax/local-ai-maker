# Local AI Maker

> **Work in progress.** The reader opens templates and prepares your machine; generation itself is not wired yet.

Local AI Maker is a free, open-source (MIT) Windows program that opens a **template exported from the
author's production pipeline**, checks that your machine can run it, downloads the models it needs, and
generates **one publication** on your own computer: text with llama.cpp, image / video / music with
ComfyUI, montage with ffmpeg. You get the files and the caption.

## What it does

- Opens an exported template (`.json`) and shows its name, format and median views (when measured).
- Checks the GPU, VRAM, RAM and free disk against what the template requires.
- Lists the models with size, state and licence link; downloads the missing ones (resumable, sha256 verified).
- Compares your ComfyUI / llama.cpp versions with the ones the template was tested with (informational only).
- Generates one publication into your output folder.

## What it does not do

- **It never posts to any social network.** It only writes files.
- It does not install ComfyUI or llama.cpp: you point it to your installation in Settings.
- It never updates anything without you asking.

## Requirements

- Windows 11, Python 3.11 (until the installer exists)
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
