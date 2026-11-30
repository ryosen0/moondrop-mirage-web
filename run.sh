#!/usr/bin/env sh
# Linux / macOS launcher
cd "$(dirname "$0")" || exit 1
exec python3 app.py
