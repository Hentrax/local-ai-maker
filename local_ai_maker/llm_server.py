"""llama-server: launch it, ask for JSON-schema constrained text, stop it."""
from __future__ import annotations

import json
import shlex

import requests

from . import procs
from .journal import log
from .settings import server_log_path

# Options we set ourselves; the template's server_args may not override them.
_OWN_OPTIONS = {"-m": 1, "--model": 1, "-c": 1, "--ctx-size": 1, "--port": 1, "--host": 1}


def split_args(text: str) -> list[str]:
    """Split a command-line string, keeping Windows backslashes, honouring quotes."""
    lex = shlex.shlex(text or "", posix=False)
    lex.whitespace_split = True
    lex.commenters = ""
    out = []
    for tok in lex:
        if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in "\"'":
            tok = tok[1:-1]
        out.append(tok)
    return out


def strip_own_options(args: list[str]) -> list[str]:
    out, i = [], 0
    while i < len(args):
        a = args[i]
        name = a.split("=", 1)[0]
        if name in _OWN_OPTIONS:
            i += 1 if "=" in a else 1 + _OWN_OPTIONS[name]
            continue
        out.append(a)
        i += 1
    return out


def build_command(llama_server: str, gguf: str, ctx: int, port: int, server_args: str = "") -> list[str]:
    return [llama_server, "-m", gguf, "-c", str(ctx), "--host", "127.0.0.1", "--port", str(port),
            *strip_own_options(split_args(server_args))]


class LlamaServer:
    def __init__(self, llama_server: str, gguf: str, ctx: int, server_args: str = ""):
        self.cmd_args = (llama_server, gguf, ctx, server_args)
        self.port = 0
        self.proc = None

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self, timeout: float = 600) -> None:
        self.port = procs.free_port()
        cmd = build_command(*self.cmd_args[:3], self.port, self.cmd_args[3])
        log(f"Starting llama-server on port {self.port}")
        log_file = server_log_path("llama-server")
        self.proc = procs.spawn(cmd, log_file=log_file)
        try:
            procs.wait_http(self.base_url + "/health", timeout, self.proc)
        except Exception:
            self.stop()
            procs.log_tail(log_file)
            raise

    def complete(self, prompt: str, schema: dict | None = None, n_predict: int = 4096,
                 temperature: float = 0.8, timeout: float = 1800) -> str:
        body = {"prompt": prompt, "n_predict": n_predict, "temperature": temperature, "stream": False}
        if schema is not None:
            body["json_schema"] = schema
        resp = requests.post(self.base_url + "/completion", json=body, timeout=timeout)
        resp.raise_for_status()
        return resp.json().get("content", "")

    def chat(self, prompt: str, schema: dict | None = None, max_tokens: int = 32768,
             temperature: float = 0.7, no_think: bool = False, timeout: float = 1800) -> str:
        """One user message through the model's chat template (instruct models need it), the answer
        constrained to `schema` when given."""
        body = {"model": "local", "messages": [{"role": "user", "content": prompt}],
                "max_tokens": max_tokens, "temperature": temperature}
        if schema is not None:
            body["response_format"] = {"type": "json_schema", "json_schema": {"name": "response", "schema": schema}}
        if no_think:
            body["chat_template_kwargs"] = {"enable_thinking": False}
        resp = requests.post(self.base_url + "/v1/chat/completions", json=body, timeout=timeout)
        resp.raise_for_status()
        return (resp.json()["choices"][0]["message"].get("content") or "")

    def complete_json(self, prompt: str, schema: dict, **kw) -> dict:
        return json.loads(self.complete(prompt, schema, **kw))

    def stop(self) -> None:
        procs.stop(self.proc)
        self.proc = None

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *exc):
        self.stop()
