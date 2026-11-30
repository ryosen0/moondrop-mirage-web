"""MOONDROP MIRAGE control over Bluetooth Classic RFCOMM SPP — Gaia V3 (Windows, stdlib only).

Protocol facts reverse-engineered in MoondropMirageHarmony's PROTOCOL.md (MIT) and
verified live against firmware 3.5.2.

Transport frame:  FF | VER | FLAGS | LEN(payload len) | V3PDU
V3PDU:            vendor U16BE (29 = QTIL V3) | cmdDesc U16BE | payload
cmdDesc:          feature[9:15] | type[7:8] | command[0:6]
"""
import ctypes
import json
import queue
import socket
import threading
import time
import winreg
from ctypes import (POINTER, Structure, c_char, c_char_p, c_int, c_ubyte, c_uint32,
                    c_ulong, c_ulonglong, c_ushort, c_void_p, create_string_buffer)

SOF = 0xFF
VER_V1 = 0x01
VER_V3 = 0x04
VENDOR_QTIL_V1V2 = 10
VENDOR_QTIL_V3 = 29

CMD, NOTIF, RESP, ERR = 0, 1, 2, 3

FEAT_BASIC = 0
FEAT_ANC = 2
FEAT_MUSIC = 5
FEAT_BATTERY = 13
FEAT_DAC_GAIN = 15
FEAT_CODEC = 16
FEAT_LED = 19
FEAT_MULTIPOINT = 20
FEAT_TOUCHV2 = 22
FEAT_ANC_V2 = 32

ANC_MODES = {0: "Off", 1: "ANC", 2: "Transparency", 3: "Anti-wind", 4: "Adaptive ANC", 5: "Live"}
# Modes the Mirage firmware actually accepts (1 / 3 / 5 answer with an error frame).
ANC_SUPPORTED = [0, 2, 4]

AF_BTH, SOCK_STREAM, BTHPROTO_RFCOMM = 32, 1, 3


# --------------------------------------------------------------------------- framing
def build(feat, typ, cmd, payload=b"", vendor=VENDOR_QTIL_V3):
    desc = ((feat & 0x7F) << 9) | ((typ & 3) << 7) | (cmd & 0x7F)
    pdu = bytes([vendor >> 8, vendor & 0xFF, desc >> 8, desc & 0xFF]) + bytes(payload)
    return bytes([SOF, VER_V3, 0x00, len(payload)]) + pdu


def parse_frames(buf):
    """Split a byte stream into Gaia frames. Returns (frames, remainder)."""
    frames, i = [], 0
    while i + 4 <= len(buf):
        if buf[i] != SOF:
            i += 1
            continue
        if i + 8 > len(buf):
            break
        total = 8 + buf[i + 3]
        if i + total > len(buf):
            break
        pdu = buf[i + 4:i + total]
        desc = (pdu[2] << 8) | pdu[3]
        frames.append({
            "vendor": (pdu[0] << 8) | pdu[1],
            "feature": (desc >> 9) & 0x7F,
            "type": (desc >> 7) & 3,
            "cmd": desc & 0x7F,
            "payload": pdu[4:],
        })
        i += total
    return frames, buf[i:]


def decode_battery(payload):
    """TLV: 01 LL 02 RR 03 CC, 0xFF = channel not reported."""
    out = {"left": None, "right": None, "case": None}
    for i in range(0, len(payload) - 1, 2):
        k, v = payload[i], payload[i + 1]
        if v == 0xFF or v > 100:
            continue
        if k == 1:
            out["left"] = v
        elif k == 2:
            out["right"] = v
        elif k == 3:
            out["case"] = v
    return out


# --------------------------------------------------------------------------- parametric EQ
EQ_BAND_COUNT = 10
EQ_CUSTOM_ID = 0x3F
EQ_TYPES = {0: "Peak", 1: "Low shelf", 2: "High shelf"}


