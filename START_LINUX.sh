#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"

if [ -x "./MediaToolkitGUI" ]; then
    exec "./MediaToolkitGUI"
fi
if [ -x "./dist/MediaToolkitGUI" ]; then
    exec "./dist/MediaToolkitGUI"
fi

if [ ! -x ".venv/bin/python" ]; then
    echo "[1/3] Setting up MediaToolkit GUI for the first time..."
    python3 -m venv .venv
    echo "[2/3] Installing GUI framework (PySide6)..."
    .venv/bin/pip install --upgrade pip >/dev/null
    .venv/bin/pip install -r requirements.txt
    echo "[3/3] Downloading N_m3u8DL-RE, FFmpeg, and mp4decrypt into tools/..."
    .venv/bin/python setup_tools.py || true
fi

exec .venv/bin/python main.py
