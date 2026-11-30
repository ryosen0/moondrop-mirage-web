"""Bluetooth Classic RFCOMM (SPP) transport and paired-device discovery per OS.

Windows: ctypes -> ws2_32 (no dependencies, WinRT not needed)
Linux:   kernel AF_BLUETOOTH socket (Python built in)
macOS:   IOBluetooth via pyobjc (`pip install pyobjc-framework-IOBluetooth`)
"""
import ctypes
import platform
import socket
import subprocess
import sys
import time
from ctypes import (POINTER, Structure, c_char, c_char_p, c_int, c_ubyte, c_uint32,
                    c_ulong, c_ulonglong, c_ushort, c_void_p, create_string_buffer)

SYSTEM = platform.system()  # 'Windows' | 'Linux' | 'Darwin'


# --------------------------------------------------------------------------- Windows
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


def _mac_to_int(mac):
    value = 0
    for part in mac.replace("-", ":").split(":"):
        value = (value << 8) | int(part, 16)
    return value


class _WindowsSpp:
    def __init__(self, mac, channel=0):
        self.mac, self.channel, self._sock, self._ws = mac, channel, None, None

    def connect(self, timeout_s=15):
        ws = ctypes.WinDLL("ws2_32", use_last_error=True)
        ws.WSAStartup.argtypes = (c_ushort, POINTER(_WSA))
        ws.socket.argtypes = (c_int, c_int, c_int)
        ws.socket.restype = c_void_p
        ws.connect.argtypes = (c_void_p, c_void_p, c_int)
        ws.send.argtypes = (c_void_p, c_char_p, c_int, c_int)
        ws.recv.argtypes = (c_void_p, c_char_p, c_int, c_int)
        ws.setsockopt.argtypes = (c_void_p, c_int, c_int, c_void_p, c_int)
        ws.shutdown.argtypes = (c_void_p, c_int)
        ws.closesocket.argtypes = (c_void_p,)
        self._ws = ws

        wsa = _WSA()
        if ws.WSAStartup(0x0202, ctypes.byref(wsa)) != 0:
            raise OSError("WSAStartup failed")
        sock = ws.socket(32, 1, 3)  # AF_BTH, SOCK_STREAM, BTHPROTO_RFCOMM
        if not sock or sock == ctypes.c_void_p(-1).value:
            raise OSError(ctypes.get_last_error(), "cannot create RFCOMM socket")
        sa = _SOCKADDR_BTH()
        sa.addressFamily = 32
        sa.btAddr = _mac_to_int(self.mac)
        sa.serviceClassId = _SPP_GUID
        sa.port = self.channel
        if ws.connect(ctypes.c_void_p(sock), ctypes.byref(sa), ctypes.sizeof(sa)) != 0:
            err = ctypes.get_last_error()
            ws.closesocket(ctypes.c_void_p(sock))
            raise OSError(err, "RFCOMM connect failed (out of range, not paired, or busy channel)")
        ms = c_ulong(int(timeout_s * 1000))
        ws.setsockopt(ctypes.c_void_p(sock), 0xFFFF, 0x1005, ctypes.byref(ms), 4)
        self._sock = ctypes.c_void_p(sock)

    def send(self, data):
        if self._ws.send(self._sock, data, len(data), 0) <= 0:
            raise OSError(ctypes.get_last_error(), "RFCOMM send failed")

    def recv(self, size=1024, timeout_s=1.0):
        ms = c_ulong(int(timeout_s * 1000))
        self._ws.setsockopt(self._sock, 0xFFFF, 0x1006, ctypes.byref(ms), 4)
        buf = create_string_buffer(size)
        got = self._ws.recv(self._sock, buf, size, 0)
        if got > 0:
            return buf.raw[:got]
        if got == 0:
            raise ConnectionError("earbuds closed the RFCOMM channel")
        err = ctypes.get_last_error()
        if err in (10060, 10035):
            return b""
        raise OSError(err, "RFCOMM recv failed")

    def close(self):
        if self._sock:
            try:
                self._ws.shutdown(self._sock, 2)
                self._ws.closesocket(self._sock)
            except OSError:
                pass
            self._sock = None