def decode_bands(payload):
    """[start][end][pregain i16 BE] then N * [freq u16BE][Q*4096 u16BE][type u8][gain*60 i16BE]."""
    if len(payload) < 4:
        raise ValueError("short EQ payload")
    pregain = int.from_bytes(payload[2:4], "big", signed=True) / 60
    body = payload[4:]
    bands = []
    for i in range(0, len(body) - 6, 7):
        bands.append({
            "freq": int.from_bytes(body[i:i + 2], "big"),
            "q": round(int.from_bytes(body[i + 2:i + 4], "big") / 4096, 4),
            "type": body[i + 4],
            "gain": int.from_bytes(body[i + 5:i + 7], "big", signed=True) / 60,
        })
    return {"start": payload[0], "end": payload[1], "pregain": pregain, "bands": bands}


def encode_bands(start, bands, pregain=0.0):
    out = bytearray([start, start + len(bands) - 1])
    out += int(round(pregain * 60)).to_bytes(2, "big", signed=True)
    for b in bands:
        freq = max(1, min(65535, int(b["freq"])))
        q = max(1, min(65535, int(round(b["q"] * 4096))))
        typ = int(b.get("type", 0)) & 0xFF
        gain = max(-32768, min(32767, int(round(b["gain"] * 60))))
        out += freq.to_bytes(2, "big") + q.to_bytes(2, "big") + bytes([typ])
        out += gain.to_bytes(2, "big", signed=True)
    return bytes(out)


# --------------------------------------------------------------------------- winsock
class _WSA(Structure):
    _fields_ = [("wVersion", c_ushort), ("wHighVersion", c_ushort),
                ("szDescription", c_char * 257), ("szSystemStatus", c_char * 129),
                ("iMaxSockets", c_ushort), ("iMaxUdpDg", c_ushort), ("lpVendorInfo", c_char_p)]


class _GUID(Structure):
    _fields_ = [("Data1", c_uint32), ("Data2", c_ushort), ("Data3", c_ushort), ("Data4", c_ubyte * 8)]


class _SOCKADDR_BTH(Structure):
    _pack_ = 1  # matches Windows ws2bth.h packing
    _fields_ = [("addressFamily", c_ushort), ("btAddr", c_ulonglong),
                ("serviceClassId", _GUID), ("port", c_ulong)]


_SPP_GUID = _GUID(0x00001101, 0x0000, 0x1000,
                  (c_ubyte * 8)(0x80, 0x00, 0x00, 0x80, 0x5F, 0x9B, 0x34, 0xFB))
_ws = ctypes.WinDLL("ws2_32", use_last_error=True)
_ws.WSAStartup.argtypes = (c_ushort, POINTER(_WSA))
_ws.socket.argtypes = (c_int, c_int, c_int)
_ws.socket.restype = c_void_p
_ws.connect.argtypes = (c_void_p, c_void_p, c_int)
_ws.send.argtypes = (c_void_p, c_char_p, c_int, c_int)
_ws.recv.argtypes = (c_void_p, c_char_p, c_int, c_int)
_ws.setsockopt.argtypes = (c_void_p, c_int, c_int, c_void_p, c_int)
_ws.closesocket.argtypes = (c_void_p,)
_ws.shutdown.argtypes = (c_void_p, c_int)


def _mac_to_u64(mac):
    v = 0
    for part in mac.replace("-", ":").split(":"):
        v = (v << 8) | int(part, 16)
    return v


def paired_devices():
    """[(name, mac)] straight from the Windows Bluetooth stack registry key."""
    out = []
    path = r"SYSTEM\CurrentControlSet\Services\BTHPORT\Parameters\Devices"
    try:
        root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path)
    except OSError:
        return out
    for i in range(winreg.QueryInfoKey(root)[0]):
        sub = winreg.EnumKey(root, i)
        mac = ":".join(sub[j:j + 2] for j in range(0, 12, 2)).upper()
        name = ""
        try:
            with winreg.OpenKey(root, sub) as dk:
                val, _ = winreg.QueryValueEx(dk, "Name")
                name = (val.decode("utf-8", "ignore") if isinstance(val, bytes) else str(val)).strip("\x00 ")
        except OSError:
            pass
        out.append((name, mac))
    return out


