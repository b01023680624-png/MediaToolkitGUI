"""Localhost HTTP bridge for browser extensions and smart clipboard stream detection."""

from __future__ import annotations

import json
import re
import shlex
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable
from urllib.parse import urlparse

from PySide6.QtCore import QObject, Signal

from app.core.commands import sanitize_filename
from app.core.parser import ParsedCommand, parse_pasted_command
from app.version import APP_NAME, APP_VERSION

DEFAULT_BRIDGE_PORT = 47891
_MAX_BODY_BYTES = 256 * 1024
_MAX_CLIPBOARD_LEN = 16 * 1024

# Tracks the most recent text copied *by* MediaToolkit GUI itself so the clipboard
# watcher never re-triggers on the user clicking "Copy Command" inside the app.
_internal_clipboard_lock = threading.Lock()
_last_internal_clipboard_text: str = ""


def mark_internal_clipboard_text(text: str) -> None:
    """Remember text copied internally by MediaToolkit GUI to suppress self-triggering."""
    global _last_internal_clipboard_text
    with _internal_clipboard_lock:
        _last_internal_clipboard_text = text.strip()


def is_internal_clipboard_text(text: str) -> bool:
    """Return True if text matches the most recent internally copied snippet."""
    with _internal_clipboard_lock:
        return bool(_last_internal_clipboard_text) and text.strip() == _last_internal_clipboard_text


@dataclass
class StreamImportPayload:
    """Normalized stream/command import request from clipboard or local browser extension API."""

    url: str = ""
    headers: list[str] = field(default_factory=list)
    keys: list[str] = field(default_factory=list)
    save_name: str = ""
    mux_format: str = ""
    raw_command: str = ""
    parsed: ParsedCommand | None = None
    source: str = "extension"  # "extension" | "clipboard"
    auto_load_streams: bool = True
    focus_window: bool = True

    def summary(self) -> str:
        """Concise human-readable description for banners and notifications."""
        parts: list[str] = []
        if self.save_name:
            parts.append(self.save_name)
        elif self.url:
            path = urlparse(self.url).path.rstrip("/")
            tail = path.rsplit("/", 1)[-1] if "/" in path else self.url
            parts.append(tail[:42] if tail else "Stream URL")
        meta: list[str] = []
        if self.url:
            meta.append("URL")
        if self.headers:
            meta.append(f"{len(self.headers)} header(s)")
        if self.keys:
            meta.append(f"{len(self.keys)} key(s)")
        if self.mux_format:
            meta.append(self.mux_format.upper())
        if meta:
            return f"{parts[0]} — {', '.join(meta)}" if parts else ", ".join(meta)
        return parts[0] if parts else "Stream import"

    def to_parsed_command(self) -> ParsedCommand:
        """Convert into a ParsedCommand suitable for DownloaderTab._apply_parsed_command."""
        if self.parsed is not None and self.parsed.detected:
            # Copy and apply any explicit overrides (e.g., save_name/keys/headers/mux_format)
            p = ParsedCommand(
                detected=True,
                source_kind=self.parsed.source_kind or self.source,
                url=self.url or self.parsed.url,
                headers=list(self.headers) if self.headers else list(self.parsed.headers),
                keys=list(self.keys) if self.keys else list(self.parsed.keys),
                key_text_file=self.parsed.key_text_file,
                decryption_engine=self.parsed.decryption_engine,
                save_name=sanitize_filename(self.save_name or self.parsed.save_name)
                if (self.save_name or self.parsed.save_name)
                else "",
                save_dir=self.parsed.save_dir,
                tmp_dir=self.parsed.tmp_dir,
                mux_enabled=self.parsed.mux_enabled,
                mux_format=self.mux_format or self.parsed.mux_format,
                muxer=self.parsed.muxer,
                keep_temp_after_mux=self.parsed.keep_temp_after_mux,
                auto_select=self.parsed.auto_select,
                select_video=self.parsed.select_video,
                select_audio=self.parsed.select_audio,
                select_subtitle=self.parsed.select_subtitle,
                sub_format=self.parsed.sub_format,
                thread_count=self.parsed.thread_count,
                retry_count=self.parsed.retry_count,
                max_speed=self.parsed.max_speed,
                proxy_url=self.parsed.proxy_url,
                use_system_proxy=self.parsed.use_system_proxy,
                del_after_done=self.parsed.del_after_done,
                no_date_info=self.parsed.no_date_info,
                live_real_time_merge=self.parsed.live_real_time_merge,
                live_record_limit=self.parsed.live_record_limit,
                extra_args=list(self.parsed.extra_args),
            )
            return p

        return ParsedCommand(
            detected=True,
            source_kind=self.source,
            url=self.url,
            headers=list(self.headers),
            keys=list(self.keys),
            save_name=sanitize_filename(self.save_name) if self.save_name else "",
            mux_format=self.mux_format,
        )

    def to_update_source_text(self) -> str:
        """Build a clean command/URL string for QueueManager.update_job_source_and_resume."""
        if self.raw_command.strip():
            return self.raw_command.strip()
        if not self.headers and not self.keys and not self.mux_format:
            return self.url
        parts = ["N_m3u8DL-RE", shlex.quote(self.url)]
        for h in self.headers:
            parts.extend(["-H", shlex.quote(h)])
        for k in self.keys:
            parts.extend(["--key", shlex.quote(k)])
        if self.mux_format:
            parts.extend(["-M", f"format={self.mux_format.lower()}"])
        return " ".join(parts)


