# MediaToolkit GUI

A clean, modern cross-platform desktop GUI built with **Python + PySide6 (Qt 6)** that brings **N_m3u8DL-RE**, **FFmpeg / FFprobe**, and **mp4decrypt (Bento4)** together in one simple interface.

## Features

- **Stream Downloader (`N_m3u8DL-RE`)**
  - Download HLS (`.m3u8`), DASH (`.mpd`), and MSS streams or local manifests
  - Stream selection filters (`--auto-select`, `-sv`, `-sa`, `-ss`, subtitle format)
  - Integrated decryption (`--key`, `--key-text-file`, `MP4DECRYPT` / `FFMPEG` / `SHAKA_PACKAGER` engine selection with automatic binary path handoff)
  - Integrated FFmpeg auto-muxing (`-M format=mp4|mkv:muxer=ffmpeg`)
  - Custom HTTP headers (`-H`), custom proxy, thread/retry/speed controls, live stream real-time merge & record limit
- **FFmpeg Media Tools (`ffmpeg` & `ffprobe`)**
  - **Convert / Transcode**: Video codecs (`libx264`, `libx265`, `copy`, `libvpx-vp9`, `libaom-av1`, `h264_nvenc`, `hevc_nvenc`), CRF, preset, scaling, audio codecs & bitrates
  - **Remux (Lossless)**: Instant container switching (`mp4`, `mkv`, `mov`, `ts`, `webm`) with optional MP4 `+faststart`
  - **Merge Tracks**: Combine separate video, multiple audio tracks, and subtitle files losslessly
  - **Trim / Cut**: Fast stream-copy cuts or frame-accurate re-encoding
  - **Extract Audio**: Lossless copy or transcode to AAC, MP3, FLAC, Opus, WAV
  - **Custom Command**: Run arbitrary FFmpeg args with `{input}` and `{output}` placeholders
  - **Built-in Media Inspector**: Inspect streams & metadata via `ffprobe`
- **MP4 Decryption (`mp4decrypt`)**
  - **Single File** or **Batch Multiple Files** mode
  - Supports multiple `KID:KEY` or `TRACK_ID:KEY` pairs (automatically cleans `--key` prefixes and ignores `#` comments)
  - Optional `--fragments-info` init segment support for fragmented `.m4s` files
- **Batch Queue & Live Console**
  - Run any mix of download, FFmpeg, and decryption jobs sequentially or in parallel (1–8 concurrent jobs)
  - Real-time progress bars, status badges, pause/resume/cancel/retry controls, and live CLI output viewer
- **Tool Path Manager & Settings**
  - Auto-detects `N_m3u8DL-RE`, `ffmpeg`, `ffprobe`, and `mp4decrypt` from a local `tools/` folder or system `PATH`
  - Browse for custom paths, verify installed versions, and jump directly to official download pages

## One-Click Launch (No Terminal Commands Required)

- **Windows**:
  - Double-click **`START_WINDOWS.bat`** — on the first run it automatically creates the environment, downloads `N_m3u8DL-RE`, `FFmpeg`/`FFprobe`, and `mp4decrypt` into `tools/`, and opens the app cleanly.
  - Want a standalone `.exe` + Desktop icon? Double-click **`BUILD_WINDOWS_EXE.bat`** once.
- **macOS**:
  - Double-click **`START_MAC.command`** in Finder.
- **Linux**:
  - Double-click **`START_LINUX.sh`** (or **`MediaToolkitGUI.desktop`**), or run the prebuilt standalone binary **`MediaToolkitGUI`** if present.

Inside the app, you can also click **Auto-Install Missing Tools** in **Tool Paths & Settings** anytime to download or update the CLI binaries into `tools/`.

## Manual Setup (Optional)

### 1. Install Python dependencies

```bash
python3 -m venv .venv
# Windows:
.venv\Scripts\activate
# macOS / Linux:
source .venv/bin/activate

pip install -r requirements.txt
```

### 2. Install the CLI binaries

Run `python setup_tools.py` to auto-download them into `tools/`, or install manually from:

- **N_m3u8DL-RE**: https://github.com/nilaoda/N_m3u8DL-RE/releases
- **FFmpeg & FFprobe**: https://ffmpeg.org/download.html
- **mp4decrypt (Bento4)**: https://www.bento4.com/downloads/

### 3. Run the app

```bash
python main.py
```

## Building a Standalone Windows `.exe` (or macOS/Linux Binary)

```bash
pip install -r requirements-dev.txt
python build_exe.py
```

The built executable will be placed in `dist/MediaToolkitGUI.exe` (Windows) or `dist/MediaToolkitGUI` (macOS/Linux). Place a `tools/` folder alongside the executable for a fully portable bundle.

## Running Tests

```bash
QT_QPA_PLATFORM=offscreen pytest -v
```