# --------------------------------------------------------------------------- Linux
class _LinuxSpp:
    """Kernel RFCOMM socket. Channel 0 means 'let SDP decide' on Windows only, so the
    channel is scanned when the caller does not know it."""

    def __init__(self, mac, channel=0):
        self.mac, self.channel, self._sock = mac, channel, None

    def connect(self, timeout_s=15):
        if not hasattr(socket, "AF_BLUETOOTH"):
            raise RuntimeError("this Python build has no Bluetooth socket support")
        last = None
        channels = [self.channel] if self.channel else list(range(1, 31))
        for channel in channels:
            sock = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
            sock.settimeout(timeout_s)
            try:
                sock.connect((self.mac, channel))
                self._sock = sock
                return
            except OSError as e:
                last = e
                sock.close()
        raise OSError(getattr(last, "errno", None), f"no RFCOMM channel accepted ({last})")

    def send(self, data):
        self._sock.sendall(data)

    def recv(self, size=1024, timeout_s=1.0):
        self._sock.settimeout(timeout_s)
        try:
            return self._sock.recv(size)
        except socket.timeout:
            return b""

    def close(self):
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None


# --------------------------------------------------------------------------- macOS
class _MacSpp:
    """IOBluetooth RFCOMM channel via pyobjc. Opens an SPP channel and pumps bytes
    through a delegate-less run loop."""

    def __init__(self, mac, channel=0):
        self.mac, self.channel, self._channel = mac, channel, None

    def connect(self, timeout_s=15):
        try:
            from IOBluetooth import IOBluetoothDevice
            from Foundation import NSRunLoop, NSDate
        except ImportError as e:
            raise RuntimeError("macOS transport needs pyobjc: pip install pyobjc-framework-IOBluetooth") from e

        device = IOBluetoothDevice.deviceWithAddressString_(self.mac)
        if device is None:
            raise OSError(f"device {self.mac} not found")
        device.openConnection()
        deadline = time.time() + timeout_s
        while time.time() < deadline and not device.isConnected():
            NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(0.2))

        channels = [self.channel] if self.channel else [1, 2, 3, 4, 5, 6, 7, 8]
        for ch in channels:
            channel = device.openRFCOMMChannelSync_withChannelID_delegate_(None, ch, None)
            if channel is not None:
                self._channel = channel
                return
        raise OSError("no RFCOMM channel accepted on this device")

    def send(self, data):
        payload = bytes(data)
        result = self._channel.writeSync_length_(payload, len(payload))
        if result != 0:
            raise OSError(f"IOBluetooth write failed ({result})")

    def recv(self, size=1024, timeout_s=1.0):
        try:
            from Foundation import NSRunLoop, NSDate
        except ImportError:
            return b""
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            data = self._channel.readSync_length_(size)
            if data:
                return bytes(data)
            NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(0.05))
        return b""

    def close(self):
        if self._channel:
            try:
                self._channel.closeChannel()
            except Exception:
                pass
            self._channel = None


# --------------------------------------------------------------------------- factory
def SppTransport(mac, channel=0):
    if SYSTEM == "Windows":
        return _WindowsSpp(mac, channel)
    if SYSTEM == "Linux":
        return _LinuxSpp(mac, channel)
    if SYSTEM == "Darwin":
        return _MacSpp(mac, channel)
    raise RuntimeError(f"unsupported platform: {SYSTEM}")


def _run(args):
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def paired_devices():
    """[(name, mac)] of devices already paired with this machine."""
    if SYSTEM == "Windows":
        import winreg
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
                    value, _ = winreg.QueryValueEx(dk, "Name")
                    name = (value.decode("utf-8", "ignore") if isinstance(value, bytes) else str(value)).strip("\x00 ")
            except OSError:
                pass
            out.append((name, mac))
        return out

    if SYSTEM == "Linux":
        out = []
        for line in _run(["bluetoothctl", "devices", "Paired"]).splitlines():
            parts = line.split(" ", 2)
            if len(parts) == 3 and parts[0] == "Device":
                out.append((parts[2], parts[1].upper()))
        return out

    if SYSTEM == "Darwin":
        out = []
        for line in _run(["system_profiler", "SPBluetoothDataType"]).splitlines():
            line = line.strip()
            if line.endswith(":") and "Address:" not in line:
                name = line[:-1]
                out.append((name, ""))
        # blueutil gives the address mapping when installed
        for line in _run(["blueutil", "--paired"]).splitlines():
            if "," in line:
                mac, name = line.split(",", 1)
                if name.strip():
                    out = [(n, m) if n != name.strip() else (n, mac.strip()) for n, m in out]
                    out.append((name.strip(), mac.strip()))
        return out

    return []
