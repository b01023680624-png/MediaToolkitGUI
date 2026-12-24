"""Smart full-featured parser for pasted N_m3u8DL-RE or curl commands."""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass, field


@dataclass
class ParsedCommand:
    """All structured GUI options extracted from a pasted N_m3u8DL-RE or curl command."""

    detected: bool = False
    source_kind: str = ""  # "n_m3u8dl_re" or "curl"
    url: str = ""
    headers: list[str] = field(default_factory=list)
    keys: list[str] = field(default_factory=list)
    key_text_file: str = ""
    decryption_engine: str = ""
    save_name: str = ""
    save_dir: str = ""
    tmp_dir: str = ""
    mux_enabled: bool | None = None
    mux_format: str = ""
    muxer: str = ""
    keep_temp_after_mux: bool | None = None
    auto_select: bool | None = None
    select_video: str = ""
    select_audio: str = ""
    select_subtitle: str = ""
    sub_format: str = ""
    thread_count: int | None = None
    retry_count: int | None = None
    max_speed: str = ""
    proxy_url: str = ""
    use_system_proxy: bool | None = None
    del_after_done: bool | None = None
    no_date_info: bool | None = None
    live_real_time_merge: bool | None = None
    live_record_limit: str = ""
    extra_args: list[str] = field(default_factory=list)

    def summary(self) -> str:
        parts = []
        if self.url:
            parts.append("URL")
        if self.headers:
            parts.append(f"{len(self.headers)} header(s)")
        if self.keys:
            parts.append(f"{len(self.keys)} key(s)")
        if self.save_name:
            parts.append(f"name '{self.save_name}'")
        if self.mux_format:
            parts.append(f"format {self.mux_format.upper()}")
        if self.thread_count is not None:
            parts.append(f"{self.thread_count} threads")
        if self.select_video or self.select_audio or self.select_subtitle:
            parts.append("stream filters")
        if self.extra_args:
            parts.append(f"{len(self.extra_args)} extra flag(s)")
        return ", ".join(parts)


def _safe_split(text: str) -> list[str]:
    """Split a shell command line forgivingly across Windows/Linux quoting styles."""
    cleaned = re.sub(r"\s*(\\|\^|`)\s*\r?\n\s*", " ", text.strip())
    try:
        return shlex.split(cleaned, posix=True)
    except ValueError:
        if cleaned.count('"') % 2 == 1:
            try:
                return shlex.split(cleaned + '"', posix=True)
            except ValueError:
                pass
        return cleaned.split()


def _parse_bool(val: str) -> bool | None:
    low = val.strip().lower()
    if low in ("true", "1", "yes"):
        return True
    if low in ("false", "0", "no"):
        return False
    return None


def looks_like_cli_command(text: str) -> bool:
    """Return True if the user pasted a full N_m3u8DL-RE or curl command instead of a bare URL."""
    s = text.strip()
    if not s:
        return False
    low = s.lower()
    if re.match(r'^["\']?([^"\'\s]*[/\\])?(n_m3u8dl-re(\.exe)?|curl(\.exe)?)["\']?\s+', low):
        return True
    # Also catch pasted arguments without the binary name (e.g. `"https://..." -H "..." --key ...`)
    if any(
        flag in low
        for flag in (
            " -h ",
            " --header ",
            " --key ",
            " --save-name ",
            " -m ",
            " --mux-after-done ",
            " -sv ",
            " -sa ",
            " --thread-count ",
        )
    ) and ("http://" in low or "https://" in low or ".m3u8" in low or ".mpd" in low):
        return True
    return False


