"""Self-checks for the Gaia frame codec (no hardware needed): python test_gaia.py"""
import gaia


def test_frame_build():
    # battery levels query, as captured on the wire
    assert gaia.build(13, 0, 1, b"\x01\x02") == bytes(
        [0xFF, 0x04, 0x00, 0x02, 0x00, 0x1D, 0x1A, 0x01, 0x01, 0x02]
    )
    # ANC set mode 4 (adaptive)
    assert gaia.build(32, 0, 4, b"\x04") == bytes(
        [0xFF, 0x04, 0x00, 0x01, 0x00, 0x1D, 0x40, 0x04, 0x04]
    )


def test_parse_roundtrip():
    frames = [
        gaia.build(13, 2, 1, b"\x01\x64\x02\x64\x03\xff"),
        gaia.build(0, 2, 5, b"3.5.2"),
        gaia.build(32, 1, 1, b"\x02"),
    ]
    buf = b"\x00\x13" + b"".join(frames)  # leading garbage must be skipped
    parsed, rest = gaia.parse_frames(buf)
    assert rest == b""
    assert [f["feature"] for f in parsed] == [13, 0, 32]
    assert parsed[0]["payload"] == b"\x01\x64\x02\x64\x03\xff"
    assert parsed[1]["payload"] == b"3.5.2"


def test_partial_frame_waits():
    frame = gaia.build(13, 2, 1, b"\x01\x64")
    parsed, rest = gaia.parse_frames(frame[:-1])
    assert parsed == [] and rest == frame[:-1]
    parsed, rest = gaia.parse_frames(rest + frame[-1:])
    assert len(parsed) == 1 and rest == b""


def test_battery():
    assert gaia.decode_battery(b"\x01\x64\x02\x64\x03\xff") == {"left": 100, "right": 100, "case": None}
    assert gaia.decode_battery(b"\x01\x54\x02\x56") == {"left": 84, "right": 86, "case": None}


def test_eq_roundtrip():
    payload = (
        b"\x00\x09\xff\xa0"                       # start 0, end 9, pregain -1.6 dB
        b"\x00\x3c\x04\xcd\x00\x00\x5a"            # 60 Hz, Q 0.30, peak, +1.5 dB
        b"\x05\xdc\x09\x99\x00\xff\xa6"            # 1500 Hz, Q 0.60, peak, -1.5 dB
        b"\x1b\x58\x0e\x66\x00\xfe\xf2"            # 7000 Hz, Q 0.90, peak, -4.5 dB
        b"\x00\xc8\x0b\x4f\x00\x00\x00"
        b"\x01\xae\x0b\x4f\x00\x00\x00"
        b"\x03\xa2\x0b\x4f\x00\x00\x00"
        b"\x07\xd0\x0b\x4f\x00\x00\x00"
        b"\x10\xd6\x0b\x4f\x00\x00\x00"
        b"\x24\x40\x0b\x4f\x00\x00\x00"
        b"\x4e\x20\x0b\x4f\x00\x00\x00"
    )
    eq = gaia.decode_bands(payload)
    assert len(eq["bands"]) == 10
    assert round(eq["pregain"], 2) == -1.6
    assert eq["bands"][0] == {"freq": 60, "q": 0.3000, "type": 0, "gain": 1.5}
    assert eq["bands"][2]["gain"] == -4.5
    # re-encode must be byte-identical after rounding to the wire resolution
    assert gaia.encode_bands(0, eq["bands"], eq["pregain"]) == payload


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print(f"ok  {name}")
    print("all gaia codec checks passed")
