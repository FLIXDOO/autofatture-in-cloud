"""
Autofatture Desktop — PyWebView launcher.
Avvia Flask in background e apre l'app in una finestra nativa macOS.
"""
import base64
import os
import sys
import threading

# When running as a .app bundle, set the working directory to the Resources folder
# so Flask can find templates/, prompt.md, etc.
if getattr(sys, "frozen", False):
    bundle_dir = os.path.dirname(os.path.abspath(__file__))
    os.chdir(bundle_dir)

import webview

from app import app

PORT = 5050


class Api:
    """Exposed to JS as window.pywebview.api"""

    def save_file(self, b64data: str, filename: str) -> str:
        """Open a native Save dialog and write the file bytes."""
        windows = webview.windows
        if not windows:
            return "error:no window"
        result = windows[0].create_file_dialog(
            webview.SAVE_DIALOG,
            save_filename=filename,
        )
        if not result:
            return "cancelled"
        path = result if isinstance(result, str) else result[0]
        try:
            with open(path, "wb") as f:
                f.write(base64.b64decode(b64data))
            return f"ok:{path}"
        except Exception as e:
            return f"error:{e}"


def start_flask():
    app.run(port=PORT, debug=False, use_reloader=False)


if __name__ == "__main__":
    api = Api()

    # Start Flask in a daemon thread
    server = threading.Thread(target=start_flask, daemon=True)
    server.start()

    # Open native window
    webview.create_window(
        "Autofatture",
        f"http://127.0.0.1:{PORT}",
        width=950,
        height=750,
        min_size=(700, 500),
        js_api=api,
    )
    webview.start()
