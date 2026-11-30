"""Default output volume per OS.

The earbuds follow AVRCP absolute volume, so changing the system endpoint changes the
volume of the earbuds while they are the active output.
"""
import platform
import re
import subprocess

SYSTEM = platform.system()


def _run(args):
    return subprocess.run(args, capture_output=True, text=True, timeout=5).stdout


class _Linux:
    def get(self):
        vol = _run(["pactl", "get-sink-volume", "@DEFAULT_SINK@"])
        mute = _run(["pactl", "get-sink-mute", "@DEFAULT_SINK@"])
        match = re.search(r"(\d+)%", vol)
        if not match:
            raise OSError("pactl returned no volume, is PipeWire/PulseAudio running?")
        return {"level": int(match.group(1)) / 100, "muted": "yes" in mute.lower()}

    def set_level(self, level):
        _run(["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{round(max(0, min(1, level)) * 100)}%"])
        return self.get()

    def set_mute(self, muted):
        _run(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "1" if muted else "0"])
        return self.get()


class _Mac:
    def get(self):
        vol = _run(["osascript", "-e", "output volume of (get volume settings)"])
        mute = _run(["osascript", "-e", "output muted of (get volume settings)"])
        return {"level": int(vol.strip() or 0) / 100, "muted": mute.strip() == "true"}

    def set_level(self, level):
        _run(["osascript", "-e", f"set volume output volume {round(max(0, min(1, level)) * 100)}"])
        return self.get()

    def set_mute(self, muted):
        _run(["osascript", "-e", f"set volume output muted {'true' if muted else 'false'}"])
        return self.get()


class EndpointVolume:
    def __init__(self):
        if SYSTEM == "Windows":
            import pvolume
            self._impl = pvolume.EndpointVolume()
        elif SYSTEM == "Linux":
            self._impl = _Linux()
        elif SYSTEM == "Darwin":
            self._impl = _Mac()
        else:
            raise RuntimeError(f"unsupported platform: {SYSTEM}")

    def get(self):
        return self._impl.get()

    def set_level(self, level):
        return self._impl.set_level(level)

    def set_mute(self, muted):
        return self._impl.set_mute(muted)
