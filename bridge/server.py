"""Local bridge: serves the UI and speaks Gaia V3 to the earbuds over RFCOMM SPP.

Run:  python server.py [--port 8765] [--no-open]
UI:   http://127.0.0.1:8765  (or the hosted copy on GitHub Pages, which calls this bridge)
"""
import argparse
import json
import mimetypes
import os
import queue
import threading
import time
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import gaia
import volume

ROOT = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(os.path.dirname(ROOT), "docs")

app = None


class App:
    def __init__(self):
        self.session = gaia.GaiaSession()
        self.session.on_change = self._broadcast
        self.subscribers = set()
        self.lock = threading.Lock()
        self.log = []
        self._connect_lock = threading.Lock()
        self.volume = volume.EndpointVolume()
        self.volume_error = None

    # ---- plumbing
    def log_line(self, text):
        with self.lock:
            self.log.append({"t": time.strftime("%H:%M:%S"), "text": text})
            del self.log[:-80]

    def volume_state(self):
        try:
            v = self.volume.get()
            self.volume_error = None
            return v
        except Exception as e:
            self.volume_error = str(e)
            return {"level": None, "muted": None}

    def state(self):
        snap = self.session.snapshot()
        snap["anc_modes"] = [{"value": m, "label": gaia.ANC_MODES[m]} for m in gaia.ANC_SUPPORTED]
        snap["anc_label"] = gaia.ANC_MODES.get(snap.get("anc"), None)
        snap["paired"] = [{"name": n.strip("\x00 "), "mac": m} for n, m in gaia.paired_devices()]
        snap["log"] = list(self.log)
        snap["volume"] = self.volume_state()
        snap["volume_error"] = self.volume_error
        return snap

    def _broadcast(self, _state):
        payload = json.dumps(self.state()).encode()
        with self.lock:
            dead = [q for q in self.subscribers if not self._push(q, payload)]
            for q in dead:
                self.subscribers.discard(q)

    @staticmethod
    def _push(q, payload):
        try:
            q.put_nowait(payload)
            return True
        except queue.Full:
            return False

    def subscribe(self):
        q = queue.Queue(maxsize=8)
        with self.lock:
            self.subscribers.add(q)
        return q

    def unsubscribe(self, q):
        with self.lock:
            self.subscribers.discard(q)

    # ---- link management
    def ensure_link(self):
        with self._connect_lock:
            if self.session.state.get("connected") and self.session._alive:
                return
            name, mac = gaia.find_mirage()
            if not mac:
                raise RuntimeError("MOONDROP MIRAGE is not paired with this PC")
            try:
                self.session.connect(mac, name)
                self.log_line(f"connected to {name.strip(chr(0) + ' ')}")
            except Exception as e:
                self.log_line(f"connect failed: {e}")
                raise

    def call(self, fn, *args, **kwargs):
        self.ensure_link()
        try:
            return fn(*args, **kwargs)
        except (TimeoutError, ConnectionError, OSError) as first:
            self.log_line(f"{type(first).__name__} - reconnecting")
            self.session.disconnect()
            time.sleep(0.4)
            self.ensure_link()
            return fn(*args, **kwargs)

    def watchdog(self, interval=8.0):
        """Keep trying to reach the earbuds when they power on after the bridge starts."""
        last_error = None
        while True:
            time.sleep(interval)
            if self.session.state.get("connected") and self.session._alive:
                last_error = None
                continue
            try:
                self.ensure_link()
                last_error = None
            except Exception as exc:
                message = str(exc)
                if message != last_error:
                    self.log_line(f"waiting for earbuds ({message})")
                    last_error = message


def parse_hex(text):
    return bytes.fromhex((text or "").replace(" ", "").replace("0x", ""))