_STREAM_URL_RE = re.compile(
    r"^https?://[^\s<>\"']+$",
    re.IGNORECASE,
)

_MANIFEST_HINTS = (
    ".m3u8",
    ".mpd",
    ".ism/manifest",
    "/manifest(",
    "format=m3u8",
    "format=mpd",
    "playlist.m3u8",
    "master.m3u8",
)


def looks_like_stream_url(text: str) -> bool:
    """Return True if text is a bare single-line HTTP(S) URL pointing to an HLS/DASH manifest."""
    s = text.strip()
    if not s or "\n" in s or "\r" in s or len(s) > 4096:
        return False
    if not _STREAM_URL_RE.match(s):
        return False
    low = s.lower()
    return any(hint in low for hint in _MANIFEST_HINTS)


def looks_like_webpage_url(text: str) -> bool:
    """Return True if text is a regular HTTP(S) webpage URL (not a CLI command or manifest)."""
    s = text.strip()
    if not s or "\n" in s or "\r" in s or " " in s:
        return False
    if not _STREAM_URL_RE.match(s):
        return False
    return not looks_like_stream_url(s)


def detect_clipboard_stream(text: str) -> StreamImportPayload | None:
    """Inspect clipboard text and return a StreamImportPayload if it is a stream command or manifest URL."""
    s = (text or "").strip()
    if not s or len(s) > _MAX_CLIPBOARD_LEN:
        return None
    if is_internal_clipboard_text(s):
        return None
    # Never trigger on exported diagnostic logs or JS snippets
    if s.startswith(("MediaToolkit GUI", "=== MediaToolkit", "await fetch(", "async function sendToMediaToolkit")):
        return None

    parsed = parse_pasted_command(s)
    if parsed.detected and parsed.url and parsed.url.lower().startswith(("http://", "https://")):
        return StreamImportPayload(
            url=parsed.url,
            headers=list(parsed.headers),
            keys=list(parsed.keys),
            save_name=parsed.save_name,
            mux_format=parsed.mux_format,
            raw_command=s,
            parsed=parsed,
            source="clipboard",
            auto_load_streams=True,
            focus_window=True,
        )

    if looks_like_stream_url(s):
        return StreamImportPayload(
            url=s,
            source="clipboard",
            auto_load_streams=True,
            focus_window=True,
        )

    return None


