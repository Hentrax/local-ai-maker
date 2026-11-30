"""Entry point: starts the local server and opens the pywebview window."""
from __future__ import annotations

import sys
import threading
from pathlib import Path

from . import procs
from .app import State, create_app, open_at_launch
from .journal import log


class Api:
    """Native dialogs exposed to the page (window.pywebview.api)."""

    window = None

    def pick_file(self) -> str:
        import webview

        res = self.window.create_file_dialog(webview.OPEN_DIALOG, file_types=("Local AI Maker template (*.laim)",))
        return res[0] if res else ""

    def pick_folder(self) -> str:
        import webview

        res = self.window.create_file_dialog(webview.FOLDER_DIALOG)
        return res[0] if res else ""

    def pick_exe(self) -> str:
        import webview

        res = self.window.create_file_dialog(webview.OPEN_DIALOG)
        return res[0] if res else ""


def main(argv: list[str] | None = None) -> None:
    """`argv`: a template to open at start, as Windows passes it on a double-click on a .laim file."""
    import uvicorn
    import webview

    args = sys.argv[1:] if argv is None else argv
    state = State()
    port = procs.free_port()
    server = uvicorn.Server(uvicorn.Config(create_app(state), host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    log(f"Local AI Maker started on 127.0.0.1:{port}")
    if args:
        open_at_launch(state, args[0])
    api = Api()
    api.window = webview.create_window("Local AI Maker", f"http://127.0.0.1:{port}/",
                                       js_api=api, width=1100, height=800)
    webview.start(icon=str(Path(__file__).with_name("web") / "icon.ico"))   # window and taskbar icon
    server.should_exit = True


if __name__ == "__main__":
    main()
