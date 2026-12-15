"""Reading an exported template and checking it can be opened by this reader."""
from __future__ import annotations

import json
from pathlib import Path

from . import __version__

SUPPORTED_FORMAT_MAJOR = 1   # 1.0 and 1.1 (GGUF `parts`) are both read; a newer minor only adds ignorable keys
# A template is a JSON document saved as .laim: the extension tells a Local AI Maker template from
# any other JSON file (README, "The .laim template format").
EXTENSION = ".laim"
NOT_LAIM = "Local AI Maker opens template files ending in .laim."
NOT_LAIM_ACTION = "Choose the .laim file of the template."


class TemplateError(Exception):
    """A template cannot be used. `action` tells the user what to do."""

    def __init__(self, message: str, action: str = ""):
        super().__init__(message)
        self.action = action


def parse_version(text: str) -> tuple[int, ...]:
    try:
        return tuple(int(p) for p in str(text).strip().split("."))
    except ValueError:
        raise TemplateError(f"Invalid version number: {text!r}") from None


def check_compat(doc: dict, reader_version: str = __version__) -> None:
    fv = doc.get("format_version")
    if not fv:
        raise TemplateError("This file has no format_version: not a Local AI Maker template.")
    if parse_version(fv)[0] > SUPPORTED_FORMAT_MAJOR:
        raise TemplateError(
            f"This template uses format {fv}, newer than this reader supports "
            f"(format {SUPPORTED_FORMAT_MAJOR}.x).",
            action="Update Local AI Maker, then open the template again.",
        )
    need = (doc.get("requires") or {}).get("reader_min")
    if need and parse_version(need) > parse_version(reader_version):
        raise TemplateError(
            f"This template needs Local AI Maker {need} or newer (you have {reader_version}).",
            action="Update Local AI Maker, then open the template again.",
        )


def load_template(path: str | Path) -> dict:
    if Path(path).suffix.lower() != EXTENSION:
        raise TemplateError(NOT_LAIM, action=NOT_LAIM_ACTION)
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise TemplateError(f"Cannot read the file: {exc}") from exc
    except ValueError as exc:
        raise TemplateError(f"The file is not valid JSON: {exc}") from exc
    if not isinstance(doc, dict):
        raise TemplateError("The file is not a template (expected a JSON object).")
    check_compat(doc)
    return doc
