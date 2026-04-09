"""
Autofatture Desktop — PyWebView launcher.
Avvia Flask in background e apre l'app in una finestra nativa macOS.
"""
import os
import sys
import threading

# When running as a .app bundle, set the working directory to the Resources folder
# so Flask can find templates/, prompt.md, .env etc.
if getattr(sys, "frozen", False):
    bundle_dir = os.path.dirname(os.path.abspath(__file__))
    os.chdir(bundle_dir)

import webview

from app import app

PORT = 5050


def start_flask():
    app.run(port=PORT, debug=False, use_reloader=False)


if __name__ == "__main__":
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
    )
    webview.start()
