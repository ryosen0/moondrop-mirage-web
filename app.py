"""Desktop launcher: runs the bridge and opens the panel.

Native window when pywebview is installed (`pip install pywebview`), otherwise the
default browser. Works on Windows, macOS and Linux; the Bluetooth and volume layers
pick their platform backend in bridge/transport.py and bridge/volume.py.
"""
import os
import sys
import threading
import time
import webbrowser

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(ROOT, "bridge"))

import server  # noqa: E402

PORT = int(os.environ.get("MIRAGE_PORT", "8765"))


def main():
    inst, srv, url = server.make_server(PORT)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    threading.Thread(target=lambda: (time.sleep(0.3), inst.ensure_link()), daemon=True).start()
    print(f"Mirage Control -> {url}")

    try:
        import webview  # pywebview

        webview.create_window("Mirage Control", url, width=1120, height=780, min_size=(880, 620))
        webview.start()
        return
    except Exception as exc:  # not installed, or no GUI backend on this box
        print(f"native window unavailable ({exc.__class__.__name__}); using the browser")

    webbrowser.open(url)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