class Handler(BaseHTTPRequestHandler):
    server_version = "mirage-bridge/2.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    # ---- CORS: the UI may be served from github.io (https) and call http://127.0.0.1
    def _cors(self):
        origin = self.headers.get("Origin")
        self.send_header("Access-Control-Allow-Origin", origin or "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Private-Network", "true")
        self.send_header("Vary", "Origin")

    def _json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._cors()
        self.end_headers()
        self.wfile.write(body)

    def _error(self, exc, code=400):
        self._json({"error": f"{type(exc).__name__}: {exc}"}, code)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}") if n else {}

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        path = self.path.split("?")[0]
        if path in ("/status", "/api/status"):
            return self._json(self._status())
        if path == "/api/state":
            return self._json(app.state())
        if path == "/api/devices":
            return self._json([{"name": n.strip("\x00 "), "mac": m} for n, m in gaia.paired_devices()])
        if path == "/api/stream":
            return self._stream()
        return self._static(path)

    def _status(self):
        """Compact shape used by the single-file rack UI."""
        s = app.state()
        return {
            "left_battery": s["battery"]["left"],
            "right_battery": s["battery"]["right"],
            "fw": s["firmware"],
            "sn_l": s["sn_left"],
            "sn_r": s["sn_right"],
            "multipoint": bool(s.get("multipoint")),
            "peer_devices": s.get("peers") or [],
            "anc_mode": {0: "normal", 2: "ambient", 4: "anc"}.get(s.get("anc")),
            "connected": s["connected"],
            "error": s.get("error"),
        }

    def do_POST(self):
        path = self.path.split("?")[0]
        try:
            body = self._body()
            if path == "/anc":
                aliases = {"anc": 4, "adaptive": 4, "normal": 0, "off": 0, "ambient": 2, "transparent": 2}
                mode = body.get("mode")
                value = int(body["value"]) if "value" in body else aliases.get(str(mode).lower())
                if value is None:
                    raise ValueError(f"unknown anc mode {mode!r}")
                app.call(app.session.set_anc, value)
                return self._json(self._status())
            if path == "/multipoint":
                enabled = bool(body.get("enabled", body.get("on", True)))
                app.call(app.session.set_multipoint, enabled)
                return self._json(self._status())
            if path in ("/raw_command", "/raw"):
                payload = parse_hex(body.get("payload", ""))
                feat, cmd = int(body["feature"]), int(body["cmd"])
                p, typ = app.call(app.session.request, feat, cmd, payload, 1.5)
                return self._json({"type": typ, "payload": p.hex(" ")})
            if path == "/api/connect":
                app.session.disconnect()
                app.ensure_link()
                return self._json(app.state())
            if path == "/api/disconnect":
                app.session.disconnect()
                app.log_line("disconnected")
                return self._json(app.state())
            if path == "/api/anc":
                app.call(app.session.set_anc, int(body["mode"]))
                return self._json(app.state())
            if path == "/api/multipoint":
                app.call(app.session.set_multipoint, bool(body["enabled"]))
                return self._json(app.state())
            if path == "/api/refresh":
                app.call(app.session.refresh_all)
                return self._json(app.state())
            if path == "/api/volume":
                if "level" in body:
                    app.volume.set_level(float(body["level"]))
                if "muted" in body:
                    app.volume.set_mute(bool(body["muted"]))

                return self._json(app.state())
            if path == "/api/power_off":
                app.call(app.session.power_off)
                app.log_line("power-off sent")
                return self._json(app.state())
            if path == "/api/eq/preset":
                app.call(app.session.set_eq_preset, int(body["id"]))
                return self._json(app.state())
            if path == "/api/eq/bands":
                app.call(app.session.set_eq, body["bands"], body.get("pregain"))
                app.log_line("EQ written")
                return self._json(app.state())
            if path == "/api/raw":
                payload = parse_hex(body.get("payload", ""))
                p, typ = app.call(app.session.request, int(body["feature"]), int(body["cmd"]), payload, 1.5)
                return self._json({"type": typ, "payload": p.hex(" ")})
            return self._json({"error": "not found"}, 404)
        except Exception as e:
            traceback.print_exc()
            self._error(e)

    # ---- static files
    def _static(self, path):
        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        full = os.path.normpath(os.path.join(WEB, rel))
        if not full.startswith(WEB) or not os.path.isfile(full):
            self.send_error(404)
            return
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        with open(full, "rb") as f:
            data = f.read()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    # ---- server-sent events
    def _stream(self):
        q = app.subscribe()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self._cors()
        self.end_headers()
        try:
            self.wfile.write(b"retry: 2000\n\n")
            self.wfile.write(b"data: " + json.dumps(app.state()).encode() + b"\n\n")
            self.wfile.flush()
            while True:
                try:
                    payload = q.get(timeout=15)
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    continue
                self.wfile.write(b"data: " + payload + b"\n\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            app.unsubscribe(q)


def make_server(port=8765):
    """Create the app and an HTTP server bound to loopback. Returns (app, server, url)."""
    global app
    app = App()
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    threading.Thread(target=app.watchdog, daemon=True).start()
    return app, server, f"http://127.0.0.1:{port}/"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-open", action="store_true")
    args = ap.parse_args()

    inst, server, url = make_server(args.port)
    print(f"Mirage bridge -> {url}")
    print(f"serving UI from {WEB}")

    threading.Thread(target=lambda: (time.sleep(0.3), inst.ensure_link()), daemon=True).start()
    if not args.no_open:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        inst.session.disconnect()


if __name__ == "__main__":
    main()