class SppTransport:
    def __init__(self, mac, channel=0):
        self.mac, self.channel, self._sock = mac, channel, None

    def connect(self, timeout_s=15):
        wsa = _WSA()
        if _ws.WSAStartup(0x0202, ctypes.byref(wsa)) != 0:
            raise OSError("WSAStartup failed")
        sock = _ws.socket(AF_BTH, SOCK_STREAM, BTHPROTO_RFCOMM)
        if not sock or sock == ctypes.c_void_p(-1).value:
            raise OSError(ctypes.get_last_error(), "cannot create RFCOMM socket")
        sa = _SOCKADDR_BTH()
        sa.addressFamily = AF_BTH
        sa.btAddr = _mac_to_u64(self.mac)
        sa.serviceClassId = _SPP_GUID
        sa.port = self.channel
        if _ws.connect(ctypes.c_void_p(sock), ctypes.byref(sa), ctypes.sizeof(sa)) != 0:
            err = ctypes.get_last_error()
            _ws.closesocket(ctypes.c_void_p(sock))
            raise OSError(err, "RFCOMM connect failed (earbuds out of range / not paired?)")
        ms = c_ulong(int(timeout_s * 1000))
        _ws.setsockopt(ctypes.c_void_p(sock), 0xFFFF, 0x1005, ctypes.byref(ms), 4)  # SO_SNDTIMEO
        self._sock = ctypes.c_void_p(sock)

    def send(self, data):
        n = _ws.send(self._sock, data, len(data), 0)
        if n <= 0:
            raise OSError(ctypes.get_last_error(), "RFCOMM send failed")
        return n

    def recv(self, n=1024, timeout_s=1.0):
        ms = c_ulong(int(timeout_s * 1000))
        _ws.setsockopt(self._sock, 0xFFFF, 0x1006, ctypes.byref(ms), 4)  # SO_RCVTIMEO
        buf = create_string_buffer(n)
        r = _ws.recv(self._sock, buf, n, 0)
        if r > 0:
            return buf.raw[:r]
        if r == 0:
            raise ConnectionError("earbuds closed the RFCOMM channel")
        err = ctypes.get_last_error()
        if err in (10060, 10035):  # WSAETIMEDOUT / WSAEWOULDBLOCK
            return b""
        raise OSError(err, "RFCOMM recv failed")

    def close(self):
        if self._sock:
            try:
                _ws.shutdown(self._sock, 2)
                _ws.closesocket(self._sock)
            except OSError:
                pass
            self._sock = None


