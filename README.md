# Mirage Control

Web control panel for **MOONDROP MIRAGE** earbuds (Hatsune Miku edition) on Windows: noise control,
parametric EQ, volume, battery and device info from a browser.

Tested on firmware **3.5.2** while audio streams over A2DP.

## Why there is a bridge

The earbuds' control channel is **Bluetooth Classic RFCOMM (SPP, UUID 1101)** carrying Qualcomm
**Gaia V3** frames. Browsers cannot open RFCOMM sockets, so the static page talks to a small Python
process on your machine over HTTP + server-sent events. That process owns the Bluetooth socket.

```
docs/ (static UI, GitHub Pages)  ──HTTP/SSE──  bridge/ (localhost:8765)  ──RFCOMM──  MIRAGE
```

## Use

1. Pair the earbuds with the PC once.
2. Run `run.bat` or `python bridge/server.py`.
3. Open `http://127.0.0.1:8765/`. The page auto-connects to the bridge; if the port is not 8765,
   set the bridge URL under **Bridge**.

`docs/` is a plain static site, so it also works from any other host. The repository is Pages-ready:
make it public (or use a plan that allows Pages on private repos) and set Pages to `main` /docs.

Python 3.9+, standard library only. No `pip install`.

## Features

| Area | What it does |
|---|---|
| Noise control | Off, transparency, adaptive ANC |
| Volume | System output volume and mute (A2DP absolute volume reaches the buds) |
| Parametric EQ | 10 bands, read and write, frequency, Q, filter type, gain, automatic pregain |
| EQ presets | Reference tuning and the custom curve stored on the earbuds |
| Saved curves | Named slots in the browser, JSON import and export |
| Device | Battery, firmware, left and right serials, multipoint peer |
| Bridge | Hosted page can point at any bridge URL, live state over SSE |
| Extras | Keyboard shortcuts, PWA install, activity log, raw Gaia console |

Power off is exposed as an unverified command: the firmware does not acknowledge it.

## Layout

| Path | Role |
|---|---|
| `docs/` | Static site, published by GitHub Pages |
| `bridge/gaia.py` | RFCOMM transport (ctypes → ws2_32), Gaia framing, session, EQ codec |
| `bridge/server.py` | HTTP + SSE bridge, CORS for the hosted page |
| `bridge/pvolume.py` | Windows Core Audio endpoint volume and mute |
| `bridge/test_gaia.py` | Codec checks, no hardware needed |


## Protocol notes

```
FF | ver(04) | flags(00) | len | vendor U16BE (001D) | cmd U16BE | payload
cmd = feature[9:15] | type[7:8] | command[0:6]     type 0 cmd, 1 notif, 2 resp, 3 err
```

Handshake after connect: `FF 01 00 00 00 0A 03 00`.

- ANC: feature 32, get command 3, set command 4, values 0 off, 2 transparency, 4 adaptive.
- Battery: feature 13 command 1, payload TLV `01 L 02 R 03 C`.
- EQ: feature 5. Command 3 selects a preset (`0x3F` custom), command 5 reads bands with
  payload `[start][end]`, command 6 writes `[start][end][pregain]` plus 7 bytes per band:
  `freq u16 · Q×4096 u16 · type u8 · gain×60 i16`, all big endian.

Unknown commands can make the firmware stop replying; the bridge detects the stall and rebuilds the
link.

## Credits and disclaimer

Unofficial, not affiliated with MOONDROP. Protocol facts cross-checked against
[MoondropMirageHarmony](https://github.com/GLZ-gaoxiaoling/MoondropMirageHarmony) (MIT),
[TWS-Pods-PC](https://github.com/Zhaoyi-ya/TWS-Pods-PC) (GPL-3.0) and
[moondrop-pc](https://github.com/herikk04/moondrop-pc). Interface direction and craft pass follow
[unslop](https://github.com/heydamir/unslop) by Damir Sokolovsky (CC BY 4.0). This repository's own
code is MIT.

EQ writes persist on the earbuds; the Reference preset restores stock tuning.