def parse_pasted_command(raw_text: str) -> ParsedCommand:
    """Parse a pasted N_m3u8DL-RE or curl command into all structured GUI options."""
    if not looks_like_cli_command(raw_text):
        return ParsedCommand(detected=False)

    tokens = _safe_split(raw_text)
    if not tokens:
        return ParsedCommand(detected=False)

    result = ParsedCommand(detected=True)
    first_low = tokens[0].lower().replace("\\", "/").rsplit("/", 1)[-1]

    if first_low in ("n_m3u8dl-re", "n_m3u8dl-re.exe"):
        result.source_kind = "n_m3u8dl_re"
        idx = 1
    elif first_low in ("curl", "curl.exe"):
        result.source_kind = "curl"
        idx = 1
    else:
        result.source_kind = "n_m3u8dl_re"
        idx = 0

    n = len(tokens)

    def peek_next() -> str:
        return tokens[idx + 1] if idx + 1 < n else ""

    def take_next() -> str:
        nonlocal idx
        if idx + 1 < n:
            idx += 1
            return tokens[idx]
        return ""

    def take_optional_bool(default: bool = True) -> bool:
        nxt = peek_next()
        parsed = _parse_bool(nxt)
        if parsed is not None:
            take_next()
            return parsed
        return default

    while idx < n:
        tok = tokens[idx]
        low = tok.lower()

        # Split --flag=value into (flag, inline_val)
        inline_val: str | None = None
        if tok.startswith("--") and "=" in tok:
            flag, inline_val = tok.split("=", 1)
            flag_low = flag.lower()
        else:
            flag = tok
            flag_low = low

        def get_val() -> str:
            return inline_val if inline_val is not None else take_next()

        if flag in ("-H", "--header") or flag_low == "--header":
            val = get_val()
            if val:
                result.headers.append(val)
        elif flag_low == "--key":
            val = get_val()
            if val:
                result.keys.append(val)
        elif flag_low == "--key-text-file":
            result.key_text_file = get_val()
        elif flag_low == "--decryption-engine":
            result.decryption_engine = get_val().upper()
        elif flag_low in ("--decryption-binary-path", "--ffmpeg-binary-path"):
            # Handled automatically by configured tool paths
            get_val()
        elif flag_low == "--save-name":
            from app.core.commands import sanitize_filename

            raw_name = get_val()
            result.save_name = sanitize_filename(raw_name, fallback="") if raw_name else ""
        elif flag_low == "--save-dir":
            result.save_dir = get_val()
        elif flag_low == "--tmp-dir":
            result.tmp_dir = get_val()
        elif flag in ("-sv", "--select-video") or flag_low == "--select-video":
            result.select_video = get_val()
        elif flag in ("-sa", "--select-audio") or flag_low == "--select-audio":
            result.select_audio = get_val()
        elif flag in ("-ss", "--select-subtitle") or flag_low == "--select-subtitle":
            result.select_subtitle = get_val()
        elif flag_low == "--sub-format":
            result.sub_format = get_val().upper()
        elif flag_low == "--thread-count":
            raw_num = get_val()
            if raw_num.isdigit():
                result.thread_count = max(1, min(64, int(raw_num)))
        elif flag_low == "--download-retry-count":
            raw_num = get_val()
            if raw_num.isdigit():
                result.retry_count = max(0, min(20, int(raw_num)))
        elif flag in ("-R", "--max-speed") or flag_low == "--max-speed":
            result.max_speed = get_val()
        elif flag in ("--custom-proxy", "-x", "--proxy") or flag_low == "--custom-proxy":
            result.proxy_url = get_val()
        elif flag_low == "--use-system-proxy":
            result.use_system_proxy = (
                _parse_bool(inline_val) if inline_val is not None else take_optional_bool(True)
            )
        elif flag_low == "--auto-select":
            result.auto_select = (
                _parse_bool(inline_val) if inline_val is not None else take_optional_bool(True)
            )
        elif flag_low == "--del-after-done":
            result.del_after_done = (
                _parse_bool(inline_val) if inline_val is not None else take_optional_bool(True)
            )
        elif flag_low == "--no-date-info":
            result.no_date_info = (
                _parse_bool(inline_val) if inline_val is not None else take_optional_bool(True)
            )
        elif flag_low == "--live-real-time-merge":
            result.live_real_time_merge = (
                _parse_bool(inline_val) if inline_val is not None else take_optional_bool(True)
            )
        elif flag_low == "--live-record-limit":
            result.live_record_limit = get_val()
        elif flag in ("-M", "--mux-after-done") or flag_low == "--mux-after-done":
            val = get_val()
            result.mux_enabled = True
            fmt_match = re.search(r"format=(mp4|mkv)", val, re.IGNORECASE)
            if fmt_match:
                result.mux_format = fmt_match.group(1).lower()
            elif val.lower() in ("mp4", "mkv"):
                result.mux_format = val.lower()
            muxer_match = re.search(r"muxer=(ffmpeg|mkvmerge)", val, re.IGNORECASE)
            if muxer_match:
                result.muxer = muxer_match.group(1).lower()
            keep_match = re.search(r"keep=(true|false)", val, re.IGNORECASE)
            if keep_match:
                result.keep_temp_after_mux = keep_match.group(1).lower() == "true"
        elif flag in ("-A", "--user-agent"):
            ua = get_val()
            if ua:
                result.headers.append(f"User-Agent: {ua}")
        elif flag in ("-e", "--referer"):
            ref = get_val()
            if ref:
                result.headers.append(f"Referer: {ref}")
        elif flag in ("-b", "--cookie"):
            ck = get_val()
            if ck:
                result.headers.append(f"Cookie: {ck}")
        elif not tok.startswith("-") and not result.url:
            if tok.startswith(("http://", "https://")) or "." in tok:
                result.url = tok
        elif result.source_kind == "n_m3u8dl_re":
            result.extra_args.append(tok)

        idx += 1

    if not result.url:
        m = re.search(r'https?://[^\s"\']+', raw_text)
        if m:
            result.url = m.group(0)

    if not result.url:
        return ParsedCommand(detected=False)
    return result


def diagnose_failure(tool_kind: str, logs: list[str]) -> str:
    """Inspect CLI logs and return a plain-English hint explaining why a job failed."""
    joined = "\n".join(logs[-60:])
    low = joined.lower()

    if "failed to load url" in low:
        if "n_m3u8dl-re " in low and "loading url: n_m3u8dl-re" in low:
            return "A full command was passed as the URL instead of only the stream link."
        return (
            "Could not load the stream URL. Common causes: the link/token expired, "
            "required HTTP headers (Referer / Origin / User-Agent / Cookie) are missing, "
            "or a proxy/VPN is needed."
        )
    if "403" in low or "forbidden" in low:
        return "Server returned HTTP 403 Forbidden — check your Referer, Origin, User-Agent, or Cookie headers."
    if "404" in low or "not found" in low:
        return "Stream or segment returned HTTP 404 Not Found — the playlist URL may have expired."
    if "failed to start" in low or "no such file or directory" in low:
        return "Tool binary could not be started — open Settings and click 'Auto-Install Missing Tools'."
    if "invalid key" in low or ("decrypt" in low and "error" in low):
        return "Decryption failed — verify your KID:KEY format (32-hex:32-hex) and mp4decrypt path."
    if tool_kind == "ffmpeg" and ("invalid data found" in low or "moov atom not found" in low):
        return "FFmpeg could not read the input file — it may still be encrypted or corrupted."
    return ""