def _normalize_headers(raw_headers: Any) -> list[str]:
    result: list[str] = []
    if isinstance(raw_headers, dict):
        for k, v in raw_headers.items():
            ks = str(k).strip()
            vs = str(v).strip()
            if ks and vs:
                result.append(f"{ks}: {vs}")
    elif isinstance(raw_headers, list):
        for item in raw_headers:
            if isinstance(item, dict) and "name" in item and "value" in item:
                ks = str(item["name"]).strip()
                vs = str(item["value"]).strip()
                if ks and vs:
                    result.append(f"{ks}: {vs}")
            else:
                line = str(item).strip()
                if line:
                    result.append(line)
    elif isinstance(raw_headers, str) and raw_headers.strip():
        for line in raw_headers.splitlines():
            clean = line.strip()
            if clean:
                result.append(clean)
    return result


def _normalize_keys(raw_keys: Any, single_key: Any = None) -> list[str]:
    keys: list[str] = []
    if isinstance(raw_keys, list):
        for item in raw_keys:
            s = str(item).strip()
            if s:
                keys.append(s)
    elif isinstance(raw_keys, str) and raw_keys.strip():
        for line in re.split(r"[\r\n,]+", raw_keys):
            s = line.strip()
            if s:
                keys.append(s)
    if single_key is not None:
        sk = str(single_key).strip()
        if sk and sk not in keys:
            keys.append(sk)
    return keys


def parse_api_import_payload(data: dict[str, Any]) -> StreamImportPayload:
    """Parse JSON body from POST /api/import or POST /api/update-link into StreamImportPayload."""
    if not isinstance(data, dict):
        raise ValueError("JSON body must be an object.")

    raw_cmd = str(data.get("command") or data.get("raw_command") or data.get("cmd") or "").strip()
    url = str(data.get("url") or data.get("manifest_url") or data.get("stream_url") or "").strip()
    headers = _normalize_headers(data.get("headers"))
    keys = _normalize_keys(data.get("keys"), data.get("key"))
    save_name = str(data.get("save_name") or data.get("title") or data.get("name") or "").strip()
    mux_format = str(data.get("mux_format") or data.get("format") or "").strip().lower()
    if mux_format not in ("mp4", "mkv"):
        mux_format = ""

    auto_load = bool(data.get("auto_load_streams", True))
    focus_window = bool(data.get("focus", True))

    parsed: ParsedCommand | None = None
    if raw_cmd:
        p = parse_pasted_command(raw_cmd)
        if p.detected and p.url:
            parsed = p
            if not url:
                url = p.url
            if not headers:
                headers = list(p.headers)
            if not keys:
                keys = list(p.keys)
            if not save_name:
                save_name = p.save_name
            if not mux_format:
                mux_format = p.mux_format
        elif raw_cmd.lower().startswith(("http://", "https://")) and not url:
            url = raw_cmd

    if not url:
        raise ValueError("Missing 'url' or valid 'command' containing a stream URL.")
    if not url.lower().startswith(("http://", "https://")):
        raise ValueError("Stream URL must start with http:// or https://.")

    if save_name:
        save_name = sanitize_filename(save_name)

    return StreamImportPayload(
        url=url,
        headers=headers,
        keys=keys,
        save_name=save_name,
        mux_format=mux_format,
        raw_command=raw_cmd,
        parsed=parsed,
        source="extension",
        auto_load_streams=auto_load,
        focus_window=focus_window,
    )


def is_allowed_origin(origin: str) -> bool:
    """Allow local tools (no Origin), browser extensions, and localhost only."""
    if not origin:
        return True
    low = origin.strip().lower()
    if low.startswith(
        (
            "chrome-extension://",
            "moz-extension://",
            "safari-web-extension://",
            "extension://",
            "edge-extension://",
        )
    ):
        return True
    if re.match(r"^https?://(127\.0\.0\.1|localhost)(:\d+)?$", low):
        return True
    return False


