"""Entry point: starts the local server and opens the pywebview window."""
from __future__ import annotations

import threading

from . import procs
from .app import create_app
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


def main() -> None:
    import uvicorn
    import webview

    port = procs.free_port()
    server = uvicorn.Server(uvicorn.Config(create_app(), host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    log(f"Local AI Maker started on 127.0.0.1:{port}")
    api = Api()
    api.window = webview.create_window("Local AI Maker", f"http://127.0.0.1:{port}/",
                                       js_api=api, width=1100, height=800)
    webview.start()
    server.should_exit = True


if __name__ == "__main__":
    main()
