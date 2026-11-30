"""Windows default audio endpoint volume via Core Audio (stdlib ctypes only).

Bluetooth earbuds expose AVRCP absolute volume, so changing this endpoint volume changes
the earbud volume too.
"""
import ctypes
from ctypes import POINTER, Structure, byref, c_float, c_int, c_uint, c_void_p, c_wchar_p
from ctypes import wintypes as wt

ole32 = ctypes.WinDLL("ole32")
ole32.CoInitializeEx.argtypes = (c_void_p, wt.DWORD)
ole32.CoCreateInstance.argtypes = (c_void_p, c_void_p, wt.DWORD, c_void_p, POINTER(c_void_p))


class GUID(Structure):
    _fields_ = [("Data1", wt.DWORD), ("Data2", wt.WORD), ("Data3", wt.WORD), ("Data4", ctypes.c_ubyte * 8)]

    def __init__(self, data1, data2, data3, data4):
        super().__init__(data1, data2, data3, (ctypes.c_ubyte * 8)(*data4))


CLSID_MMDeviceEnumerator = GUID(0xBCDE0395, 0xE52F, 0x467C, (0x8E, 0x3D, 0xC4, 0x57, 0x92, 0x91, 0x69, 0x2E))
IID_IMMDeviceEnumerator = GUID(0xA95664D2, 0x9614, 0x4F35, (0xA7, 0x46, 0xDE, 0x8D, 0xB6, 0x36, 0x17, 0xE6))
IID_IAudioEndpointVolume = GUID(0x5CDF2C82, 0x841E, 0x4546, (0x97, 0x22, 0x0C, 0xF7, 0x40, 0x78, 0x22, 0x9A))

CLSCTX_ALL = 23
eRender, eMultimedia = 0, 1


def _vtbl_call(ptr, index, restype, *args):
    """Call COM method #index on an interface pointer."""
    vtable = ctypes.cast(ptr, POINTER(POINTER(c_void_p))).contents
    fn = ctypes.WINFUNCTYPE(restype, c_void_p, *[a[0] for a in args])(vtable[index])
    return fn(ptr, *[a[1] for a in args])


class EndpointVolume:
    def __init__(self):
        self._iface = None

    def open(self):
        if self._iface:
            return self
        hr = ole32.CoInitializeEx(None, 0)  # STA / already initialized is fine
        enumerator = c_void_p()
        hr = ole32.CoCreateInstance(byref(CLSID_MMDeviceEnumerator), None, CLSCTX_ALL,
                                    byref(IID_IMMDeviceEnumerator), byref(enumerator))
        if hr != 0:
            raise OSError(f"CoCreateInstance(MMDeviceEnumerator) hr=0x{hr & 0xFFFFFFFF:08x}")
        device = c_void_p()
        hr = _vtbl_call(enumerator, 4, ctypes.c_long,
                        (wt.DWORD, eRender), (wt.DWORD, eMultimedia), (POINTER(c_void_p), byref(device)))
        if hr != 0:
            raise OSError(f"GetDefaultAudioEndpoint hr=0x{hr & 0xFFFFFFFF:08x}")
        iface = c_void_p()
        hr = _vtbl_call(device, 3, ctypes.c_long,
                        (POINTER(GUID), byref(IID_IAudioEndpointVolume)),
                        (wt.DWORD, CLSCTX_ALL), (c_void_p, None), (POINTER(c_void_p), byref(iface)))
        if hr != 0:
            raise OSError(f"Activate(IAudioEndpointVolume) hr=0x{hr & 0xFFFFFFFF:08x}")
        self._iface = iface
        return self

    def get(self):
        self.open()
        scalar = c_float()
        hr = _vtbl_call(self._iface, 9, ctypes.c_long, (POINTER(c_float), byref(scalar)))
        muted = wt.BOOL()
        hr2 = _vtbl_call(self._iface, 15, ctypes.c_long, (POINTER(wt.BOOL), byref(muted)))
        if hr != 0 or hr2 != 0:
            raise OSError("GetMasterVolumeLevelScalar failed")
        return {"level": round(scalar.value, 4), "muted": bool(muted.value)}

    def set_level(self, level):
        level = max(0.0, min(1.0, float(level)))
        self.open()
        hr = _vtbl_call(self._iface, 7, ctypes.c_long, (c_float, level), (c_void_p, None))
        if hr != 0:
            raise OSError(f"SetMasterVolumeLevelScalar hr=0x{hr & 0xFFFFFFFF:08x}")
        return self.get()

    def set_mute(self, muted):
        self.open()
        hr = _vtbl_call(self._iface, 14, ctypes.c_long, (wt.BOOL, bool(muted)), (c_void_p, None))
        if hr != 0:
            raise OSError("SetMute failed")
        return self.get()


if __name__ == "__main__":
    ep = EndpointVolume()
    print("before", ep.get())
    print("set 35%", ep.set_level(0.35))
    print("restore", ep.set_level(0.5))

