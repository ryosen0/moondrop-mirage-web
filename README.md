# Mirage Control

Control panel for **MOONDROP MIRAGE** earbuds (Hatsune Miku edition): noise control, 10-band
parametric EQ, volume, battery and device info.

Web UI plus a small local bridge that owns the Bluetooth link. Runs on Windows, macOS and Linux.

Live UI: https://ryosen0.github.io/moondrop-mirage-web/ (the bridge still runs locally)

## Why a bridge

The earbuds' control channel is **Bluetooth Classic RFCOMM (SPP, UUID 1101)** carrying Qualcomm
**Gaia V3** frames. Browsers cannot open RFCOMM sockets, so the page talks to a local process over
HTTP + server-sent events; that process owns the socket and the OS volume.

```
docs/ (UI, also on GitHub Pages)  ──HTTP/SSE──  bridge (127.0.0.1:8765)  ──RFCOMM──  MIRAGE
```

The bridge is the "native" part: per-OS Bluetooth transport, per-OS volume, optional native window.

| Platform | Bluetooth transport | Volume | Status |
|---|---|---|---|
| Windows 10/11 | `ws2_32` via ctypes | Core Audio endpoint | tested on firmware 3.5.2 |
| Linux | kernel `AF_BLUETOOTH` RFCOMM | `pactl` | written, untested on hardware |
| macOS | IOBluetooth via pyobjc | `osascript` | written, untested on hardware |

## Use

1. Pair the earbuds with the machine once.
2. Run `run.bat` (Windows) or `./run.sh` (macOS, Linux). Python 3.9+, no packages required.
3. A window opens with the panel, or a browser tab if pywebview is missing.

- Optional native window: `pip install pywebview`.
- macOS Bluetooth: `pip install pyobjc-framework-IOBluetooth`.
- Headless bridge only: `python bridge/server.py` then open http://127.0.0.1:8765/.

## Features

| Area | What it does |
|---|---|
| Noise control | Off, transparency, adaptive ANC |
| Volume | System output volume and mute (A2DP absolute volume reaches the buds) |
| Parametric EQ | 10 bands, read and write, frequency, Q, filter type, gain, automatic pregain |
| EQ presets | Reference tuning and the custom curve stored on the earbuds |
| Saved curves | Named slots in the browser, JSON import and export |
| Multipoint | Enable or disable dual-device mode, show the paired peer |
| Device | Battery, firmware, left and right serials |
| Bridge | Any bridge URL, live state over SSE, works from the hosted page |
| Extras | Keyboard shortcuts, PEQ faders with response curve, raw Gaia console |

Power off is an unverified command: the firmware does not acknowledge it.

## Layout

| Path | Role |
|---|---|
| `docs/index.html` | Single-file UI (inline CSS/JS), published by GitHub Pages |
| `bridge/transport.py` | RFCOMM transport and paired-device discovery per OS |
| `bridge/volume.py` | Output volume per OS, `pvolume.py` holds the Windows Core Audio code |
| `bridge/gaia.py` | Gaia framing, session, EQ codec |
| `bridge/server.py` | HTTP + SSE bridge with CORS for the hosted page |
| `bridge/test_gaia.py` | Codec checks, no hardware needed |
| `app.py` | Desktop launcher, native window when pywebview is installed |

## Protocol notes

```
FF | ver(04) | flags(00) | len | vendor U16BE (001D) | cmd U16BE | payload
cmd = feature[9:15] | type[7:8] | command[0:6]     type 0 cmd, 1 notif, 2 resp, 3 err
```

Handshake after connect: `FF 01 00 00 00 0A 03 00`.

- ANC: feature 32, get 3, set 4, values 0 off, 2 transparency, 4 adaptive.
- Battery: feature 13 command 1, TLV `01 L 02 R 03 C`.
- EQ: feature 5. 3 selects a preset (`0x3F` custom), 5 reads bands with `[start][end]`,
  6 writes `[start][end][pregain]` plus 7 bytes per band: `freq u16 · Q×4096 u16 · type u8 ·
  gain×60 i16`, big endian.
- Multipoint: feature 20, 1 reads the toggle, 2 sets it, 5 returns the peer.

Unknown commands can make the firmware stop replying; the bridge detects the stall and rebuilds
the link.

Not exposed: touch remapping, game mode, prompt language, LED and OTA. Reads were mapped where the
firmware answers, but the writes are unverified, so they stay out of the UI.

## Credits and disclaimer

Unofficial, not affiliated with MOONDROP. Protocol facts cross-checked against
[MoondropMirageHarmony](https://github.com/GLZ-gaoxiaoling/MoondropMirageHarmony) (MIT),
[TWS-Pods-PC](https://github.com/Zhaoyi-ya/TWS-Pods-PC) (GPL-3.0) and
[moondrop-pc](https://github.com/herikk04/moondrop-pc). Interface pass follows
[unslop](https://github.com/heydamir/unslop) by Damir Sokolovsky (CC BY 4.0). This repository's own
code is MIT.

EQ writes persist on the earbuds; the Reference preset restores stock tuning.