# --------------------------------------------------------------------------- session
class GaiaSession:
    """One SPP link + command/response correlation + live state cache."""

    def __init__(self):
        self.state = {
            "connected": False, "mac": None, "name": None,
            "battery": {"left": None, "right": None, "case": None},
            "anc": None, "firmware": None, "sn_left": None, "sn_right": None,
            "peers": [], "codec": None,
            "eq": {"active": None, "presets": [], "pregain": 0, "bands": []},
            "error": None,
        }
        self.on_change = None          # set by server: callable(state)
        self._lock = threading.Lock()
        self._pending = {}
        self._tx = None
        self._rx_thread = None
        self._alive = False
        self._notifications = queue.Queue()
        self._poll_stop = threading.Event()

    # -- lifecycle
    def connect(self, mac, name=None):
        self.disconnect()
        tx = SppTransport(mac)
        tx.connect()
        self._tx = tx
        self._alive = True
        self._pending.clear()
        self._buf = b""
        self._rx_thread = threading.Thread(target=self._reader, daemon=True)
        self._rx_thread.start()
        # V1 version negotiation (captured on the wire from the official app)
        tx.send(bytes([0xFF, VER_V1, 0x00, 0x00, 0x00, 0x0A, 0x03, 0x00]))
        with self._lock:
            self.state.update(connected=True, mac=mac, name=name or mac, error=None)
        self._notify()
        self.refresh_all()
        self._poll_stop = threading.Event()  # fresh event, so an older poll loop stays stopped
        threading.Thread(target=self._poll_loop, daemon=True).start()

    def disconnect(self):
        self._poll_stop.set()
        self._alive = False
        if self._tx:
            self._tx.close()
            self._tx = None
        with self._lock:
            self.state["connected"] = False
        self._notify()

    def _notify(self):
        cb = self.on_change
        if cb:
            try:
                cb(self.snapshot())
            except Exception:
                pass

    def snapshot(self):
        with self._lock:
            s = dict(self.state)
            s["battery"] = dict(self.state["battery"])
            s["peers"] = list(self.state["peers"])
            s["eq"] = json.loads(json.dumps(self.state["eq"]))
            return s

    # -- io
    def _reader(self):
        buf = b""
        while self._alive:
            try:
                chunk = self._tx.recv()
            except Exception as e:
                if self._alive:
                    with self._lock:
                        self.state.update(connected=False, error=str(e))
                    self._alive = False
                    self._notify()
                return
            if not chunk:
                continue
            buf += chunk
            frames, buf = parse_frames(buf)
            for f in frames:
                self._handle(f)

    def _handle(self, f):
        key = (f["feature"], f["cmd"])
        if f["type"] in (RESP, ERR):
            waiter = self._pending.pop(key, None)
            if waiter is not None:
                waiter(f)
        if f["type"] in (RESP, NOTIF):
            if f["feature"] == FEAT_BATTERY and f["cmd"] == 1:
                with self._lock:
                    self.state["battery"] = decode_battery(f["payload"])
                self._notify()
            elif f["feature"] == FEAT_ANC_V2 and f["cmd"] == 1 and f["payload"]:
                with self._lock:
                    self.state["anc"] = f["payload"][0]
                self._notify()

    def request(self, feat, cmd, payload=b"", timeout=2.0):
        if not self._alive:
            raise ConnectionError("not connected")
        done = threading.Event()
        box = {}

        def waiter(f):
            box["frame"] = f
            done.set()

        self._pending[(feat, cmd)] = waiter
        self._tx.send(build(feat, CMD, cmd, payload))
        if not done.wait(timeout):
            self._pending.pop((feat, cmd), None)
            raise TimeoutError(f"no reply to feature {feat} cmd {cmd}")
        f = box["frame"]
        return f["payload"], f["type"]

    # -- high level
    def get_battery(self):
        payload, _ = self.request(FEAT_BATTERY, 1, b"\x01\x02")
        levels = decode_battery(payload)
        with self._lock:
            self.state["battery"] = levels
        self._notify()
        return levels

    def get_anc(self):
        payload, _ = self.request(FEAT_ANC_V2, 3)
        mode = payload[0] if payload else None
        with self._lock:
            self.state["anc"] = mode
        self._notify()
        return mode

    def set_anc(self, mode):
        self.request(FEAT_ANC_V2, 4, bytes([mode]))
        with self._lock:
            self.state["anc"] = mode
        self._notify()
        return mode

    def get_firmware(self):
        payload, _ = self.request(FEAT_BASIC, 5)
        fw = payload.decode("ascii", "ignore").strip("\x00")
        with self._lock:
            self.state["firmware"] = fw
        self._notify()
        return fw

    def get_sn(self):
        left, _ = self.request(FEAT_BASIC, 20)
        right, _ = self.request(FEAT_BASIC, 21)
        with self._lock:
            self.state["sn_left"] = left.decode("ascii", "ignore").strip("\x00")
            self.state["sn_right"] = right.decode("ascii", "ignore").strip("\x00")
        self._notify()
        return self.state["sn_left"], self.state["sn_right"]

    def get_peers(self):
        payload, _ = self.request(FEAT_MULTIPOINT, 5)
        peers = []
        if len(payload) >= 9:
            # 00 12 | 6-byte MAC (little endian) | peer name
            mac = ":".join(f"{b:02X}" for b in payload[2:8][::-1])
            name = payload[8:].decode("ascii", "ignore").strip("\x00 ")
            if name:
                peers.append({"mac": mac, "name": name})
        with self._lock:
            self.state["peers"] = peers
        self._notify()
        return peers

    def power_off(self):
        """Experimental: POWER_CONTROL feature, unverified reply (fire and forget)."""
        self._tx.send(build(24, CMD, 1))
        return True

    # -- parametric EQ (MUSIC_PROCESSING feature, verified write path)
    def get_eq(self):
        presets = []
        try:
            payload, _ = self.request(FEAT_MUSIC, 1, timeout=1.2)
            if len(payload) > 1:
                presets = list(payload[1:1 + payload[0]])
        except (TimeoutError, ConnectionError):
            pass
        try:
            payload, _ = self.request(FEAT_MUSIC, 2, timeout=1.2)
            active = payload[0] if payload else None
        except (TimeoutError, ConnectionError):
            active = None
        payload, _ = self.request(FEAT_MUSIC, 5, bytes([0, EQ_BAND_COUNT - 1]))
        eq = decode_bands(payload)
        eq["active"] = active
        eq["presets"] = presets
        with self._lock:
            self.state["eq"] = eq
        self._notify()
        return eq

    def set_eq_preset(self, preset_id):
        # The earbuds don't acknowledge SET_PRESET; read the state back instead.
        try:
            self.request(FEAT_MUSIC, 3, bytes([preset_id]), timeout=0.8)
        except (TimeoutError, ConnectionError):
            pass
        time.sleep(0.2)
        return self.get_eq()

    def set_eq(self, bands, pregain=None):
        """Write the 10-band user EQ. Bands are dicts: freq, q, type, gain (dB)."""
        if len(bands) != EQ_BAND_COUNT:
            raise ValueError(f"expected {EQ_BAND_COUNT} bands")
        if pregain is None:
            pregain = -(max(b["gain"] for b in bands) + 0.2)
        self.set_eq_preset(EQ_CUSTOM_ID)
        time.sleep(0.2)
        # one packet carries all bands (74 bytes is well under the 255-byte length field)
        payload = encode_bands(0, bands, pregain)
        try:
            self.request(FEAT_MUSIC, 6, payload, timeout=1.2)
        except (TimeoutError, ConnectionError):
            pass  # SET has no ack on this firmware
        time.sleep(0.2)
        return self.get_eq()


    def refresh_all(self):
        for fn in (self.get_firmware, self.get_battery, self.get_anc, self.get_sn, self.get_peers, self.get_eq):
            try:
                fn()
            except Exception as e:
                with self._lock:
                    self.state["error"] = f"{fn.__name__}: {e}"

    def _poll_loop(self):
        while not self._poll_stop.is_set():
            if self._poll_stop.wait(3.0):
                break
            if not self._alive:
                break
            try:
                self.get_battery()
                self.get_anc()
            except Exception:
                pass


def find_mirage():
    for name, mac in paired_devices():
        if "MIRAGE" in name.upper():
            return name.strip("\x00 "), mac
    return None, None


if __name__ == "__main__":
    import json
    name, mac = find_mirage()
    if not mac:
        raise SystemExit("MOONDROP MIRAGE not found among paired devices")
    s = GaiaSession()
    s.connect(mac, name)
    time.sleep(1.0)
    print(json.dumps(s.snapshot(), indent=2, ensure_ascii=False))
    s.disconnect()