def build_extension_snippet(port: int = DEFAULT_BRIDGE_PORT, token: str = "") -> str:
    """Return a clean, drop-in JS snippet users can paste into their own browser extension."""
    token_header = f',\n      "X-MediaToolkit-Token": "{token}"' if token else ""
    return (
        f"// Add \"http://127.0.0.1:{port}/*\" to host_permissions in manifest.json\n"
        f"async function sendToMediaToolkit({{ command = \"\", url = \"\", headers = [], keys = [], save_name = \"\" }}) {{\n"
        f"  const res = await fetch(\"http://127.0.0.1:{port}/api/import\", {{\n"
        f"    method: \"POST\",\n"
        f"    headers: {{\n"
        f"      \"Content-Type\": \"application/json\"{token_header}\n"
        f"    }},\n"
        f"    body: JSON.stringify({{ command, url, headers, keys, save_name, auto_load_streams: true, focus: true }})\n"
        f"  }});\n"
        f"  return res.json();\n"
        f"}}\n"
    )


class BrowserBridgeServer(QObject):
    """Loopback-only HTTP server allowing browser extensions to send stream imports to MediaToolkit GUI."""

    import_received = Signal(object)  # StreamImportPayload
    update_link_received = Signal(str, object, bool)  # (job_id_or_empty, StreamImportPayload, auto_resume)

    def __init__(
        self,
        jobs_provider: Callable[[], list[dict[str, Any]]] | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._jobs_provider = jobs_provider
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._port: int = 0
        self._token: str = ""
        self._last_error: str = ""
        self._waiting_until: float = 0.0
        self._waiting_page_url: str = ""

    @property
    def is_running(self) -> bool:
        return self._httpd is not None

    @property
    def port(self) -> int:
        return self._port

    @property
    def last_error(self) -> str:
        return self._last_error

    def mark_waiting_for_import(self, page_url: str = "", timeout_sec: float = 300.0) -> None:
        """Signal to polling extensions that the user clicked 'Open in Browser' and is expecting a capture."""
        self._waiting_page_url = page_url
        self._waiting_until = time.monotonic() + max(10.0, timeout_sec)

    def clear_waiting_for_import(self) -> None:
        self._waiting_until = 0.0
        self._waiting_page_url = ""

    @property
    def is_waiting_for_import(self) -> bool:
        return time.monotonic() < self._waiting_until

    def start(self, port: int = DEFAULT_BRIDGE_PORT, token: str = "") -> tuple[bool, str]:
        """Start (or restart) the loopback HTTP server on 127.0.0.1:<port>."""
        self.stop()
        self._token = token.strip()
        self._last_error = ""

        bridge = self

        class _BridgeHandler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                # Suppress noisy stderr console logs in desktop app & tests
                return

            def _origin(self) -> str:
                return str(self.headers.get("Origin", "")).strip()

            def _send_json(self, status: int, payload: dict[str, Any]) -> None:
                body = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                origin = self._origin()
                if origin and is_allowed_origin(origin):
                    self.send_header("Access-Control-Allow-Origin", origin)
                    self.send_header("Vary", "Origin")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header(
                    "Access-Control-Allow-Headers",
                    "Content-Type, X-MediaToolkit-Token, Authorization",
                )
                self.send_header("Access-Control-Allow-Private-Network", "true")
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _check_access(self, body_dict: dict[str, Any] | None = None) -> bool:
                origin = self._origin()
                if not is_allowed_origin(origin):
                    self._send_json(403, {"ok": False, "error": "Origin not allowed."})
                    return False
                if bridge._token:
                    hdr_tok = str(self.headers.get("X-MediaToolkit-Token", "")).strip()
                    if not hdr_tok:
                        auth = str(self.headers.get("Authorization", "")).strip()
                        if auth.lower().startswith("bearer "):
                            hdr_tok = auth[7:].strip()
                    body_tok = str(body_dict.get("token", "")).strip() if isinstance(body_dict, dict) else ""
                    if hdr_tok != bridge._token and body_tok != bridge._token:
                        self._send_json(401, {"ok": False, "error": "Invalid or missing X-MediaToolkit-Token."})
                        return False
                return True

            def _read_json_body(self) -> dict[str, Any] | None:
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    self._send_json(400, {"ok": False, "error": "Invalid Content-Length."})
                    return None
                if length <= 0 or length > _MAX_BODY_BYTES:
                    self._send_json(400, {"ok": False, "error": "Request body empty or too large."})
                    return None
                raw = self.rfile.read(length)
                try:
                    data = json.loads(raw.decode("utf-8"))
                except Exception:
                    self._send_json(400, {"ok": False, "error": "Invalid JSON body."})
                    return None
                if not isinstance(data, dict):
                    self._send_json(400, {"ok": False, "error": "JSON body must be an object."})
                    return None
                return data

            def do_OPTIONS(self) -> None:  # noqa: N802
                origin = self._origin()
                if not is_allowed_origin(origin):
                    self._send_json(403, {"ok": False, "error": "Origin not allowed."})
                    return
                self.send_response(204)
                if origin:
                    self.send_header("Access-Control-Allow-Origin", origin)
                    self.send_header("Vary", "Origin")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header(
                    "Access-Control-Allow-Headers",
                    "Content-Type, X-MediaToolkit-Token, Authorization",
                )
                self.send_header("Access-Control-Allow-Private-Network", "true")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_GET(self) -> None:  # noqa: N802
                path = urlparse(self.path).path.rstrip("/")
                if not self._check_access():
                    return
                jobs = bridge._jobs_provider() if bridge._jobs_provider else []
                resumable = [j for j in jobs if j.get("resumable")]
                if path in ("/api/status", "/api/ping", ""):
                    self._send_json(
                        200,
                        {
                            "ok": True,
                            "app": APP_NAME,
                            "version": APP_VERSION,
                            "port": bridge._port,
                            "waiting_for_import": bridge.is_waiting_for_import,
                            "waiting_page_url": bridge._waiting_page_url if bridge.is_waiting_for_import else "",
                            "resumable_jobs": resumable,
                        },
                    )
                    return
                if path == "/api/jobs":
                    self._send_json(200, {"ok": True, "jobs": jobs, "resumable_jobs": resumable})
                    return
                self._send_json(404, {"ok": False, "error": "Unknown endpoint."})

            def do_POST(self) -> None:  # noqa: N802
                path = urlparse(self.path).path.rstrip("/")
                data = self._read_json_body()
                if data is None:
                    return
                if not self._check_access(data):
                    return

                if path == "/api/import":
                    try:
                        payload = parse_api_import_payload(data)
                    except ValueError as exc:
                        self._send_json(400, {"ok": False, "error": str(exc)})
                        return
                    bridge.clear_waiting_for_import()
                    bridge.import_received.emit(payload)
                    self._send_json(
                        200,
                        {
                            "ok": True,
                            "imported": True,
                            "summary": payload.summary(),
                        },
                    )
                    return

                if path == "/api/update-link":
                    try:
                        payload = parse_api_import_payload(data)
                    except ValueError as exc:
                        self._send_json(400, {"ok": False, "error": str(exc)})
                        return
                    job_id = str(data.get("job_id") or "").strip()
                    auto_resume = bool(data.get("auto_resume", True))
                    bridge.clear_waiting_for_import()
                    bridge.update_link_received.emit(job_id, payload, auto_resume)
                    self._send_json(
                        200,
                        {
                            "ok": True,
                            "updated": True,
                            "job_id": job_id,
                            "auto_resume": auto_resume,
                            "summary": payload.summary(),
                        },
                    )
                    return

                self._send_json(404, {"ok": False, "error": "Unknown endpoint."})

        try:
            ThreadingHTTPServer.allow_reuse_address = True
            httpd = ThreadingHTTPServer(("127.0.0.1", port), _BridgeHandler)
        except OSError as exc:
            self._last_error = str(exc)
            return False, str(exc)

        self._httpd = httpd
        self._port = int(httpd.server_address[1])
        self._thread = threading.Thread(
            target=httpd.serve_forever,
            kwargs={"poll_interval": 0.2},
            name="MediaToolkitBrowserBridge",
            daemon=True,
        )
        self._thread.start()
        return True, f"Listening on http://127.0.0.1:{self._port}"

    def stop(self) -> None:
        httpd = self._httpd
        self._httpd = None
        self._port = 0
        if httpd is not None:
            try:
                httpd.shutdown()
            except Exception:
                pass
            try:
                httpd.server_close()
            except Exception:
                pass
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        self._thread = None
