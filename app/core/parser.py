"""Smart parser for pasted N_m3u8DL-RE or curl commands."""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass, field


@dataclass
class ParsedCommand:
    """Fields extracted from a pasted N_m3u8DL-RE or curl CLI string."""

    detected: bool = False
    source_kind: str = ""  # "n_m3u8dl_re" or "curl"
    url: str = ""
    headers: list[str] = field(default_factory=list)
    keys: list[str] = field(default_factory=list)
    save_name: str = ""
    save_dir: str = ""
    mux_format: str = ""
    select_video: str = ""
    select_audio: str = ""
    select_subtitle: str = ""
    proxy_url: str = ""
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
        return ", ".join(parts)


def _safe_split(text: str) -> list[str]:
    """Split a shell command line forgivingly across Windows/Linux quoting styles."""
    # Remove line continuations (`\` on bash, `^` on cmd, `` ` `` on PowerShell)
    cleaned = re.sub(r"\s*(\\|\^|`)\s*\r?\n\s*", " ", text.strip())
    try:
        return shlex.split(cleaned, posix=True)
    except ValueError:
        # Fallback if quotes are unbalanced (e.g., partial copy-paste)
        return shlex.split(cleaned + '"', posix=True) if cleaned.count('"') % 2 else cleaned.split()


def looks_like_cli_command(text: str) -> bool:
    """Return True if the user pasted a full N_m3u8DL-RE or curl command instead of a bare URL."""
    s = text.strip()
    if not s:
        return False
    low = s.lower()
    if re.match(r'^"?([^"\s]*[/\\])?(n_m3u8dl-re(\.exe)?|curl(\.exe)?)"?\s+', low):
        return True
    # Also catch cases where user pasted `"https://..." -H "..." --key ...` without the exe name
    if (" -h " in low or " --header " in low or " --key " in low) and (
        "http://" in low or "https://" in low
    ):
        return True
    return False


def parse_pasted_command(raw_text: str) -> ParsedCommand:
    """Parse a pasted N_m3u8DL-RE or curl command into structured GUI fields."""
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
    while idx < n:
        tok = tokens[idx]
        low = tok.lower()

        def take_next() -> str:
            nonlocal idx
            if idx + 1 < n:
                idx += 1
                return tokens[idx]
            return ""

        if tok in ("-H", "--header"):
            val = take_next()
            if val:
                result.headers.append(val)
        elif low.startswith("--header="):
            result.headers.append(tok.split("=", 1)[1])
        elif tok == "--key":
            val = take_next()
            if val:
                result.keys.append(val)
        elif low.startswith("--key="):
            result.keys.append(tok.split("=", 1)[1])
        elif tok == "--save-name":
            result.save_name = take_next()
        elif low.startswith("--save-name="):
            result.save_name = tok.split("=", 1)[1]
        elif tok == "--save-dir":
            result.save_dir = take_next()
        elif low.startswith("--save-dir="):
            result.save_dir = tok.split("=", 1)[1]
        elif tok in ("-sv", "--select-video"):
            result.select_video = take_next()
        elif tok in ("-sa", "--select-audio"):
            result.select_audio = take_next()
        elif tok in ("-ss", "--select-subtitle"):
            result.select_subtitle = take_next()
        elif tok in ("--custom-proxy", "-x", "--proxy"):
            result.proxy_url = take_next()
        elif tok in ("-M", "--mux-after-done"):
            val = take_next()
            fmt_match = re.search(r"format=(mp4|mkv)", val, re.IGNORECASE)
            if fmt_match:
                result.mux_format = fmt_match.group(1).lower()
            elif val.lower() in ("mp4", "mkv"):
                result.mux_format = val.lower()
        elif tok in ("-A", "--user-agent"):
            ua = take_next()
            if ua:
                result.headers.append(f"User-Agent: {ua}")
        elif tok in ("-e", "--referer"):
            ref = take_next()
            if ref:
                result.headers.append(f"Referer: {ref}")
        elif tok in ("-b", "--cookie"):
            ck = take_next()
            if ck:
                result.headers.append(f"Cookie: {ck}")
        elif not tok.startswith("-") and not result.url:
            if tok.startswith(("http://", "https://")) or "." in tok:
                result.url = tok
        elif result.source_kind == "n_m3u8dl_re":
            # Preserve unrecognized N_m3u8DL-RE flags as extra args if they aren't curl-only
            if tok not in ("--auto-select", "--no-date-info"):
                result.extra_args.append(tok)

        idx += 1

    if not result.url:
        # Fallback regex extraction if URL was embedded unusually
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
    if "invalid key" in low or "decrypt" in low and "error" in low:
        return "Decryption failed — verify your KID:KEY format (32-hex:32-hex) and mp4decrypt path."
    if tool_kind == "ffmpeg" and ("invalid data found" in low or "moov atom not found" in low):
        return "FFmpeg could not read the input file — it may still be encrypted or corrupted."
    return ""
